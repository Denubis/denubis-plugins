"""Step 2.3 & 2.4 tests: CLI parity, unified wake, Claude hold, agy input_guard."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from denubis_supervision.adapters import agy_input_guard
from denubis_supervision.adapters.agy import AgyAdapter, AgyApprovalCoordinator
from denubis_supervision.adapters.agy_input_guard import (
    InputGuardError,
    PaneGuardSnapshot,
    is_agy_permission_dialog_visible,
    send_guarded_agy_decision,
)
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.adapters.claude import ClaudeAdapter, HeldPermissionCoordinator
from denubis_supervision.cli import main as cli_main
from denubis_supervision.client import SupervisionClient
from denubis_supervision.daemon import EphemeralSecretStore, SupervisionDaemon
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux

REPO_ROOT = Path(__file__).resolve().parents[1]
INTAKE_SCRIPT = (
    REPO_ROOT
    / "plugins"
    / "denubis-external-agents"
    / "scripts"
    / "agy_approver_intake.py"
)


def _mock_proc_root(tmp_path: Path, pane_pid: int = 4000, fg_pid: int = 4001) -> Path:
    proc_root = tmp_path / "proc"
    (proc_root / str(pane_pid)).mkdir(parents=True)
    (proc_root / str(fg_pid)).mkdir(parents=True)
    # Fields after ") ": state ppid pgrp session tty_nr tpgid ... [19]=starttime
    pane_fields = ["S", "1", "4000", "4000", "0", str(fg_pid)] + ["0"] * 16
    fg_fields = (
        ["S", str(pane_pid), str(fg_pid), "4000", "0", str(fg_pid)]
        + ["0"] * 13
        + ["987654", "0", "0"]
    )
    (proc_root / str(pane_pid) / "stat").write_text(
        f"{pane_pid} (bash) " + " ".join(pane_fields)
    )
    (proc_root / str(fg_pid) / "stat").write_text(
        f"{fg_pid} (agy) " + " ".join(fg_fields)
    )
    return proc_root


def test_cli_allows_25_seconds_for_live_approval(monkeypatch, capsys) -> None:
    from denubis_supervision.protocol import Response

    def approve(_self, method, _params, *, caller_presence_id, io_timeout):
        assert method == "record_approval"
        assert io_timeout == 25.0
        return Response.success("test", {"decision": "accept"})

    monkeypatch.setattr(SupervisionClient, "call", approve)
    assert (
        cli_main(
            [
                "--no-auto-caller",
                "approve",
                "--mandate-id",
                "m",
                "--edge-id",
                "e",
                "--request-id",
                "r",
                "--tool-name",
                "Bash",
                "--request-summary",
                "test",
                "--decision",
                "accept",
                "--reason",
                "test",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["result"]["decision"] == "accept"


def test_daemon_accepts_a_client_disconnect_after_request_processing() -> None:
    import socket
    from io import BytesIO
    from unittest.mock import Mock

    from denubis_supervision.daemon import _RequestHandler
    from denubis_supervision.protocol import Response

    for disconnect in (BrokenPipeError, ConnectionResetError):
        handler = object.__new__(_RequestHandler)
        handler.rfile = BytesIO(b"request\n")
        handler.server = Mock()
        process = handler.server.daemon_ref.process_raw_line
        process.return_value = Response.success("test", {"recorded": True})
        handler.wfile = Mock()
        handler.wfile.write.side_effect = disconnect
        handler.connection, client = socket.socketpair()
        with handler.connection, client:
            handler.handle()
        process.assert_called_once_with(b"request\n")
        handler.wfile.write.assert_called_once()


def test_tail_client_preserves_event_and_assistant_item_beyond_one_mib(
    tmp_path, monkeypatch
) -> None:
    from denubis_supervision.protocol import Response

    text = "message\n" * 150_000
    expected = {
        "events": [{"event_id": "stop-event"}],
        "items": [{"type": "agentMessage", "text": text}],
    }

    def reply(_line: bytes) -> Response:
        return Response.success("tail-request", expected)

    socket_path = tmp_path / "hub.sock"
    daemon = SupervisionDaemon(socket_path, SupervisionService(InMemoryStore()))
    monkeypatch.setattr(daemon, "process_raw_line", reply)
    thread = threading.Thread(target=daemon.serve_forever)
    thread.start()
    try:
        assert daemon.wait_until_ready(timeout=3.0)
        response = SupervisionClient(socket_path).call("tail_edge", {"edge_id": "edge"})
        assert response.ok, response.error
        assert response.result == expected
    finally:
        daemon.shutdown()
        thread.join(timeout=3.0)


def test_cli_auto_discovery_upserts_presence_and_captures_csrf_across_rpcs(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    sock_path = tmp_path / "run" / "hub.sock"
    store = InMemoryStore()
    secrets = EphemeralSecretStore()
    service = SupervisionService(store, tmux=FakeTmux(100, {"%55": ("@1", 255)}))
    daemon = SupervisionDaemon(sock_path, service, secret_store=secrets)
    t = threading.Thread(target=daemon.serve_forever, daemon=True)
    t.start()
    assert daemon.wait_until_ready(timeout=2.0)

    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "conv-auto-1")
    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "127.0.0.1:41111")
    monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "ram-only-csrf-777")
    monkeypatch.setenv("ANTIGRAVITY_PROJECT_ID", "proj-abc-123")
    monkeypatch.setenv("TMUX_PANE", "%55")
    try:
        assert cli_main(["--socket", str(sock_path), "status"]) == 0
        out1 = json.loads(capsys.readouterr().out)
        assert out1["ok"] is True
        presences = out1["result"]["presences"]
        assert len(presences) == 1
        pid1 = presences[0]["presence_id"]
        assert secrets.get(pid1, "antigravity_csrf_token") == "ram-only-csrf-777"
        assert secrets.get(pid1, "antigravity_project_id") == "proj-abc-123"
        assert "ram-only-csrf-777" not in json.dumps(store.presences, default=str)

        # Second call with rotated CSRF upserts the SAME presence_id (no duplicate row)
        monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "ram-only-csrf-888")
        assert cli_main(["--socket", str(sock_path), "status"]) == 0
        out2 = json.loads(capsys.readouterr().out)
        assert len(out2["result"]["presences"]) == 1
        assert out2["result"]["presences"][0]["presence_id"] == pid1
        assert secrets.get(pid1, "antigravity_csrf_token") == "ram-only-csrf-888"

        # AgyAdapter._target_ls_env propagates ANTIGRAVITY_PROJECT_ID alongside LS/CSRF
        agy_adapter = service.adapters["agy"]
        env_pair = agy_adapter._target_ls_env(store.get_presence(pid1))
        assert isinstance(env_pair, tuple)
        env_map, conv = env_pair
        assert conv == "conv-auto-1"
        assert env_map["ANTIGRAVITY_PROJECT_ID"] == "proj-abc-123"
        assert env_map["ANTIGRAVITY_CSRF_TOKEN"] == "ram-only-csrf-888"
    finally:
        daemon.shutdown()
        t.join(timeout=2.0)


def test_unified_exclusive_claim_wake_and_endpoint_retry() -> None:
    store = InMemoryStore()
    wakes: list[str] = []
    should_fail = {"flag": False}

    class _WakeAdapter:
        harness = "agy"

        def wake(self, _presence: dict[str, Any], *, pointer: str) -> AdapterResult:
            if should_fail["flag"]:
                return AdapterResult(
                    ok=False, status="error", message="csrf rotated / 401"
                )
            wakes.append(pointer)
            return AdapterResult(ok=True, status="confirmed")

    svc = SupervisionService(
        store,
        tmux=FakeTmux(100, {"%1": ("@1", 200), "%2": ("@1", 201)}),
        adapters={"agy": _WakeAdapter()},
        sync_push_wake=True,
    )
    sup = svc.register_presence(
        harness="agy",
        project_realpath="/repo",
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%1",
        pid=200,
        endpoint_kind="agy_agentapi",
        endpoint_addr="127.0.0.1:41000",
        vendor_session_id="conv-sup",
    )
    wrk = svc.register_presence(
        harness="codex",
        project_realpath="/repo",
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%2",
        pid=201,
        endpoint_kind="codex_rpc",
        vendor_session_id="thr-wrk",
    )
    inst = svc.start_supervisor_instance(sup["presence_id"], granted_by="brian")
    edge = svc.bind_edge(inst["instance_id"], wrk["presence_id"], mandate="execute")

    disp1 = svc.create_dispatch(
        edge["edge_id"], mandate="execute", subject="s1", prompt_text="p1"
    )
    assert disp1["wake_delivery"] == "push"

    # 1. Successful push claims event atomically -> Stop pull gets NO duplicate wake.
    svc.record_event(
        producer_key="ev-push-ok-1",
        presence_id=wrk["presence_id"],
        edge_id=edge["edge_id"],
        kind="stop",
    )
    assert len(wakes) == 1
    sup_stop = svc.record_event(
        producer_key="ev-sup-stop-1",
        presence_id=sup["presence_id"],
        kind="stop",
    )
    assert "pending_wake" not in sup_stop

    # 2. Failed push leaves event unclaimed -> Stop pull retrieves it AND next send
    # keeps the configured push route.
    should_fail["flag"] = True
    svc.record_event(
        producer_key="ev-push-fail-2",
        presence_id=wrk["presence_id"],
        edge_id=edge["edge_id"],
        kind="stop",
    )
    assert len(wakes) == 1
    [failure] = svc._wakes.failures()
    assert failure["presence_id"] == sup["presence_id"]
    disp2 = svc.create_dispatch(
        edge["edge_id"], mandate="execute", subject="s2", prompt_text="p2"
    )
    assert disp2["wake_delivery"] == "push"

    sup_stop2 = svc.record_event(
        producer_key="ev-sup-stop-2",
        presence_id=sup["presence_id"],
        kind="stop",
    )
    assert "kind=stop" in sup_stop2["pending_wake"]

    # 3. Re-registration keeps the push route.
    svc.register_presence(
        harness="agy",
        project_realpath="/repo",
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%1",
        pid=200,
        endpoint_kind="agy_agentapi",
        endpoint_addr="127.0.0.1:41001",
        vendor_session_id="conv-sup",
    )
    disp3 = svc.create_dispatch(
        edge["edge_id"], mandate="execute", subject="s3", prompt_text="p3"
    )
    assert disp3["wake_delivery"] == "push"


def test_claude_held_permission_approve_and_native_retirement(tmp_path: Path) -> None:
    store = InMemoryStore()
    coord = HeldPermissionCoordinator()
    state_box = {"state": "blocked"}
    blocked_sampled = threading.Event()

    def observe_state(_presence: Any) -> str:
        state = state_box["state"]
        if state == "blocked":
            blocked_sampled.set()
        return state

    svc = SupervisionService(
        store,
        tmux=FakeTmux(100, {"%1": ("@1", 200), "%2": ("@1", 201)}),
        adapters={"claude": ClaudeAdapter(permission_coordinator=coord)},
        permission_coordinator=coord,
        claude_state_checker=observe_state,
        sync_push_wake=True,
    )
    sup = svc.register_presence(
        harness="agy",
        project_realpath=str(tmp_path),
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%1",
        pid=200,
        endpoint_kind="agy_agentapi",
    )
    wrk = svc.register_presence(
        harness="claude",
        project_realpath=str(tmp_path),
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%2",
        pid=201,
        endpoint_kind="claude_inbox",
        vendor_session_id="claude-sess-1",
    )
    # Unbound Claude session returns immediately with held=False
    unbound = svc.hold_permission_request(
        producer_key="unbound-1",
        vendor_session_id="claude-sess-1",
        tool_name="Bash",
        hold_timeout=5.0,
    )
    assert unbound == {"held": False, "decision": None}

    inst = svc.start_supervisor_instance(sup["presence_id"], granted_by="brian")
    edge = svc.bind_edge(inst["instance_id"], wrk["presence_id"], mandate="execute")
    mandate = svc.grant_approval_mandate(
        edge["edge_id"],
        task_statement="run tests",
        cwd_root=str(tmp_path),
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
        granted_by="brian",
    )

    # 1. Held request resolved via supervisor record_approval -> allow
    hold_res: dict[str, Any] = {}

    def _run_hold(key: str) -> None:
        hold_res["out"] = svc.hold_permission_request(
            producer_key=key,
            vendor_session_id="claude-sess-1",
            tool_name="Read",
            tool_input={"file_path": str(tmp_path / "a.py")},
            hold_timeout=5.0,
        )

    th = threading.Thread(target=_run_hold, args=("perm-hold-1",), daemon=True)
    th.start()
    deadline = time.monotonic() + 2.0
    events: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        events = store.list_events_for_edge(edge["edge_id"])
        if events:
            break
        time.sleep(0.02)
    req_id = events[-1]["payload_json"]["request_id"]
    audit = svc.record_approval_decision(
        mandate["mandate_id"],
        edge["edge_id"],
        request_id=req_id,
        tool_name="Read",
        request_summary="read a.py",
        decision="accept",
        one_line_reason="in scope",
    )
    th.join(timeout=2.0)
    assert audit["decision"] == "accept"
    assert hold_res["out"]["decision"] == "allow"

    # 2. Native pane answer retires held request via claude_state != 'blocked',
    # leaving a second identical request answerable.
    hold_res2: dict[str, Any] = {}

    def _run_hold2() -> None:
        hold_res2["out"] = svc.hold_permission_request(
            producer_key="perm-hold-2",
            vendor_session_id="claude-sess-1",
            tool_name="Read",
            tool_input={"file_path": str(tmp_path / "a.py")},
            hold_timeout=5.0,
        )

    th2 = threading.Thread(target=_run_hold2, daemon=True)
    blocked_sampled.clear()
    th2.start()
    assert blocked_sampled.wait(timeout=2.0)
    state_box["state"] = "running"
    th2.join(timeout=2.0)
    assert hold_res2["out"]["state"] == "retired"
    assert hold_res2["out"]["decision"] is None


def test_claude_hold_samples_native_prompt_before_first_wait(monkeypatch) -> None:
    coord = HeldPermissionCoordinator()
    entry = coord.register_pending(
        "request", presence_id="worker", edge_id="edge", tool_name="Bash"
    )
    now = 0.0

    def advance(timeout: float) -> bool:
        nonlocal now
        now += timeout
        return entry.resolved.is_set()

    monkeypatch.setattr(time, "monotonic", lambda: now)
    monkeypatch.setattr(entry.resolved, "wait", advance)
    svc = SupervisionService(
        InMemoryStore(),
        permission_coordinator=coord,
        claude_state_checker=lambda _: (
            "blocked" if now == 0 else "unknown" if now < 0.08 else "idle"
        ),
    )

    svc._await_held_permission(entry, presence={}, request_id="request", hold_timeout=1)

    assert entry.state == "retired"
    assert now >= 0.08


def test_agy_input_guard_bridge_43_col_and_refusals(tmp_path: Path) -> None:
    proc_root = _mock_proc_root(tmp_path)
    dialog_43_col = (
        "Allow creation of this file?\n"
        "Path: /tmp/a-very-long-wrapped-path/foo.txt\n"
        "  \u203a 1. Yes\n"
        "    2. No\n"
    )
    assert is_agy_permission_dialog_visible(dialog_43_col) is True
    assert is_agy_permission_dialog_visible("Idle prompt > ") is False

    tmux_calls: list[tuple[str, ...]] = []
    sync_flag = {"val": "0"}
    dialog_open = {"val": True}

    def fake_tmux(cmd: tuple[str, ...]) -> str:
        tmux_calls.append(cmd)
        if cmd[1] == "capture-pane":
            return dialog_43_col if dialog_open["val"] else "done\n"
        if cmd[1] == "display-message":
            return f"$1\t@1\t%42\t4000\tagy\t{sync_flag['val']}\n"
        if cmd[1] == "if-shell":
            return ""
        return ""

    # 1. Valid dialog + 6-field guard sends single-action '1'
    send_guarded_agy_decision("%42", "accept", runner=fake_tmux, proc_root=proc_root)
    if_shells = [c for c in tmux_calls if c[1] == "if-shell"]
    assert len(if_shells) == 1
    assert "send-keys -t '$1:@1.%42' 1" in if_shells[0]

    # 2. Closed dialog refused with zero keystrokes
    dialog_open["val"] = False
    try:
        send_guarded_agy_decision(
            "%42", "accept", runner=fake_tmux, proc_root=proc_root
        )
        raise AssertionError("expected InputGuardError when dialog closed")
    except InputGuardError as exc:
        assert "no longer open" in str(exc)

    # 3. synchronize-panes=1 refused with zero keystrokes
    dialog_open["val"] = True
    sync_flag["val"] = "1"
    try:
        send_guarded_agy_decision(
            "%42", "accept", runner=fake_tmux, proc_root=proc_root
        )
        raise AssertionError("expected InputGuardError when synchronize-panes on")
    except InputGuardError as exc:
        assert "synchronize-panes" in str(exc)

    # 4. Changed foreground process refused
    sync_flag["val"] = "0"
    stale_snap = PaneGuardSnapshot(
        session_id="$1",
        window_id="@1",
        pane_id="%42",
        pane_pid=4000,
        pane_current_command="agy",
        pane_synchronized="0",
        foreground_pid=4001,
        foreground_start_ticks=111111,
    )
    try:
        send_guarded_agy_decision(
            "%42",
            "decline",
            expected_snapshot=stale_snap,
            runner=fake_tmux,
            proc_root=proc_root,
        )
        raise AssertionError("expected InputGuardError when fg process changed")
    except InputGuardError as exc:
        assert "foreground process changed" in str(exc)


@pytest.mark.parametrize(
    ("refused", "expected"), [(True, "refused"), (False, "uncertain")]
)
def test_agy_input_guard_distinguishes_dispatch_uncertainty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    refused: bool,
    expected: str,
) -> None:
    fake_proc = _mock_proc_root(tmp_path)
    attempts: list[tuple[str, ...]] = []
    effects: list[str] = []

    def run(
        command: tuple[str, ...], **_kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        if command[1] == "capture-pane":
            return subprocess.CompletedProcess(command, 0, "1. Yes\n2. No", "")
        if command[1] == "display-message":
            return subprocess.CompletedProcess(
                command, 0, "$1\t@1\t%42\t4000\tagy\t0\n", ""
            )
        assert command[1] == "if-shell"
        attempts.append(command)
        if refused:
            return subprocess.CompletedProcess(
                command,
                0,
                "source process changed or synchronize-panes enabled; input refused\n",
                "",
            )
        effects.append(command[6])
        return subprocess.CompletedProcess(command, -15, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    foreground_identity = agy_input_guard.foreground_identity

    def inspect_fake_proc(pane_pid: int, *, proc_root: Path) -> tuple[int, int] | None:
        assert proc_root == Path("/proc")
        return foreground_identity(pane_pid, proc_root=fake_proc)

    monkeypatch.setattr(
        agy_input_guard,
        "foreground_identity",
        inspect_fake_proc,
    )
    approvals = AgyApprovalCoordinator()
    adapter = AgyAdapter(
        secret_store=EphemeralSecretStore(),
        approval_coordinator=approvals,
    )
    call = approvals.open_call(
        tool_call_id="call",
        presence_id="presence",
        edge_id=None,
        pane_id="%42",
        tool_name="write_file",
        tool_args={"Path": "/repo/example"},
        effective_decision="ask",
        escalated_to_human=True,
    )
    answer = partial(
        adapter.approve,
        {"presence_id": "presence"},
        request_id="call",
        decision="accept",
        human_override=True,
        expected_call=call,
    )
    assert answer().status == expected
    assert answer().status == "refused"
    assert len(attempts) == (2 if refused else 1)
    assert len(effects) == (0 if refused else 1)


def test_agy_input_guard_recognizes_native_command_confirmation() -> None:
    command_confirmation = (
        "Run this command?\n"
        "> 1. Yes, run command\n"
        "  2. Yes, and always allow in this\n"
        "conversation for commands that start with\n"
        "  3. Yes, and always allow for commands\n"
        "that start with 'fixture' (Persist to\n"
        "settings.json)\n"
        "  4. No, cancel\n"
    )
    assert is_agy_permission_dialog_visible(command_confirmation)
    assert is_agy_permission_dialog_visible(command_confirmation + "\n" * 30)
    assert not is_agy_permission_dialog_visible(
        command_confirmation.removeprefix("Run this command?\n")
    )
    assert not is_agy_permission_dialog_visible(
        command_confirmation.replace("  4. No, cancel\n", "")
    )


def test_agy_approver_intake_passthrough_and_server_bridge(tmp_path: Path) -> None:
    sock_path = tmp_path / "run" / "hub.sock"
    store = InMemoryStore()
    secrets = EphemeralSecretStore()
    coord = AgyApprovalCoordinator()
    dialog_state = {"open": True}
    sent_keys: list[str] = []

    def fake_tmux(cmd: tuple[str, ...]) -> str:
        if cmd[1] == "capture-pane":
            return "1. Yes\n2. No\n" if dialog_state["open"] else "settled\n"
        if cmd[1] == "display-message":
            return f"$1\t@1\t%88\t{os.getpid()}\tpython3\t0\n"
        if cmd[1] == "if-shell":
            sent_keys.append(cmd[6])
            dialog_state["open"] = False
            return ""
        return ""

    agy_adapter = AgyAdapter(
        secret_store=secrets,
        tmux_runner=fake_tmux,
        approval_coordinator=coord,
        settlement_timeout=0.5,
    )
    svc = SupervisionService(
        store,
        tmux=FakeTmux(100, {"%1": ("@1", 200), "%88": ("@1", 201)}),
        adapters={"agy": agy_adapter},
        sync_push_wake=True,
    )
    daemon = SupervisionDaemon(
        sock_path, svc, secret_store=secrets, adapters={"agy": agy_adapter}
    )
    t = threading.Thread(target=daemon.serve_forever, daemon=True)
    t.start()
    assert daemon.wait_until_ready(timeout=2.0)

    # Fake agy_approver.py returning verbatim stdout for auto_approve / bare allow / ask
    fake_approver = tmp_path / "fake_agy_approver.py"
    fake_approver.write_text(
        "import json, os, sys\n"
        "sys.stdin.read()\n"
        "mode = os.environ.get('FAKE_MODE', 'bare_allow')\n"
        "if mode == 'auto_approve':\n"
        "    out = {'decision': 'auto_approve', 'reason': 'safe'}\n"
        "elif mode == 'force_ask':\n"
        "    out = {'decision': 'force_ask', 'reason': 'check'}\n"
        "else:\n"
        "    out = {'decision': 'allow'}\n"
        "sys.stdout.write(json.dumps(out))\n",
        encoding="utf-8",
    )

    try:
        sup = svc.register_presence(
            harness="codex",
            project_realpath=str(tmp_path),
            tmux_server_pid=100,
            tmux_window="@1",
            tmux_pane="%1",
            pid=200,
            endpoint_kind="codex_rpc",
        )
        wrk = svc.register_presence(
            harness="agy",
            project_realpath=str(tmp_path),
            tmux_server_pid=100,
            tmux_window="@1",
            tmux_pane="%88",
            pid=201,
            endpoint_kind="agy_agentapi",
            vendor_session_id="conv-worker-88",
        )
        inst = svc.start_supervisor_instance(sup["presence_id"], granted_by="brian")
        edge = svc.bind_edge(inst["instance_id"], wrk["presence_id"], mandate="execute")
        svc.grant_approval_mandate(
            edge["edge_id"],
            task_statement="edit workspace",
            cwd_root=str(tmp_path),
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
            granted_by="brian",
        )

        # 1. Bare {"decision": "allow"} (no-opinion file tool) NEVER auto-approves;
        # routes as 'ask' and forwards verbatim stdout to agy.
        in_payload = json.dumps(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv-worker-88",
                "cwd": str(tmp_path),
                "toolCall": {
                    "id": "call-bare-1",
                    "name": "write_file",
                    "args": {"Path": str(tmp_path / "outside_nope.txt")},
                },
            }
        )
        env_bare = {
            **os.environ,
            "DENUBIS_SUPERVISION_SOCKET": str(sock_path),
            "TMUX_PANE": "%88",
            "FAKE_MODE": "bare_allow",
        }
        proc = subprocess.run(
            [
                sys.executable,
                str(INTAKE_SCRIPT),
                "--approver-python",
                sys.executable,
                "--approver-script",
                str(fake_approver),
            ],
            input=in_payload,
            capture_output=True,
            text=True,
            env=env_bare,
            check=False,
        )
        assert proc.returncode == 0
        assert json.loads(proc.stdout) == {"decision": "allow"}
        open_call = coord.get("call-bare-1")
        assert open_call is not None
        _check_native_output(proc, open_call, coord, in_payload, env_bare)
        assert sent_keys == []

        # 2. Out-of-scope call escalates straight to Brian (escalated_to_human=True)
        esc_res = SupervisionClient(sock_path).call(
            "report_agy_pre_tool_use",
            {
                "tool_call_id": "call-oob-2",
                "tool_name": "write_file",
                "effective_decision": "ask",
                "tool_args": {"Path": "/etc/hosts"},
                "conversation_id": "conv-worker-88",
                "tmux_pane": "%88",
            },
        )
        assert esc_res.ok is True and esc_res.result is not None
        assert esc_res.result["action"] == "escalate_human"
        listed = SupervisionClient(sock_path).call(
            "list_pending_agy_approvals", {"escalated_only": True}
        )
        assert listed.ok is True and listed.result is not None
        assert any(
            item["tool_call_id"] == "call-oob-2" for item in listed.result["pending"]
        )

        # 3. PostToolUse clears tool_call_id so delayed approve refuses cleanly
        SupervisionClient(sock_path).call(
            "report_agy_post_tool_use",
            {"tool_call_id": "call-oob-2", "conversation_id": "conv-worker-88"},
        )
        assert coord.get("call-oob-2") is not None
        cleared_call = coord.get("call-oob-2")
        assert cleared_call is not None
        assert cleared_call.state == "cleared"
    finally:
        daemon.shutdown()
        t.join(timeout=2.0)


def test_register_presence_resolves_missing_tmux_identity_on_daemon(
    tmp_path: Path,
) -> None:
    """Sandboxed CLI clients sending server_pid=0/window='' upsert cleanly."""
    from denubis_supervision.tmux import TmuxController

    tmux = TmuxController(runner=lambda _: "12277\t$1\t@212\t%588\t4110965\n")
    svc = SupervisionService(InMemoryStore(), tmux=tmux)
    p1 = svc.register_presence(
        harness="agy",
        project_realpath=str(tmp_path),
        tmux_server_pid=12277,
        tmux_window="@212",
        tmux_pane="%588",
        pid=4110965,
        endpoint_kind="agy_agentapi",
        endpoint_addr="localhost:41239",
        vendor_session_id="conv-sandbox-1",
    )
    p2 = svc.register_presence(
        harness="agy",
        project_realpath=str(tmp_path),
        tmux_server_pid=0,
        tmux_window="",
        tmux_pane="%588",
        pid=0,
        endpoint_kind="agy_agentapi",
        endpoint_addr="localhost:41239",
        vendor_session_id="conv-sandbox-1",
    )
    assert p1["presence_id"] == p2["presence_id"]
    assert p2["tmux_server_pid"] == 12277
    assert p2["tmux_window"] == "@212"
    assert len(svc.store.list_active_presences()) == 1


def test_intake_unreachable_daemon_preserves_child_bytes(tmp_path):
    child = tmp_path / "child.py"
    stdout = b'{"decision":"force_ask","reason":"check"}\r\n'
    stderr = b"\xff\x00error\n"
    child.write_text(
        f"import sys\nsys.stdout.buffer.write({stdout!r})\n"
        f"sys.stderr.buffer.write({stderr!r})\nsys.exit(7)"
    )
    result = subprocess.run(
        [
            sys.executable,
            str(INTAKE_SCRIPT),
            "--approver-python",
            sys.executable,
            "--approver-script",
            str(child),
        ],
        input=b'{"toolCall":{"id":"7"}}',
        capture_output=True,
        env={**os.environ, "DENUBIS_SUPERVISION_SOCKET": str(tmp_path / "absent")},
        check=False,
    )
    assert (result.stdout, result.stderr, result.returncode) == (stdout, stderr, 7)


def _check_native_output(proc, open_call, coord, in_payload, env_bare):
    assert open_call.effective_decision == "ask"
    assert open_call.to_summary()["approver_output"] == {"decision": "allow"}
    ask = subprocess.run(
        proc.args,
        input=in_payload.replace("call-bare-1", "call-ask"),
        capture_output=True,
        text=True,
        env={**env_bare, "FAKE_MODE": "force_ask"},
        check=False,
    )
    assert ask.returncode == 0
    asked = coord.get("call-ask")
    assert asked is not None
    assert asked.to_summary()["approver_output"] == {
        "decision": "force_ask",
        "reason": "check",
    }
