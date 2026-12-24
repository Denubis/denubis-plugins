"""Hold Claude permission hooks until an answer, withdrawal or timeout."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from denubis_supervision.delivery import caller_gone
from denubis_supervision.event_keys import Key
from denubis_supervision.pending_requests import extract_target_path

if TYPE_CHECKING:
    from collections.abc import Callable

    from denubis_supervision.binding import Binding
    from denubis_supervision.callers import Callers
    from denubis_supervision.events import Events
    from denubis_supervision.sessions import Sessions


@dataclass(kw_only=True, eq=False)
class PermissionHolds:
    callers: Callers
    binding: Binding
    sessions: Sessions
    events: Events
    get_coordinator: Callable[[], Any]

    def _await_held_permission(
        self,
        entry: Any,
        *,
        request_id: str,
        hold_timeout: float,
    ) -> None:
        """Wait until the request ends, its hook is stopped or the time is over.

        A closing prompt and the end of a turn may be the parent's when a subagent
        asks, so neither ends a request.
        """
        deadline = time.monotonic() + max(0.05, float(hold_timeout))
        coordinator = self.get_coordinator()
        if coordinator is None:
            return
        while not entry.resolved.is_set() and time.monotonic() < deadline:
            if caller_gone.get()():
                coordinator.withdraw(request_id)
                return
            entry.resolved.wait(
                timeout=min(0.05, max(0.0, deadline - time.monotonic()))
            )

    def hold_permission_request(
        self,
        *,
        producer_key: str,
        tool_name: str,
        presence_id: str | None = None,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
        edge_id: str | None = None,
        tool_input: dict[str, Any] | None = None,
        payload_json: dict[str, Any] | None = None,
        hold_timeout: float = 280.0,
    ) -> dict[str, Any]:
        """Hold a bound Claude PermissionRequest until approve or native retirement."""
        resolved_presence = self.callers.resolve_presence_id(
            presence_id, vendor_session_id=vendor_session_id, tmux_pane=tmux_pane
        )
        if resolved_presence is None or self.get_coordinator() is None:
            return {"held": False, "decision": None}
        resolved_edge = edge_id or self.binding.resolve_active_edge_for_supervisee(
            resolved_presence
        )
        if resolved_edge is None:
            return {"held": False, "decision": None}
        request_id = str(uuid.uuid7())
        payload = dict(payload_json or {})
        call = payload.pop("call", None)
        target_path = extract_target_path(tool_input)
        if tool_name == "Bash":
            target_path = (
                extract_target_path({"cwd": payload.get("cwd")}) or target_path
            )
        entry = self.get_coordinator().register_pending(
            request_id,
            presence_id=resolved_presence,
            edge_id=resolved_edge,
            tool_name=tool_name,
            target_path=target_path,
            tool_args=tool_input,
            call=call,
        )
        ev_payload = {
            **payload,
            "request_id": request_id,
            "tool_name": tool_name,
            "tool_input": tool_input or {},
            "target_path": target_path,
        }
        self.events.record_event(
            producer_key=producer_key,
            presence_id=resolved_presence,
            edge_id=resolved_edge,
            kind="permission_request",
            payload_json=ev_payload,
        )
        presence = self.sessions.require_live_presence(resolved_presence)
        self._await_held_permission(
            entry,
            request_id=request_id,
            hold_timeout=hold_timeout,
        )
        if (
            presence["harness"] == "claude"
            and self.get_coordinator().expire(request_id)
            and self.events.reminder_edge_active(resolved_edge)
        ):
            self.events.record_resolved_event(
                producer_key=Key.HOLD_ENDED.build(producer_key),
                kind="error",
                resolved_presence=resolved_presence,
                edge_id=resolved_edge,
                payload_json={"request_id": request_id},
            )
        return {
            "held": True,
            "request_id": request_id,
            "edge_id": resolved_edge,
            "decision": entry.decision if entry.state == "decided" else None,
            "reason": entry.reason,
            "state": entry.state,
        }

    def retire_held_permission(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.get_coordinator() is None:
            return {"retired": []}
        retired = self.get_coordinator().retire_on_native_answer(
            params.get("claude_state", "running"),
            presence_id=params.get("presence_id"),
            request_id=params.get("request_id"),
        )
        return {"retired": retired}
