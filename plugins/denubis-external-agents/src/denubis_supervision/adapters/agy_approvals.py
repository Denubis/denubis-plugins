"""Pending Antigravity tool calls and decisions for each occurrence."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from denubis_supervision.event_keys import Key

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping


class InputGuardError(RuntimeError):
    """Raised when pane identity, dialog state, or tmux guard refuses input."""


@dataclass
class AgyPendingToolCall:
    """In-flight PreToolUse call for an agy presence."""

    tool_call_id: str
    presence_id: str
    edge_id: str | None
    pane_id: str
    tool_name: str
    tool_args: dict[str, Any]
    effective_decision: str
    rewritten_args: dict[str, Any] | None = None
    target_path: str | None = None
    approver_output: dict[str, Any] | None = None
    state: str = "open"
    escalated_to_human: bool = False
    conversation_id: str | None = None
    producer_key: str = field(default_factory=lambda: Key.AGY_CALL.build(uuid.uuid7()))
    answered: bool = False
    awaiting_dialog: bool = False
    input_reserved: bool = False
    opened: float = field(default_factory=time.monotonic)
    cleared: threading.Event = field(default_factory=threading.Event)

    @property
    def forced(self) -> bool:
        return (self.approver_output or {}).get("decision") == "force_ask"

    def to_summary(self) -> dict[str, Any]:
        return {
            "request_id": self.tool_call_id,
            "age_seconds": time.monotonic() - self.opened,
            "tool_call_id": self.tool_call_id,
            "presence_id": self.presence_id,
            "edge_id": self.edge_id,
            "pane_id": self.pane_id,
            "tool_name": self.tool_name,
            "tool_args": dict(self.tool_args),
            "effective_decision": self.effective_decision,
            **(
                {"approver_output": self.approver_output}
                if self.approver_output is not None
                else {}
            ),
            "rewritten_args": (
                dict(self.rewritten_args) if self.rewritten_args is not None else None
            ),
            "target_path": self.target_path,
            "state": self.state,
            "escalated_to_human": self.escalated_to_human,
        }


class AgyApprovalCoordinator:
    """Thread-safe tracker for agy PreToolUse calls."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._calls: dict[str, AgyPendingToolCall] = {}
        self._native: dict[str, AgyPendingToolCall] = {}
        self._human_occurrences: dict[str, tuple[str, str]] = {}

    def moved_on(
        self,
        presence_id: str,
        conversation_id: str | None = None,
        next_id: str | None = None,
    ) -> bool:
        """Clear native calls on Stop or a later tool in their conversation."""
        changed = False
        with self._lock:
            for call in list(self._native.values()):
                if call.presence_id != presence_id:
                    continue
                if next_id is not None and (
                    call.conversation_id != conversation_id
                    or call.tool_call_id == next_id
                    # Legacy bound force-asks can coexist when intake omits
                    # their conversation. Only the worker's Stop relates them.
                    or (
                        conversation_id is None
                        and call.edge_id is not None
                        and call.forced
                    )
                ):
                    continue
                self._close_call(call, "cleared")
                changed = True
        return changed

    def open_call(
        self,
        *,
        tool_call_id: str,
        presence_id: str,
        edge_id: str | None,
        pane_id: str,
        tool_name: str,
        tool_args: Mapping[str, Any],
        effective_decision: str,
        conversation_id: str | None = None,
        covered: bool = False,
        awaiting_dialog: bool | None = None,
        escalated_to_human: bool = False,
        rewritten_args: Mapping[str, Any] | None = None,
        target_path: str | None = None,
        approver_output: dict[str, Any] | None = None,
    ) -> AgyPendingToolCall:
        entry = AgyPendingToolCall(
            tool_call_id=tool_call_id,
            presence_id=presence_id,
            edge_id=edge_id,
            pane_id=pane_id,
            tool_name=tool_name,
            tool_args=dict(tool_args),
            conversation_id=conversation_id,
            effective_decision=effective_decision,
            rewritten_args=dict(rewritten_args) if rewritten_args is not None else None,
            target_path=target_path,
            approver_output=approver_output,
        )
        with self._lock:
            previous = self._calls.get(tool_call_id)
            if (
                previous
                and previous.state == "open"
                and not previous.answered
                and previous.presence_id == presence_id
                and previous.edge_id == edge_id
                and previous.conversation_id == conversation_id
                and previous.tool_name == tool_name
                and previous.tool_args == entry.tool_args
                and previous.rewritten_args == entry.rewritten_args
                and previous.effective_decision == effective_decision
                and previous.approver_output == entry.approver_output
            ):
                return previous
            if previous is not None and previous.state == "open":
                self._close_call(previous, "cleared")
            if effective_decision == "ask" and (not entry.forced or escalated_to_human):
                self._native[entry.producer_key] = entry
            entry.awaiting_dialog = (
                covered and not entry.forced
                if awaiting_dialog is None
                else awaiting_dialog
            )
            self._calls[tool_call_id] = entry
            if escalated_to_human:
                self.mark_escalated(tool_call_id)
        return entry

    def get(self, tool_call_id: str) -> AgyPendingToolCall | None:
        with self._lock:
            return self._calls.get(tool_call_id)

    def human_occurrence(
        self, producer_key: str
    ) -> tuple[str, AgyPendingToolCall | None] | None:
        """Resolve an escalated occurrence without redirecting to a reused ID."""
        with self._lock:
            owner = self._human_occurrences.get(producer_key)
            if owner is None:
                return None
            presence_id, tool_call_id = owner
            call = self._calls[tool_call_id]
            return presence_id, call if call.producer_key == producer_key else None

    def clear_call(
        self,
        tool_call_id: str | None = None,
        *,
        presence_id: str | None = None,
    ) -> list[str]:
        cleared_ids: list[str] = []
        with self._lock:
            if tool_call_id is not None:
                entry = self._calls.get(tool_call_id)
                if (
                    entry is not None
                    and entry.state == "open"
                    and (presence_id is None or entry.presence_id == presence_id)
                ):
                    self._close_call(entry, "cleared")
                    cleared_ids.append(entry.tool_call_id)
                return cleared_ids
            for entry in self._calls.values():
                if entry.state != "open":
                    continue
                if presence_id is not None and entry.presence_id != presence_id:
                    continue
                self._close_call(entry, "cleared")
                cleared_ids.append(entry.tool_call_id)
        return cleared_ids

    def _close_call(self, call: AgyPendingToolCall, state: str) -> None:
        self._native.pop(call.producer_key, None)
        call.state = state
        call.cleared.set()

    def apply_to_current(
        self, call: AgyPendingToolCall, operation: Callable[[], None]
    ) -> bool:
        with self._lock:
            if self._calls.get(call.tool_call_id) is not call or call.state != "open":
                return False
            operation()
            return True

    def send_to_current(
        self, call: AgyPendingToolCall, send: Callable[[], None]
    ) -> str:
        """Claim input exactly once, keeping the occurrence current through send."""
        with self._lock:
            if self._calls.get(call.tool_call_id) is not call or call.state != "open":
                return "already_settled"
            if call.input_reserved:
                return "reserved"
            call.input_reserved = True
            try:
                send()
            except InputGuardError:
                call.input_reserved = False
                raise
            return "sent"

    def mark_settled(
        self, tool_call_id: str, expected: AgyPendingToolCall | None = None
    ) -> None:
        with self._lock:
            entry = self._calls.get(tool_call_id)
            if entry is not None and (expected is None or entry is expected):
                self._close_call(entry, "settled")

    def mark_escalated(self, tool_call_id: str) -> bool:
        with self._lock:
            entry = self._calls.get(tool_call_id)
            if entry is None or entry.state != "open":
                return False
            entry.escalated_to_human = True
            self._human_occurrences[entry.producer_key] = (
                entry.presence_id,
                tool_call_id,
            )
            return True

    def list_open(
        self,
        *,
        edge_id: str | None = None,
        presence_id: str | None = None,
        escalated_only: bool = False,
        include_key: bool = False,
        include_unbound: bool = True,
    ) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                entry.to_summary()
                | ({"agy_key": entry.producer_key} if include_key else {})
                | (
                    {"can_answer": not entry.input_reserved}
                    if include_key and escalated_only
                    else {}
                )
                for entry in self._calls.values()
                if entry.state == "open"
                and not entry.awaiting_dialog
                and (include_unbound or entry.edge_id is not None)
                and (edge_id is None or entry.edge_id == edge_id)
                and (presence_id is None or entry.presence_id == presence_id)
                and (not escalated_only or entry.escalated_to_human)
            ]
        return items
