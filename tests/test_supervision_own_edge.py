"""Approval routing through two bindings of the same worker."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import partial
from threading import Event

import pytest
from denubis_supervision.adapters.agy import AgyAdapter, AgyApprovalCoordinator
from denubis_supervision.adapters.agy_input_guard import send_guarded_agy_decision
from denubis_supervision.adapters.claude import ClaudeAdapter, HeldPermissionCoordinator
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.daemon import EphemeralSecretStore
from denubis_supervision.protocol import Request
from denubis_supervision.service import SupervisionService
from supervision_fake_tmux import FakeTmux
from test_supervision_codex_adapter import _wait_for_subscriber, fake_server
from test_supervision_step23_24 import _mock_proc_root
from test_supervision_store_contract import _presence, store

__all__ = ["fake_server", "store"]


def _service(store, h, tmp_path, sent):
    def tmux(c):
        if c[1] == "capture-pane":
            return "settled\n" if sent else "1. Yes\n2. No\n"
        if c[1] == "display-message":
            return "$1\t@1\t%2\t4000\tpython3\t0\n"
        if c[1] == "if-shell":
            sent.append(c[6])
        return ""

    coord = HeldPermissionCoordinator()
    adapter = {
        "agy": AgyAdapter(
            guarded_decision_sender=partial(
                send_guarded_agy_decision,
                runner=tmux,
                proc_root=_mock_proc_root(tmp_path),
            ),
            secret_store=EphemeralSecretStore(),
            tmux_runner=tmux,
            approval_coordinator=AgyApprovalCoordinator(),
            settlement_timeout=0.5,
        ),
        "claude": ClaudeAdapter(permission_coordinator=coord),
        "codex": CodexAdapter(settle_seconds=0.03),
    }[h]
    return SupervisionService(
        store,
        tmux=FakeTmux(100, {"%1": ("@1", 201), "%2": ("@1", 202)}),
        adapters={h: adapter},
        permission_coordinator=coord,
        claude_state_checker=lambda p: "blocked",
        sync_push_wake=True,
    )


@pytest.mark.parametrize(
    ("h", "late_binding", "tool", "content"),
    [
        ("codex", False, None, {}),
        ("claude", False, "Write", {"content": "written"}),
        ("claude", False, "Edit", {"old_string": "before", "new_string": "after"}),
        ("agy", False, "write_file", {"Content": "written"}),
        ("agy", False, "edit_file", {"OldString": "before", "NewString": "after"}),
        ("codex", True, None, {}),
    ],
)
@pytest.mark.parametrize("covered", [True, False])
@pytest.mark.parametrize("temp_target", [True, False])
def test_own_edge(
    store,
    fake_server,
    h,
    covered,
    tmp_path,
    *,
    tool,
    content,
    request,
    late_binding,
    temp_target,
):
    sent = []
    svc = _service(store, h, tmp_path, sent)
    if h == "codex":
        request.addfinalizer(svc.adapters[h].close_watchers)
    root = str(tmp_path)

    def rpc(method, caller=None, ok=True, **params):
        r = svc.handle_request(
            Request(method=method, params=params, caller_presence_id=caller)
        )
        assert r.ok == ok, r
        return r.result if ok else str(r.error)

    def reg(i, h, **kw):
        return rpc(
            "register_presence",
            harness=h,
            project_realpath=root,
            tmux_server_pid=100,
            tmux_window="@1",
            tmux_pane=f"%{i}",
            pid=200 + i,
            **kw,
        )["presence_id"]

    sup = reg(1, "claude" if h == "codex" else "codex")
    endpoint = (
        {"endpoint_kind": "codex_rpc", "endpoint_addr": str(fake_server.socket_path)}
        if h == "codex"
        else {}
    )
    worker = reg(2, h, vendor_session_id="thr-app", **endpoint)
    inst = rpc("start_supervisor", supervisor_presence_id=sup, granted_by="human")[
        "instance_id"
    ]

    grant_root = "/workspace" if temp_target else root

    def bind(task, grant):
        spec = {
            "task_statement": task,
            "cwd_root": grant_root,
            "expires_at": (datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
            "granted_by": "human",
        }
        return rpc(
            "bind_edge",
            instance_id=inst,
            supervisee_pane="%2",
            mandate=task,
            allowed_scope=root,
            **({"approval_mandate": spec} if grant else {}),
        )

    if h == "codex":
        fake_server.threads["thr-app"] = {
            "id": "thr-app",
            "status": {"type": "active", "activeFlags": ["waitingOnApproval"]},
            "turns": [{"id": "turn-1", "status": "inProgress"}],
            "hasRollout": True,
        }
    if not late_binding:
        other = bind("execute", True)
    owner = bind("review", covered)
    with ThreadPoolExecutor() as pool:
        held = _submit(
            pool,
            rpc,
            h,
            worker,
            root,
            tool=tool,
            content=content,
            server=fake_server,
            covered=covered,
        )
        if h == "codex":
            _wait_for_offer(svc, store, owner)
        if late_binding:
            other = bind("execute", True)
        rid = _check_request(
            rpc, sup, h, other, owner, tool=tool, content=content, covered=covered
        )
        assert len(sent) == int(h == "agy" and covered)
        assert fake_server.client_responses == (
            [{"id": 7, "result": {"decision": "accept"}}]
            if h == "codex" and covered
            else []
        )
        if not held:
            return
        if not covered:
            rpc(
                "retire_held_permission",
                presence_id=worker,
                request_id=rid,
            )
        assert (held.result()["decision"] == "allow") == covered


def _wait_for_offer(svc, store, owner):
    def offered():
        return any(
            row["payload_json"].get("request_id") == 7
            for row in store.list_events_for_edge(owner["edge_id"])
        )

    with svc.events.condition:
        assert svc.events.condition.wait_for(offered, timeout=2)


def _submit(pool, rpc, h, worker, root, *, tool, content, server, covered):
    if h == "codex":
        cmd = "cat file"
        _wait_for_subscriber(server, "thr-app")
        message = {
            "id": 7,
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": "thr-app",
                "kind": "command",
                "command": cmd,
                "cwd": root,
                "availableDecisions": ["accept", "decline"],
            },
        }
        assert server.push_to_subscribers("thr-app", message) == 1
    elif h == "claude":
        return pool.submit(
            rpc,
            "hold_permission_request",
            producer_key="req7",
            presence_id=worker,
            tool_name=tool,
            tool_input={"file_path": root + "/file", **content},
            hold_timeout=4,
        )
    else:
        result = rpc(
            "report_agy_pre_tool_use",
            presence_id=worker,
            tool_call_id="7",
            tool_name=tool,
            tool_args={"Path": root + "/file", **content},
            effective_decision="ask",
            approver_output=OUTPUT,
            wait_for_dialog=False,
        )
        assert result["action"] == ("supervisor_wake" if covered else "escalate_human")
    return None


def _check_edit_content(h, body, tool, content):
    if h == "agy":
        assert body["approver_output"] == OUTPUT
    if tool:
        key = "Path" if h == "agy" else "file_path"
        assert body["worker"]["tool_name"] == tool
        assert body["worker"]["tool_input"] == {key: body["target_path"], **content}


def _check_request(rpc, sup, h, other, owner, *, tool, content, covered):
    a, b = other["edge_id"], owner["edge_id"]
    wake = rpc("wait_event", edge_id=b, timeout=1)
    assert wake["timed_out"] == (h == "agy" and not covered)
    if not wake["timed_out"]:
        assert "siblings_waiting" not in wake["wake_pointer"]
        body = json.loads(wake["wake_pointer"].split(" request=", 1)[1])
        assert body["can_answer"] == covered
        if covered:
            grant = owner["approval_mandate"]
            assert body["mandate_id"] == grant["mandate_id"]
            assert body["task_statement"] == grant["task_statement"]
        _check_edit_content(h, body, tool, content)
        assert rpc("wait_event", edge_id=b, timeout=0, after_event_id=wake["event_id"])[
            "timed_out"
        ]
    assert rpc("wait_event", edge_id=a, timeout=0)["timed_out"]
    rows = {r["edge_id"]: r for r in rpc("list_workers", sup)["workers"]}
    [req] = rows[b]["requests"]
    assert req["can_answer"] == covered
    _check_readable(rpc, b, covered=covered)
    if h == "agy":
        for method in ("tail_edge", "inspect_edge"):
            [pending] = rpc(method, edge_id=b)["pending_approvals"]
            assert pending["approver_output"] == OUTPUT
            assert not rpc(method, edge_id=a)["pending_approvals"]
    rid = str(req["request_id"])
    if not wake["timed_out"]:
        assert body["request_id"] == rid

    def answer(binding, ok, decision="accept"):
        return rpc(
            "record_approval",
            edge_id=binding["edge_id"],
            mandate_id=binding["approval_mandate"]["mandate_id"],
            request_id=rid,
            vendor_request_id=rid,
            decision=decision,
            tool_name="write",
            request_summary="probe",
            one_line_reason="probe",
            ok=ok,
        )

    errors = [answer(other, False, d) for d in ("accept", "decline", "escalate")]
    assert len(set(errors)) == 1 and "edge" in errors[0]
    if h == "codex":
        assert rows[a]["state"] == "waiting" and "error" not in rows[a]
    assert not rows[a]["requests"]
    if covered:
        assert answer(owner, True)["edge_id"] == b
    return rid


OUTPUT = {"decision": "force_ask", "reason": "  Why?\n✓ "}


def test_agy_output(store, tmp_path):
    service = _service(store, "agy", tmp_path, [])

    def rpc(method, **params):
        response = service.handle_request(Request(method=method, params=params))
        assert response.ok and response.result, response
        return response.result

    def register(i, h):
        return rpc(
            "register_presence",
            harness=h,
            project_realpath=str(tmp_path),
            tmux_server_pid=100,
            tmux_window="@1",
            tmux_pane=f"%{i}",
            pid=200 + i,
        )["presence_id"]

    sup = register(1, "codex")
    worker = register(2, "agy")
    inst = rpc("start_supervisor", supervisor_presence_id=sup, granted_by="human")
    edge = rpc(
        "bind_edge",
        instance_id=inst["instance_id"],
        supervisee_pane="%2",
        mandate="execute",
        approval_mandate={
            "task_statement": "write",
            "cwd_root": str(tmp_path),
            "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            "granted_by": "human",
        },
    )["edge_id"]
    _submit(
        None,
        rpc,
        "agy",
        worker,
        str(tmp_path),
        tool="write_file",
        content={},
        server=None,
        covered=True,
    )
    for method in ("inspect_edge", "tail_edge"):
        result = rpc(method, edge_id=edge)
        [event] = [e for e in result["events"] if e["kind"] == "permission_request"]
        assert event["payload_json"]["approver_output"] == OUTPUT
        if method == "inspect_edge":
            assert result["pending_approvals"][0]["approver_output"] == OUTPUT
    [row] = service.list_workers(sup)["workers"]
    assert row["requests"][0]["approver_output"] == OUTPUT


def test_bind_subscribes_before_first_dispatch(
    store, fake_server, tmp_path, monkeypatch
):
    svc = _service(store, "codex", tmp_path, [])
    fake_server.threads["worker"] = {"id": "worker", "hasRollout": True}

    sup = _presence(svc, 1, harness="claude")["presence_id"]
    worker = _presence(svc, 2, session="worker")["presence_id"]
    store.update_presence(
        worker, endpoint_kind="codex_rpc", endpoint_addr=str(fake_server.socket_path)
    )
    inst = svc.start_supervisor_instance(sup, granted_by="human")
    entered, release = Event(), Event()
    resume = fake_server._rpc_thread_resume

    def stalled(*args):
        entered.set()
        release.wait(5)
        resume(*args)

    monkeypatch.setattr(fake_server, "_rpc_thread_resume", stalled)
    try:
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(
                svc.handle_request,
                Request(
                    method="bind_edge",
                    caller_presence_id=sup,
                    params={
                        "instance_id": inst["instance_id"],
                        "supervisee_presence_id": worker,
                        "mandate": "execute",
                    },
                ),
            )
            try:
                assert entered.wait(2)
                response = future.result(timeout=0.8)
                assert response.ok and response.result, response
                edge = response.result
            finally:
                release.set()
        _wait_for_subscriber(fake_server, "worker")
        assert (
            fake_server.push_to_subscribers(
                "worker",
                {
                    "id": 14,
                    "method": "item/commandExecution/requestApproval",
                    "params": {
                        "threadId": "worker",
                        "turnId": "first",
                        "command": "pwd",
                        "cwd": str(tmp_path),
                    },
                },
            )
            == 1
        )
        result = svc.wait_event(edge_id=edge["edge_id"], timeout=2)
        assert result["kind"] == "permission_request"
        assert (
            svc.wait_event(edge_id=edge["edge_id"], timeout=0)["event_id"]
            == result["event_id"]
        )
    finally:
        svc.adapters["codex"].close_watchers()


def _check_readable(rpc, edge_id, *, covered):
    result = rpc("inspect_edge", edge_id=edge_id, readable=True, limit=0)
    assert result["pane"] == "%2"
    assert "event_id" in result["pending_approvals"][0] or not covered
    [held] = result["pending_approvals"]
    assert held["can_answer"] == covered
    if covered:
        [grant] = result["grants"]
        assert grant["cwd_root"] and grant["mandate_id"] == held["mandate_id"]
    else:
        assert held["reason"] == "no mandate"
