from __future__ import annotations

import contextlib
import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from denubis_supervision.adapters.base import AdapterResult, Capability
from denubis_supervision.build import build_service
from denubis_supervision.cli import build_parser
from denubis_supervision.cli import main as cli_main
from denubis_supervision.client import SupervisionClient, call_fail_open
from denubis_supervision.daemon import EphemeralSecretStore, SupervisionDaemon
from denubis_supervision.mcp_server import SupervisionMCPServer
from denubis_supervision.protocol import ErrorCode
from denubis_supervision.review_pass import ReviewPassResult
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux

SUPERVISION_CTL = (
    Path(__file__).resolve().parents[1]
    / "plugins/denubis-external-agents/scripts/supervision_ctl.py"
)


def test_client_fail_open_when_daemon_down(tmp_path: Path) -> None:
    missing_sock = tmp_path / "nonexistent.sock"
    start = time.monotonic()
    result = call_fail_open(missing_sock, "ping", {}, connect_timeout=0.4)
    elapsed = time.monotonic() - start
    assert result is None
    assert elapsed < 0.5

    client = SupervisionClient(missing_sock, connect_timeout=0.4)
    resp = client.call("ping", {})
    assert resp.ok is False
    assert resp.error is not None
    assert resp.error.code == ErrorCode.SERVICE_UNAVAILABLE.value


def test_daemon_socket_permissions_secret_isolation_and_roundtrip(
    tmp_path: Path, capsys
) -> None:
    sock_path = tmp_path / "run" / "hub.sock"
    store = InMemoryStore()
    secrets = EphemeralSecretStore()
    service = build_service(
        sock_path,
        store,
        secret_store=secrets,
        tmux=FakeTmux(4242, {"%9": ("@7", 5000), "%10": ("@7", 5001)}),
    )
    daemon = SupervisionDaemon(sock_path, service, secret_store=secrets)

    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)

    try:
        mode = stat.S_IMODE(sock_path.stat().st_mode)
        assert mode == 0o600

        client = SupervisionClient(sock_path)
        ping = client.call("ping", {})
        assert ping.ok is True
        assert ping.result is not None
        assert ping.result["daemon_epoch"] == 1

        secret_token = "csrf-super-secret-value-999"
        reg = client.call(
            "register_presence",
            {
                "harness": "agy",
                "project_realpath": "/repo",
                "tmux_server_pid": 4242,
                "tmux_window": "@7",
                "tmux_pane": "%9",
                "pid": 5000,
                "endpoint_kind": "agy_agentapi",
                "endpoint_addr": "127.0.0.1:41234",
                "antigravity_csrf_token": secret_token,
            },
        )
        assert reg.ok is True
        assert reg.result is not None
        presence_id = reg.result["presence_id"]

        # Secret is kept ONLY in daemon RAM, never in store or response or repr
        assert secrets.get(presence_id, "antigravity_csrf_token") == secret_token
        assert secret_token not in repr(secrets)
        assert secret_token not in json.dumps(reg.result)
        stored = store.get_presence(presence_id)
        assert stored is not None
        assert secret_token not in json.dumps(stored, default=str)

        # CLI round-trip against live daemon
        exit_code = cli_main(["--socket", str(sock_path), "ping"])
        assert exit_code == 0
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is True
        assert out["result"]["daemon_epoch"] == 1

        # Null ephemeral secret is stripped cleanly without crashing or storing
        reg_null = client.call(
            "register_presence",
            {
                "harness": "agy",
                "project_realpath": "/repo",
                "tmux_server_pid": 4242,
                "tmux_window": "@7",
                "tmux_pane": "%10",
                "pid": 5001,
                "endpoint_kind": "agy_agentapi",
                "antigravity_csrf_token": None,
            },
        )
        assert reg_null.ok is True
        assert reg_null.result is not None
        assert (
            secrets.get(reg_null.result["presence_id"], "antigravity_csrf_token")
            is None
        )
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)

    assert not sock_path.exists()


def test_sequential_daemon_restart_bumps_epoch_and_expires_edges(
    tmp_path: Path,
) -> None:
    sock_path = tmp_path / "run" / "hub.sock"
    shared_store = InMemoryStore()

    # First daemon instance (epoch 1)
    d1 = SupervisionDaemon(
        sock_path,
        build_service(
            sock_path,
            shared_store,
            tmux=FakeTmux(100, {"%1": ("@1", 200), "%2": ("@1", 201)}),
        ),
    )
    t1 = threading.Thread(target=d1.serve_forever, daemon=True)
    t1.start()
    d1.wait_until_ready(timeout=2.0)
    try:
        client = SupervisionClient(sock_path)
        assert client.call("ping", {}).result == {"daemon_epoch": 1, "status": "ok"}
        sup = client.call(
            "register_presence",
            {
                "harness": "agy",
                "project_realpath": "/repo",
                "tmux_server_pid": 100,
                "tmux_window": "@1",
                "tmux_pane": "%1",
                "pid": 200,
                "endpoint_kind": "agy_agentapi",
            },
        ).result
        wrk = client.call(
            "register_presence",
            {
                "harness": "codex",
                "project_realpath": "/repo",
                "tmux_server_pid": 100,
                "tmux_window": "@1",
                "tmux_pane": "%2",
                "pid": 201,
                "endpoint_kind": "codex_rpc",
            },
        ).result
        assert sup is not None and wrk is not None
        inst = client.call(
            "start_supervisor",
            {"supervisor_presence_id": sup["presence_id"], "granted_by": "brian"},
        ).result
        assert inst is not None
        edge = client.call(
            "bind_edge",
            {
                "instance_id": inst["instance_id"],
                "supervisee_presence_id": wrk["presence_id"],
                "mandate": "execute",
            },
        ).result
        assert edge is not None
        edge_id = edge["edge_id"]
    finally:
        d1.shutdown()
        t1.join(timeout=2.0)

    # Second daemon instance sharing the same store bumps epoch to 2 & expires edge
    d2 = SupervisionDaemon(
        sock_path,
        build_service(
            sock_path,
            shared_store,
            tmux=FakeTmux(100, {"%1": ("@1", 200), "%2": ("@1", 201)}),
        ),
    )
    t2 = threading.Thread(target=d2.serve_forever, daemon=True)
    t2.start()
    d2.wait_until_ready(timeout=2.0)
    try:
        client2 = SupervisionClient(sock_path)
        assert client2.call("ping", {}).result == {"daemon_epoch": 2, "status": "ok"}
        resp = client2.call(
            "create_dispatch",
            {
                "edge_id": edge_id,
                "mandate": "execute",
                "subject": "post-restart",
                "prompt_text": "must fail",
            },
        )
        assert resp.ok is False
        assert resp.error is not None
        assert resp.error.code == ErrorCode.EDGE_EXPIRED.value
    finally:
        d2.shutdown()
        t2.join(timeout=2.0)


class _StubCodexAdapter:
    harness = "codex"

    def __init__(self, calls: list[tuple[str, dict[str, Any]]]) -> None:
        self._calls = calls

    def launch_settings(self, model: str | None, effort: str | None) -> tuple[str, str]:
        return model or "gpt-6.3-astra", effort or "medium"

    def spawn(
        self,
        target_window: str,
        *,
        cwd: str,
        model: str | None = None,
        effort: str | None = None,
        socket_path: Path | str | None = None,
        **kwargs: Any,
    ) -> AdapterResult:
        self._calls.append(
            (
                "spawn",
                {
                    **kwargs,
                    "target_window": target_window,
                    "cwd": cwd,
                    "model": model,
                    "effort": effort,
                    "socket_path": str(socket_path) if socket_path else None,
                },
            )
        )
        payload: dict[str, Any] = {"pane_id": "%42", "cwd": cwd, "model": model}
        if socket_path is not None:
            payload["socket_path"] = str(socket_path)
        return AdapterResult(
            ok=True,
            status="spawned",
            payload=payload,
        )

    def send(
        self,
        presence: dict[str, Any],
        *,
        dispatch_id: str,
        prompt_text: str,
        mandate: str,
    ) -> AdapterResult:
        self._calls.append(
            (
                "send",
                {
                    "presence_id": presence["presence_id"],
                    "endpoint_addr": presence.get("endpoint_addr"),
                    "dispatch_id": dispatch_id,
                    "prompt_text": prompt_text,
                    "mandate": mandate,
                },
            )
        )
        return AdapterResult(
            ok=True,
            status="confirmed",
            payload={"turn_id": "turn-live-1", "dispatch_id": dispatch_id},
        )

    def new(
        self,
        presence: dict[str, Any],
        *,
        cwd: str,
        model: str | None = None,
        effort: str | None = None,
    ) -> AdapterResult:
        self._calls.append(
            (
                "new",
                {
                    "presence_id": presence["presence_id"],
                    "cwd": cwd,
                    "model": model,
                    "effort": effort,
                },
            )
        )
        return AdapterResult(
            ok=True,
            status="started",
            payload={"presence_id": presence["presence_id"], "cwd": cwd},
        )

    def steer(self, presence: dict[str, Any], *, message: str) -> AdapterResult:
        self._calls.append(
            ("steer", {"presence_id": presence["presence_id"], "message": message})
        )
        return AdapterResult(ok=True, status="confirmed", payload={"message": message})

    def interrupt(self, presence: dict[str, Any]) -> AdapterResult:
        self._calls.append(("interrupt", {"presence_id": presence["presence_id"]}))
        return AdapterResult(ok=True, status="interrupted")


def _register_pair_and_bind(
    client: SupervisionClient,
    cwd: str,
    *,
    supervisor: tuple[str, str] = ("agy", "agy_agentapi"),
) -> tuple[str, str]:
    harness, endpoint_kind = supervisor
    sup = client.call(
        "register_presence",
        {
            "harness": harness,
            "project_realpath": cwd,
            "tmux_server_pid": 777,
            "tmux_window": "@5",
            "tmux_pane": "%1",
            "pid": 3001,
            "endpoint_kind": endpoint_kind,
        },
    ).result
    wrk = client.call(
        "register_presence",
        {
            "harness": "codex",
            "project_realpath": cwd,
            "tmux_server_pid": 777,
            "tmux_window": "@5",
            "tmux_pane": "%2",
            "pid": 3002,
            "endpoint_kind": "codex_rpc",
        },
    ).result
    assert sup is not None and wrk is not None
    inst = client.call(
        "start_supervisor",
        {"supervisor_presence_id": sup["presence_id"], "granted_by": "brian"},
    ).result
    assert inst is not None
    edge = client.call(
        "bind_edge",
        {
            "instance_id": inst["instance_id"],
            "supervisee_presence_id": wrk["presence_id"],
            "mandate": "execute",
        },
    ).result
    assert edge is not None
    return str(sup["presence_id"]), str(edge["edge_id"])


def test_spawn_rejects_raw_cli_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        build_parser().parse_args(
            ["spawn", "--harness", "codex", "--cwd", "/repo", "--extra-arg=--verbose"]
        )
    assert error.value.code == 2
    assert "unrecognized arguments: --extra-arg=--verbose" in capsys.readouterr().err


def test_daemon_uses_built_adapters_and_dispatches_adapter_rpcs(
    tmp_path: Path,
) -> None:
    """SupervisionDaemon uses the configured adapters for RPCs."""
    default_service = build_service(tmp_path / "default.sock", InMemoryStore())
    default_daemon = SupervisionDaemon(tmp_path / "default.sock", default_service)
    assert set(default_daemon.service.adapters) == {"codex", "agy", "claude"}
    assert default_daemon.service.permission_coordinator is not None

    calls: list[tuple[str, dict[str, Any]]] = []

    def _stub_review_pass(**kwargs: Any) -> ReviewPassResult:
        calls.append(("review_pass", dict(kwargs)))
        return ReviewPassResult(
            ok=True,
            mandate="review",
            supervisor_harness=str(kwargs["supervisor_harness"]),
            reviewer_harness=str(kwargs["reviewer_harness"]),
            pane_id="%99",
            staging_dir=tmp_path / "staged",
            edge_id="edge-review-1",
            review_output={"summary": "LGTM"},
        )

    sock_path = tmp_path / "run" / "adapters.sock"
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(
            777, {"%1": ("@5", 3001), "%2": ("@5", 3002), "%42": ("@5", 3042)}
        ),
        adapters={"codex": _StubCodexAdapter(calls)},
        review_pass_runner=_stub_review_pass,
    )
    daemon = SupervisionDaemon(sock_path, service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)

    try:
        client = SupervisionClient(sock_path)
        sup_id, edge_id = _register_pair_and_bind(client, str(tmp_path))

        spawn_resp = client.call(
            "spawn_worker",
            {"harness": "codex", "cwd": str(tmp_path), "model": "gpt-5"},
            caller_presence_id=sup_id,
        )
        assert spawn_resp.ok is True and spawn_resp.result is not None
        assert spawn_resp.result["status"] == "spawned"
        assert spawn_resp.result["payload"]["pane_id"] == "%42"

        flag = "--dangerously-bypass-approvals-and-sandbox"
        legacy = client.call(
            "spawn_worker",
            {"harness": "codex", "cwd": str(tmp_path), "extra_args": [flag]},
            caller_presence_id=sup_id,
        )
        assert legacy.ok and legacy.result and legacy.result["status"] == "spawned"
        assert "extra_args" not in calls[-1][1] and flag not in json.dumps(calls[-1][1])

        missing_spawn = client.call(
            "spawn_worker",
            {"harness": "claude", "cwd": str(tmp_path)},
            caller_presence_id=sup_id,
        )
        assert missing_spawn.ok is False and missing_spawn.error is not None
        assert missing_spawn.error.code == ErrorCode.UNSUPPORTED_CAPABILITY.value

        new_resp = client.call(
            "new_session",
            {"edge_id": edge_id, "cwd": str(tmp_path), "model": "gpt-5"},
            caller_presence_id=sup_id,
        )
        assert new_resp.ok is True and new_resp.result is not None
        assert new_resp.result["status"] == "started"

        steer_resp = client.call(
            "steer_edge",
            {"edge_id": edge_id, "message": "focus on unit tests"},
            caller_presence_id=sup_id,
        )
        assert steer_resp.ok is True and steer_resp.result is not None
        assert steer_resp.result["status"] == "confirmed"

        int_resp = client.call(
            "interrupt_edge",
            {"edge_id": edge_id},
            caller_presence_id=sup_id,
        )
        assert int_resp.ok is True and int_resp.result is not None
        assert int_resp.result["status"] == "interrupted"

        rp_resp = client.call(
            "review_pass",
            {
                "target_harness": "codex",
                "prompt": "Verify changes",
                "effort": "medium",
                "cwd": str(tmp_path),
                "mandate": "review",
            },
            caller_presence_id=sup_id,
        )
        assert rp_resp.ok is True and rp_resp.result is not None
        assert rp_resp.result["ok"] is True
        assert rp_resp.result["reviewer_harness"] == "codex"
        assert rp_resp.result["supervisor_harness"] == "agy"
        assert rp_resp.result["pane_id"] == "%99"
        assert calls[-1][1]["prompt"] == "Verify changes"
        assert calls[-1][1]["effort"] == "medium"

        assert [name for name, _ in calls] == [
            "spawn",
            "spawn",
            "new",
            "steer",
            "interrupt",
            "review_pass",
        ]
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_daemon_refuses_review_pass_without_supervisor_harness(
    tmp_path: Path,
) -> None:
    """review_pass without caller presence or supervisor_harness is refused."""
    sock_path = tmp_path / "run" / "unresolved.sock"
    service = SupervisionService(
        InMemoryStore(),
        adapters={"codex": _StubCodexAdapter([])},
    )
    daemon = SupervisionDaemon(sock_path, service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)
    try:
        client = SupervisionClient(sock_path)
        resp = client.call(
            "review_pass",
            {
                "target_harness": "codex",
                "prompt": "Verify changes",
                "cwd": str(tmp_path),
            },
            caller_presence_id=None,
        )
        assert resp.ok is False and resp.error is not None
        assert resp.error.code == ErrorCode.REFUSED.value
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_rich_status_spawn_autoregister_ergonomic_bind_and_live_dispatch(
    tmp_path: Path,
) -> None:
    """spawn registers worker, bind resolves pane, status is rich, send delivers."""
    calls: list[tuple[str, dict[str, Any]]] = []
    sock_path = tmp_path / "run" / "uat1.sock"
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(
            777, {"%1": ("@5", 3001), "%2": ("@5", 3002), "%42": ("@5", 3042)}
        ),
        adapters={"codex": _StubCodexAdapter(calls)},
    )
    daemon = SupervisionDaemon(sock_path, service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)
    try:
        client = SupervisionClient(sock_path)
        registered = client.call(
            "register_presence",
            {
                "harness": "agy",
                "project_realpath": str(tmp_path),
                "tmux_server_pid": 777,
                "tmux_window": "@5",
                "tmux_pane": "%1",
                "pid": 3001,
                "endpoint_kind": "agy_agentapi",
            },
        )
        assert registered.result is not None, registered.error
        sup_id = str(registered.result["presence_id"])

        worker_sock = tmp_path / "codex-worker.sock"
        spawn_resp = client.call(
            "spawn_worker",
            {
                "harness": "codex",
                "cwd": str(tmp_path),
                "model": "gpt-5.4",
                "effort": "medium",
                "socket_path": str(worker_sock),
            },
            caller_presence_id=sup_id,
        )
        assert spawn_resp.ok is True and spawn_resp.result is not None
        assert spawn_resp.result["pane_id"] == "%42"
        assert spawn_resp.result["supervisor_presence_id"] == sup_id
        assert spawn_resp.result["supervisee_presence_id"]
        assert spawn_resp.result["instance_id"]
        assert spawn_resp.result["socket_path"] == str(worker_sock)

        # Ergonomic bind_edge: only supervisee_pane + mandate (no manual UUIDs)
        bind_resp = client.call(
            "bind_edge",
            {"supervisee_pane": "%42", "mandate": "execute"},
            caller_presence_id=sup_id,
        )
        assert bind_resp.ok is True and bind_resp.result is not None
        edge_id = str(bind_resp.result["edge_id"])
        assert (
            bind_resp.result["supervisee_presence_id"]
            == spawn_resp.result["supervisee_presence_id"]
        )

        # Rich status returns epoch, presences, supervisor_instances, active_edges
        status_resp = client.call("status", {})
        assert status_resp.ok is True and status_resp.result is not None
        assert status_resp.result["daemon_epoch"] == 1
        assert len(status_resp.result["presences"]) == 2
        assert len(status_resp.result["supervisor_instances"]) == 1
        assert len(status_resp.result["active_edges"]) == 1
        assert status_resp.result["active_edges"][0]["edge_id"] == edge_id

        # create_dispatch delivers via adapter.send when endpoint_addr is set
        disp_resp = client.call(
            "create_dispatch",
            {
                "edge_id": edge_id,
                "mandate": "execute",
                "subject": "run checks",
                "prompt_text": "Execute unit tests",
            },
            caller_presence_id=sup_id,
        )
        assert disp_resp.ok is True and disp_resp.result is not None
        assert disp_resp.result["delivery_state"] == "confirmed"
        assert disp_resp.result["vendor_turn_id"] == "turn-live-1"
        assert calls[-1][0] == "send"
        assert calls[-1][1]["endpoint_addr"] == str(worker_sock)
        assert calls[-1][1]["prompt_text"] == "Execute unit tests"
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_spawn_worker_stores_capabilities_conversation_and_real_folder(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "work"
    folder.mkdir()
    link = tmp_path / "link"
    link.symlink_to(folder)

    class _CapableStubAdapter(_StubCodexAdapter):
        capabilities = frozenset(
            {Capability.PRESENCE, Capability.SEND, Capability.STEER}
        )

        def spawn(self, target_window: str, **kwargs: Any) -> AdapterResult:
            res = super().spawn(target_window, **kwargs)
            res.payload["thread_id"] = "thr-spawn-42"
            return res

    store = InMemoryStore()
    sock_path = tmp_path / "run" / "caps.sock"
    adapter = _CapableStubAdapter([])
    service = SupervisionService(
        store,
        tmux=FakeTmux(
            777, {"%1": ("@5", 3001), "%2": ("@5", 3002), "%42": ("@5", 3042)}
        ),
        adapters={"codex": adapter},
    )
    daemon = SupervisionDaemon(sock_path, service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)
    try:
        client = SupervisionClient(sock_path)
        sup = client.call(
            "register_presence",
            {
                "harness": "agy",
                "project_realpath": str(tmp_path),
                "tmux_server_pid": 777,
                "tmux_window": "@5",
                "tmux_pane": "%1",
                "pid": 3001,
                "endpoint_kind": "agy_agentapi",
            },
        ).result
        assert sup is not None
        spawn_resp = client.call(
            "spawn_worker",
            {
                "harness": "codex",
                "cwd": str(link),
                "socket_path": str(tmp_path / "codex.sock"),
            },
            caller_presence_id=str(sup["presence_id"]),
        )
        assert spawn_resp.ok is True and spawn_resp.result is not None
        worker_id = str(spawn_resp.result["supervisee_presence_id"])
        worker = store.get_presence(worker_id)
        assert worker is not None
        assert worker["project_realpath"] == str(folder.resolve())
        assert worker["vendor_session_id"] == "thr-spawn-42"
        assert worker["capabilities"] == sorted(c.value for c in adapter.capabilities)
        assert len(worker["capabilities"]) == 3
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_create_dispatch_returns_delivery_error_when_adapter_refuses(
    tmp_path: Path,
) -> None:
    """create_dispatch includes delivery_error and delivery_error_code on refusal."""

    class _RefusingCodexAdapter(_StubCodexAdapter):
        def send(
            self,
            presence: dict[str, Any],
            *,
            dispatch_id: str,
            prompt_text: str,
            mandate: str,
        ) -> AdapterResult:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="thread is busy; use steer or wait for Stop",
            )

    sock_path = tmp_path / "run" / "refuse.sock"
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(777, {"%1": ("@5", 3001), "%2": ("@5", 3002)}),
        adapters={"codex": _RefusingCodexAdapter([])},
    )
    daemon = SupervisionDaemon(sock_path, service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)
    try:
        client = SupervisionClient(sock_path)
        sup = client.call(
            "register_presence",
            {
                "harness": "agy",
                "project_realpath": str(tmp_path),
                "tmux_server_pid": 777,
                "tmux_window": "@5",
                "tmux_pane": "%1",
                "pid": 3001,
                "endpoint_kind": "agy_agentapi",
            },
        ).result
        wrk = client.call(
            "register_presence",
            {
                "harness": "codex",
                "project_realpath": str(tmp_path),
                "tmux_server_pid": 777,
                "tmux_window": "@5",
                "tmux_pane": "%2",
                "pid": 3002,
                "endpoint_kind": "codex_rpc",
                "endpoint_addr": str(tmp_path / "codex.sock"),
            },
        ).result
        assert sup is not None and wrk is not None
        inst = client.call(
            "start_supervisor",
            {"supervisor_presence_id": sup["presence_id"], "granted_by": "brian"},
        ).result
        assert inst is not None
        edge = client.call(
            "bind_edge",
            {
                "instance_id": inst["instance_id"],
                "supervisee_presence_id": wrk["presence_id"],
                "mandate": "execute",
            },
        ).result
        assert edge is not None

        disp_resp = client.call(
            "create_dispatch",
            {
                "edge_id": edge["edge_id"],
                "mandate": "execute",
                "subject": "try send",
                "prompt_text": "Do work",
            },
            caller_presence_id=str(sup["presence_id"]),
        )
        assert disp_resp.ok is True and disp_resp.result is not None
        assert disp_resp.result["delivery_state"] == "refused"
        assert (
            disp_resp.result["delivery_error"]
            == "thread is busy; use steer or wait for Stop"
        )
        assert disp_resp.result["delivery_error_code"] == ErrorCode.REFUSED.value
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_inspect_edge_includes_live_pending_approvals_and_status(
    tmp_path: Path,
) -> None:
    """inspect_edge attaches live status/approvals and never fails on live errors."""

    class _InspectStubAdapter(_StubCodexAdapter):
        capabilities = frozenset(
            {Capability.PRESENCE, Capability.SEND, Capability.APPROVE}
        )

        def __init__(self, *, fail_live: bool = False) -> None:
            super().__init__([])
            self.fail_live = fail_live

        def pending_approvals(self, presence: dict[str, Any]) -> AdapterResult:
            if self.fail_live:
                return AdapterResult(
                    ok=False,
                    status="unavailable",
                    error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                    message="app-server unreachable",
                )
            return AdapterResult(
                ok=True,
                status="ok",
                payload={
                    "pending": [
                        {
                            "request_id": 7,
                            "method": "item/commandExecution/requestApproval",
                            "command": "pytest -q",
                            "cwd": str(tmp_path),
                            "reason": "run tests",
                        }
                    ]
                },
            )

        def check_presence(self, presence: dict[str, Any]) -> AdapterResult:
            if self.fail_live:
                return AdapterResult(
                    ok=False,
                    status="unavailable",
                    error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                    message="thread read failed",
                )
            return AdapterResult(
                ok=True,
                status="ok",
                payload={
                    "thread_id": presence.get("vendor_session_id"),
                    "thread_status": "active",
                    "active_flags": ["waitingOnApproval"],
                },
            )

    adapter = _InspectStubAdapter()
    sock_path = tmp_path / "run" / "inspect.sock"
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(777, {"%1": ("@5", 3001), "%2": ("@5", 3002)}),
        adapters={"codex": adapter},
    )
    daemon = SupervisionDaemon(sock_path, service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)
    try:
        client = SupervisionClient(sock_path)
        sup = client.call(
            "register_presence",
            {
                "harness": "agy",
                "project_realpath": str(tmp_path),
                "tmux_server_pid": 777,
                "tmux_window": "@5",
                "tmux_pane": "%1",
                "pid": 3001,
                "endpoint_kind": "agy_agentapi",
            },
        ).result
        wrk = client.call(
            "register_presence",
            {
                "harness": "codex",
                "project_realpath": str(tmp_path),
                "tmux_server_pid": 777,
                "tmux_window": "@5",
                "tmux_pane": "%2",
                "pid": 3002,
                "endpoint_kind": "codex_rpc",
                "endpoint_addr": str(tmp_path / "codex.sock"),
                "vendor_session_id": "thr-live-1",
            },
        ).result
        assert sup is not None and wrk is not None
        inst = client.call(
            "start_supervisor",
            {"supervisor_presence_id": sup["presence_id"], "granted_by": "brian"},
        ).result
        assert inst is not None
        edge = client.call(
            "bind_edge",
            {
                "instance_id": inst["instance_id"],
                "supervisee_presence_id": wrk["presence_id"],
                "mandate": "execute",
            },
        ).result
        assert edge is not None

        inspected = client.call("inspect_edge", {"edge_id": edge["edge_id"]})
        assert inspected.ok is True and inspected.result is not None
        assert inspected.result["pending_approvals"] == [
            {
                "request_id": 7,
                "method": "item/commandExecution/requestApproval",
                "command": "pytest -q",
                "cwd": str(tmp_path),
                "reason": "run tests",
            }
        ]
        assert inspected.result["live_status"] == {
            "thread_id": "thr-live-1",
            "thread_status": "active",
            "active_flags": ["waitingOnApproval"],
        }
        assert "live_error" not in inspected.result

        # When live query fails, inspect_edge still succeeds and reports live_error.
        adapter.fail_live = True
        degraded = client.call("inspect_edge", {"edge_id": edge["edge_id"]})
        assert degraded.ok is True and degraded.result is not None
        assert degraded.result["edge"]["edge_id"] == edge["edge_id"]
        assert "live_error" in degraded.result
        assert "app-server unreachable" in degraded.result["live_error"]
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_record_approval_invokes_live_adapter_and_captures_post_message(
    tmp_path: Path,
) -> None:
    """record_approval invokes adapter.approve, captures output, and refuses errors."""
    from datetime import UTC, datetime, timedelta

    approve_calls: list[dict[str, Any]] = []

    class _ApprovingCodexAdapter(_StubCodexAdapter):
        capabilities = frozenset(
            {Capability.PRESENCE, Capability.SEND, Capability.APPROVE}
        )

        def __init__(self) -> None:
            super().__init__([])
            self.should_fail = False

        def approve(
            self,
            presence: dict[str, Any],
            *,
            request_id: str,
            decision: str,
            vendor_request_id: str | None = None,
            approval_mandate: Any = None,
        ) -> AdapterResult:
            approve_calls.append(
                {
                    "presence_id": presence["presence_id"],
                    "request_id": request_id,
                    "decision": decision,
                    "vendor_request_id": vendor_request_id,
                    "mandate_id": (
                        approval_mandate.get("mandate_id")
                        if isinstance(approval_mandate, dict)
                        else None
                    ),
                }
            )
            if self.should_fail:
                return AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.REFUSED.value,
                    message="approval request_id is stale",
                )
            return AdapterResult(
                ok=True,
                status="resolved",
                payload={"post_approval_message": "TESTS_PASSED"},
            )

    store = InMemoryStore()
    adapter = _ApprovingCodexAdapter()
    sock_path = tmp_path / "run" / "approve.sock"
    service = SupervisionService(
        store,
        tmux=FakeTmux(777, {"%1": ("@5", 3001), "%2": ("@5", 3002)}),
        adapters={"codex": adapter},
    )
    daemon = SupervisionDaemon(sock_path, service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)
    try:
        client = SupervisionClient(sock_path)
        sup = client.call(
            "register_presence",
            {
                "harness": "agy",
                "project_realpath": str(tmp_path),
                "tmux_server_pid": 777,
                "tmux_window": "@5",
                "tmux_pane": "%1",
                "pid": 3001,
                "endpoint_kind": "agy_agentapi",
            },
        ).result
        wrk = client.call(
            "register_presence",
            {
                "harness": "codex",
                "project_realpath": str(tmp_path),
                "tmux_server_pid": 777,
                "tmux_window": "@5",
                "tmux_pane": "%2",
                "pid": 3002,
                "endpoint_kind": "codex_rpc",
                "endpoint_addr": str(tmp_path / "codex.sock"),
                "vendor_session_id": "thr-app-1",
            },
        ).result
        assert sup is not None and wrk is not None
        inst = client.call(
            "start_supervisor",
            {"supervisor_presence_id": sup["presence_id"], "granted_by": "brian"},
        ).result
        assert inst is not None
        edge = client.call(
            "bind_edge",
            {
                "instance_id": inst["instance_id"],
                "supervisee_presence_id": wrk["presence_id"],
                "mandate": "execute",
            },
        ).result
        assert edge is not None
        expires = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        mandate = client.call(
            "grant_approval_mandate",
            {
                "edge_id": edge["edge_id"],
                "task_statement": "Run unit tests in worktree",
                "cwd_root": str(tmp_path),
                "expires_at": expires,
                "granted_by": "brian",
            },
        ).result
        assert mandate is not None

        ok_resp = client.call(
            "record_approval",
            {
                "mandate_id": mandate["mandate_id"],
                "edge_id": edge["edge_id"],
                "request_id": "req-42",
                "vendor_request_id": "42",
                "tool_name": "commandExecution",
                "request_summary": "pytest -q",
                "decision": "accept",
                "one_line_reason": "in-scope test execution",
            },
        )
        assert ok_resp.ok is True and ok_resp.result is not None
        assert ok_resp.result["post_approval_message"] == "TESTS_PASSED"
        assert len(approve_calls) == 1
        assert approve_calls[0]["vendor_request_id"] == "42"
        assert approve_calls[0]["mandate_id"] == mandate["mandate_id"]
        assert len(store.audits) == 1

        # When adapter refuses, record_approval raises REFUSED and writes NO audit row.
        adapter.should_fail = True
        fail_resp = client.call(
            "record_approval",
            {
                "mandate_id": mandate["mandate_id"],
                "edge_id": edge["edge_id"],
                "request_id": "req-43",
                "vendor_request_id": "43",
                "tool_name": "commandExecution",
                "request_summary": "pytest -q",
                "decision": "accept",
                "one_line_reason": "in-scope test execution",
            },
        )
        assert fail_resp.ok is False and fail_resp.error is not None
        assert fail_resp.error.code == ErrorCode.REFUSED.value
        assert "stale" in fail_resp.error.message
        assert len(store.audits) == 1
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_supervision_bind_with_approval_mandate_creates_mandate(
    tmp_path: Path,
) -> None:
    """supervision_bind accepts approval_mandate and persists it on the new edge."""
    from datetime import UTC, datetime, timedelta

    from denubis_supervision.mcp_server import SupervisionMCPServer

    store = InMemoryStore()
    sock_path = tmp_path / "run" / "bind-mandate.sock"
    service = build_service(
        sock_path, store, tmux=FakeTmux(777, {"%1": ("@5", 3001), "%2": ("@5", 3002)})
    )
    daemon = SupervisionDaemon(sock_path, service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)
    try:
        client = SupervisionClient(sock_path)
        sup = client.call(
            "register_presence",
            {
                "harness": "agy",
                "project_realpath": str(tmp_path),
                "tmux_server_pid": 777,
                "tmux_window": "@5",
                "tmux_pane": "%1",
                "pid": 3001,
                "endpoint_kind": "agy_agentapi",
            },
        ).result
        wrk = client.call(
            "register_presence",
            {
                "harness": "codex",
                "project_realpath": str(tmp_path),
                "tmux_server_pid": 777,
                "tmux_window": "@5",
                "tmux_pane": "%2",
                "pid": 3002,
                "endpoint_kind": "codex_rpc",
            },
        ).result
        assert sup is not None and wrk is not None
        inst = client.call(
            "start_supervisor",
            {"supervisor_presence_id": sup["presence_id"], "granted_by": "brian"},
        ).result
        assert inst is not None

        mcp = SupervisionMCPServer(
            socket_path=sock_path, caller_presence_id=str(sup["presence_id"])
        )
        tools_resp = mcp.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        )
        assert tools_resp is not None
        bind_tool = next(
            t for t in tools_resp["result"]["tools"] if t["name"] == "supervision_bind"
        )
        assert "approval_mandate" in bind_tool["inputSchema"]["properties"]

        expires = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        call_resp = mcp.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "supervision_bind",
                    "arguments": {
                        "instance_id": inst["instance_id"],
                        "supervisee_presence_id": wrk["presence_id"],
                        "mandate": "execute",
                        "approval_mandate": {
                            "task_statement": "Run pytest in worktree",
                            "cwd_root": str(tmp_path),
                            "expires_at": expires,
                        },
                    },
                },
            }
        )
        assert call_resp is not None
        assert call_resp["result"]["isError"] is False
        payload = json.loads(call_resp["result"]["content"][0]["text"])
        assert "approval_mandate" in payload
        mandate_id = payload["approval_mandate"]["mandate_id"]
        stored_mandate = store.get_approval_mandate(mandate_id)
        assert stored_mandate is not None
        assert stored_mandate["edge_id"] == payload["edge_id"]
        assert stored_mandate["task_statement"] == "Run pytest in worktree"
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_adapter_event_records_permission_request_and_pushes_supervisor_wake(
    tmp_path: Path,
) -> None:
    """_on_adapter_event records event into service and pushes fixed-pointer wake."""
    wakes: list[tuple[dict[str, Any], str]] = []

    class _StubSupervisorAdapter:
        harness = "agy"

        def wake(self, presence: dict[str, Any], *, pointer: str) -> AdapterResult:
            wakes.append((dict(presence), pointer))
            return AdapterResult(ok=True, status="woken")

    class _StubEventCodexAdapter:
        harness = "codex"

        def __init__(self) -> None:
            self.cb: Any = None
            self.pending: list[dict[str, Any]] = []

        def set_event_callback(self, cb: Any) -> None:
            def emit(event):
                self.pending = [event["payload"]]
                cb(event)

            self.cb = emit

        def pending_snapshot(self, presence):
            return contextlib.nullcontext(self.pending)

    codex_stub = _StubEventCodexAdapter()
    store = InMemoryStore()
    service = SupervisionService(
        store,
        tmux=FakeTmux(900, {"%10": ("@9", 4001), "%11": ("@9", 4002)}),
        adapters={"agy": _StubSupervisorAdapter(), "codex": codex_stub},
        sync_push_wake=True,
    )
    assert codex_stub.cb is not None

    sup = service.register_presence(
        harness="agy",
        project_realpath=str(tmp_path),
        tmux_server_pid=900,
        tmux_window="@9",
        tmux_pane="%10",
        pid=4001,
        endpoint_kind="agy_agentapi",
        endpoint_addr="127.0.0.1:45555",
    )
    wrk = service.register_presence(
        harness="codex",
        project_realpath=str(tmp_path),
        tmux_server_pid=900,
        tmux_window="@9",
        tmux_pane="%11",
        pid=4002,
        endpoint_kind="codex_rpc",
        endpoint_addr=str(tmp_path / "codex.sock"),
        vendor_session_id="thr-live-1",
    )
    inst = service.start_supervisor_instance(sup["presence_id"], granted_by="brian")
    edge = service.bind_edge(inst["instance_id"], wrk["presence_id"], mandate="execute")

    codex_stub.cb(
        {
            "socket_path": str(tmp_path / "codex.sock"),
            "thread_id": "thr-live-1",
            "kind": "permission_request",
            "vendor_request_id": "42",
            "payload": {
                "request_id": 42,
                "method": "item/commandExecution/requestApproval",
                "command": "pytest -q",
                "cwd": str(tmp_path),
                "reason": "run tests",
            },
        }
    )

    events = store.list_events_for_edge(edge["edge_id"])
    assert len(events) == 1
    assert events[0]["kind"] == "permission_request"
    assert events[0]["payload_json"]["command"] == "pytest -q"

    assert len(wakes) == 1
    sup_seen, pointer = wakes[0]
    assert sup_seen["presence_id"] == sup["presence_id"]
    assert pointer.startswith("[supervision] ")
    assert f"edge={edge['edge_id']}" in pointer
    assert "kind=permission_request" in pointer


def test_retire_edge_and_mcp_supervision_retire_invoke_adapter_retire(
    tmp_path: Path,
    capsys: Any,
) -> None:
    """retire_edge, MCP supervision_retire, and CLI retire invoke adapter.retire."""
    from denubis_supervision.mcp_server import SupervisionMCPServer

    retired_presences: list[dict[str, Any]] = []
    panes = FakeTmux(777, {"%1": ("@5", 3001), "%2": ("@5", 3002)})

    class _RetiringCodexAdapter:
        harness = "codex"

        def retire(
            self, presence: dict[str, Any], *, kill_pane: bool = True
        ) -> AdapterResult:
            retired_presences.append(
                {"presence": dict(presence), "kill_pane": kill_pane}
            )
            if kill_pane:
                panes.kill_pane(presence["tmux_pane"])
            return AdapterResult(ok=True, status="retired")

    sock_path = tmp_path / "run" / "retire.sock"
    store = InMemoryStore()
    service = SupervisionService(
        store,
        tmux=panes,
        adapters={"codex": _RetiringCodexAdapter()},
    )
    daemon = SupervisionDaemon(sock_path, service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)

    try:
        client = SupervisionClient(sock_path)
        sup_id, edge_id_1 = _register_pair_and_bind(client, str(tmp_path))

        # 1. Retire via MCP supervision_retire
        mcp = SupervisionMCPServer(socket_path=sock_path, caller_presence_id=sup_id)
        resp = mcp.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "supervision_retire",
                    "arguments": {"edge_id": edge_id_1, "reason": "done_testing"},
                },
            }
        )
        assert resp is not None
        assert resp["result"]["isError"] is False, resp
        out = json.loads(resp["result"]["content"][0]["text"])
        assert out == {
            "ok": True,
            "edge_id": edge_id_1,
            "retired": True,
            "pane_id": "%2",
        }
        stored_edge = store.get_edge(edge_id_1)
        assert stored_edge is not None
        assert stored_edge["retired_at"] is not None
        assert stored_edge["retire_reason"] == "done_testing"
        assert len(retired_presences) == 1
        assert retired_presences[0]["kill_pane"] is True

        # 2. Retire via CLI `retire --no-kill-pane`
        assert "%2" not in panes.panes
        panes.panes["%2"] = ("@5", 3002)
        _sup2, edge_id_2 = _register_pair_and_bind(client, str(tmp_path))
        rc = cli_main(
            [
                "--socket",
                str(sock_path),
                "retire",
                "--edge-id",
                edge_id_2,
                "--no-kill-pane",
                "--reason",
                "cli_retired",
            ]
        )
        assert rc == 0
        cli_out = json.loads(capsys.readouterr().out)
        assert cli_out["ok"] is True
        assert cli_out["result"]["retired"] is True
        assert retired_presences[-1]["kill_pane"] is False
        assert "%2" in panes.panes
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def _emit_delayed_event(
    sock_path: Path,
    *,
    delay: float,
    params: dict[str, Any],
) -> threading.Thread:
    def _worker() -> None:
        time.sleep(delay)
        SupervisionClient(sock_path).call("record_event", params)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    return thread


def test_wait_event_blocks_until_worker_event_and_times_out_cleanly(
    tmp_path: Path,
    capsys: Any,
) -> None:
    """wait_event and CLI wait --once block for worker events without leaking prose."""
    sock_path = tmp_path / "run" / "wait.sock"
    store = InMemoryStore()
    daemon = SupervisionDaemon(
        sock_path,
        build_service(
            sock_path,
            store,
            tmux=FakeTmux(777, {"%1": ("@5", 3001), "%2": ("@5", 3002)}),
        ),
    )
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)

    try:
        client = SupervisionClient(sock_path)
        _sup_id, edge_id = _register_pair_and_bind(client, str(tmp_path))
        edge = store.get_edge(edge_id)
        assert edge is not None
        worker_id = str(edge["supervisee_presence_id"])

        # 1. Short timeout with no events returns timed_out=True
        t0 = time.monotonic()
        timeout_resp = client.call(
            "wait_event", {"edge_id": edge_id, "timeout": 0.15}, io_timeout=5.0
        )
        assert timeout_resp.ok is True and timeout_resp.result == {
            "timed_out": True,
            "edge_id": edge_id,
        }
        assert time.monotonic() - t0 >= 0.1

        # 2. Blocking CLI `wait --once` wakes immediately on permission_request
        secret_prose = "RAW WORKER PROSE MUST NEVER LEAK INTO WAKE POINTER"
        emitter1 = _emit_delayed_event(
            sock_path,
            delay=0.15,
            params={
                "producer_key": "wait-test-perm-1",
                "presence_id": worker_id,
                "edge_id": edge_id,
                "kind": "permission_request",
                "vendor_turn_id": "turn-perm-1",
                "payload_json": {"summary": secret_prose},
            },
        )
        t1 = time.monotonic()
        rc = cli_main(
            [
                "--socket",
                str(sock_path),
                "wait",
                "--once",
                "--edge-id",
                edge_id,
                "--timeout",
                "5.0",
            ]
        )
        elapsed_wake = time.monotonic() - t1
        emitter1.join(timeout=2.0)

        assert rc == 0 and elapsed_wake < 2.0
        raw_out = capsys.readouterr().out
        assert secret_prose not in raw_out
        res1 = json.loads(raw_out)["result"]
        assert res1["timed_out"] is False and res1["kind"] == "permission_request"
        assert res1["edge_id"] == edge_id and res1["vendor_turn_id"] == "turn-perm-1"
        header, body = res1["wake_pointer"].split(" request=", 1)
        assert header == (
            f"[supervision] event={res1['event_id']} edge={edge_id} "
            "kind=permission_request turn=turn-perm-1"
        )

        assert json.loads(body) == {
            "can_answer": False,
            "reason": "no pending request id",
            "worker": {"tool_name": None},
        }

        # 3. Subsequent wait with after_event_id blocks until next stop event
        first_event_id = str(res1["event_id"])
        emitter2 = _emit_delayed_event(
            sock_path,
            delay=0.15,
            params={
                "producer_key": "wait-test-stop-2",
                "presence_id": worker_id,
                "edge_id": edge_id,
                "kind": "stop",
                "vendor_turn_id": "turn-stop-2",
                "payload_json": {"transcript": secret_prose},
            },
        )
        stop_resp = client.call(
            "wait_event",
            {"edge_id": edge_id, "timeout": 5.0, "after_event_id": first_event_id},
            io_timeout=10.0,
        )
        emitter2.join(timeout=2.0)

        assert stop_resp.ok is True and stop_resp.result is not None
        assert secret_prose not in json.dumps(stop_resp.result)
        assert stop_resp.result["timed_out"] is False
        assert stop_resp.result["kind"] == "stop"
        assert stop_resp.result["event_id"] > first_event_id
        assert "kind=stop" in stop_resp.result["wake_pointer"]
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_daemon_concurrent_clients_and_single_owner_lock(tmp_path: Path) -> None:
    import concurrent.futures

    import pytest
    from denubis_supervision.daemon import DaemonAlreadyRunningError

    sock_path = tmp_path / "run" / "hub.sock"
    store = InMemoryStore()
    d1 = SupervisionDaemon(sock_path, build_service(sock_path, store))
    t1 = threading.Thread(target=d1.serve_forever, daemon=True)
    t1.start()
    assert d1.wait_until_ready(timeout=2.0)

    try:
        # Second daemon targeting the same socket must be refused BEFORE bumping epoch
        # or unlinking the live socket.
        d2 = SupervisionDaemon(sock_path, build_service(sock_path, store))
        with pytest.raises(DaemonAlreadyRunningError):
            d2.serve_forever()

        assert sock_path.exists()
        assert d1.service.daemon_epoch == 1
        assert store.get_max_daemon_epoch() <= 1

        # Concurrent clients both succeed cleanly against the running daemon.
        def _ping_worker(idx: int) -> dict[str, Any]:
            resp = SupervisionClient(sock_path).call("ping", {"worker": idx})
            assert resp.ok is True and resp.result is not None
            return resp.result

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_ping_worker, range(8)))
        assert all(r["daemon_epoch"] == 1 for r in results)
    finally:
        d1.shutdown()
        t1.join(timeout=2.0)

    assert not sock_path.exists()


def test_ctl_compact_in_another_process_leaves_the_sessions_mcp_tools_free(
    tmp_path: Path,
) -> None:
    started, release = threading.Event(), threading.Event()

    class SlowCompactor:
        def compact(self, _presence: dict[str, Any]) -> AdapterResult:
            started.set()
            assert release.wait(timeout=30)
            return AdapterResult(ok=True, status="compacted")

    store = InMemoryStore()
    service = SupervisionService(
        store,
        tmux=FakeTmux(777, {"%1": ("@5", 3001), "%2": ("@5", 3002)}),
        adapters={"codex": SlowCompactor()},
    )
    daemon = SupervisionDaemon(tmp_path / "run" / "hub.sock", service)
    serving = threading.Thread(target=daemon.serve_forever, daemon=True)
    serving.start()
    assert daemon.wait_until_ready(timeout=2.0)
    supervisor, edge_id = _register_pair_and_bind(
        SupervisionClient(daemon.socket_path),
        str(tmp_path),
        supervisor=("claude", "claude_inbox"),
    )
    # What a background shell inherits from the Claude session that started it.
    session = {
        "CLAUDECODE": "1",
        "CLAUDE_CODE_MESSAGING_SOCKET": str(tmp_path / "inbox.sock"),
        "TMUX_PANE": "%1",
    }
    ctl = [sys.executable, str(SUPERVISION_CTL), "--socket", str(daemon.socket_path)]
    mcp = SupervisionMCPServer(
        daemon.socket_path, vendor_session_id="", tmux_pane="%1", harness="claude"
    )
    compacting = subprocess.Popen(
        [*ctl, "compact", "--edge-id", edge_id],
        env={**session, "PATH": os.environ["PATH"]},
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert started.wait(timeout=30)
        for tool in ("supervision_status", "supervision_workers"):
            reply = mcp._call_tool({"name": tool, "arguments": {}})
            assert not reply["isError"], reply
        assert edge_id in reply["content"][0]["text"]
        assert compacting.poll() is None
        release.set()
        output, _ = compacting.communicate(timeout=30)
        assert compacting.returncode == 0
        assert json.loads(output)["result"]["status"] == "compacted"
        caller = store.find_active_presence(tmux_pane="%1", tmux_server_pid=777)
        assert caller is not None
        assert caller["presence_id"] == supervisor
        assert caller["endpoint_addr"] == session["CLAUDE_CODE_MESSAGING_SOCKET"]
    finally:
        release.set()
        compacting.kill()
        compacting.wait()
        daemon.shutdown()
        serving.join(timeout=2.0)


def test_daemon_reclaims_stale_socket_and_refuses_unsafe_paths(tmp_path: Path) -> None:
    import socket

    import pytest

    # 1. Verified stale Unix socket (no lock holder) is reclaimed cleanly.
    sock_dir = tmp_path / "private"
    sock_dir.mkdir(mode=0o700)
    stale_sock = sock_dir / "hub.sock"
    raw = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    raw.bind(str(stale_sock))
    raw.close()
    assert stale_sock.exists()

    store = InMemoryStore()
    daemon = SupervisionDaemon(stale_sock, build_service(stale_sock, store))
    t = threading.Thread(target=daemon.serve_forever, daemon=True)
    t.start()
    assert daemon.wait_until_ready(timeout=2.0)
    try:
        resp = SupervisionClient(stale_sock).call("ping", {})
        assert resp.ok is True and resp.result is not None
        assert resp.result["daemon_epoch"] == 1
    finally:
        daemon.shutdown()
        t.join(timeout=2.0)

    # 2. Refuses regular file at socket path without unlinking it.
    reg_file = sock_dir / "not-a-socket.sock"
    reg_file.write_text("keep me")
    d_file = SupervisionDaemon(reg_file, SupervisionService(InMemoryStore()))
    with pytest.raises(RuntimeError, match="non-socket"):
        d_file.serve_forever()
    assert reg_file.read_text() == "keep me"

    # 3. Refuses symlink parent directory, bare /tmp, and world-writable parent.
    real_dir = tmp_path / "real"
    real_dir.mkdir(mode=0o700)
    link_dir = tmp_path / "link"
    link_dir.symlink_to(real_dir)
    with pytest.raises(RuntimeError, match="symlink"):
        SupervisionDaemon(
            link_dir / "hub.sock", SupervisionService(InMemoryStore())
        ).serve_forever()

    with pytest.raises(RuntimeError, match="shared/unsafe"):
        SupervisionDaemon(
            Path("/tmp/hub.sock"), SupervisionService(InMemoryStore())
        ).serve_forever()

    world_dir = tmp_path / "world"
    world_dir.mkdir()
    world_dir.chmod(0o777)
    try:
        with pytest.raises(RuntimeError, match="shared/unsafe"):
            SupervisionDaemon(
                world_dir / "hub.sock", SupervisionService(InMemoryStore())
            ).serve_forever()
    finally:
        world_dir.chmod(0o700)


def test_daemon_main_fails_closed_without_dsn_or_unreachable_db(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from denubis_supervision.daemon import main as daemon_main

    monkeypatch.delenv("DENUBIS_SUPERVISION_DSN", raising=False)
    monkeypatch.delenv("AGENT_RECORD_DSN", raising=False)
    sock = tmp_path / "run" / "hub.sock"

    assert daemon_main(["--socket", str(sock)]) == 2
    assert "refusing startup" in capsys.readouterr().err

    assert (
        daemon_main(
            [
                "--socket",
                str(sock),
                "--dsn",
                "host=127.0.0.1 port=1 dbname=nonexistent connect_timeout=1",
            ]
        )
        == 2
    )
    assert "refusing startup" in capsys.readouterr().err


def test_daemon_sweeps_legacy_owner_and_stops_its_launched_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import subprocess
    import tempfile

    from denubis_supervision.client import default_socket_path
    from denubis_supervision.process_owner import socket_record_path

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    legacy_dir = tmp_path / "denubis-codex-sockets"
    legacy_dir.mkdir()
    legacy_socket = legacy_dir / "codex-old.sock"
    legacy_socket.touch()
    legacy_record = socket_record_path(legacy_socket)
    with subprocess.Popen(["sleep", "30"], start_new_session=True) as previous:
        previous.terminate()
        previous.wait(timeout=2)
    legacy_record.write_text(
        json.dumps(
            {
                "pid": previous.pid,
                "socket_path": str(legacy_socket),
            }
        )
    )

    daemon = SupervisionDaemon(
        default_socket_path({}), build_service(default_socket_path({}), InMemoryStore())
    )
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    child = None
    try:
        assert daemon.wait_until_ready()
        assert not legacy_record.exists()
        assert not legacy_socket.exists()
        child = daemon.process_owner.start(["sleep", "30"], kind="daemon-test")
        assert child.path.exists()
    finally:
        daemon.shutdown()
        thread.join(timeout=6)
    try:
        assert not thread.is_alive()
        assert child is not None
        with pytest.raises(ProcessLookupError):
            os.killpg(child.pid, 0)
        assert not child.path.exists()
    finally:
        if child is not None and child.path.exists():
            child.stop()


def test_ctl_missing_socket_points_to_startup_error(tmp_path, capsys):
    socket = tmp_path / "absent.sock"
    assert cli_main(["--socket", str(socket), "--no-auto-caller", "doctor"]) == 1
    message = json.loads(capsys.readouterr().out)["error"]["message"]
    assert str(socket) in message
    assert "journalctl --user -u permission-queue-supervision-daemon.service" in message
