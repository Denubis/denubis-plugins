"""Voice bridge messages and transcript cursors for registered sessions."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from weakref import WeakValueDictionary

from denubis_supervision.adapters.base import require_adapter
from denubis_supervision.agy_transcript import read_transcript
from denubis_supervision.protocol import ErrorCode, ProtocolError

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from denubis_supervision.sessions import Sessions
    from denubis_supervision.store import SupervisionStore


@dataclass(kw_only=True, eq=False)
class SessionMessages:
    store: SupervisionStore
    sessions: Sessions
    adapters: Mapping[str, Any]
    brain_root: Path | None
    _send_guard: threading.Lock = field(init=False, default_factory=threading.Lock)
    _send_locks: WeakValueDictionary[str, threading.Lock] = field(
        init=False, default_factory=WeakValueDictionary
    )

    def _agy_conversation(self, presence_id: str) -> tuple[dict[str, Any], str]:
        presence = self.sessions.require_agy_presence(presence_id, None)
        conversation_id = presence.get("vendor_session_id")
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ProtocolError(ErrorCode.REFUSED, "no registered agy conversation")
        return presence, conversation_id

    def send_presence_message(
        self, *, presence_id: str, content: str
    ) -> dict[str, Any]:
        """Capture both cursors before delivery, including when Stop races the CLI."""
        if not isinstance(content, str) or not content.strip() or "\x00" in content:
            raise ProtocolError(ErrorCode.INVALID_REQUEST, "invalid message content")
        with self._send_guard:
            lock = self._send_locks.setdefault(presence_id, threading.Lock())
        with lock:
            presence, conversation_id = self._agy_conversation(presence_id)
            baseline = read_transcript(
                conversation_id, brain_root=self.brain_root, limit=0
            )
            events = self.store.list_events_for_presence(
                presence_id, wake_only=True, limit=1
            )
            result = require_adapter(self.adapters, "agy").send_voice_message(
                presence, content=content
            )
            if not result.ok:
                raise ProtocolError(
                    ErrorCode.SERVICE_UNAVAILABLE, "agy voice delivery unconfirmed"
                )
            return {
                "ok": True,
                "presence_id": presence_id,
                "conversation_id": conversation_id,
                "baseline_step_index": baseline["latest_step_index"],
                "baseline_event_id": events[0]["event_id"] if events else None,
                "delivery_mode": "title_human_voice",
            }

    def read_presence_replies(
        self, *, presence_id: str, after_step_index: int | None = None, limit: int = 10
    ) -> dict[str, Any]:
        """Read replies and pending questions from the registered conversation."""
        _, conversation_id = self._agy_conversation(presence_id)
        # A Stop racing the file read must still wake the next event wait.
        events = self.store.list_events_for_presence(
            presence_id, wake_only=True, limit=1
        )
        transcript = read_transcript(
            conversation_id,
            brain_root=self.brain_root,
            after_step_index=after_step_index,
            limit=limit,
        )
        return {
            "presence_id": presence_id,
            "conversation_id": conversation_id,
            "latest_event_id": events[0]["event_id"] if events else None,
            **transcript,
        }
