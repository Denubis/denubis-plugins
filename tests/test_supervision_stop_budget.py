"""A Stop has one short hook response window, including the incoming event."""

import runpy
from pathlib import Path
from time import monotonic

import pytest
from denubis_supervision import delivery
from denubis_supervision.protocol import Request
from denubis_supervision.service import InMemoryStore, SupervisionService
from test_supervision_restart import bind, panes, register, stop

__all__ = ["panes"]


def test_deadline_tracks_all_three_stop_hooks(monkeypatch):
    root = Path(__file__).resolve().parents[1] / "plugins/denubis-external-agents"
    timeouts = (
        runpy.run_path(str(root / "hooks/supervision-claude.py"))["_IO_TIMEOUT"],
        runpy.run_path(str(root / "hooks/supervision-codex.py"))["_IO_TIMEOUT"],
        runpy.run_path(str(root / "scripts/agy_hook.py"))["IO_TIMEOUT"],
    )
    monkeypatch.setattr(delivery, "monotonic", lambda: 0.0)
    assert timeouts == delivery.STOP_HOOK_TIMEOUTS
    assert delivery.stop_deadline() == min(timeouts) * 0.75


@pytest.fixture
def queue(panes, tmp_path):
    svc = SupervisionService(InMemoryStore(), tmux=panes, sync_push_wake=True)
    owner = register(svc, tmp_path, 1, "claude")
    worker = register(svc, tmp_path, 2, "claude")
    bind(svc, owner, worker)
    for n in range(20):
        stop(svc, worker, n)
    return svc, owner


def test_cold_stop_batches_before_claim_and_next_stop_finishes(queue, monkeypatch):
    svc, owner = queue
    pending = svc.store.pending_wakes
    rows = pending(owner)
    start = monotonic()
    elapsed = 0.0
    render = svc.events.event_wake
    still_pending = []

    def cold_scan(pid):
        nonlocal elapsed
        elapsed += 0.05
        return pending(pid)

    def slow_pointer(event, **kwargs):
        nonlocal elapsed
        elapsed += 0.023
        still_pending.append(svc.store.wake_pending(rows[0]["event_id"]))
        return render(event, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(delivery, "monotonic", lambda: start + elapsed)
        patch.setattr(svc.store, "pending_wakes", cold_scan)
        patch.setattr(svc.events, "event_wake", slow_pointer)
        batch = stop(svc, owner, 1)
    assert elapsed < 0.3
    assert still_pending and all(still_pending)
    count = len(batch.splitlines())
    assert 0 < count < len(rows)
    assert pending(owner) == rows[count:]
    remainder = stop(svc, owner, 2)
    assert (batch + "\n" + remainder).splitlines() == [render(row) for row in rows]
    assert not pending(owner)


@pytest.mark.parametrize("delay,expected", [(0.22, 1), (0.41, 0)])
def test_incoming_stop_time_counts_but_oldest_can_still_fit(
    queue, monkeypatch, delay, expected
):
    svc, owner = queue
    rows = svc.store.pending_wakes(owner)
    now = monotonic()
    resolve = svc.callers.resolve_presence_id

    def slow_resolution(*args, **kwargs):
        nonlocal now
        now += delay
        return resolve(*args, **kwargs)

    monkeypatch.setattr(delivery, "monotonic", lambda: now)
    monkeypatch.setattr(svc.callers, "resolve_presence_id", slow_resolution)
    batch = stop(svc, owner, 1)
    assert (batch or "").splitlines() == [
        svc.events.event_wake(r) for r in rows[:expected]
    ]
    assert svc.store.pending_wakes(owner) == rows[expected:]


def test_stop_avoids_slow_sibling_probe(queue, monkeypatch):
    svc, owner = queue
    rows = svc.store.pending_wakes(owner)
    monkeypatch.setattr(
        svc.events.context, "siblings_waiting", lambda edge: pytest.fail("probe")
    )
    assert stop(svc, owner, 1).splitlines() == [
        svc.events.event_wake(r, siblings=False) for r in rows
    ]


def test_render_running_past_deadline_leaves_entire_batch_unclaimed(queue, monkeypatch):
    svc, owner = queue
    rows = svc.store.pending_wakes(owner)
    render = svc.events.event_wake
    now = monotonic()

    def stall_second(event, **kwargs):
        nonlocal now
        if event["event_id"] == rows[1]["event_id"]:
            now += 0.5
        return render(event, **kwargs)

    monkeypatch.setattr(delivery, "monotonic", lambda: now)
    monkeypatch.setattr(svc.events, "event_wake", stall_second)
    assert stop(svc, owner, 1) is None
    assert svc.store.pending_wakes(owner) == rows


def test_hook_budget_starts_before_caller_lookup(queue, monkeypatch):
    svc, owner = queue
    rows = svc.store.pending_wakes(owner)
    now = monotonic()

    def slow_caller(params, caller):
        nonlocal now
        now += 0.41
        return caller

    with monkeypatch.context() as patch:
        patch.setattr(delivery, "monotonic", lambda: now)
        patch.setattr(svc.callers, "_register", slow_caller)
        patch.setattr(svc.store, "pending_wakes", lambda pid: pytest.fail("late scan"))
        reply = svc.handle_request(
            Request(
                method="record_event",
                caller_presence_id=owner,
                params={"kind": "stop", "producer_key": "hook", "presence_id": owner},
            )
        )
    assert reply.ok and "pending_wake" not in reply.result
    assert svc.store.pending_wakes(owner) == rows
