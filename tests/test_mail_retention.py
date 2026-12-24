"""What the hourly clean-up of the record does with mail and with addresses."""

from __future__ import annotations

import errno
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, LiteralString

import pytest
from denubis_supervision import processes, retention, schema
from denubis_supervision.mail_store import MailStore
from denubis_supervision.retention import RecordCleaner
from test_mail_requests import (
    FIRST,
    SECOND,
    THIRD,
    Open,
    Session,
    asker,
    needs_proc,
    open_session,
    other,
    programs,
    record,
    service,
    tmux,
)
from test_supervision_retention import _event

if TYPE_CHECKING:
    from denubis_supervision.processes import Process
    from denubis_supervision.service import SupervisionService
    from test_mail_store import Record

__all__ = ["asker", "open_session", "other", "programs", "record", "service", "tmux"]
pytestmark = [pytest.mark.live, needs_proc]

FOURTH = "m-aaaaaaa5"


@pytest.fixture
def cleaner(service: SupervisionService) -> RecordCleaner:
    return RecordCleaner(service.store, service.sessions)


def seen_days_ago(record: Record, session: Session, days: float) -> None:
    """Set back the last hook of a session."""
    record.rows(
        "UPDATE {s}.participant_presence SET seen_at = now() - %(age)s "
        "WHERE presence_id = %(id)s",
        id=session.presence,
        age=timedelta(days=days),
    )


def ended(record: Record) -> set[str]:
    rows = record.rows(
        "SELECT address FROM {s}.participants WHERE ended_at IS NOT NULL"
    )
    return {row["address"] for row in rows}


def warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """What the clean-up logged. The delivery of mail has lines of its own."""
    return [
        line.getMessage() for line in caplog.records if line.name == retention.__name__
    ]


def close_reason(record: Record, message_id: str, recipient: Session) -> str | None:
    return record.delivery(message_id, recipient.address)["close_reason"]


def test_mail_goes_a_week_after_it_closed_and_never_while_it_is_open(
    record: Record, cleaner: RecordCleaner, asker: Session, other: Session
) -> None:
    for message_id in (FIRST, SECOND, THIRD, FOURTH):
        asker.send(message_id, to=other.address, wants_answer=True)
    record.closed_days_ago(FIRST, 8)
    record.closed_days_ago(SECOND, 6)
    other.get("confirm_mail", message_ids=[FOURTH])
    record.rows("UPDATE {s}.mail_messages SET sent_at = now() - interval '60 days'")
    cleaner.clean(datetime.now(UTC))
    assert record.message_ids() == [SECOND, THIRD, FOURTH]
    assert other.get("read_mail")["to_answer"] == [THIRD, FOURTH]


def test_a_session_left_open_keeps_its_address_and_mail_until_a_month_after_it_quit(
    record: Record, cleaner: RecordCleaner, asker: Session, other: Session
) -> None:
    now = datetime.now(UTC)
    asker.send(to=other.address, wants_answer=True)
    seen_days_ago(record, other, 31)
    cleaner.clean(now)
    assert ended(record) == set()
    assert other.unread() == [FIRST]

    other.quit()
    cleaner.clean(now + timedelta(days=29))
    assert ended(record) == set()
    assert close_reason(record, FIRST, other) is None
    seen_days_ago(record, other, 31)
    cleaner.clean(now)
    assert ended(record) == {other.address}
    assert close_reason(record, FIRST, other) == "ended"


def test_a_session_without_a_conversation_gets_mail_once_it_names_one(
    record: Record,
    service: SupervisionService,
    cleaner: RecordCleaner,
    asker: Session,
    open_session: Open,
) -> None:
    unnamed = open_session(service, "agy")
    unnamed.register(None)
    unnamed.quit()
    seen_days_ago(record, unnamed, 31)
    cleaner.clean(datetime.now(UTC))
    assert ended(record) == {unnamed.address}
    before = unnamed.address
    unnamed.register("its own")
    assert unnamed.address == before
    assert asker.send(to=before)["recipients"] == {before: "later"}


REFUSED: dict[LiteralString, str] = {
    "UPDATE ON {s}.participant_presence": "Addresses that have not run for 30 days",
    "DELETE ON {s}.mail_messages": "Closed mail",
    "DELETE ON {s}.events": "Old supervision events",
}


@pytest.mark.parametrize("right", REFUSED)
def test_a_step_that_fails_keeps_no_other_from_its_work(
    record: Record,
    service: SupervisionService,
    asker: Session,
    other: Session,
    *,
    caplog: pytest.LogCaptureFixture,
    right: LiteralString,
) -> None:
    """The first refuses the note that a session still runs, so none may end."""
    asker.send(FIRST, to=other.address, subject="a secret", body="a secret")
    record.closed_days_ago(FIRST, 8)
    asker.send(SECOND, to=other.address, wants_answer=True)
    other.quit()
    seen_days_ago(record, other, 31)
    record.rows(
        "UPDATE {s}.participant_presence SET ended_at = now() - interval '8 days' "
        "WHERE presence_id = %(id)s",
        id=other.presence,
    )
    event = _event(service.store, other.presence)
    cleaner = RecordCleaner(service.store, service.sessions)
    record.rows(f"REVOKE {right} FROM {schema.ROLE_APP}")

    cleaner.clean(datetime.now(UTC))

    [line] = warnings(caplog)
    assert line.startswith(REFUSED[right])
    assert "permission denied" in line
    assert "\n" not in line
    assert "secret" not in line
    failed = list(REFUSED).index(right)
    assert (ended(record) == set()) == (failed == 0)
    assert (FIRST in record.message_ids()) == (failed == 1)
    assert (service.store.get_event(event) is not None) == (failed == 2)


@pytest.mark.parametrize("command", [False, True])
def test_no_address_ends_while_a_process_cannot_be_read(
    record: Record,
    cleaner: RecordCleaner,
    asker: Session,
    other: Session,
    *,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    command: bool,
) -> None:
    """It may be the program of a session, either in the table or with its command."""
    asker.send(to=other.address)
    seen_days_ago(record, other, 31)
    read = processes.read_process
    below = read(other.command)
    assert below is not None

    def fail(pid: int, *, with_command: bool = False) -> Process | None:
        if (pid, with_command) == (below.parent, command):
            raise OSError(errno.EMFILE, "Too many open files")
        return read(pid, with_command=with_command)

    monkeypatch.setattr(processes, "read_process", fail)
    cleaner.clean(datetime.now(UTC))
    [line] = warnings(caplog)
    assert "Too many open files" in line
    assert ended(record) == set()
    assert close_reason(record, FIRST, other) is None


def test_a_conversation_that_is_resumed_during_the_step_gets_its_address_back(
    record: Record,
    service: SupervisionService,
    cleaner: RecordCleaner,
    open_session: Open,
    asker: Session,
    *,
    other: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asker.send(to=other.address)
    other.quit()
    seen_days_ago(record, other, 31)
    found, go_on = threading.Event(), threading.Event()
    long_unused = MailStore.long_unused

    def held(mail: MailStore, before: datetime) -> list[str]:
        addresses = long_unused(mail, before)
        assert addresses == [other.address]
        found.set()
        assert go_on.wait(30)
        return addresses

    monkeypatch.setattr(MailStore, "long_unused", held)
    resumed = open_session(service, "codex")
    with ThreadPoolExecutor() as pool:
        try:
            cleaning = pool.submit(cleaner.clean, datetime.now(UTC))
            assert found.wait(30), cleaning
            registering = pool.submit(resumed.register, "the other's")
            # Without the lock it registers now, and then loses its address.
            with pytest.raises(TimeoutError):
                registering.result(0.5)
        finally:
            go_on.set()
        cleaning.result(30)
        registering.result(30)
    assert resumed.address == other.address
    assert ended(record) == set()
    assert close_reason(record, FIRST, resumed) == "ended"
    assert resumed.unread() == []


@pytest.mark.parametrize("days_ago", [(20, 10), (-1, -2)], ids=["before", "during"])
@pytest.mark.parametrize("last_has_quit", [False, True])
def test_the_registration_that_was_seen_last_stays_the_one_seen_last(
    record: Record,
    service: SupervisionService,
    cleaner: RecordCleaner,
    open_session: Open,
    *,
    last_has_quit: bool,
    days_ago: tuple[int, int],
) -> None:
    """Both panes have one conversation. The first is still open, or both are.

    A session that registers during the clean-up is seen later than its time.
    """
    first, last = open_session(service, "codex"), open_session(service, "codex")
    for days, session in zip(days_ago, (first, last), strict=True):
        session.register("shared")
        seen_days_ago(record, session, days)
    if last_has_quit:
        last.quit()

    def chosen() -> tuple[list[str], str]:
        [rows] = record.mail().running_at([first.address]).values()
        found = service.store.find_active_presence(vendor_session_id="shared")
        assert found is not None
        return [row["presence_id"] for row in rows], found["presence_id"]

    before = chosen()
    assert before == ([last.presence, first.presence], last.presence)
    now = datetime.now(UTC)
    cleaner.clean(now)
    assert chosen() == before
    cleaner.clean(now + timedelta(days=29))
    assert ended(record) == set()
