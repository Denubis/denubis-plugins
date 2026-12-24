"""Claude hooks and Antigravity calls during shutdown and changes of ownership."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from denubis_supervision.adapters.agy import AgyAdapter
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.adapters.claude import HeldPermissionCoordinator
from denubis_supervision.client import SupervisionClient
from denubis_supervision.daemon import EphemeralSecretStore, SupervisionDaemon
from denubis_supervision.process_owner import SHUTDOWN_BUDGET_SECONDS
from denubis_supervision.protocol import ErrorCode, ProtocolError, Request
from denubis_supervision.service import InMemoryStore, SupervisionService
from test_supervision_operations import _edge, _rpc, _tmux


def test_adapter_result_preserves_mappings_and_wraps_other_values():
    from denubis_supervision.adapters.base import adapter_result_to_dict

    assert adapter_result_to_dict({"ok": False}) == {"ok": False}
    assert adapter_result_to_dict(42) == {
        "ok": True,
        "status": "ok",
        "payload": {"result": 42},
    }


def test_absent_coordinators_leave_no_pending_work():
    service = SupervisionService(InMemoryStore(), tmux=_tmux())
    service.permission_holds._await_held_permission(
        None, request_id="rid", hold_timeout=30
    )
    assert _rpc(service, "retire_held_permission") == {"retired": []}
    assert _rpc(service, "list_pending_agy_approvals") == {"pending": []}
    assert service.report_agy_post_tool_use() == {"cleared": []}
    pid = _edge(service, worker="agy")["supervisee_presence_id"]
    assert service.report_agy_pre_tool_use(
        presence_id=pid, tool_call_id="x", tool_name="Read", effective_decision="ask"
    ) == {"bound": False, "action": "noop"}


def test_unbound_hook_does_not_wait():
    holds = HeldPermissionCoordinator()
    service = SupervisionService(
        InMemoryStore(), tmux=_tmux(), permission_coordinator=holds
    )
    edge = _edge(service, worker="claude")
    result = service.hold_permission_request(
        producer_key="claude:x",
        tool_name="Read",
        presence_id=edge["supervisor_presence_id"],
        hold_timeout=0,
    )
    assert result == {"held": False, "decision": None}
    assert holds.list_pending() == []


@pytest.fixture
def agy():
    adapter = AgyAdapter(secret_store=EphemeralSecretStore())
    service = SupervisionService(
        InMemoryStore(), tmux=_tmux(), adapters={"agy": adapter}
    )
    edge = _edge(service, worker="agy")
    call = adapter.approval_coordinator.open_call(
        tool_call_id="call",
        presence_id=edge["supervisee_presence_id"],
        edge_id=edge["edge_id"],
        pane_id="%2",
        tool_name="Read",
        tool_args={},
        effective_decision="ask",
        escalated_to_human=True,
    )
    return service, adapter, call


@pytest.mark.parametrize("when", ["poll", "publish", "answered", "replaced"])
def test_stale_dialog_cannot_publish(agy, when):
    service, adapter, call = agy
    if when == "answered":
        call.answered = True
    elif when == "replaced":
        adapter.approval_coordinator.clear_call("call")
    else:
        service.store.retire_edge(call.edge_id, "2026-01-01", "done")
    if when == "poll":
        assert service.agy_dialogs._poll_agy_call(call, False)
    else:
        service.agy_dialogs._publish_agy_call(call)
    assert service.store.get_event_by_producer_key(call.producer_key) is None
    if when != "answered":
        assert call.state == "cleared"


def test_allowed_call_starts_background_settlement(agy, monkeypatch):
    service, adapter, call = agy
    seen = threading.Event()

    def settle(current, *, poll_timeout):
        if (
            current.tool_call_id == "next"
            and poll_timeout == 4
            and threading.current_thread().daemon
        ):
            seen.set()

    monkeypatch.setattr(adapter, "auto_settle_allowed_call", settle)
    result = service.report_agy_pre_tool_use(
        tool_call_id="next",
        presence_id=call.presence_id,
        tool_name="Read",
        effective_decision="allow",
        poll_timeout=4,
    )
    assert result["action"] == "server_auto_settle"
    assert seen.wait(2)
    assert service.report_agy_post_tool_use(
        tool_call_id="missing", presence_id=call.presence_id
    ) == {"cleared": []}


def test_unknown_occurrence_and_tool_id_are_refused(agy):
    service, _, call = agy
    with pytest.raises(ProtocolError, match="unknown agy approval occurrence") as exc:
        service.human_answer_approval(
            harness="agy",
            presence_id=call.presence_id,
            request_id="missing",
            decision="accept",
        )
    assert exc.value.code is ErrorCode.NOT_FOUND
    result = service.handle_request(
        Request(
            method="human_answer_agy_approval",
            params={"tool_call_id": "missing", "decision": "accept"},
        )
    )
    assert result.error.code == ErrorCode.NOT_FOUND.value
    assert result.error.message == "no open agy approval: missing"


def test_human_input_rechecks_the_binding(agy):
    service, _, call = agy
    service.store.retire_edge(call.edge_id, "2026-01-01", "done")
    with pytest.raises(ProtocolError, match="agy approval binding changed") as exc:
        service.human_answer_approval(
            harness="agy",
            presence_id=call.presence_id,
            request_id=call.producer_key,
            decision="accept",
        )
    assert exc.value.code is ErrorCode.REFUSED


def test_adapter_reports_settlement_during_human_answer(agy, monkeypatch):
    service, adapter, call = agy

    def settled(*args, **kwargs):
        return AdapterResult(ok=False, status="already_settled", message="cleared")

    monkeypatch.setattr(adapter, "approve", settled)
    result = service.human_answer_approval(
        harness="agy",
        presence_id=call.presence_id,
        request_id=call.producer_key,
        decision="accept",
    )
    assert result == {
        "settled": False,
        "status": "already_settled",
        "message": "cleared",
    }


def test_shutdown_does_not_join_a_held_hook_or_dialog_poller(tmp_path, monkeypatch):
    holds = HeldPermissionCoordinator()
    adapter = AgyAdapter(secret_store=EphemeralSecretStore())
    service = SupervisionService(
        InMemoryStore(),
        tmux=_tmux(),
        permission_coordinator=holds,
        adapters={"agy": adapter},
    )
    path = tmp_path / "run" / "hub.sock"
    daemon = SupervisionDaemon(path, service)
    server = threading.Thread(target=daemon.serve_forever, daemon=True)
    held = threading.Event()
    watching = threading.Event()
    wait = service.permission_holds._await_held_permission

    def observe(entry, **kwargs):
        held.set()
        wait(entry, **kwargs)

    def closed(pane):
        watching.set()
        return False

    monkeypatch.setattr(service.permission_holds, "_await_held_permission", observe)
    monkeypatch.setattr(adapter, "is_dialog_open", closed)
    server.start()
    with ThreadPoolExecutor() as pool:
        try:
            assert daemon.wait_until_ready(timeout=2)
            worker = _edge(service, worker="claude")["supervisee_presence_id"]
            agy_worker = _edge(service, pane=3, worker="agy")["supervisee_presence_id"]
            service.grant_approval_mandate(
                next(iter(service.binding.active_binding_ids(agy_worker))),
                task_statement="check",
                cwd_root="/tmp",
                expires_at="2099-01-01T00:00:00+00:00",
                granted_by="human",
            )
            service.report_agy_pre_tool_use(
                presence_id=agy_worker,
                tool_call_id="call",
                tool_name="Read",
                effective_decision="ask",
            )
            assert watching.wait(2)
            poller = service.agy_dialogs._agy_poller
            assert poller is not None and poller.daemon
            client = SupervisionClient(path, io_timeout=20)
            hook = pool.submit(
                client.call,
                "hold_permission_request",
                {
                    "presence_id": worker,
                    "producer_key": "claude:hold",
                    "tool_name": "Read",
                    "hold_timeout": 15,
                },
            )
            assert held.wait(2)
            start = time.monotonic()
            daemon.shutdown()
            server.join(timeout=SHUTDOWN_BUDGET_SECONDS)
            assert time.monotonic() - start < SHUTDOWN_BUDGET_SECONDS
            assert not server.is_alive() and not path.exists()
            assert not hook.done() and poller.is_alive()
        finally:
            for row in holds.list_pending():
                holds.withdraw(row["request_id"])
            adapter.approval_coordinator.clear_call()
            poller = service.agy_dialogs._agy_poller
            if poller:
                poller.join(timeout=2)
                assert not poller.is_alive()
            if server.is_alive():
                daemon.shutdown()
                server.join(timeout=2)
        assert hook.result(timeout=2).ok
