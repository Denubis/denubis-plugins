"""Single-action supervisor decisions, approval audits and human answers."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any

from denubis_supervision import schema
from denubis_supervision.adapters.base import Capability, require_adapter
from denubis_supervision.adapters.codex_approvals import parse_vendor_request_id
from denubis_supervision.event_keys import Key
from denubis_supervision.grants import Refusal, check_grant, inactive_reason
from denubis_supervision.pending_requests import extract_target_path
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.store import now_iso

if TYPE_CHECKING:
    from collections.abc import Callable

    from denubis_supervision.adapters.agy_approvals import AgyPendingToolCall
    from denubis_supervision.binding import Binding
    from denubis_supervision.events import Events
    from denubis_supervision.pending_requests import PendingRequests
    from denubis_supervision.sessions import Sessions
    from denubis_supervision.store import SupervisionStore

_LOGGER = logging.getLogger(__name__)


def normalize_audit_request_ids(
    edge_id: str, request_id: str, vendor_request_id: str | None
) -> tuple[str, str | None]:
    """Ensure approval_audit.request_id is a valid UUID while preserving vendor IDs."""
    raw = str(request_id)
    try:
        return str(uuid.UUID(raw)), vendor_request_id
    except ValueError:
        derived = str(uuid.uuid5(uuid.NAMESPACE_OID, f"{edge_id}:{raw}"))
        return derived, (vendor_request_id if vendor_request_id is not None else raw)


@dataclass(frozen=True)
class _RequestIds:
    request_id: str
    vendor_request_id: str | None


@dataclass(kw_only=True, eq=False)
class Approvals:
    store: SupervisionStore
    binding: Binding
    sessions: Sessions
    adapters: Mapping[str, Any]
    events: Events
    pending: PendingRequests
    answer_agy: Callable[[str, str, str], dict[str, Any]]

    def _codex_decision_edge(self, pid: str, vendor_id: int | str) -> str | None:
        worker = self.store.get_presence(pid)
        if not worker:
            return None
        recorded = getattr(self.adapters.get("codex"), "recorded_requests", None)
        pending = recorded(worker) if recorded else []
        req = next((r for r in pending if r["request_id"] == vendor_id), None)
        if req is None:
            if recorded and len(self.store.list_active_edges_for_supervisee(pid)) > 1:
                raise ProtocolError(
                    ErrorCode.MANDATE_VIOLATION,
                    "Cannot verify the owning edge. Reconnect with inspect or tail.",
                )
            req = {"request_id": vendor_id}
        return self.binding.codex_permission_edge(worker, req)

    def _approval_request_edge(
        self, edge: Mapping[str, Any], request_id: str, vendor_request_id: str | None
    ) -> str | None:
        harness = edge["supervisee_harness"]
        if harness == "codex":
            vendor_id = parse_vendor_request_id(
                vendor_request_id if vendor_request_id is not None else request_id
            )
            return self._codex_decision_edge(edge["supervisee_presence_id"], vendor_id)
        if harness == "claude":
            held = (
                self.events.permission_coordinator.get(request_id)
                if self.events.permission_coordinator
                else None
            )
            return held.edge_id if held else None
        coordinator = getattr(self.adapters.get(harness), "approval_coordinator", None)
        if coordinator is None:
            return None
        call = coordinator.get(vendor_request_id or request_id) or coordinator.get(
            request_id
        )
        return call.edge_id if call else None

    def _execute_live_approval(
        self,
        *,
        edge: Mapping[str, Any],
        mandate: Mapping[str, Any],
        ids: _RequestIds,
        decision: str,
        post_approval_message: str | None,
    ) -> str | None:
        if decision not in {"accept", "decline"}:
            return post_approval_message
        adapter = self.adapters.get(str(edge["supervisee_harness"]))
        if adapter is None:
            return post_approval_message
        if Capability.APPROVE not in getattr(adapter, "capabilities", ()):
            raise ProtocolError(
                ErrorCode.UNSUPPORTED_CAPABILITY,
                f"approve unsupported for harness: {edge['supervisee_harness']}",
            )
        presence = self.sessions.require_live_presence(
            str(edge["supervisee_presence_id"])
        )
        res = adapter.approve(
            presence,
            request_id=ids.request_id,
            decision=decision,
            vendor_request_id=ids.vendor_request_id,
            approval_mandate=mandate,
        )
        if not getattr(res, "ok", False):
            raise ProtocolError(
                ErrorCode.REFUSED,
                getattr(res, "message", None) or "adapter refused approval",
            )
        self.events.notify_change()
        if post_approval_message is None:
            payload = getattr(res, "payload", None)
            if isinstance(payload, Mapping) and payload.get("post_approval_message"):
                return str(payload["post_approval_message"])
        return post_approval_message

    def event_decision(self, event: dict[str, Any]) -> str | None:
        req = event["payload_json"]
        rid = req.get("request_id")
        vendor = json.dumps(rid) if Key.OFFER.matches(event["producer_key"]) else None
        edge = event["edge_id"]
        ids = normalize_audit_request_ids(edge, str(rid), vendor)
        since = event["received_at"]
        until = "infinity"
        if vendor:
            offers = self.store.list_events_for_edge(
                edge, limit=None, permission_id=rid
            )
            for offer in offers:  # newest first, stop at this occurrence
                if offer["event_id"] == event["event_id"]:
                    break
                if Key.OFFER.matches(offer["producer_key"]):
                    until = offer["received_at"]
        return self.store.prior_decision(edge, *ids, since, until)

    def _approval_event(
        self, edge: dict[str, Any], event_id: str, mandate_id: str
    ) -> dict[str, Any]:
        event = self.store.get_event(event_id)
        if (
            not event
            or event["edge_id"] != edge["edge_id"]
            or event["presence_id"] != edge["supervisee_presence_id"]
            or event["kind"] != "permission_request"
        ):
            raise ProtocolError(
                ErrorCode.REFUSED, "permission event does not match edge"
            )
        details = self.pending.permission_details(event, edge["edge_id"])
        if decision := self.event_decision(event):
            raise ProtocolError(
                ErrorCode.REFUSED, f"already answered ({decision}), nothing left to do"
            )
        current = details.get("mandate_id")
        if details["reason"] == "outside rails":
            grants = self.store.list_active_approval_mandates_for_edge(edge["edge_id"])
            current = next(
                (g["mandate_id"] for g in grants if not inactive_reason(g)), None
            )
        if current and current != mandate_id:
            raise ProtocolError(
                ErrorCode.REFUSED, f"grant replaced by mandate {current}"
            )
        if not details["can_answer"]:
            reason = details["reason"]
            raise ProtocolError(ErrorCode.REFUSED, reason)
        return details

    def _mark_answered(
        self,
        approved: dict[str, Any],
        answered: str | int,
        event_id: str | None,
        agy_key: str | None,
    ) -> None:
        if approved["supervisee_harness"] == "agy":
            # A replacement can already be open under the same vendor ID.
            event = self.store.get_event_by_producer_key(agy_key) if agy_key else None
            event_id = event["event_id"] if event else None
        elif event_id is None:
            events = self.store.list_events_for_edge(
                approved["edge_id"], limit=1, permission_id=answered
            )
            event_id = next((event["event_id"] for event in events), None)
        if event_id:
            self.store.claim_event_for_supervisor(event_id, now_iso())

    def _remaining_requests(
        self,
        approved: dict[str, Any],
        request_id: str,
        vendor_id: str | None,
        event_id: str | None,
        agy_key: str | None = None,
    ) -> dict[str, Any]:
        """The audit is complete. Never retry an approval to recover this snapshot."""
        answered = (
            parse_vendor_request_id(vendor_id or request_id)
            if approved["supervisee_harness"] == "codex"
            else request_id
        )
        try:
            self._mark_answered(approved, answered, event_id, agy_key)
            edges = self.store.list_active_edges()
        except self.store.read_errors:
            _LOGGER.exception("Cannot settle wake or list edges after approval")
            return {
                "remaining_requests": None,
                "remaining_requests_error": "unavailable",
            }
        remaining = []
        unreadable = []
        for edge in edges:
            if edge["instance_id"] != approved["instance_id"]:
                continue
            worker = None
            try:
                worker = self.store.get_presence(edge["supervisee_presence_id"])
                requests, reason = self.pending.waiting_on_edge(
                    edge,
                    worker,
                    (agy_key or answered)
                    if edge["edge_id"] == approved["edge_id"]
                    else None,
                )
                remaining.extend(requests)
            except self.store.read_errors:
                _LOGGER.exception("Cannot read pending requests on %s", edge["edge_id"])
                reason = "request read failed"
            if reason:
                unreadable.append(
                    {
                        "edge_id": edge["edge_id"],
                        "pane": (worker or {}).get("tmux_pane"),
                        "reason": reason,
                    }
                )
        return {"remaining_requests": remaining, "unreadable_workers": unreadable}

    def _agy_approval_call(
        self, request_id: str, event_id: str | None
    ) -> AgyPendingToolCall | None:
        call = self.adapters["agy"].approval_coordinator.get(request_id)
        if event_id is not None:
            event = self.store.get_event(event_id)
            if (
                not call
                or call.state != "open"
                or call.answered
                or not event
                or call.producer_key != event["producer_key"]
            ):
                raise ProtocolError(ErrorCode.REFUSED, "request no longer waiting")
        return call

    def _require_live_mandate(self, mandate_id: str, edge_id: str) -> dict[str, Any]:
        mandate = self.store.get_approval_mandate(mandate_id)
        if mandate is None or mandate["edge_id"] != edge_id:
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION, "approval mandate does not match edge"
            )
        result = check_grant(mandate, now=datetime.now(UTC))
        if result is Refusal.EXPIRY:
            raise ProtocolError(ErrorCode.INVALID_REQUEST, "expires_at is required")
        if isinstance(result, Refusal):
            messages = {
                Refusal.MISSING: "approval mandate does not match edge",
                Refusal.REVOKED: "approval mandate is revoked",
                Refusal.EXPIRED: "approval mandate has expired",
                Refusal.FAMILY: "same-family approval_mandate is prohibited",
                Refusal.TASK: "approval_mandate requires a non-empty task_statement",
                Refusal.ROOT: "approval_mandate requires a non-empty cwd_root",
                Refusal.OUTSIDE: "requested path is outside approval_mandate cwd_root",
            }
            raise ProtocolError(ErrorCode.MANDATE_VIOLATION, messages[result])
        return mandate

    def record_approval_decision(
        self,
        mandate_id: str,
        edge_id: str,
        *,
        request_id: str | None = None,
        tool_name: str | None = None,
        request_summary: str | None = None,
        event_id: str | None = None,
        decision: str,
        one_line_reason: str,
        vendor_request_id: str | None = None,
        post_approval_message: str | None = None,
    ) -> dict[str, Any]:
        """Record a single-action approval decision (standing grants refused)."""
        edge = self.binding.require_active_edge(edge_id)
        if event_id is not None:
            details = self._approval_event(edge, event_id, mandate_id)
            request_id = details["request_id"]
            vendor_request_id = details.get("vendor_request_id")
            tool_name = details["worker"]["tool_name"]
            request_summary = f"{tool_name} (event {event_id})"
        if request_id is None or tool_name is None or request_summary is None:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, "missing approval request details"
            )
        if decision not in schema.APPROVAL_DECISIONS:
            raise ProtocolError(
                ErrorCode.REFUSED,
                f"invalid or standing-grant approval decision: {decision}",
            )
        if not one_line_reason.strip():
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION, "one_line_reason is required"
            )
        with self.binding.binding_lock(edge["supervisee_presence_id"]):
            mandate = self._require_live_mandate(mandate_id, edge_id)
            agy_call = None
            if edge["supervisee_harness"] == "agy":
                agy_call = self._agy_approval_call(
                    vendor_request_id or request_id, event_id
                )
            owner_edge = self._approval_request_edge(
                edge, request_id, vendor_request_id
            )
            if owner_edge is not None and owner_edge != edge_id:
                raise ProtocolError(
                    ErrorCode.MANDATE_VIOLATION,
                    "approval request belongs to another edge",
                )
            post_approval_message = self._execute_live_approval(
                edge=edge,
                mandate=mandate,
                ids=_RequestIds(request_id, vendor_request_id),
                decision=decision,
                post_approval_message=post_approval_message,
            )
            audit_request_id, audit_vendor_id = normalize_audit_request_ids(
                edge_id, request_id, vendor_request_id
            )
            record = {
                "audit_id": str(uuid.uuid7()),
                "mandate_id": mandate_id,
                "edge_id": edge_id,
                "request_id": audit_request_id,
                "vendor_request_id": audit_vendor_id,
                "tool_name": tool_name,
                "request_summary": request_summary,
                "task_statement": mandate["task_statement"],
                "decision": decision,
                "one_line_reason": one_line_reason.strip(),
                "post_approval_message": post_approval_message,
                "created_at": now_iso(),
            }
            audit = self.store.create_approval_audit(record)
            if agy_call is not None:
                agy_call.answered = True
        result = audit | self._remaining_requests(
            edge,
            request_id,
            vendor_request_id,
            event_id,
            agy_call.producer_key if agy_call else None,
        )
        result["what_next"] = self._approval_next_step(edge, result)
        return result

    def _approval_next_step(
        self, edge: Mapping[str, Any], result: Mapping[str, Any]
    ) -> str:
        """Use the returned snapshot. The decision is already recorded."""
        steps = []
        if result["decision"] == "escalate":
            steps.append("Ask the human to answer in the worker's pane.")
        if result["remaining_requests"] is None:
            steps.append(
                "Use workers to recover the request list. "
                "The decision stands. Do not repeat it."
            )
        if result.get("unreadable_workers"):
            steps.append("Report each unreadable worker's reason and pane if known.")
        if result["remaining_requests"]:
            steps.append(
                "Answer the next request in remaining_requests if covered. "
                "Otherwise tell the human."
            )
        if steps:
            return " ".join(steps)
        try:
            route = self.events.supervisor_wake_delivery(edge)
        except self.store.read_errors:
            _LOGGER.exception("Cannot check wake delivery after approval")
            return (
                "The decision stands. Report that the wake route could not be checked."
            )
        if route == "push":
            return (
                "Nothing else is waiting. End your turn. "
                "The worker's Stop will wake you. "
                "No need to look up the worker."
            )
        return (
            "Nothing else is waiting. No push route. Your Stop collects queued wakes. "
            "Use wait --once for a later wake."
        )

    @staticmethod
    def _tool_readback(row: dict[str, Any]) -> dict[str, Any]:
        args = row.get("rewritten_args")
        if args is None:
            args = row["tool_args"]
        target = (
            args.get("command")
            or args.get("CommandLine")
            or args.get("TargetFile")
            or extract_target_path(args)
            or row.get("target_path")
        )
        return {
            "request_id": row.get("agy_key", row["request_id"]),
            "edge_id": row["edge_id"],
            "tool_name": row["tool_name"],
            "summary": json.dumps(args, sort_keys=True, ensure_ascii=False),
            "command_or_path": target,
            "approver_reason": (row.get("approver_output") or {}).get("reason"),
            "age_seconds": row["age_seconds"],
            "can_answer": row.get("can_answer", True),
        }

    def _human_requests(
        self, presence: dict[str, Any], edge_ids: set[str]
    ) -> list[dict[str, Any]]:
        pid = presence["presence_id"]
        harness = presence["harness"]
        adapter = self.adapters.get(harness)
        if harness == "agy" and (
            calls := getattr(adapter, "approval_coordinator", None)
        ):
            rows = calls.list_open(
                presence_id=pid, escalated_only=True, include_key=True
            )
        elif not edge_ids:
            return []
        elif harness == "claude" and self.events.permission_coordinator is not None:
            rows = [
                row
                for row in self.events.permission_coordinator.list_pending(
                    presence_id=pid
                )
                if not self.pending.has_covering_approval_mandate(
                    row["edge_id"],
                    row.get("target_path") or extract_target_path(row["tool_args"]),
                )
            ]
        elif harness == "codex" and hasattr(adapter, "human_approval_requests"):
            return adapter.human_approval_requests(
                presence,
                mandates_for_edge=self.store.list_active_approval_mandates_for_edge,
                edge_id=next(iter(edge_ids))
                if len(edge_ids) == 1
                else partial(self.binding.codex_permission_edge, presence),
            )
        else:
            return []
        return [
            self._tool_readback(row)
            for row in rows
            if row["edge_id"] in (edge_ids or {None})
        ]

    @staticmethod
    def validate_presence_filter(presence_id: str | None) -> None:
        if presence_id is not None and (
            not isinstance(presence_id, str) or not presence_id.strip()
        ):
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, "presence_id must be a non-blank string"
            )

    def list_human_approvals(self, *, presence_id: str | None = None) -> dict[str, Any]:
        """Project visible requests and derive their digest from the same rows."""
        self.validate_presence_filter(presence_id)
        edges: dict[str, set[str]] = {}
        for edge in self.store.list_active_edges():
            edges.setdefault(edge["supervisee_presence_id"], set()).add(edge["edge_id"])
        pending = []
        for presence in self.store.list_active_presences():
            pid = presence["presence_id"]
            if presence_id is not None and pid != presence_id:
                continue
            for request in self._human_requests(presence, edges.get(pid, set())):
                pending.append(
                    {
                        **request,
                        "harness": presence["harness"],
                        "presence_id": pid,
                        "project": presence["project_realpath"],
                        "pane_id": presence["tmux_pane"],
                    }
                )
        pending.sort(key=lambda row: (row["presence_id"], row["request_id"]))
        stable = [
            {k: v for k, v in row.items() if k != "age_seconds"} for row in pending
        ]
        digest = hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()
        return {"pending": pending, "approval_fingerprint": digest}

    def _answer_claude_hold(
        self,
        presence_id: str,
        edge_ids: set[str],
        request_id: str,
        decision: str,
        reason: str | None,
    ) -> dict[str, Any]:
        holds = self.events.permission_coordinator
        if holds is None:
            raise ProtocolError(ErrorCode.REFUSED, "Claude holds unavailable")
        entry = holds.get(request_id)
        if entry is None or entry.presence_id != presence_id:
            raise ProtocolError(ErrorCode.REFUSED, "unknown or foreign Claude request")
        if entry.state != "pending":
            return {
                "settled": False,
                "status": "already_settled",
                "message": "Claude hold ended",
            }
        if entry.edge_id not in edge_ids:
            raise ProtocolError(ErrorCode.REFUSED, "Claude binding changed")
        resolved = holds.resolve(
            request_id,
            presence_id=presence_id,
            edge_id=entry.edge_id,
            decision="allow" if decision == "accept" else "deny",
            reason=reason,
        )
        if resolved is None:
            return {
                "settled": False,
                "status": "already_settled",
                "message": "Claude hold ended",
            }
        return {"settled": True, "status": "confirmed"}

    def human_answer_approval(
        self,
        *,
        harness: str,
        presence_id: str,
        request_id: str,
        decision: str,
        reason: str | None = None,
    ) -> dict[str, Any]:
        if decision not in ("accept", "decline"):
            raise ProtocolError(
                ErrorCode.REFUSED, "only single-action decisions are allowed"
            )
        presence = self.sessions.require_live_presence(presence_id)
        if presence["harness"] != harness:
            raise ProtocolError(
                ErrorCode.REFUSED, "approval harness does not match presence"
            )
        if harness == "agy":
            return self.answer_agy(presence_id, request_id, decision)
        with self.binding.binding_lock(presence_id):
            edge_ids = self.binding.active_binding_ids(presence_id)
            if harness == "claude":
                return self._answer_claude_hold(
                    presence_id, edge_ids, request_id, decision, reason
                )
            if harness != "codex" or not edge_ids:
                raise ProtocolError(ErrorCode.REFUSED, "expected a bound Codex worker")
            result = require_adapter(self.adapters, "codex").human_answer_approval(
                presence,
                edge_id=edge_ids,
                request_id=request_id,
                decision=decision,
                resolve_edge=partial(self.binding.codex_permission_edge, presence)
                if len(edge_ids) > 1
                else None,
            )
        if not result.ok and result.status != "already_settled":
            raise ProtocolError(
                ErrorCode(result.error_code or ErrorCode.REFUSED),
                result.message or result.status,
            )
        return {
            "settled": result.ok,
            "status": result.status,
            "message": result.message or result.status,
        }
