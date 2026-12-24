"""Delivery to a busy supervisor, including the Stop/idle race."""

from threading import Event

import pytest
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.adapters.claude import HeldPermissionCoordinator
from denubis_supervision.protocol import ErrorCode
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux
from test_supervision_restart import Inbox, bind, panes, register, stop
from test_supervision_store_contract import store

__all__ = ["panes", "store"]


class _CodexSupervisor:
    """Answers like CodexAdapter.send (codex.py:2451-2457) while its turn runs."""

    harness = "codex"

    def __init__(self) -> None:
        self.busy = True
        self.delivered: list[str] = []
        self.calls = 0

    def wake(self, presence, *, pointer):
        self.calls += 1
        if self.busy:
            return AdapterResult(
                ok=False,
                status="refused",
                busy=True,
                error_code=ErrorCode.REFUSED.value,
                message="thread is busy; use steer or wait for Stop",
            )
        self.delivered.append(pointer)
        return AdapterResult(ok=True, status="confirmed")


def test_idle_codex_supervisor_is_pushed_after_an_earlier_busy_refusal():
    adapter = _CodexSupervisor()
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(100, {"%1": ("@1", 201), "%2": ("@1", 202)}),
        adapters={"codex": adapter},
        sync_push_wake=True,
    )
    supervisor = service.register_presence(
        harness="codex",
        project_realpath="/repo",
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%1",
        pid=201,
        endpoint_kind="codex_rpc",
        endpoint_addr="/tmp/supervisor.sock",
        vendor_session_id="thr-supervisor",
    )["presence_id"]
    worker = service.register_presence(
        harness="codex",
        project_realpath="/repo",
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%2",
        pid=202,
        vendor_session_id="thr-worker",
    )["presence_id"]
    instance = service.start_supervisor_instance(supervisor, granted_by="human")
    edge = service.bind_edge(instance["instance_id"], worker, mandate="execute")
    edge_id = edge["edge_id"]

    # 1. The worker stops while the supervisor's own turn is still running.
    service.record_event(
        producer_key="worker-stop-1", presence_id=worker, edge_id=edge_id, kind="stop"
    )
    assert adapter.calls == 1
    # 2. Designed path: the supervisor's Stop hands it the refused wake.
    stop = service.record_event(
        producer_key="supervisor-stop-1", presence_id=supervisor, kind="stop"
    )
    assert "kind=stop" in stop["pending_wake"]
    # 3. The supervisor is now idle. A later worker event must be pushed to it.
    adapter.busy = False
    service.record_event(
        producer_key="worker-permission-2",
        presence_id=worker,
        edge_id=edge_id,
        kind="permission_request",
        payload_json={"tool_name": "shell", "tool_input": {"command": "true"}},
    )
    assert adapter.calls == 2
    assert len(adapter.delivered) == 1


def pair(svc, root, n=1):
    owner = register(
        svc,
        root,
        n,
        "codex",
        endpoint_kind="codex_rpc",
        endpoint_addr="/fake",
        vendor_session_id=f"thread-{n}",
    )
    worker = register(svc, root, n + 1, "claude")
    return owner, worker, bind(svc, owner, worker)


def test_stop_drains_in_order(store, panes, tmp_path):
    svc = SupervisionService(store, tmux=panes, sync_push_wake=True)
    owner, worker, _ = pair(svc, tmp_path)
    rows = [
        svc.record_event(producer_key=k, kind=k, presence_id=worker)
        for k in ("error", "completion")
    ]
    assert stop(svc, owner, 1) == "\n".join(row["wake_pointer"] for row in rows)
    assert stop(svc, owner, 2) is None


def _retry_endpoint(reason, attempts, *, sent, blocked, release, other):
    class Endpoint:
        def wake(self, presence, *, pointer):
            if presence["tmux_pane"] == "%3":
                other.set()
                return AdapterResult(ok=True, status="sent")
            attempts.append(pointer)
            if len(attempts) == 1:
                if reason == "exception":
                    raise RuntimeError("temporary failure")
                return AdapterResult(
                    ok=False,
                    status="refused",
                    busy=reason != "failure",
                    message="opaque",
                )
            if reason in {"race", "independent"}:
                blocked.set()
                assert release.wait(3)
            sent.set()
            return AdapterResult(ok=True, status="sent")

    return Endpoint()


def _pause_retry(svc, owner, monkeypatch, *, reason, delays, retry, tick):
    clock = [0.0]
    ready = svc.events.delivery._receiver(owner).ready
    real_wait = ready.wait
    monkeypatch.setattr("denubis_supervision.delivery.monotonic", lambda: clock[0])

    def wait(seconds):
        if seconds == 30:
            return real_wait(seconds)
        delays.append(seconds)
        retry.set()
        if reason == "shutdown":
            return svc.events.delivery.closed.wait(3)
        assert tick.wait(3)
        clock[0] += seconds

    monkeypatch.setattr(ready, "wait", wait)


@pytest.mark.parametrize(
    "reason",
    [
        "busy",
        "failure",
        "exception",
        "answered",
        "retired",
        "race",
        "independent",
        "shutdown",
    ],
)
def test_retry_without_new_event(reason, panes, tmp_path, monkeypatch):
    retry, tick, sent, blocked, release, other = (Event() for _ in range(6))
    attempts, delays = [], []

    endpoint = _retry_endpoint(
        reason, attempts, sent=sent, blocked=blocked, release=release, other=other
    )
    coord = HeldPermissionCoordinator()
    svc = SupervisionService(
        InMemoryStore(),
        tmux=panes,
        adapters={"codex": endpoint},
        permission_coordinator=coord,
    )
    owner, worker, eid = pair(svc, tmp_path)
    if reason == "answered":
        coord.register_pending("r", presence_id=worker, edge_id=eid, tool_name="Write")
    monkeypatch.setattr(svc.health, "check_environment", lambda: {"failures": []})

    _pause_retry(
        svc, owner, monkeypatch, reason=reason, delays=delays, retry=retry, tick=tick
    )
    try:
        assert stop(svc, owner, 0) is None
        svc.record_event(
            producer_key="first",
            payload_json={"request_id": "r"} if reason == "answered" else {},
            kind="permission_request" if reason == "answered" else "stop",
            presence_id=worker,
        )
        assert retry.wait(0.5), "no autonomous retry scheduled"
        assert bool(svc.doctor()["wake_failures"]) == (
            reason in {"failure", "exception"}
        )
        if reason == "answered":
            assert coord.retire_on_native_answer("running", request_id="r") == ["r"]
        if reason == "retired":
            svc.retire_edge(eid, kill_pane=False)
        assert delays == ([1] if reason in {"failure", "exception"} else [0.5])
        if reason == "shutdown":
            svc.events.delivery.close()
            assert len(attempts) == 1
            assert len(svc.store.pending_wakes(owner)) == 1
            return
        tick.set()
        if reason in {"race", "independent"}:
            assert blocked.wait(1)
            if reason == "race":
                assert stop(svc, owner, 1) is None
            else:
                _, second, _ = pair(svc, tmp_path, 3)
                stop(svc, second, 1)
                assert other.wait(1)
            release.set()
        if reason not in {"answered", "retired"}:
            assert sent.wait(1)
        else:
            svc.events.delivery.drain(owner)
    finally:
        release.set()
        tick.set()
        svc.events.delivery.close()
    assert len(attempts) == (1 if reason in {"answered", "retired"} else 2)
    assert not svc.doctor()["wake_failures"]
    assert stop(svc, owner, 2) is None


def test_each_waiting_event_backs_off_until_recovery(panes, tmp_path, caplog):
    inbox = Inbox(accept=False)
    svc = SupervisionService(
        InMemoryStore(), tmux=panes, adapters={"codex": inbox}, sync_push_wake=True
    )
    owner, worker, _ = pair(svc, tmp_path)
    first, second = [
        svc.record_event(
            producer_key=k, kind=k, presence_id=worker, schedule_wake=False
        )["wake_pointer"]
        for k in ("error", "completion")
    ]
    assert [svc.events.delivery.drain(owner) for _ in range(7)] == [
        1,
        2,
        4,
        8,
        16,
        30,
        30,
    ]
    assert inbox.calls == [(owner, first), (owner, second)] * 7
    assert caplog.text.count("Wake delivery failed") == 1
    inbox.accept = True
    assert svc.events.delivery.drain(owner) is None
    assert inbox.calls[14:] == [(owner, first), (owner, second)]
    assert not svc.events.delivery.failures()


def test_receipt_retry_does_not_repeat_push(panes, tmp_path, monkeypatch):
    inbox = Inbox()
    svc = SupervisionService(
        InMemoryStore(), tmux=panes, adapters={"codex": inbox}, sync_push_wake=True
    )
    owner, worker, _ = pair(svc, tmp_path)
    with monkeypatch.context() as patch:

        def unavailable(*args):
            raise OSError("receipt failed")

        patch.setattr(svc.store, "claim_event_for_supervisor", unavailable)
        stop(svc, worker, 1)
        assert svc.events.delivery.failures()
    assert stop(svc, owner, 2) is None
    assert len(inbox.calls) == 1
    assert not svc.store.pending_wakes(owner)
    assert not svc.events.delivery.failures()


def test_registration_supplies_missing_route(store, panes, tmp_path):
    inbox = Inbox()
    svc = SupervisionService(
        store, tmux=panes, adapters={"codex": inbox}, sync_push_wake=True
    )
    owner = register(svc, tmp_path, 1, "codex", vendor_session_id="t")
    worker = register(svc, tmp_path, 2, "claude")
    bind(svc, owner, worker)
    stop(svc, worker, 1)
    assert not inbox.calls
    assert (
        register(
            svc,
            tmp_path,
            1,
            "codex",
            vendor_session_id="t",
            endpoint_kind="codex_rpc",
            endpoint_addr="/fake",
        )
        == owner
    )
    assert len(inbox.calls) == 1
    assert not store.pending_wakes(owner)


def test_uncertain_start_checks_history_before_repeating(panes, tmp_path):
    calls, items = [], []

    class Endpoint:
        def wake(self, presence, *, pointer):
            calls.append(pointer)
            return AdapterResult(ok=False, status="uncertain", message="reply lost")

        def tail(self, presence):
            return AdapterResult(ok=True, status="ok", payload={"items": items})

    svc = SupervisionService(
        InMemoryStore(), tmux=panes, adapters={"codex": Endpoint()}, sync_push_wake=True
    )
    owner, worker, _ = pair(svc, tmp_path)
    stop(svc, worker, 1)
    assert stop(svc, owner, 1) is None
    [pointer] = calls
    items.append({"type": "agentMessage", "text": pointer})
    assert svc.events.delivery.drain(owner)
    assert svc.events.delivery.failures()
    items.append({"type": "userMessage", "text": pointer})
    assert svc.events.delivery.drain(owner) is None
    assert not svc.store.pending_wakes(owner)
    assert not svc.events.delivery.failures()
    assert calls == [pointer]


def test_stop_keeps_successful_prefix(panes, tmp_path, monkeypatch):
    svc = SupervisionService(InMemoryStore(), tmux=panes, sync_push_wake=True)
    owner, worker, _ = pair(svc, tmp_path)
    for i in range(2):
        stop(svc, worker, i)
    first, second = svc.store.pending_wakes(owner)
    render = svc.events.event_wake

    def fail_second(event, **kwargs):
        if event["event_id"] == second["event_id"]:
            raise RuntimeError("failed render")
        return render(event, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(svc.events, "event_wake", fail_second)
        assert stop(svc, owner, 2) == render(first)
    assert stop(svc, owner, 3) == render(second)


def test_delivery_recovers_when_routing_read_fails_after_insert(
    panes, tmp_path, monkeypatch
):
    sent = Event()

    class Endpoint:
        def wake(self, presence, *, pointer):
            sent.set()
            return AdapterResult(ok=True, status="sent")

    store = InMemoryStore()
    svc = SupervisionService(store, tmux=panes, adapters={"codex": Endpoint()})
    owner, worker, _ = pair(svc, tmp_path)
    lookup = store.get_edge
    failed = Event()

    def lookup_once(edge):
        if store.get_event_by_producer_key("recorded") and not failed.is_set():
            failed.set()
            raise OSError("transient store read")
        return lookup(edge)

    monkeypatch.setattr(store, "get_edge", lookup_once)
    try:
        svc.record_event(producer_key="recorded", presence_id=worker, kind="completion")
        assert failed.is_set()
        assert sent.wait(2)
    finally:
        svc.events.delivery.close()
    assert not store.pending_wakes(owner)


def test_unexpected_failure_is_local_to_one_wake(panes, tmp_path, monkeypatch):
    inbox = Inbox()
    svc = SupervisionService(
        InMemoryStore(), tmux=panes, adapters={"codex": inbox}, sync_push_wake=True
    )
    owner, worker, _ = pair(svc, tmp_path)
    first, second = [
        svc.record_event(
            producer_key=k, kind=k, presence_id=worker, schedule_wake=False
        )
        for k in ("error", "completion")
    ]
    render = svc.events.event_wake

    def fail_first(event, **kwargs):
        if event["event_id"] == first["event_id"]:
            raise RuntimeError("one bad event")
        return render(event, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(svc.events, "event_wake", fail_first)
        assert svc.events.delivery.drain(owner) == 1
        assert inbox.calls == [(owner, second["wake_pointer"])]
    assert svc.events.delivery.drain(owner) is None
    assert inbox.calls[1:] == [(owner, first["wake_pointer"])]


@pytest.mark.parametrize("history", ["empty", "broken"])
def test_lost_reply_replays_after_bounded_checks(history, panes, tmp_path):
    calls, checks = [], []

    class Endpoint:
        def wake(self, presence, *, pointer):
            calls.append(pointer)
            if len(calls) == 1:
                return AdapterResult(ok=False, status="uncertain")
            return AdapterResult(ok=True, status="confirmed")

        def tail(self, presence):
            checks.append(1)
            if history == "broken":
                raise OSError("history offline")
            return AdapterResult(ok=True, status="ok", payload={"items": []})

    svc = SupervisionService(
        InMemoryStore(), tmux=panes, adapters={"codex": Endpoint()}, sync_push_wake=True
    )
    owner, worker, _ = pair(svc, tmp_path)
    svc.record_event(
        producer_key="lost", kind="stop", presence_id=worker, schedule_wake=False
    )
    elapsed = 0
    while elapsed < 12 and (delay := svc.events.delivery.drain(owner)):
        elapsed += delay
    assert len(calls) == 2 and calls[0] == calls[1]
    assert 7 <= elapsed <= 11 and 2 <= len(checks) <= 5
    assert not svc.events.delivery.failures()


@pytest.mark.parametrize("trigger", ["event", "route"])
def test_publication_interrupts_retry_wait(trigger, panes, tmp_path):
    failed, sent = Event(), Event()
    calls = []

    class Endpoint:
        def wake(self, presence, *, pointer):
            calls.append(pointer)
            if len(calls) == 1:
                failed.set()
                return AdapterResult(ok=False, status="refused", message="offline")
            sent.set()
            return AdapterResult(ok=True, status="sent")

    svc = SupervisionService(
        InMemoryStore(), tmux=panes, adapters={"codex": Endpoint()}
    )
    owner, worker, _ = pair(svc, tmp_path)
    try:
        stop(svc, worker, 1)
        assert failed.wait(1)
        if trigger == "event":
            stop(svc, worker, 2)
        else:
            assert (
                register(
                    svc,
                    tmp_path,
                    1,
                    "codex",
                    endpoint_kind="codex_rpc",
                    endpoint_addr="/changed",
                    vendor_session_id="thread-1",
                )
                == owner
            )
        assert sent.wait(0.35)
        assert (calls[1] == calls[0]) == (trigger == "route")
    finally:
        svc.events.delivery.close()


def test_busy_slows_until_supervisor_stop(panes, tmp_path):
    adapter = _CodexSupervisor()
    svc = SupervisionService(
        InMemoryStore(), tmux=panes, adapters={"codex": adapter}, sync_push_wake=True
    )
    owner, worker, _ = pair(svc, tmp_path)
    svc.record_event(
        producer_key="busy", kind="stop", presence_id=worker, schedule_wake=False
    )
    assert [svc.events.delivery.drain(owner) for _ in range(5)] == [0.5, 1, 2, 4, 4]
    svc.record_event(producer_key="adapter:idle", kind="stop", presence_id=owner)
    assert svc.events.delivery.drain(owner) == 0.5


@pytest.mark.parametrize("end", ["worker", "supervisor", "uncertain"])
def test_doctor_only_reports_blocked_wakes(end, panes, tmp_path, monkeypatch):
    class Endpoint:
        def wake(self, presence, *, pointer):
            return AdapterResult(
                ok=False, status="uncertain" if end == "uncertain" else "refused"
            )

    svc = SupervisionService(
        InMemoryStore(), tmux=panes, adapters={"codex": Endpoint()}, sync_push_wake=True
    )
    monkeypatch.setattr(svc.health, "check_environment", lambda: {"failures": []})
    owner, worker, edge = pair(svc, tmp_path)
    stop(svc, worker, 1)
    assert svc.doctor()["wake_failures"]
    if end == "supervisor":
        svc.store.end_review_presence(owner, "2026-12-17T00:00:00+00:00")
    else:
        svc.retire_edge(edge, kill_pane=False)
    assert not svc.doctor()["wake_failures"]


def test_prior_busy_does_not_block_next_ready_item(panes, tmp_path, monkeypatch):
    calls = []

    class Endpoint:
        def wake(self, presence, *, pointer):
            calls.append(pointer)
            return AdapterResult(
                ok=len(calls) > 2, status="refused", busy=len(calls) == 2
            )

    clock = [0.0]
    monkeypatch.setattr("denubis_supervision.delivery.monotonic", lambda: clock[0])
    svc = SupervisionService(
        InMemoryStore(), tmux=panes, adapters={"codex": Endpoint()}
    )
    owner, worker, _ = pair(svc, tmp_path)
    for kind in ("completion", "error"):
        svc.record_event(
            producer_key=kind, kind=kind, presence_id=worker, schedule_wake=False
        )
    assert svc.events.delivery.drain(owner) == 0.5
    clock[0] = 0.5
    assert svc.events.delivery.drain(owner) == 0.5
    assert calls[2:] == [calls[1]]


def test_first_start_replays_retired_edge_notices(store, panes, tmp_path):
    svc = SupervisionService(store, tmux=panes, sync_push_wake=True)
    owner, worker, edge = pair(svc, tmp_path)
    notices = []
    for prefix, kind in (
        ("pane_gone", "crash"),
        ("bound-review:end", "completion"),
        ("daemon_restart", "error"),
    ):
        row = svc.events.record_resolved_event(
            producer_key=f"{prefix}:{edge}",
            kind=kind,
            resolved_presence=worker,
            edge_id=edge,
            payload_json={"links": ["old"]},
            schedule_wake=False,
        )
        notices.append(row["event_id"])
    svc.retire_edge(edge, kill_pane=False)
    inbox = Inbox()
    fresh = SupervisionService(
        store, tmux=panes, adapters={"codex": inbox}, sync_push_wake=True
    )
    fresh.start_daemon_epoch()
    assert len(inbox.calls) == 3
    for (target, pointer), eid in zip(inbox.calls, notices, strict=True):
        assert target == owner and eid in pointer
