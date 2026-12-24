"""Tests for Antigravity (agy 1.5.25) adapter and agy_hook.py."""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision.adapters.agy import (
    AgyAdapter,
    AgyCommandError,
    _build_bootstrap_register_prompt,
)
from denubis_supervision.adapters.base import (
    UNIVERSAL_CAPABILITIES,
    Adapter,
    AdapterResult,
    Capability,
)
from denubis_supervision.build import build_service
from denubis_supervision.daemon import EphemeralSecretStore, SupervisionDaemon
from denubis_supervision.protocol import ErrorCode
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.tmux import TmuxController
from supervision_fake_tmux import FakeTmux

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_ROOT = REPO_ROOT / "plugins" / "denubis-external-agents"
AGY_HOOK_SCRIPT = PLUGIN_ROOT / "scripts" / "agy_hook.py"
SUPERVISION_CTL_SCRIPT = PLUGIN_ROOT / "scripts" / "supervision_ctl.py"


def _make_presence(
    presence_id: str = "pres-agy-1",
    *,
    pane: str = "%42",
    endpoint_addr: str = "127.0.0.1:43123",
    conversation_id: str = "conv-uuid-1234",
) -> dict[str, Any]:
    return {
        "presence_id": presence_id,
        "harness": "agy",
        "tmux_pane": pane,
        "tmux_window": "@3",
        "endpoint_kind": "agy_agentapi",
        "endpoint_addr": endpoint_addr,
        "vendor_session_id": conversation_id,
    }


def test_agy_adapter_capabilities_and_approve_refused() -> None:
    adapter = AgyAdapter(secret_store=EphemeralSecretStore())
    assert isinstance(adapter, Adapter)
    assert adapter.harness == "agy"
    assert adapter.capabilities == (
        UNIVERSAL_CAPABILITIES
        | frozenset(
            {
                Capability.STEER,
                Capability.INTERRUPT,
                Capability.COMPACT,
                Capability.APPROVE,
            }
        )
    )
    assert Capability.APPROVE in adapter.capabilities

    # Refused cleanly when no open PreToolUse tool_call_id exists (zero keystrokes)
    res = adapter.approve(
        _make_presence(),
        request_id="req-1",
        decision="accept",
    )
    assert res.ok is False
    assert res.status == "refused"
    assert res.error_code == ErrorCode.REFUSED.value
    assert "no open agy PreToolUse" in str(res.message)

    # Standing grants are always refused
    standing = adapter.approve(
        _make_presence(),
        request_id="req-1",
        decision="acceptForSession",
    )
    assert standing.ok is False
    assert standing.status == "refused"
    assert standing.error_code == ErrorCode.REFUSED.value


def test_agy_human_answer_refuses_reused_occurrence() -> None:
    def unexpected_input(*args, **kwargs):
        pytest.fail("an answer for the replaced occurrence sent input")

    adapter = AgyAdapter(
        secret_store=EphemeralSecretStore(), guarded_decision_sender=unexpected_input
    )
    coordinator = adapter.approval_coordinator

    def on_edge(edge_id: str):
        return coordinator.open_call(
            tool_call_id="call",
            presence_id="pres-agy-1",
            pane_id="%42",
            tool_name="write_file",
            tool_args={},
            effective_decision="ask",
            edge_id=edge_id,
        )

    first = on_edge("edge-first")
    replacement = on_edge("edge-replacement")
    assert coordinator.mark_escalated("call")

    result = adapter.approve(
        _make_presence(),
        request_id="call",
        decision="accept",
        human_override=True,
        expected_call=first,
    )
    assert not result.ok and "replaced" in str(result.message)
    assert replacement.state == "open"


def test_agy_spawn_and_new_use_tmux_cwd_and_scrub_antigravity_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "supervisor-secret-csrf")
    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "127.0.0.1:9999")
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "supervisor-conv-id")

    tmux_calls: list[tuple[str, ...]] = []

    def fake_tmux(cmd: tuple[str, ...]) -> str:
        tmux_calls.append(cmd)
        if "split-window" in cmd:
            return "%77\n"
        return ""

    adapter = AgyAdapter(
        secret_store=EphemeralSecretStore(),
        tmux=TmuxController(runner=fake_tmux),
        tmux_runner=fake_tmux,
    )

    spawn_res = adapter.spawn(
        "@3",
        cwd="/tmp/worker-repo",
        model="gemini-3-pro",
        env={
            "PATH": "/usr/bin",
            "ANTIGRAVITY_CSRF_TOKEN": "leaked-csrf",
            "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:8888",
            "ANTIGRAVITY_CONVERSATION_ID": "leaked-conv",
        },
    )
    assert spawn_res.ok is True
    assert spawn_res.payload["pane_id"] == "%77"
    assert len(tmux_calls) == 1
    spawn_cmd = tmux_calls[0]
    assert spawn_cmd[:2] == ("tmux", "split-window")
    # Workspace bound via tmux -c <cwd>, NEVER agy -c <cwd>
    c_idx = spawn_cmd.index("-c")
    assert spawn_cmd[c_idx + 1] == "/tmp/worker-repo"
    shell_cmd = spawn_cmd[-1]
    assert "uv run --project" not in shell_cmd
    assert (
        "supervision-ctl --socket" in shell_cmd
        or f"{SUPERVISION_CTL_SCRIPT} --socket" in shell_cmd
    )
    assert " register" in shell_cmd
    assert "agy -c" not in shell_cmd
    assert "--continue" not in shell_cmd
    assert "leaked-csrf" not in shell_cmd
    assert "supervisor-secret-csrf" not in shell_cmd
    assert "-u ANTIGRAVITY_CSRF_TOKEN" in shell_cmd
    assert "-u ANTIGRAVITY_LS_ADDRESS" in shell_cmd
    assert "-u ANTIGRAVITY_CONVERSATION_ID" in shell_cmd

    new_res = adapter.new(
        _make_presence(pane="%77"),
        cwd="/tmp/worker-repo-2",
        model="gemini-3-pro",
    )
    assert new_res.ok is True
    assert len(tmux_calls) == 2
    respawn_cmd = tmux_calls[1]
    assert respawn_cmd[:3] == ("tmux", "respawn-pane", "-k")
    c_idx2 = respawn_cmd.index("-c")
    assert respawn_cmd[c_idx2 + 1] == "/tmp/worker-repo-2"
    assert "agy -c" not in respawn_cmd[-1]
    assert "supervisor-secret-csrf" not in respawn_cmd[-1]


def test_agy_spawn_and_new_unconditionally_unset_antigravity_vars_with_clean_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in list(os.environ):
        if key.startswith("ANTIGRAVITY_"):
            monkeypatch.delenv(key, raising=False)

    tmux_calls: list[tuple[str, ...]] = []

    def fake_tmux(cmd: tuple[str, ...]) -> str:
        tmux_calls.append(cmd)
        if "split-window" in cmd:
            return "%88\n"
        return ""

    adapter = AgyAdapter(
        secret_store=EphemeralSecretStore(),
        tmux=TmuxController(runner=fake_tmux),
        tmux_runner=fake_tmux,
    )
    spawn_res = adapter.spawn("@3", cwd="/tmp/clean-repo")
    assert spawn_res.ok is True
    new_res = adapter.new(_make_presence(pane="%88"), cwd="/tmp/clean-repo")
    assert new_res.ok is True

    expected_flags = (
        "-u ANTIGRAVITY_CONVERSATION_ID",
        "-u ANTIGRAVITY_LS_ADDRESS",
        "-u ANTIGRAVITY_CSRF_TOKEN",
        "-u ANTIGRAVITY_PROJECT_ID",
        "-u ANTIGRAVITY_AGENTAPI_EXE",
    )
    assert len(tmux_calls) == 2
    for cmd in tmux_calls:
        shell_cmd = cmd[-1]
        for flag in expected_flags:
            assert flag in shell_cmd


def test_agy_spawn_refuses_a_bypass_flag_given_as_its_model() -> None:
    tmux_calls: list[tuple[str, ...]] = []
    adapter = AgyAdapter(
        secret_store=EphemeralSecretStore(),
        tmux=TmuxController(runner=lambda cmd: (tmux_calls.append(cmd), "")[1]),
    )
    res = adapter.spawn("@3", cwd="/repo", model="--dangerously-skip-permissions")
    assert res.ok is False
    assert res.status == "refused"
    assert res.error_code == ErrorCode.REFUSED.value
    assert tmux_calls == []


def test_agy_send_wake_steer_isolate_csrf_in_ram_and_never_log_or_persist(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "wrong-supervisor-csrf")
    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "127.0.0.1:1111")
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "wrong-conv")

    store = InMemoryStore()
    service = SupervisionService(store, tmux=FakeTmux(100, {"%42": ("@3", 2000)}))
    secrets = EphemeralSecretStore()
    presence = service.register_presence(
        harness="agy",
        project_realpath="/repo",
        tmux_server_pid=100,
        tmux_window="@3",
        tmux_pane="%42",
        pid=2000,
        endpoint_kind="agy_agentapi",
        endpoint_addr="127.0.0.1:43123",
        vendor_session_id="conv-worker-99",
    )
    target_csrf = "worker-ram-only-csrf-token-xyz"
    secrets.set(presence["presence_id"], "antigravity_csrf_token", target_csrf)

    recorded: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def fake_agy(cmd: tuple[str, ...], env: Mapping[str, str]) -> str:
        recorded.append((cmd, dict(env)))
        return '{"ok": true}'

    adapter = AgyAdapter(secret_store=secrets, agy_runner=fake_agy)

    with caplog.at_level(logging.DEBUG):
        send_res = adapter.send(
            presence,
            dispatch_id="disp-1",
            prompt_text="Run targeted tests",
            mandate="verify",
        )
        wake_res = adapter.wake(
            presence,
            pointer="[supervision] event=e1 edge=ed1 kind=stop",
        )
        steer_res = adapter.steer(presence, message="Focus on edge case")

    assert send_res.ok is True
    assert wake_res.ok is True
    assert steer_res.ok is True
    assert len(recorded) == 3

    for cmd, env in recorded:
        assert cmd[:4] == ("agy", "agentapi", "send-message", "--title")
        assert cmd[5] == "conv-worker-99"
        # Only target pane's ANTIGRAVITY_* vars are set
        agy_vars = {k: v for k, v in env.items() if k.startswith("ANTIGRAVITY_")}
        assert agy_vars == {
            "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:43123",
            "ANTIGRAVITY_CSRF_TOKEN": target_csrf,
            "ANTIGRAVITY_CONVERSATION_ID": "conv-worker-99",
        }

    # CSRF token must NEVER appear in DB, results, or logs
    assert target_csrf not in json.dumps(store.presences, default=str)
    assert target_csrf not in json.dumps(send_res.to_dict())
    assert target_csrf not in json.dumps(wake_res.to_dict())
    assert target_csrf not in json.dumps(steer_res.to_dict())
    assert target_csrf not in caplog.text


def test_agy_interrupt_compact_status_and_tail_never_capture_pane() -> None:
    secrets = EphemeralSecretStore()
    presence = _make_presence()
    secrets.set(presence["presence_id"], "antigravity_csrf_token", "tok-123")

    tmux_calls: list[tuple[str, ...]] = []
    agy_calls: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def fake_tmux(cmd: tuple[str, ...]) -> str:
        tmux_calls.append(cmd)
        return ""

    def fake_agy(cmd: tuple[str, ...], env: Mapping[str, str]) -> str:
        agy_calls.append((cmd, dict(env)))
        if "get-conversation-metadata" in cmd:
            return json.dumps({"conversationId": "conv-uuid-1234", "status": "idle"})
        return "{}"

    adapter = AgyAdapter(
        secret_store=secrets,
        tmux=TmuxController(runner=fake_tmux),
        tmux_runner=fake_tmux,
        agy_runner=fake_agy,
    )

    int_res = adapter.interrupt(presence)
    assert int_res.ok is True
    assert tmux_calls == [("tmux", "send-keys", "-t", "%42", "Escape")]

    cmp_res = adapter.compact(presence)
    assert cmp_res.ok is True
    assert agy_calls[0][0] == (
        "agy",
        "conversations",
        "compact",
        "conv-uuid-1234",
        "--yes",
    )

    pres_res = adapter.check_presence(presence)
    assert pres_res.ok is True
    assert pres_res.payload["metadata"]["status"] == "idle"

    tail_res = adapter.tail(presence, limit=10)
    assert tail_res.ok is True
    assert tail_res.payload["metadata"]["conversationId"] == "conv-uuid-1234"
    assert all("capture-pane" not in " ".join(c) for c in tmux_calls)


def _compact_with(
    runner: Callable[[tuple[str, ...], Mapping[str, str]], str],
    *,
    compact_timeout: float = 5.0,
) -> AdapterResult:
    secrets = EphemeralSecretStore()
    presence = _make_presence()
    secrets.set(presence["presence_id"], "antigravity_csrf_token", "tok-123")
    adapter = AgyAdapter(
        secret_store=secrets, agy_runner=runner, compact_timeout=compact_timeout
    )
    return adapter.compact(presence)


def test_agy_compact_past_its_limit_is_left_to_finish() -> None:
    release, finished = threading.Event(), threading.Event()

    def slow_agy(_cmd: tuple[str, ...], _env: Mapping[str, str]) -> str:
        release.wait(timeout=5)
        finished.set()
        return "{}"

    result = _compact_with(slow_agy, compact_timeout=0.05)
    assert (result.ok, result.status, result.error_code) == (True, "running", None)
    assert not finished.is_set()
    release.set()
    assert finished.wait(timeout=5)


def test_agy_compact_reports_a_command_that_fails_or_cannot_start() -> None:
    def failing_agy(_cmd: tuple[str, ...], _env: Mapping[str, str]) -> str:
        raise AgyCommandError("conversation is busy")

    result = _compact_with(failing_agy)
    assert (result.status, result.message) == ("error", "conversation is busy")

    def missing_agy(_cmd: tuple[str, ...], _env: Mapping[str, str]) -> str:
        raise FileNotFoundError("agy")

    with pytest.raises(FileNotFoundError):
        _compact_with(missing_agy)


def test_agy_hook_emits_valid_json_when_daemon_down_ac03(tmp_path: Path) -> None:
    missing_sock = tmp_path / "missing.sock"
    env = os.environ.copy()
    env["DENUBIS_SUPERVISION_SOCKET"] = str(missing_sock)

    for event_name, payload in (
        ("SessionStart", {"hookEventName": "SessionStart", "conversationId": "c1"}),
        (
            "Stop",
            {
                "hookEventName": "Stop",
                "conversationId": "c1",
                "continuationActive": False,
            },
        ),
    ):
        start = time.monotonic()
        proc = subprocess.run(
            [sys.executable, str(AGY_HOOK_SCRIPT), "--event", event_name],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        elapsed = time.monotonic() - start
        assert proc.returncode == 0, proc.stderr
        assert elapsed < 1.5
        assert proc.stdout.strip() != "", "AC-03: hook stdout must never be empty"
        parsed = json.loads(proc.stdout)
        assert isinstance(parsed, dict)
        if event_name == "Stop":
            assert parsed.get("decision") != "continue"


def test_agy_hook_session_start_passes_csrf_to_daemon_ram_only(
    tmp_path: Path,
) -> None:
    sock_path = tmp_path / "run" / "hub.sock"
    store = InMemoryStore()
    secrets = EphemeralSecretStore()
    service = build_service(
        sock_path,
        store,
        secret_store=secrets,
        tmux=FakeTmux(3333, {"%11": ("@5", 2011)}),
    )
    daemon = SupervisionDaemon(sock_path, service, secret_store=secrets)

    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)

    csrf_secret = "hook-ram-only-csrf-98765"
    try:
        env = os.environ.copy()
        env["DENUBIS_SUPERVISION_SOCKET"] = str(sock_path)
        env["ANTIGRAVITY_CSRF_TOKEN"] = csrf_secret
        env["ANTIGRAVITY_LS_ADDRESS"] = "127.0.0.1:44444"
        env["ANTIGRAVITY_CONVERSATION_ID"] = "conv-hook-1"
        env["TMUX_PANE"] = "%11"
        env["TMUX"] = "/tmp/private,3333,0"
        env["PATH"] = str(tmp_path)

        proc = subprocess.run(
            [sys.executable, str(AGY_HOOK_SCRIPT), "--event", "SessionStart"],
            input=json.dumps(
                {
                    "hookEventName": "SessionStart",
                    "conversationId": "conv-hook-1",
                    "cwd": str(tmp_path),
                }
            ),
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert json.loads(proc.stdout) == {}
        assert csrf_secret not in proc.stdout
        assert csrf_secret not in proc.stderr

        assert len(store.presences) == 1
        presence_id = next(iter(store.presences))
        assert secrets.get(presence_id, "antigravity_csrf_token") == csrf_secret
        assert csrf_secret not in json.dumps(store.presences, default=str)
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_agy_hook_stop_wake_and_continuation_active_loop_guard(
    tmp_path: Path,
) -> None:
    sock_path = tmp_path / "wake.sock"
    wake_pointer = "[supervision] event=evt-1 edge=edge-1 kind=stop"
    received_stops: list[dict] = []

    server_ready = threading.Event()
    stop_flag = threading.Event()

    def _serve_fake_daemon() -> None:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
            srv.bind(str(sock_path))
            srv.listen(5)
            srv.settimeout(0.1)
            server_ready.set()
            while not stop_flag.is_set():
                try:
                    conn, _ = srv.accept()
                except TimeoutError:
                    continue
                with conn:
                    raw = conn.recv(65536).decode("utf-8")
                    req = json.loads(raw)
                    received_stops.append(req["params"]["payload_json"])
                    resp = {
                        "version": 1,
                        "request_id": req["request_id"],
                        "ok": True,
                        "result": {
                            "event_id": "evt-1",
                            "pending_wake": wake_pointer,
                        },
                    }
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))

    thread = threading.Thread(target=_serve_fake_daemon, daemon=True)
    thread.start()
    server_ready.wait(timeout=2.0)

    try:
        env = os.environ.copy()
        env["DENUBIS_SUPERVISION_SOCKET"] = str(sock_path)
        env["DENUBIS_SUPERVISION_PRESENCE_ID"] = "pres-sup-1"
        env["DENUBIS_SUPERVISION_EDGE_ID"] = "edge-1"

        # 1. continuationActive=False -> returns continue + wake pointer
        proc1 = subprocess.run(
            [sys.executable, str(AGY_HOOK_SCRIPT), "--event", "Stop"],
            input=json.dumps(
                {
                    "hookEventName": "Stop",
                    "conversationId": "conv-1",
                    "continuationActive": False,
                    "executionNum": 0,
                }
            ),
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        assert proc1.returncode == 0, proc1.stderr
        out1 = json.loads(proc1.stdout)
        assert out1 == {"decision": "continue", "reason": wake_pointer}

        # 2. continuationActive=True -> loop guard MUST allow stop
        proc2 = subprocess.run(
            [sys.executable, str(AGY_HOOK_SCRIPT), "--event", "Stop"],
            input=json.dumps(
                {
                    "hookEventName": "Stop",
                    "conversationId": "conv-1",
                    "continuationActive": True,
                    "executionNum": 1,
                }
            ),
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        assert proc2.returncode == 0, proc2.stderr
        out2 = json.loads(proc2.stdout)
        assert out2 == {"decision": "stop"}
        assert len(received_stops) == 2
        assert received_stops[1]["continuationActive"] is True
    finally:
        stop_flag.set()
        thread.join(timeout=2.0)


def test_agy_hook_stop_unique_producer_keys_and_unset_presence_id(
    tmp_path: Path,
) -> None:
    sock_path = tmp_path / "stop-corr.sock"
    received_reqs: list[dict[str, Any]] = []
    server_ready = threading.Event()
    stop_flag = threading.Event()

    def _serve_fake_daemon() -> None:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
            srv.bind(str(sock_path))
            srv.listen(5)
            srv.settimeout(0.1)
            server_ready.set()
            while not stop_flag.is_set():
                try:
                    conn, _ = srv.accept()
                except TimeoutError:
                    continue
                with conn:
                    raw = conn.recv(65536).decode("utf-8")
                    req = json.loads(raw)
                    received_reqs.append(req)
                    resp = {
                        "version": 1,
                        "request_id": req["request_id"],
                        "ok": True,
                        "result": {"event_id": "evt-x"},
                    }
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))

    thread = threading.Thread(target=_serve_fake_daemon, daemon=True)
    thread.start()
    server_ready.wait(timeout=2.0)

    try:
        env = os.environ.copy()
        env.pop("DENUBIS_SUPERVISION_PRESENCE_ID", None)
        env["DENUBIS_SUPERVISION_SOCKET"] = str(sock_path)
        env["ANTIGRAVITY_CONVERSATION_ID"] = "conv-repeat-1"
        env["TMUX_PANE"] = "%55"

        payloads = (
            {"hookEventName": "Stop", "conversationId": "conv-repeat-1"},
            {
                "hookEventName": "Stop",
                "conversationId": "conv-repeat-1",
                "executionNum": 0,
            },
        )
        for payload in payloads:
            proc = subprocess.run(
                [sys.executable, str(AGY_HOOK_SCRIPT), "--event", "Stop"],
                input=json.dumps(payload),
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            assert proc.returncode == 0, proc.stderr
            assert json.loads(proc.stdout) == {"decision": "stop"}

        assert len(received_reqs) == 2
        keys = [req["params"]["producer_key"] for req in received_reqs]
        assert keys[0] != keys[1]
        assert all(key.startswith("agy:stop:") for key in keys)
        for req in received_reqs:
            assert req["method"] == "record_event"
            assert req["params"]["vendor_session_id"] == "conv-repeat-1"
            registration = req["params"]["registration"]
            assert registration["tmux_pane"] == "%55"
            assert registration["vendor_session_id"] == "conv-repeat-1"
            assert "tmux_pane" not in req["params"]
    finally:
        stop_flag.set()
        thread.join(timeout=2.0)


@pytest.mark.parametrize("signed_out", [True, False])
def test_agy_startup_sign_in_status_has_no_pane_text(signed_out: bool) -> None:
    calls: list[tuple[str, ...]] = []

    def tmux_runner(cmd: tuple[str, ...]) -> str:
        calls.append(cmd)
        if cmd[1] == "display-message":
            return "agy\n"
        if signed_out:
            return (
                "Welcome to the Antigravity CLI. You are\n"
                "currently not signed in.\n\n"
                "Select login method:\n\n"
                "> 1. Google OAuth\n"
                "2. Use a Google Cloud project\n"
                "PRIVATE_PANE_TEXT\n"
            )
        return "Use /login to sign in again.\nPRIVATE_PANE_TEXT\n"

    adapter = AgyAdapter(
        secret_store=EphemeralSecretStore(),
        tmux_runner=tmux_runner,
    )
    result = adapter.check_presence({"tmux_pane": "%42"})
    assert not result.ok
    if signed_out:
        assert result.payload == {
            "sign_in_required": True,
            "startup_blocker": "auth_required",
        }
        assert result.message and "sign in" in result.message
    else:
        assert not result.payload
    assert calls
    assert "PRIVATE_PANE_TEXT" not in json.dumps(result.to_dict())
    assert all(cmd[1] != "send-keys" for cmd in calls)


def test_agy_inspect_can_report_sign_in_before_language_server_registration() -> None:
    def tmux_runner(cmd: tuple[str, ...]) -> str:
        if cmd[1] == "display-message":
            return "agy\n"
        return (
            "Welcome to the Antigravity CLI. You are currently not signed in.\n"
            "Select login method:\n"
            "> 1. Google OAuth\n"
        )

    adapter = AgyAdapter(secret_store=EphemeralSecretStore(), tmux_runner=tmux_runner)
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(100, {"%42": ("@1", 105)}),
        adapters={"agy": adapter},
    )
    worker = service.register_presence(
        harness="agy",
        project_realpath="/workspace/repo",
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%42",
        pid=105,
        endpoint_kind="agy_agentapi",
    )
    result = service.listing._query_live_supervisee(
        {"supervisee_harness": "agy", "supervisee_presence_id": worker["presence_id"]}
    )
    assert result["live_status"] == {
        "sign_in_required": True,
        "startup_blocker": "auth_required",
    }
    assert "sign in" in result["live_error"]


def test_agy_bootstrap_prompt_prefers_path_and_falls_back_to_no_project_script(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    socket_path = Path("/tmp/denubis-test/hub.sock")

    monkeypatch.setattr(
        shutil, "which", lambda name: "/home/user/.local/bin/supervision-ctl"
    )
    with_path = _build_bootstrap_register_prompt(
        plugin_root=PLUGIN_ROOT, socket_path=socket_path
    )
    assert "supervision-ctl --socket /tmp/denubis-test/hub.sock register" in with_path
    assert "uv run --project" not in with_path

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    without_path = _build_bootstrap_register_prompt(
        plugin_root=PLUGIN_ROOT, socket_path=socket_path
    )
    assert "uv run --script --python '>=3.14' --no-project" in without_path
    assert str(SUPERVISION_CTL_SCRIPT) in without_path
    assert "--socket /tmp/denubis-test/hub.sock register" in without_path
    assert "uv run --project" not in without_path


def test_supervision_ctl_script_runs_from_readonly_plugin_dir_without_venv(
    tmp_path: Path,
) -> None:
    ro_plugin = tmp_path / "denubis-external-agents"
    shutil.copytree(PLUGIN_ROOT / "src", ro_plugin / "src")
    (ro_plugin / "scripts").mkdir()
    script_copy = ro_plugin / "scripts" / "supervision_ctl.py"
    shutil.copy2(SUPERVISION_CTL_SCRIPT, script_copy)
    shutil.copy2(PLUGIN_ROOT / "pyproject.toml", ro_plugin / "pyproject.toml")

    ro_plugin.chmod(0o555)
    try:
        proc = subprocess.run(
            [
                "uv",
                "run",
                "--script",
                "--python",
                ">=3.14",
                "--no-project",
                str(script_copy),
                "--help",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    finally:
        ro_plugin.chmod(0o755)

    assert proc.returncode == 0, proc.stderr
    assert "supervision-ctl" in proc.stdout
    assert not (ro_plugin / ".venv").exists()


@pytest.mark.parametrize("failure", ["ls", "token", "process", "response"])
def test_agy_voice_send_never_returns_private_diagnostics(failure: str) -> None:
    presence = _make_presence()
    secrets = EphemeralSecretStore()
    secret = "target-private-value"
    if failure == "ls":
        presence["endpoint_addr"] = " "
    secrets.set(
        presence["presence_id"],
        "antigravity_csrf_token",
        " " if failure == "token" else secret,
    )
    sent = []

    def runner(cmd: tuple[str, ...], env: Mapping[str, str]) -> str:
        sent.append(cmd)
        private = env["ANTIGRAVITY_CSRF_TOKEN"]
        if failure == "process":
            raise OSError(private)
        return json.dumps({"response": {}, "error": private})

    adapter = AgyAdapter(secret_store=secrets, agy_runner=runner)
    result = adapter.send_voice_message(presence, content="check")
    assert not result.ok and result.error_code == ErrorCode.SERVICE_UNAVAILABLE
    assert secret not in json.dumps(result.to_dict())
    assert len(sent) == int(failure in {"process", "response"})


@pytest.mark.parametrize(
    "output",
    [
        "",
        "invalid",
        '{"response": {}}',
        '{"response": {"sendMessage": {}}}',
        '{"response": {"sendMessage": {"recipientId":"different","content":"check"}}}',
    ],
)
def test_voice_send_requires_agentapi_acknowledgement(output: str) -> None:
    presence = _make_presence()
    secrets = EphemeralSecretStore()
    secrets.set(presence["presence_id"], "antigravity_csrf_token", "private")
    adapter = AgyAdapter(secret_store=secrets, agy_runner=lambda _cmd, _env: output)
    result = adapter.send_voice_message(presence, content="check")
    assert not result.ok and result.error_code == ErrorCode.SERVICE_UNAVAILABLE
