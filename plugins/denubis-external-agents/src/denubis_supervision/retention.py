"""What the supervision record keeps, and for how long."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from denubis_supervision.event_keys import Key
from denubis_supervision.processes import still_running
from denubis_supervision.store_postgres import PostgresStore

if TYPE_CHECKING:
    from collections.abc import Callable

    from denubis_supervision.mail_store import MailStore
    from denubis_supervision.sessions import Sessions
    from denubis_supervision.store import SupervisionStore

_LOG = logging.getLogger(__name__)

EVENTS_KEPT_FOR = timedelta(days=7)
CLOSED_MAIL_KEPT_FOR = timedelta(days=7)
UNUSED_ADDRESS_KEPT_FOR = timedelta(days=30)
# `wait_presence_event` returns these for any session, supervised or not. It is the
# only reader of an unsupervised session's events, and it needs none of their text.
SESSION_WAIT_KINDS = ("stop", "error")


def is_tool_call(producer_key: str, kind: str) -> bool:
    """A Claude hook reports each finished tool call.

    The report can settle a held permission request. Nothing reads it afterwards.
    """
    return kind in {"completion", "error"} and Key.CLAUDE.matches(producer_key)


class RecordCleaner:
    """Clears out the record when the daemon starts and every hour after that.

    It deletes old events and closed mail, and ends the addresses that are out of use.
    Without PostgreSQL there is no mail, and it only deletes events.
    """

    def __init__(self, store: SupervisionStore, sessions: Sessions) -> None:
        self.every = timedelta(hours=1)
        self._store = store
        self._sessions = sessions
        self._mail = store.mail if isinstance(store, PostgresStore) else None
        self._closed = threading.Event()

    def clean(self, now: datetime) -> None:
        """Take each step, whether or not the one before it succeeded."""
        self._attempt(
            "Old supervision events were not deleted",
            lambda: self._store.delete_events_ended_before(now - EVENTS_KEPT_FOR),
        )
        if (mail := self._mail) is None:
            return
        self._attempt(
            "Addresses that have not run for 30 days were not all ended",
            lambda: self._end_unused_addresses(mail, now),
        )
        self._attempt(
            "Closed mail was not deleted",
            lambda: mail.forget_closed(now - CLOSED_MAIL_KEPT_FOR),
        )

    def _end_unused_addresses(self, mail: MailStore, now: datetime) -> None:
        """End the addresses whose conversation has not run for a month.

        A session may be open that long without a hook, so those that run are noted
        first. When that fails, no address ends.
        """
        running = still_running(self._store.list_active_presences())
        mail.note_running({row["address"] for row in running}, now)
        self._sessions.end_addresses(
            lambda: mail.long_unused(now - UNUSED_ADDRESS_KEPT_FOR)
        )

    @staticmethod
    def _attempt(failure: str, step: Callable[[], object]) -> None:
        try:
            step()
        except Exception as exc:
            _LOG.warning("%s: %s", failure, " ".join(str(exc).split()))

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="record-cleaner").start()

    def close(self) -> None:
        self._closed.set()

    def _run(self) -> None:
        while not self._closed.is_set():
            self.clean(datetime.now(UTC))
            self._closed.wait(self.every.total_seconds())
