"""Track Antigravity tool calls and publish approvals when their dialogs appear."""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from denubis_supervision.adapters.base import adapter_result_to_dict, require_adapter
from denubis_supervision.pending_requests import extract_target_path
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.tmux import TmuxError

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping

    from denubis_supervision.adapters.agy_approvals import AgyPendingToolCall
    from denubis_supervision.adapters.base import AdapterResult
    from denubis_supervision.binding import Binding
    from denubis_supervision.callers import Callers
    from denubis_supervision.events import Events
    from denubis_supervision.pending_requests import PendingRequests
    from denubis_supervision.sessions import Sessions


_LOGGER = logging.getLogger(__name__)


@dataclass(kw_only=True, eq=False)
class AgyDialogs:
    callers: Callers
    binding: Binding
    sessions: Sessions
    events: Events
    adapters: Mapping[str, Any]
    pending: PendingRequests
    _agy_watch_lock: threading.Lock = field(init=False, default_factory=threading.Lock)
    _agy_watches: dict[str, tuple[AgyPendingToolCall, float, float]] = field(
        init=False, default_factory=dict
    )
    _agy_poller: threading.Thread | None = field(init=False, default=None)

    def _watch_agy_ask_dialog(self, call: AgyPendingToolCall, timeout: float) -> None:
        with self._agy_watch_lock:
            now = time.monotonic()
            self._agy_watches.setdefault(call.producer_key, (call, now + timeout, now))
            if self._agy_poller is None or not self._agy_poller.is_alive():
                self._agy_poller = threading.Thread(
                    target=self._poll_agy_dialogs, daemon=True
                )
                self._agy_poller.start()

    def _poll_agy_dialogs(self) -> None:
        """Retry failed checks once a second, reporting once per watched occurrence."""
        reported: set[str] = set()
        while True:
            with self._agy_watch_lock:
                watches = list(self._agy_watches.values())
            for call, deadline, due in watches:
                now = time.monotonic()
                if now < due:
                    continue
                delay = self._agy_retry_delay(call, now >= deadline, reported)
                with self._agy_watch_lock:
                    if delay is None:
                        reported.discard(call.producer_key)
                        self._agy_watches.pop(call.producer_key, None)
                        if not self._agy_watches:
                            self._agy_poller = None
                            return
                    else:
                        self._agy_watches[call.producer_key] = (
                            call,
                            deadline,
                            now + delay,
                        )
            time.sleep(0.1)

    def _agy_retry_delay(
        self, call: AgyPendingToolCall, expired: bool, reported: set[str]
    ) -> float | None:
        """Isolate each check so a failing call cannot stop its siblings."""
        try:
            if self._poll_agy_call(call, expired):
                return None
        except Exception:
            if call.producer_key not in reported:
                _LOGGER.exception(
                    "Cannot check Antigravity request %s, retrying", call.producer_key
                )
                reported.add(call.producer_key)
            return 1.0
        return 1.0 if expired else 0.1

    def _poll_agy_call(self, call: AgyPendingToolCall, expired: bool) -> bool:
        adapter = self.adapters["agy"]
        coordinator = adapter.approval_coordinator
        if (
            call.state != "open"
            or call.answered
            or coordinator.get(call.tool_call_id) is not call
        ):
            return True
        if (
            self.binding.resolve_active_edge_for_supervisee(call.presence_id)
            != call.edge_id
        ):
            self._clear_stale_agy_call(call)
            return True
        if not expired or not call.forced:
            try:
                if not adapter.is_dialog_open(call.pane_id):
                    return False
            except OSError, TmuxError:
                _LOGGER.debug("Cannot observe Antigravity prompt", exc_info=True)
                return False
        self._publish_agy_call(call)
        return True

    def _publish_agy_call(self, call: AgyPendingToolCall) -> None:
        def publish() -> None:
            call.awaiting_dialog = False
            if call.edge_id is not None:
                self.events.record_resolved_event(
                    producer_key=call.producer_key,
                    resolved_presence=call.presence_id,
                    edge_id=call.edge_id,
                    kind="permission_request",
                    payload_json=call.to_summary(),
                )

        with self.binding.binding_lock(call.presence_id):
            if call.answered:
                return
            if (
                self.binding.resolve_active_edge_for_supervisee(call.presence_id)
                != call.edge_id
            ):
                self._clear_stale_agy_call(call)
                return
            if self.adapters["agy"].approval_coordinator.apply_to_current(
                call, publish
            ):
                self.events.notify_change()

    def _clear_stale_agy_call(self, call: AgyPendingToolCall) -> None:
        coordinator = self.adapters["agy"].approval_coordinator
        if coordinator.apply_to_current(
            call, lambda: coordinator.clear_call(call.tool_call_id)
        ):
            self.events.notify_change()

    def report_agy_pre_tool_use(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        effective_decision: str,
        tool_args: dict[str, Any] | None = None,
        rewritten_args: dict[str, Any] | None = None,
        conversation_id: str | None = None,
        tmux_pane: str | None = None,
        presence_id: str | None = None,
        approver_output: dict[str, Any] | None = None,
        wait_for_dialog: bool = True,
        poll_timeout: float = 3.0,
    ) -> dict[str, Any]:
        """Track identifiable agy approvals and route them to their owner."""
        resolved_presence = self.callers.resolve_presence_id(
            presence_id, vendor_session_id=conversation_id, tmux_pane=tmux_pane
        )
        agy_adapter = self.adapters.get("agy")
        coordinator = getattr(agy_adapter, "approval_coordinator", None)
        if resolved_presence is None or agy_adapter is None or coordinator is None:
            return {"bound": False, "action": "noop"}
        presence = self.sessions.require_agy_presence(resolved_presence, tmux_pane)
        args_map = dict(tool_args or {})
        target_path = extract_target_path(
            rewritten_args if rewritten_args is not None else args_map
        )
        with self.binding.binding_lock(resolved_presence):
            if coordinator.moved_on(resolved_presence, conversation_id, tool_call_id):
                self.events.notify_change()
            edge_id = self.binding.resolve_active_edge_for_supervisee(resolved_presence)
            if edge_id is None and effective_decision != "ask":
                return {"bound": False, "action": "noop"}
            if effective_decision == "deny":
                return {"bound": True, "action": "denied_by_approver"}
            covered = (
                edge_id is not None
                and effective_decision == "ask"
                and self.pending.has_covering_approval_mandate(edge_id, target_path)
            )
            escalated = effective_decision == "ask" and not covered
            call = coordinator.open_call(
                covered=covered,
                awaiting_dialog=(
                    (approver_output or {}).get("decision") != "force_ask"
                    if edge_id is None
                    else None
                ),
                escalated_to_human=escalated,
                tool_call_id=tool_call_id,
                conversation_id=conversation_id,
                presence_id=resolved_presence,
                edge_id=edge_id,
                pane_id=presence["tmux_pane"],
                tool_name=tool_name,
                tool_args=args_map,
                effective_decision=effective_decision,
                rewritten_args=rewritten_args,
                approver_output=approver_output,
                target_path=target_path,
            )
            if escalated and not call.awaiting_dialog:
                self.events.notify_change()
        return self._route_agy_call(
            call,
            covered=covered,
            wait_for_dialog=wait_for_dialog,
            poll_timeout=poll_timeout,
        )

    def _route_agy_call(
        self,
        call: AgyPendingToolCall,
        *,
        covered: bool,
        wait_for_dialog: bool,
        poll_timeout: float,
    ) -> dict[str, Any]:
        edge_id = call.edge_id
        result = {"bound": edge_id is not None, "edge_id": edge_id}
        if call.effective_decision == "allow":
            threading.Thread(
                target=self.adapters["agy"].auto_settle_allowed_call,
                args=(call,),
                kwargs={"poll_timeout": poll_timeout},
                daemon=True,
            ).start()
            return result | {"action": "server_auto_settle"}
        if covered:
            if call.forced and not wait_for_dialog:
                self._publish_agy_call(call)
            else:
                self._watch_agy_ask_dialog(call, poll_timeout)
            return result | {"action": "supervisor_wake"}
        if call.awaiting_dialog:
            self._watch_agy_ask_dialog(call, poll_timeout)
        return result | {"action": "escalate_human"}

    def report_agy_post_tool_use(
        self,
        *,
        tool_call_id: str | None = None,
        conversation_id: str | None = None,
        tmux_pane: str | None = None,
        presence_id: str | None = None,
    ) -> dict[str, Any]:
        """Clear an open agy PreToolUse tool_call_id on PostToolUse."""
        agy_adapter = self.adapters.get("agy")
        coordinator = getattr(agy_adapter, "approval_coordinator", None)
        if coordinator is None:
            return {"cleared": []}
        resolved = self.callers.resolve_presence_id(
            presence_id, vendor_session_id=conversation_id, tmux_pane=tmux_pane
        )
        cleared = coordinator.clear_call(tool_call_id, presence_id=resolved)
        if cleared:
            self.events.notify_change()
        return {"cleared": cleared}

    def list_pending_agy_approvals(self, params: dict[str, Any]) -> dict[str, Any]:
        agy_adapter = self.adapters.get("agy")
        coordinator = getattr(agy_adapter, "approval_coordinator", None)
        if coordinator is None:
            return {"pending": []}
        return {
            "pending": coordinator.list_open(
                edge_id=params.get("edge_id"),
                presence_id=params.get("presence_id"),
                escalated_only=bool(params.get("escalated_only", False)),
                include_unbound=bool(params.get("include_unbound", False)),
            )
        }

    def answer_tool_call(self, params: dict[str, Any]) -> dict[str, Any]:
        agy_adapter = require_adapter(self.adapters, "agy")
        coordinator = getattr(agy_adapter, "approval_coordinator", None)
        tool_call_id = str(params["tool_call_id"])
        call = coordinator.get(tool_call_id) if coordinator is not None else None
        if call is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"no open agy approval: {tool_call_id}"
            )
        if (
            not call.escalated_to_human
            or call.awaiting_dialog
            or params.get("presence_id", call.presence_id) != call.presence_id
            or params.get("edge_id", call.edge_id) != call.edge_id
        ):
            raise ProtocolError(ErrorCode.REFUSED, "agy escalation no longer matches")
        return adapter_result_to_dict(
            self._approve_agy_for_human(call, str(params["decision"]))
        )

    @contextlib.contextmanager
    def _agy_human_input_context(self, call: AgyPendingToolCall) -> Generator[None]:
        with self.binding.binding_lock(call.presence_id):
            if call.edge_id not in (
                self.binding.active_binding_ids(call.presence_id) or {None}
            ):
                raise ProtocolError(ErrorCode.REFUSED, "agy approval binding changed")
            yield

    def _approve_agy_for_human(
        self, call: AgyPendingToolCall, decision: str
    ) -> AdapterResult:
        presence = self.sessions.require_agy_presence(call.presence_id, call.pane_id)
        return require_adapter(self.adapters, "agy").approve(
            presence,
            request_id=call.tool_call_id,
            decision=decision,
            human_override=True,
            expected_call=call,
            input_context=self._agy_human_input_context(call),
            on_approval_change=self.events.notify_change,
        )

    def answer_occurrence(
        self, presence_id: str, request_id: str, decision: str
    ) -> dict[str, Any]:
        coordinator = require_adapter(self.adapters, "agy").approval_coordinator
        occurrence = coordinator.human_occurrence(request_id)
        if occurrence is None:
            raise ProtocolError(ErrorCode.NOT_FOUND, "unknown agy approval occurrence")
        owner, call = occurrence
        if owner != presence_id:
            raise ProtocolError(
                ErrorCode.REFUSED, "agy approval belongs to another presence"
            )
        if call is None or call.state != "open":
            return {
                "settled": False,
                "status": "already_settled",
                "message": "agy approval occurrence was replaced or cleared",
            }
        result = self._approve_agy_for_human(call, decision)
        if result.status == "already_settled":
            return {
                "settled": False,
                "status": result.status,
                "message": result.message,
            }
        if not result.ok:
            raise ProtocolError(
                ErrorCode(result.error_code or ErrorCode.REFUSED.value),
                result.message or "agy approval refused",
            )
        return {
            **result.payload,
            "settled": True,
            "status": result.status,
            "request_id": request_id,
        }
