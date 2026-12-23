"""What the supervision record keeps, and for how long."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from denubis_supervision.service import SupervisionStore

_LOG = logging.getLogger(__name__)

EVENTS_KEPT_FOR = timedelta(days=7)
# `supervision_review_result` still answers from these once the pane has gone.
REVIEW_RESULT_PREFIX = "bound-review:"
# `wait_presence_event` returns these for any session, supervised or not. It is the
# only reader of an unsupervised session's events, and it needs none of their text.
SESSION_WAIT_KINDS = ("stop", "error")


def is_tool_call(producer_key: str, kind: str) -> bool:
    """A Claude hook reports each finished tool call.

    The report can settle a held permission request. Nothing reads it afterwards.
    """
    return kind in {"completion", "error"} and producer_key.startswith("claude:")


class EventPruner:
    """Deletes old events when the daemon starts and every hour after that."""

    def __init__(self, store: SupervisionStore) -> None:
        self.every = timedelta(hours=1)
        self._store = store
        self._closed = threading.Event()

    def prune(self) -> int:
        return self._store.delete_events_ended_before(
            datetime.now(UTC) - EVENTS_KEPT_FOR
        )

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="event-pruner").start()

    def close(self) -> None:
        self._closed.set()

    def _run(self) -> None:
        while not self._closed.is_set():
            try:
                self.prune()
            except self._store.read_errors as exc:
                _LOG.warning("Old supervision events were not deleted: %s", exc)
            self._closed.wait(self.every.total_seconds())
