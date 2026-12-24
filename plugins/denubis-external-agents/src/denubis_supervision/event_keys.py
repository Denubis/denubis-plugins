"""Persisted producer keys and their wake routes, shared by both stores."""

from __future__ import annotations

import json
from enum import Enum
from typing import TYPE_CHECKING, Any, LiteralString

if TYPE_CHECKING:
    from collections.abc import Mapping


class Key(Enum):
    """Terminal events can wake a supervisor after the matching edge retires."""

    ADAPTER = "adapter:", False
    CLAUDE = "claude:", False
    CODEX = "codex:", False
    AGY = "agy:", False
    AGY_CALL = "agy:pre_tool_use:", False
    OFFER = "offer:", False, True
    LOST_SIGHT = "lost_sight:", False, True, True
    HOLD_ENDED = "hold_ended:", False, True, True
    RESTART = "daemon_restart:", True, True, True
    PANE_GONE = "pane_gone:", True, True
    LINK_ENDED = "link_ended:", True, True, True
    # Reserves the three keys below it too.
    REVIEW = "bound-review:", False, True
    REVIEW_START = "bound-review:start:", False
    REVIEW_END = "bound-review:end:", True
    REVIEW_CLEANUP = "bound-review:cleanup:", False

    def __init__(
        self,
        prefix: LiteralString,
        terminal: bool,
        reserved: bool = False,
        error_wake: bool = False,
    ):
        self.prefix = prefix
        self.terminal = terminal
        self.reserved = reserved
        self.error_wake = error_wake

    def build(self, *parts: object) -> str:
        return self.prefix + ":".join(map(str, parts))

    def matches(self, key: str) -> bool:
        return key.startswith(self.prefix)


ERROR_WAKE_KINDS = frozenset(k.prefix[:-1] for k in Key if k.error_wake)
_RESERVED = tuple(k.prefix for k in Key if k.reserved)
_TERMINAL = tuple(k for k in Key if k.terminal)


def reserved(key: str) -> bool:
    return key.startswith(_RESERVED)


def reminder_source(key: str) -> str:
    return key.removeprefix(Key.HOLD_ENDED.prefix)


def hook_evidence_key(key: str, session: str | None, turn: str, event_id: str) -> str:
    # A turn without individual hook IDs can contain several approvals.
    if key == Key.CODEX.build(session, "permission_request", turn):
        return f"{key}:{event_id}"
    return key


def wake_owner(event: Mapping[str, Any], edge: Mapping[str, Any] | None) -> str | None:
    if not edge or event["presence_id"] == edge["supervisor_presence_id"]:
        return None
    if edge["retired_at"] and not any(
        event["producer_key"] == k.build(edge["edge_id"]) for k in _TERMINAL
    ):
        return None
    return edge["supervisor_presence_id"]


_TERMINAL_KEYS: LiteralString = ", ".join(
    "'" + key.prefix + "' || se.edge_id::text" for key in _TERMINAL
)

PENDING_WAKE_SQL: LiteralString = (
    "FROM {s}.events e "
    "JOIN {s}.supervision_edges se ON se.edge_id = e.edge_id "
    "WHERE NOT e.wake_suppressed "
    "AND e.delivered_to_supervisor_at IS NULL "
    "AND e.kind = ANY(%s) "
    "AND se.supervisor_presence_id = %s AND e.presence_id <> %s "
    "AND (se.retired_at IS NULL OR e.producer_key = ANY(ARRAY["
    + _TERMINAL_KEYS
    + "])) "
)


def pointer_kind(event: Mapping[str, Any]) -> str:
    if event["kind"] == "error":
        prefix, separator, _ = event["producer_key"].partition(":")
        if separator and prefix in ERROR_WAKE_KINDS:
            return prefix
    return str(event["kind"])


def offer_key(worker: Mapping[str, Any], req: Mapping[str, Any], edge: str) -> str:
    identity = [
        worker["presence_id"],
        worker.get("vendor_session_id"),
        req.get("thread_id"),
        req["request_id"],
        req.get("item_id"),
        edge,
    ]
    return Key.OFFER.build(json.dumps(identity, separators=(",", ":")))
