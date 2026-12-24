"""Queue receipts require positive evidence, including across a reader reconnect."""

import time

import pytest
from test_supervision_helper_threads import (
    _command,
    _eventually,
    _helper_case,
    _reconnect,
    _turn_completed,
    edge,
    fake_server,
    service,
    store,
)
from test_supervision_store_contract import agy_grant

__all__ = ["agy_grant", "edge", "fake_server", "service", "store"]


@pytest.mark.parametrize(
    "ending", ["hidden", "replay", "resolved", "completed", "restart"]
)
def test_queued_offer_across_reconnect(store, edge, fake_server, ending, request):
    case = _helper_case(store, edge, fake_server)
    request.addfinalizer(case.adapter.close_watchers)
    case.svc.adapters.pop("claude")
    thread = "child" if ending == "hidden" else "first"
    msg = _command(5, thread, "/tmp")
    fake_server.push_to_subscribers("first", msg)
    _eventually(lambda: store.pending_wakes(case.sup))
    [offer] = store.pending_wakes(case.sup)
    eid = offer["event_id"]
    watcher = case.adapter._get_live_watcher(case.endpoint)
    assert watcher is not None
    _reconnect(watcher)

    def stop(n):
        return case.svc.record_event(
            producer_key=f"stop:sup:{n}", kind="stop", presence_id=case.sup
        ).get("pending_wake", "")

    if ending == "hidden":
        wake = stop(1)
        assert eid in wake and "worker's pane" in wake and '"can_answer":false' in wake
        assert "human" in wake
    elif ending == "restart":
        case.adapter.close_watchers()
        case.svc.start_daemon_epoch()
        assert store.get_edge(edge["edge_id"])["retired_at"]
        assert eid not in stop(1)
        assert not store.pending_wakes(case.sup)
        return
    else:
        assert eid not in stop(1)
        assert store.wake_pending(eid)
        if ending == "replay":
            fake_server.push_to_subscribers("first", msg)
            _eventually(case.pending)
            assert eid in stop(2)
        else:
            notice = (
                _turn_completed("first", "turn-first")
                if ending == "completed"
                else {
                    "method": "serverRequest/resolved",
                    "params": {"threadId": "first", "requestId": 5},
                }
            )
            fake_server.push_to_subscribers("first", notice)

            def retired():
                assert eid not in stop(2)
                return not store.wake_pending(eid)

            _eventually(retired)
    assert not store.wake_pending(eid)
    assert eid not in stop(3)


def test_missing_agy_call_is_not_a_receipt(service, agy_grant):
    worker, edge_id, _ = agy_grant
    event = service.record_event(
        producer_key="agy:pre_tool_use:missing",
        kind="permission_request",
        presence_id=worker,
        edge_id=edge_id,
        payload_json={"request_id": "missing"},
    )
    owner = service.store.get_edge(edge_id)["supervisor_presence_id"]
    assert service.events.delivery.collect(owner) is None
    assert service.store.wake_pending(event["event_id"])


def test_stop_batch_rechecks_owner_and_deadline(service, edge, store):
    owner = edge["supervisor_presence_id"]
    event = service.record_event(
        producer_key="batch",
        kind="stop",
        presence_id=edge["supervisee_presence_id"],
        edge_id=edge["edge_id"],
    )
    eid = event["event_id"]

    def claim(pid, seconds):
        return store.claim_stop_batch(
            pid, [eid], event["received_at"], deadline=time.monotonic() + seconds
        )

    assert not claim(owner, -1)
    assert not claim(edge["supervisee_presence_id"], 1)
    assert claim(owner, 1) == {eid}
    assert not claim(owner, 1)


@pytest.mark.parametrize("change", ["foreign", "replay"])
def test_offer_changes_during_stop(
    store, edge, fake_server, change, *, request, monkeypatch
):
    case = _helper_case(store, edge, fake_server)
    request.addfinalizer(case.adapter.close_watchers)
    case.svc.adapters.pop("claude")
    msg = _command(5, "first", "/tmp")
    fake_server.push_to_subscribers("first", msg)
    _eventually(lambda: store.pending_wakes(case.sup))
    [offer] = store.pending_wakes(case.sup)
    eid = offer["event_id"]
    watcher = case.adapter._get_live_watcher(case.endpoint)
    assert watcher is not None
    _reconnect(watcher)
    check = case.svc.events.wake_relevant

    def during_check(owner, event):
        watcher._process_message_locked(
            msg
            if change == "replay"
            else {
                "method": "serverRequest/resolved",
                "params": {"threadId": "other", "requestId": 5},
            }
        )
        return check(owner, event)

    with monkeypatch.context() as patch:
        patch.setattr(case.svc.events, "wake_relevant", during_check)
        wake = case.svc.events.delivery.collect(case.sup) or ""
        assert "no longer waiting" not in wake
        if change == "foreign":
            assert store.wake_pending(eid)
    if not watcher.get_pending(5):
        watcher._process_message_locked(msg)
    next_wake = case.svc.events.delivery.collect(case.sup) or ""
    assert (wake + next_wake).count(eid) == 1
