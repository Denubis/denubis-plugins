"""Persisted producer keys and their wake routes, shared by both stores."""

from __future__ import annotations

import json
from enum import Enum
from typing import TYPE_CHECKING, Any, LiteralString

if TYPE_CHECKING:
    from collections.abc import Mapping


class Route(Enum):
    ACTIVE = "active edge"
    TERMINAL = "active or matching retired edge"
    DIRECT = "matching event without an edge"


class Key(Enum):
    """Each prefix declares its route and whether hooks may supply it."""

    ADAPTER = "adapter:", Route.ACTIVE
    CLAUDE = "claude:", Route.ACTIVE
    CODEX = "codex:", Route.ACTIVE
    AGY = "agy:", Route.ACTIVE
    AGY_CALL = "agy:pre_tool_use:", Route.ACTIVE
    OFFER = "offer:", Route.ACTIVE, True
    LOST_SIGHT = "lost_sight:", Route.ACTIVE, True, True
    HOLD_ENDED = "hold_ended:", Route.ACTIVE, True, True
    RESTART = "daemon_restart:", Route.TERMINAL, True, True
    PANE_GONE = "pane_gone:", Route.TERMINAL, True
    REVIEW = "bound-review:", Route.ACTIVE, True
    REVIEW_START = "bound-review:start:", Route.ACTIVE, True
    REVIEW_END = "bound-review:end:", Route.TERMINAL, True
    REVIEW_CLEANUP = "bound-review:cleanup:", Route.ACTIVE, True
    UNBOUND = "unbound-review:", Route.DIRECT, True

    def __init__(
        self,
        prefix: LiteralString,
        route: Route,
        reserved: bool = False,
        error_wake: bool = False,
    ):
        self.prefix = prefix
        self.route = route
        self.reserved = reserved
        self.error_wake = error_wake

    def build(self, *parts: object) -> str:
        return self.prefix + ":".join(map(str, parts))

    def matches(self, key: str) -> bool:
        return key.startswith(self.prefix)


ERROR_WAKE_KINDS = frozenset(k.prefix[:-1] for k in Key if k.error_wake)
_RESERVED = tuple(k.prefix for k in Key if k.reserved)
_TERMINAL = tuple(k for k in Key if k.route is Route.TERMINAL)
_DIRECT = tuple(k for k in Key if k.route is Route.DIRECT)


def reserved(key: str) -> bool:
    return key.startswith(_RESERVED)


def reminder_source(key: str) -> str:
    return key.removeprefix(Key.HOLD_ENDED.prefix)


def hook_evidence_key(key: str, session: str | None, turn: str, event_id: str) -> str:
    # A turn without individual hook IDs can contain several approvals.
    if key == Key.CODEX.build(session, "permission_request", turn):
        return f"{key}:{event_id}"
    return key


def is_direct(event: Mapping[str, Any]) -> bool:
    return event.get("edge_id") is None and any(
        event["producer_key"] == k.build(event["event_id"]) for k in _DIRECT
    )


def wake_owner(event: Mapping[str, Any], edge: Mapping[str, Any] | None) -> str | None:
    if is_direct(event):
        return event["presence_id"]
    if not edge or event["presence_id"] == edge["supervisor_presence_id"]:
        return None
    if edge["retired_at"] and not any(
        event["producer_key"] == k.build(edge["edge_id"]) for k in _TERMINAL
    ):
        return None
    return edge["supervisor_presence_id"]


def _matches_id(keys: tuple[Key, ...], column: LiteralString) -> LiteralString:
    expressions = ", ".join("'" + k.prefix + "' || " + column + "::text" for k in keys)
    return "e.producer_key = ANY(ARRAY[" + expressions + "])"


PENDING_WAKE_SQL: LiteralString = (
    "FROM {s}.events e "
    "LEFT JOIN {s}.supervision_edges se ON se.edge_id = e.edge_id "
    "WHERE NOT e.wake_suppressed "
    "AND e.delivered_to_supervisor_at IS NULL "
    "AND e.kind = ANY(%s) AND ("
    "(se.supervisor_presence_id = %s AND e.presence_id <> %s AND "
    "(se.retired_at IS NULL OR " + _matches_id(_TERMINAL, "se.edge_id") + ")) OR "
    "(e.edge_id IS NULL AND e.presence_id = %s AND "
    + _matches_id(_DIRECT, "e.event_id")
    + ")) "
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
