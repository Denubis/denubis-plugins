from __future__ import annotations

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from denubis_supervision import cli, requests
from denubis_supervision.adapters.claude import ClaudeAdapter, HeldPermissionCoordinator
from denubis_supervision.protocol import ErrorCode, ProtocolError, Request
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.tmux import PaneMembership
from supervision_fake_tmux import FakeTmux


def _cross_window_tmux() -> FakeTmux:
    return FakeTmux(
        1000,
        {
            "%1": ("@61", 2001),
            "%2": ("@63", 2002),
            "%3": ("@64", 2003),
        },
    )


def _register_cross_window_pair(
    svc: SupervisionService,
) -> tuple[dict, dict, dict]:
    sup = svc.register_presence(
        harness="agy",
        project_realpath="/repo",
        tmux_server_pid=1000,
        tmux_window="@61",
        tmux_pane="%1",
        pid=2001,
        endpoint_kind="agy_agentapi",
    )
    worker = svc.register_presence(
        harness="claude",
        project_realpath="/repo",
        tmux_server_pid=1000,
        tmux_window="@63",
        tmux_pane="%2",
        pid=2002,
        endpoint_kind="claude_inbox",
    )
    inst = svc.start_supervisor_instance(sup["presence_id"], granted_by="brian:cmd-1")
    return sup, worker, inst


def test_bind_across_windows_refused_by_default() -> None:
    svc = SupervisionService(InMemoryStore(), tmux=_cross_window_tmux())
    _sup, worker, inst = _register_cross_window_pair(svc)

    with pytest.raises(ProtocolError) as exc_info:
        svc.bind_edge(inst["instance_id"], worker["presence_id"], mandate="execute")

    assert exc_info.value.code is ErrorCode.REFUSED
    assert "cross-window" in exc_info.value.message


def test_bind_across_windows_succeeds_with_explicit_opt_in() -> None:
    svc = SupervisionService(InMemoryStore(), tmux=_cross_window_tmux())
    sup, worker, inst = _register_cross_window_pair(svc)
    expires = (datetime.now(UTC) + timedelta(hours=1)).isoformat()

    resp = svc.handle_request(
        Request(
            method="bind_edge",
            params={
                "instance_id": inst["instance_id"],
                "supervisee_pane": "%2",
                "mandate": "execute",
                "allow_cross_window": True,
                "approval_task_statement": "Conservative meta-approver for @63",
                "approval_cwd_root": "/repo",
                "approval_expires_at": expires,
            },
            caller_presence_id=sup["presence_id"],
        )
    )
    assert resp.ok is True
    edge = resp.result
    assert edge is not None
    assert edge["tmux_window"] == "@61"
    assert edge["supervisee_tmux_window"] == "@63"
    assert edge["allow_cross_window"] is True
    assert edge["approval_mandate"]["cwd_root"] == "/repo"

    # Re-binding the same worker reuses the active edge.
    reused = svc.bind_edge(
        inst["instance_id"],
        worker["presence_id"],
        mandate="execute",
        allow_cross_window=True,
    )
    assert reused["edge_id"] == edge["edge_id"]

    with pytest.raises(ProtocolError, match="cross-window"):
        svc.bind_edge(inst["instance_id"], worker["presence_id"], mandate="execute")
    with pytest.raises(ProtocolError, match="self-supervision"):
        svc.bind_edge(
            inst["instance_id"],
            sup["presence_id"],
            mandate="execute",
            allow_cross_window=True,
        )

    listed = svc.list_workers(sup["presence_id"])
    assert len(listed["workers"]) == 1
    row = listed["workers"][0]
    assert row["edge_id"] == edge["edge_id"]
    assert row["pane"] == "%2"
    assert row["window"] == "@63"
    assert row["approval_mandate"]["state"] == "live"
    assert row["approval_mandate"]["cwd_root"] == "/repo"


def test_bind_across_servers_refused_even_with_allow_cross_window() -> None:
    class _MultiServerTmux(FakeTmux):
        def query_pane(self, pane_id: str) -> PaneMembership:
            if pane_id == "%9":
                return PaneMembership(9999, "$2", "@63", "%9", 9001)
            return super().query_pane(pane_id)

    store = InMemoryStore()
    tmux = _MultiServerTmux(1000, {"%1": ("@61", 2001), "%2": ("@63", 2002)})
    svc = SupervisionService(store, tmux=tmux)
    sup, _worker, inst = _register_cross_window_pair(svc)
    other_server_worker = store.create_presence(
        {
            "presence_id": str(uuid.uuid7()),
            "address": "ag-bbbbbbbbbb",
            "harness": "claude",
            "vendor_session_id": "sess-other",
            "project_realpath": "/repo",
            "tmux_server_pid": 9999,
            "tmux_window": "@63",
            "tmux_pane": "%9",
            "pid": 9001,
            "endpoint_kind": "claude_inbox",
            "endpoint_addr": None,
            "capabilities": ["approve"],
            "seen_at": datetime.now(UTC).isoformat(),
            "ended_at": None,
        }
    )

    with pytest.raises(ProtocolError) as exc_info:
        svc.bind_edge(
            inst["instance_id"],
            other_server_worker["presence_id"],
            mandate="execute",
            allow_cross_window=True,
        )

    assert exc_info.value.code is ErrorCode.REFUSED
    assert "cross-server" in exc_info.value.message
    assert sup["tmux_server_pid"] == 1000


def test_rpc_bind_edge_rejects_non_bool_allow_cross_window() -> None:
    svc = SupervisionService(InMemoryStore(), tmux=_cross_window_tmux())
    sup, _worker, inst = _register_cross_window_pair(svc)

    resp = svc.handle_request(
        Request(
            method="bind_edge",
            params={
                "instance_id": inst["instance_id"],
                "supervisee_pane": "%2",
                "mandate": "execute",
                "allow_cross_window": "yes",
            },
            caller_presence_id=sup["presence_id"],
        )
    )
    assert resp.ok is False
    assert resp.error is not None
    assert resp.error.code == ErrorCode.INVALID_REQUEST.value


def test_cross_window_unlinked_panes_uses_supervisee_window() -> None:
    svc = SupervisionService(InMemoryStore(), tmux=_cross_window_tmux())
    sup, worker, inst = _register_cross_window_pair(svc)

    edge = svc.bind_edge(
        inst["instance_id"],
        worker["presence_id"],
        mandate="execute",
        allow_cross_window=True,
    )
    svc.store.retire_edge(edge["edge_id"], datetime.now(UTC).isoformat(), "done")

    unlinked = svc.list_workers(sup["presence_id"])["unlinked_panes"]
    assert unlinked == [
        {
            "pane_id": "%2",
            "harness": "claude",
            "reason": "done",
        }
    ]


def test_cli_and_mcp_expose_allow_cross_window_opt_in() -> None:
    parser = cli.build_parser()

    default_args = parser.parse_args(
        ["bind", "--supervisee-pane", "%2", "--mandate", "execute"]
    )
    method, params = cli.command_to_rpc(default_args, env={})
    assert method == "bind_edge"
    assert "allow_cross_window" not in params

    opt_in_args = parser.parse_args(
        [
            "bind",
            "--supervisee-pane",
            "%2",
            "--mandate",
            "execute",
            "--allow-cross-window",
        ]
    )
    method2, params2 = cli.command_to_rpc(opt_in_args, env={})
    assert method2 == "bind_edge"
    assert params2["allow_cross_window"] is True

    bind_tool = next(
        t for t in requests.tool_definitions() if t["name"] == "supervision_bind"
    )
    props = bind_tool["inputSchema"]["properties"]
    assert props["allow_cross_window"]["type"] == "boolean"
    assert "allow_cross_window" not in bind_tool["inputSchema"]["required"]


def test_cross_window_claude_hold_approve_inspect_and_retire() -> None:
    tmux = _cross_window_tmux()
    coordinator = HeldPermissionCoordinator()
    claude_adapter = ClaudeAdapter(tmux=tmux, permission_coordinator=coordinator)
    store = InMemoryStore()
    svc = SupervisionService(
        store,
        adapters={"claude": claude_adapter},
        permission_coordinator=coordinator,
        tmux=tmux,
    )
    sup, worker, inst = _register_cross_window_pair(svc)
    store.update_presence(
        worker["presence_id"],
        endpoint_kind="claude_inbox",
        endpoint_addr="/tmp/test-claude-cross-window.sock",
    )
    expires = (datetime.now(UTC) + timedelta(hours=1)).isoformat()

    edge = svc.bind_edge(
        inst["instance_id"],
        worker["presence_id"],
        mandate="execute",
        allow_cross_window=True,
    )
    mandate = svc.grant_approval_mandate(
        edge["edge_id"],
        task_statement="Conservative meta-approver for @63",
        cwd_root="/repo",
        expires_at=expires,
        granted_by="brian:meta",
    )

    held_result: dict[str, object] = {}

    def _run_hold() -> None:
        held_result["value"] = svc.hold_permission_request(
            producer_key="claude:cross-win:1",
            presence_id=worker["presence_id"],
            tool_name="Bash",
            tool_input={"command": "pytest -q"},
            payload_json={"cwd": "/repo"},
            hold_timeout=3.0,
        )

    holder = threading.Thread(target=_run_hold, daemon=True)
    holder.start()

    deadline = time.monotonic() + 2.0
    inspected: dict[str, object] = {}
    while time.monotonic() < deadline:
        resp = svc.handle_request(
            Request(
                method="inspect_edge",
                params={"edge_id": edge["edge_id"], "readable": True},
                caller_presence_id=sup["presence_id"],
            )
        )
        if resp.ok and resp.result and resp.result.get("pending_approvals"):
            inspected = resp.result
            break
        time.sleep(0.01)

    pending = inspected.get("pending_approvals")
    assert isinstance(pending, list) and len(pending) == 1
    req_id = pending[0]["request_id"]

    approval = svc.handle_request(
        Request(
            method="record_approval",
            params={
                "edge_id": edge["edge_id"],
                "mandate_id": mandate["mandate_id"],
                "request_id": req_id,
                "tool_name": "Bash",
                "request_summary": "pytest -q",
                "decision": "accept",
                "one_line_reason": "Routine test run inside /repo",
            },
            caller_presence_id=sup["presence_id"],
        )
    )
    assert approval.ok is True
    holder.join(timeout=2.0)
    assert not holder.is_alive()
    value = held_result["value"]
    assert isinstance(value, dict)
    assert value["held"] is True
    assert value["decision"] == "allow"
    assert value["request_id"] == req_id

    retired = svc.handle_request(
        Request(
            method="retire_edge",
            params={"edge_id": edge["edge_id"], "kill_pane": False},
            caller_presence_id=sup["presence_id"],
        )
    )
    assert retired.ok is True
