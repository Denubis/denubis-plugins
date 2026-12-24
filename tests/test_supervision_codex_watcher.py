"""Pending offers, reader shutdown and reconnect ownership."""

import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.adapters.codex_connection import (
    CodexRpcClient,
    CodexRpcError,
    CodexRpcWire,
)
from denubis_supervision.adapters.codex_threads import (
    ThreadLineage,
    belongs_on_connection,
)
from denubis_supervision.adapters.codex_watcher import (
    CodexSocketWatcher,
)
from denubis_supervision.tmux import TmuxController


def reader():
    return CodexSocketWatcher("unused", "worker")


def request(thread="worker", turn="turn"):
    return {
        "id": 1,
        "method": "item/commandExecution/requestApproval",
        "params": {"threadId": thread, "turnId": turn},
    }


def test_thread_switch_and_stop_clear_pending():
    w = reader()
    w._record_request(request())
    assert w.list_pending("other", view="human") == []
    assert not w.ensure_subscribed("other")
    assert w.get_pending(1) is None
    w.stop()
    assert not w.ensure_subscribed()
    with pytest.raises(CodexRpcError, match="watcher stopped"):
        w._connect_locked()
    w.stop()


def test_unverified_or_replaced_approval_is_refused():
    w = reader()
    w._record_request(request("unknown"))
    old = w.get_pending(1)
    assert old
    with pytest.raises(CodexRpcError, match="another worker"):
        w.answerable_request(("int", 1), "other", None)
    w._subscribed = True
    with pytest.raises(CodexRpcError, match="unverified"):
        w.answerable_request(("int", 1), "worker", None)
    w._disconnect_locked()
    with pytest.raises(CodexRpcError, match="not visible"):
        w.answerable_request(("int", 1), "worker", None)
    w._record_request(request())
    with pytest.raises(CodexRpcError, match="already closed"):
        w.answerable_request(("int", 1), "worker", old["occurrence"])
    w._subscribed = True
    with pytest.raises(CodexRpcError, match="no longer visible"):
        w.answerable_request(("int", 1), "worker", "wrong")
    with pytest.raises(CodexRpcError, match="not connected"):
        w.respond_approval(1, "accept")


def test_unconfirmed_replay_stays_blocked():
    w = reader()
    w._record_request(request())
    w._pending[("int", 1)]["uncertain"] = True
    w._disconnect_locked()
    assert w.unavailable_approval(1) == "previous approval response was not confirmed"
    assert w.unavailable_approval(2) is None
    for params in [None, {"requestId": []}, {"requestId": 2}]:
        assert (
            w._process_message_locked(
                {"method": "serverRequest/resolved", "params": params}
            )
            is None
        )
    assert w.unavailable_approval(1)
    w._process_message_locked(
        {
            "method": "turn/completed",
            "params": {
                "threadId": "worker",
                "turnId": "turn",
                "parentThreadId": "parent",
            },
        }
    )
    assert w.unavailable_approval(1) is None


def test_lineage_transport_failure_is_not_a_missing_thread():
    def fail(*args):
        raise CodexRpcError("disconnected", "gone")

    lineage = ThreadLineage()
    assert lineage.belongs(None, "worker") is False
    with pytest.raises(CodexRpcError, match="gone"):
        wire = Mock(spec=CodexRpcWire)
        wire.recv_json.side_effect = fail
        belongs_on_connection(CodexRpcClient(wire), lineage, "unknown", "worker")


def test_interleaved_requests_and_followup():
    w = reader()
    w._record_request(request())
    occurrence = w.get_pending(1)["occurrence"]
    messages = iter(
        [
            {},
            request(turn="later"),
            {
                "method": "serverRequest/resolved",
                "params": {"threadId": "worker", "requestId": 1},
            },
            {},
            request(),
            {"method": "turn/completed", "params": {"threadId": "worker"}},
        ]
    )
    client = SimpleNamespace(
        wire=SimpleNamespace(recv_json=lambda **kwargs: next(messages)),
        ingest=lambda msg: None,
    )
    emitted = []
    with pytest.raises(CodexRpcError, match="changed before confirmation"):
        w._wait_resolved_locked(client, "worker", ("int", 1), occurrence, emitted)
    assert (
        w._capture_post_approval_locked(client, "worker", float("inf"), emitted) is None
    )
    assert [e["kind"] for e in emitted] == [
        "permission_request",
        "permission_request",
        "stop",
    ]
    assert w._capture_post_approval_locked(client, "worker", 0, emitted) is None


def test_snapshot_and_offer_lifetime():
    w = reader()
    w._record_request(request())
    row = w.list_pending()[0]
    assert w.offer_state("other", row) is None
    assert w.offer_state("worker", row) == "visible"
    with w.pending_snapshot("worker") as rows:
        assert rows is None
    w._subscribed = True
    with w.pending_snapshot("worker") as rows:
        assert rows == [row]
    w._process_message_locked(
        {"method": "serverRequest/resolved", "params": {"requestId": 1}}
    )
    assert w.offer_state("worker", row) == "ended"


def test_reconnect_keeps_a_late_report():
    w = reader()
    heard = []

    def report(ready):
        w.set_reconnect_reporter(heard.append)
        return False

    assert w.begin_reconnect()
    assert not w.begin_reconnect()
    w.set_reconnect_reporter(report)
    assert not w.retry_after_report(False)
    w.finish_reconnect()
    assert w.report_due()
    assert not w.retry_after_report(True)
    assert heard == [True]
    assert not w.report_due()
    w.stop()
    assert w.stopping()
    assert w.stopped_before_retry()


def test_a_report_asked_for_as_the_loop_finishes_is_given(tmp_path):
    adapter = CodexAdapter()
    worker = {
        "endpoint_addr": str(tmp_path / "absent.sock"),
        "vendor_session_id": "worker",
    }
    heard = threading.Event()

    def report(ready):
        # The loop is still running, so this request starts none of its own.
        adapter.retry_permission_watch(worker, lambda ready: heard.set() or False)
        return False

    adapter.retry_permission_watch(worker, report)
    try:
        assert heard.wait(5)
    finally:
        adapter.close_watchers()


def test_runner_identity():
    from denubis_supervision import tmux

    assert TmuxController().run is tmux.default_runner
    assert TmuxController(runner=lambda cmd: "").run is not tmux.default_runner


def test_resume_interleaving_and_idle_subscription():
    w = reader()
    assert w._try_subscribe_locked() == []
    assert w._read_lineage_locked() == []
    events = []

    def resume(method, params):
        assert method == "thread/resume"
        events.extend([request(), {"method": "other"}])
        return {"thread": {"id": "worker"}}

    w._client = SimpleNamespace(wire=SimpleNamespace(), events=events, call=resume)
    assert [e["kind"] for e in w._try_subscribe_locked()] == ["permission_request"]
    assert w.is_subscribed("worker")
    assert w.list_pending()[0]["request_id"] == 1
    w._disconnect_locked()


def test_status_retries_resume_and_propagates_transport_failure():
    w = reader()

    def fail(*args):
        raise CodexRpcError("disconnected", "gone")

    w._resume_at = float("inf")
    status = {"method": "thread/status/changed", "params": {"threadId": "worker"}}
    wire = SimpleNamespace(recv_json=lambda **kwargs: status)
    w._client = SimpleNamespace(
        wire=wire, ingest=lambda msg: None, events=[], call=fail
    )
    with pytest.raises(CodexRpcError, match="gone"):
        w._read_once_locked()
    wire.recv_json = lambda **kwargs: {}
    assert w._read_once_locked() == []


def test_disconnect_replay_history_is_bounded(monkeypatch):
    monkeypatch.setattr("denubis_supervision.adapters.codex_watcher._OFFER_HISTORY", 1)
    w = reader()
    w._record_request(request())
    w._record_request({**request(), "id": 2})
    w._disconnect_locked()
    assert list(w._replaying) == [("int", 2)]


def test_reader_replays_interleaved_lineage_events():
    w = reader()
    events = []

    def read(method, params):
        assert method == "thread/read"
        events.extend([{"method": "other"}, request()])
        return {"thread": {"id": "helper", "parentThreadId": "worker"}}

    w._client = SimpleNamespace(wire=SimpleNamespace(), events=events, call=read)
    w._record_request({**request("helper"), "id": 2})
    assert [e["vendor_request_id"] for e in w._read_lineage_locked()] == ["1", "2"]
    assert w.belongs("helper", "worker")


def test_cycle_and_unrelated_turn_end():
    lineage = ThreadLineage()
    lineage.remember({"id": "a", "parentThreadId": "a"})
    assert lineage.belongs("a", "worker") is False
    w = reader()
    w._record_request(request())
    w._disconnect_locked()
    w._process_message_locked(
        {
            "method": "turn/completed",
            "params": {"threadId": "worker", "turnId": "other"},
        }
    )
    assert ("int", 1) in w._replaying
    w.stop()
    w.start()
    assert not w.is_alive()


def test_reader_barrier_emits_request_and_preserves_replacement():
    w = reader()
    wire = Mock(spec=CodexRpcWire)
    wire.recv_json.side_effect = [request(), {"id": "sup-1", "result": {}}]
    client = CodexRpcClient(wire)
    emitted = []
    w._approval_barrier(client, "worker", emitted)
    assert emitted[0]["vendor_request_id"] == "1"
    wire.send_json.side_effect = OSError("gone")
    with pytest.raises(CodexRpcError, match="not confirmed"):
        w._send_watched_approval(
            client, "worker", ("int", 1), "old", decision="accept", emitted=[]
        )
    assert w.unavailable_approval(1) is None


def test_failed_subscription_retries_until_reporter_releases():
    w = reader()
    wire = Mock(spec=CodexRpcWire)
    wire.recv_json.return_value = {"id": "sup-1", "result": {}}
    w._client = CodexRpcClient(wire)
    assert w.ensure_subscribed()
    w.set_reconnect_reporter(lambda ready: not ready)
    assert w.retry_after_report(False)
    assert w.report_due()
    assert not w.retry_after_report(True)
    assert not w.report_due()


def test_file_approval_visibility():
    w = reader()
    req = request()
    req["method"] = "item/fileChange/requestApproval"
    w._record_request(req)
    assert w.list_pending(view="inspect")[0]["changes"] == []
    human = w.list_pending(view="human")[0]
    assert not human["can_answer"]
    assert human["not_visible"]
    w._record_request(dict(request("unknown"), id=2))
    assert w.list_pending(view="human")[-1]["escalate_to_human"]
