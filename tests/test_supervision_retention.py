"""An event goes a week after its link or session ended."""

from __future__ import annotations

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from denubis_supervision.daemon import SupervisionDaemon
from denubis_supervision.retention import RecordCleaner
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux
from test_supervision_store_contract import _presence, edge, service, store

if TYPE_CHECKING:
    from pathlib import Path

    from denubis_supervision.service import SupervisionStore

__all__ = ["edge", "service", "store"]


def _days_ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


def _event(
    store: SupervisionStore, presence: str, edge_id: str | None = None, key: str = ""
) -> str:
    event_id = str(uuid.uuid7())
    store.create_event_or_get(
        {
            "event_id": event_id,
            "producer_key": f"{key or 'test:'}{event_id}",
            "presence_id": presence,
            "edge_id": edge_id,
            "kind": "stop",
            "payload_json": {},
            "received_at": _days_ago(30),
            "delivered_to_supervisor_at": None,
        }
    )
    return event_id


def clean(service: SupervisionService) -> None:
    RecordCleaner(service.store, service.sessions).clean(datetime.now(UTC))


@pytest.mark.parametrize(
    ("retired_days_ago", "kept"), [(None, True), (6.9, True), (7.1, False)]
)
def test_a_links_events_go_a_week_after_it_ends(
    store: SupervisionStore,
    service: SupervisionService,
    edge: dict,
    retired_days_ago: float | None,
    kept: bool,
) -> None:
    event = _event(store, edge["supervisee_presence_id"], edge["edge_id"])
    if retired_days_ago:
        store.retire_edge(edge["edge_id"], _days_ago(retired_days_ago), "done")
    clean(service)
    assert (store.get_event(event) is not None) == kept


@pytest.mark.parametrize(
    ("ended_days_ago", "kept"), [(None, True), (6.9, True), (7.1, False)]
)
def test_a_sessions_events_go_a_week_after_it_ends(
    store: SupervisionStore,
    service: SupervisionService,
    ended_days_ago: float | None,
    kept: bool,
) -> None:
    presence = _presence(service, 1)["presence_id"]
    event = _event(store, presence)
    if ended_days_ago:
        store.end_review_presence(presence, _days_ago(ended_days_ago))
    clean(service)
    assert (store.get_event(event) is not None) == kept


def test_review_results_and_the_approval_log_stay(
    store: SupervisionStore, service: SupervisionService, edge: dict
) -> None:
    worker, edge_id = edge["supervisee_presence_id"], edge["edge_id"]
    reviews = [
        _event(store, worker, edge_id, f"bound-review:{part}:")
        for part in ("start", "end", "cleanup")
    ]
    mandate = service.grant_approval_mandate(
        edge_id,
        task_statement="task",
        cwd_root="/tmp",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        granted_by="human",
    )
    request = str(uuid.uuid7())
    service.record_approval_decision(
        mandate["mandate_id"],
        edge_id,
        request_id=request,
        tool_name="Bash",
        request_summary="pytest",
        decision="accept",
        one_line_reason="fits the task",
    )
    store.retire_edge(edge_id, _days_ago(30), "done")
    store.end_review_presence(worker, _days_ago(30))
    clean(service)
    assert all(store.get_event(event) for event in reviews)
    assert (
        store.prior_decision(edge_id, request, None, "-infinity", "infinity")
        == "accept"
    )


@pytest.mark.parametrize(
    ("every", "repeats"),
    [(timedelta(hours=1), False), (timedelta(milliseconds=20), True)],
)
def test_the_daemon_cleans_at_start_and_while_it_runs(
    store: SupervisionStore, tmp_path: Path, every: timedelta, repeats: bool
) -> None:
    service = SupervisionService(store, tmux=FakeTmux(100, {"%1": ("@1", 201)}))
    presence = _presence(service, 1)["presence_id"]
    store.end_review_presence(presence, _days_ago(8))
    daemon = SupervisionDaemon(tmp_path / "hub.sock", service)
    daemon.cleaner.every = every

    def gone(event: str) -> bool:
        deadline = time.monotonic() + 5
        while store.get_event(event) and time.monotonic() < deadline:
            time.sleep(0.01)
        return store.get_event(event) is None

    before = _event(store, presence)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    try:
        assert daemon.wait_until_ready(timeout=5)
        assert gone(before)
        if repeats:
            assert gone(_event(store, presence))
    finally:
        daemon.shutdown()
        thread.join(timeout=5)
    after = _event(store, presence)
    time.sleep(0.1)
    assert store.get_event(after)


def test_a_database_outage_does_not_end_the_cleaning(
    store: SupervisionStore,
    service: SupervisionService,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = threading.Semaphore(0)

    def refuse(_before: datetime) -> int:
        calls.release()
        raise OSError("database\nis away")

    monkeypatch.setattr(store, "delete_events_ended_before", refuse)
    cleaner = RecordCleaner(store, service.sessions)
    cleaner.every = timedelta(milliseconds=1)
    cleaner.start()
    try:
        assert all(calls.acquire(timeout=5) for _ in range(3))
    finally:
        cleaner.close()
    failure = "Old supervision events were not deleted: database is away"
    assert failure in caplog.messages


def test_a_record_in_memory_has_no_mail_to_clean(
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = SupervisionService(InMemoryStore(), tmux=FakeTmux(100, {}))
    clean(service)
    assert caplog.messages == []
