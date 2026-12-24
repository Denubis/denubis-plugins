"""Record events and coordinate waiters and delivery for one supervision store."""

from __future__ import annotations

import contextlib
import logging
import threading
import time
import uuid
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import InitVar, dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any
from weakref import WeakValueDictionary

from denubis_supervision import schema
from denubis_supervision.delivery import WakeDelivery, stop_deadline
from denubis_supervision.event_keys import (
    Key,
    hook_evidence_key,
    is_direct,
    offer_key,
    pointer_kind,
    reminder_source,
    reserved,
    wake_owner,
)
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.retention import SESSION_WAIT_KINDS, is_tool_call
from denubis_supervision.store import WAIT_EVENT_KINDS, now_iso
from denubis_supervision.wake import (
    PERMISSION_KINDS,
    format_wake_pointer,
    grant_fields,
    permission_details,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from denubis_supervision.binding import Binding
    from denubis_supervision.callers import Callers
    from denubis_supervision.sessions import Sessions
    from denubis_supervision.store import SupervisionStore

type Row = dict[str, Any]
_LOGGER = logging.getLogger(__name__)
hook_deadline: ContextVar[float | None] = ContextVar("hook_deadline", default=None)


def _can_receive_wakes(producer_key: str, payload: Mapping[str, Any]) -> bool:
    reason = payload.get("stop_reason")
    return not (
        Key.ADAPTER.matches(producer_key)
        or payload.get("compact_in_progress")
        or payload.get("compacting")
        or (isinstance(reason, str) and "compact" in reason.casefold())
    )


def _not_stored(presence_id: str, kind: str) -> dict[str, Any]:
    return {"presence_id": presence_id, "kind": kind, "stored": False}


@dataclass(kw_only=True, eq=False)
class EventContext:
    """Dependencies shared with sessions and binding, which both publish events."""

    adapters: dict[str, Any]
    get_coordinator: Callable[[], Any]
    approvals: Callable[[str | None], Row]
    audit_ids: Callable[[str, str, str | None], tuple[str, str | None]]
    request_answer: Callable[[Row, list[Row], str], Row]
    sessions: Sessions
    callers: Callers
    binding: Binding
    event_decision: Callable[[Row], str | None]
    siblings_waiting: Callable[[str], int]
    with_request_evidence: Callable[[Row, Row, list[Row]], list[Row]]
    validate_presence_filter: Callable[[str | None], None]


@dataclass(kw_only=True, eq=False)
class Events:
    """One change counter shared by presence, permission and edge waits."""

    store: SupervisionStore
    sync_push_wake: InitVar[bool]
    context: EventContext = field(init=False)
    delivery: WakeDelivery = field(init=False)
    condition: threading.Condition = field(
        init=False, default_factory=threading.Condition
    )
    _change_count: int = field(init=False, default=0)
    _permission_guard: threading.Lock = field(
        init=False, default_factory=threading.Lock
    )
    _permission_locks: WeakValueDictionary[str, threading.Lock] = field(
        init=False, default_factory=WeakValueDictionary
    )
    outages: dict[str, str] = field(init=False, default_factory=dict)
    unwatched_outages: set[str] = field(init=False, default_factory=set)

    def __post_init__(self, sync_push_wake: bool) -> None:
        self.delivery = WakeDelivery(self, sync_push_wake)

    @property
    def adapters(self) -> dict[str, Any]:
        return self.context.adapters

    @property
    def permission_coordinator(self) -> Any:
        return self.context.get_coordinator()

    def connect(self, context: EventContext) -> None:
        self.context = context
        for adapter in (*self.adapters.values(), self.permission_coordinator):
            on_change = getattr(adapter, "set_approval_change_callback", None)
            if callable(on_change):
                on_change(self.notify_change)
            setter = getattr(adapter, "set_event_callback", None)
            if callable(setter):
                setter(self.on_adapter_event)

    def _find_presence_for_adapter_event(
        self, event: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        thread_id = event.get("thread_id")
        if isinstance(thread_id, str) and thread_id:
            found = self.store.find_active_presence(vendor_session_id=thread_id)
            if found is not None:
                return found
        socket_path = event.get("socket_path")
        if isinstance(socket_path, str) and socket_path:
            for presence in self.store.list_active_presences():
                if presence.get("endpoint_addr") == socket_path:
                    return presence
        return None

    def has_push_wake_endpoint(self, presence: Mapping[str, Any] | None) -> bool:
        if presence is None or presence.get("ended_at") is not None:
            return False
        presence_id = str(presence.get("presence_id") or "")
        if not str(presence.get("endpoint_addr") or "").strip():
            return False
        harness = str(presence.get("harness") or "")
        adapter = self.adapters.get(harness)
        if adapter is None or not callable(getattr(adapter, "wake", None)):
            return False
        if harness == "agy":
            secrets = getattr(adapter, "secret_store", None)
            if secrets is not None and not secrets.get(
                presence_id, "antigravity_csrf_token"
            ):
                return False
        return True

    def supervisor_wake_delivery(self, edge: Mapping[str, Any]) -> str:
        sup = self.store.get_presence(str(edge["supervisor_presence_id"]))
        return "push" if self.has_push_wake_endpoint(sup) else "manual_wait_required"

    def reminder_edge_active(self, edge_id: str) -> bool:
        edge = self.store.get_edge(edge_id)
        return edge is not None and edge["retired_at"] is None

    def wake_relevant(self, owner: str, event: dict[str, Any]) -> bool | None:
        eid = event["event_id"]
        edge = self.store.get_edge(event["edge_id"]) if event.get("edge_id") else None
        if wake_owner(event, edge) != owner or not self.store.wake_pending(eid):
            return False
        if pointer_kind(event) not in PERMISSION_KINDS:
            return True
        waiting = self.request_waiting(event)
        if waiting is False:
            self.store.claim_event_for_supervisor(eid, now_iso())
        return waiting

    def offer_state(self, event: dict[str, Any]) -> str | None:
        worker = self.store.get_presence(event["presence_id"])
        if (
            not worker
            or offer_key(worker, event["payload_json"], event["edge_id"])
            != event["producer_key"]
        ):
            return None
        adapter = self.adapters["codex"]
        if check := getattr(adapter, "offer_state", None):
            return check(worker, event["payload_json"])
        with adapter.pending_snapshot(worker) as pending:
            if pending is None:
                return None
            for req in pending:
                if offer_key(worker, req, event["edge_id"]) == event["producer_key"]:
                    return "visible"
            return None

    def request_waiting(self, event: dict[str, Any]) -> bool | None:
        rid = event["payload_json"].get("request_id")
        if rid is None:
            return True
        key = event["producer_key"]
        if Key.OFFER.matches(key):
            state = self.offer_state(event)
            return None if state is None else state != "ended"
        if Key.AGY_CALL.matches(key):
            call = self.adapters["agy"].approval_coordinator.get(rid)
            if call is None or call.producer_key != key:
                return None
            return call.state == "open" and not call.answered
        if self.permission_coordinator:
            held = self.permission_coordinator.get(rid)
            if held:
                expected = (
                    "expired" if pointer_kind(event) == "hold_ended" else "pending"
                )
                return held.state == expected
        return not self.context.event_decision(event)

    def schedule_push_wake(self, stored: Mapping[str, Any]) -> None:
        if stored.get("deduplicated") or not stored.get("stored", True):
            return
        try:
            if not self.store.wake_pending(stored["event_id"]):
                return
            edge = (
                self.store.get_edge(stored["edge_id"])
                if stored.get("edge_id")
                else None
            )
            owner = wake_owner(stored, edge)
            if owner and self.has_push_wake_endpoint(self.store.get_presence(owner)):
                self.delivery.notify(owner)
        except self.store.read_errors:
            # Publication committed. Recover routing from the table after an outage.
            self.delivery.notify(None)

    def resume_wakes(self, owner: str) -> None:
        if self.has_push_wake_endpoint(
            self.store.get_presence(owner)
        ) and self.store.pending_wakes(owner):
            self.delivery.notify(owner, route_changed=True)

    def _is_helper_thread(
        self, presence: Mapping[str, Any], event: Mapping[str, Any]
    ) -> bool:
        adapter = self.adapters.get(str(presence["harness"]))
        check = getattr(adapter, "is_helper_thread", None)
        return bool(check and check(presence, event.get("thread_id")))

    def on_adapter_event(self, event: dict[str, Any]) -> None:
        """Record an asynchronous adapter event and best-effort wake the supervisor."""
        kind = str(event.get("kind") or "")
        if kind not in schema.EVENT_KINDS:
            return
        presence = self._find_presence_for_adapter_event(event)
        if presence is None:
            return
        presence_id = str(presence["presence_id"])
        if kind == "permission_request" and presence["harness"] == "codex":
            self.offer_pending(presence)
            return
        vendor_req = event.get("vendor_request_id")
        vendor_turn = event.get("vendor_turn_id")
        unique = (
            vendor_req if vendor_req is not None else (vendor_turn or str(uuid.uuid7()))
        )
        producer_key = Key.ADAPTER.build(presence_id, kind, unique)
        raw_payload = event.get("payload")
        payload = dict(raw_payload) if isinstance(raw_payload, Mapping) else {}
        try:
            if kind == "stop" and self._is_helper_thread(presence, event):
                # A proven helper's turn ending is history, not the worker stopping.
                self.record_resolved_event(
                    producer_key=producer_key,
                    kind=kind,
                    resolved_presence=presence_id,
                    vendor_turn_id=str(vendor_turn) if vendor_turn else None,
                    payload_json=dict(payload, lineage="helper"),
                    silent=True,
                )
                return
            stored = self.record_event(
                producer_key=producer_key,
                presence_id=presence_id,
                kind=kind,
                vendor_turn_id=str(vendor_turn) if vendor_turn is not None else None,
                payload_json=payload,
                schedule_wake=False,
            )
        except Exception:
            return
        self.schedule_push_wake(stored)

    def _report_presence(
        self,
        producer_key: str,
        kind: str,
        presence_id: str | None,
        vendor_session_id: str | None,
        tmux_pane: str | None,
    ) -> str:
        if reserved(producer_key):
            raise ProtocolError(ErrorCode.REFUSED, "reserved review event producer key")
        if kind not in schema.EVENT_KINDS:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid event kind: {kind}"
            )
        resolved_presence = self.context.callers.resolve_presence_id(
            presence_id, vendor_session_id, tmux_pane
        )
        if resolved_presence is None:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST,
                "presence_id could not be resolved from hook payload",
            )
        return resolved_presence

    def _permission_lock(self, pid: str) -> threading.Lock:
        with self._permission_guard:
            return self._permission_locks.setdefault(pid, threading.Lock())

    def offer_pending(self, worker: dict[str, Any]) -> None:
        pid = worker["presence_id"]
        snapshot = getattr(self.adapters.get("codex"), "pending_snapshot", None)
        if not snapshot:
            return
        offers = []
        with self._permission_lock(pid), snapshot(worker) as pending:
            for req in pending or ():
                edge = self.context.binding.codex_permission_edge(worker, req)
                if not edge:
                    continue
                stored = self.record_resolved_event(
                    producer_key=offer_key(worker, req, edge),
                    kind="permission_request",
                    resolved_presence=pid,
                    edge_id=edge,
                    payload_json=req,
                    vendor_turn_id=req.get("turn_id"),
                    schedule_wake=False,
                )
                if not stored["deduplicated"]:
                    offers.append(stored)
        for offer in offers:
            self.schedule_push_wake(offer)

    def watch_result(self, worker: dict[str, Any], ready: bool) -> bool:
        """Record one reconnect attempt; return whether to keep watching.

        An outage seen while the worker has no active edge is not watched
        until a binding resumes it, so nothing polls the store meanwhile.
        """
        pid = worker["presence_id"]
        with self._permission_lock(pid):
            if ready:
                self.outages.pop(pid, None)
                self.unwatched_outages.discard(pid)
                return False
            if pid in self.outages:
                return True
            edge = self.context.binding.resolve_active_edge_for_supervisee(pid)
            if not edge:
                self.unwatched_outages.add(pid)
                return False
            self.unwatched_outages.discard(pid)
            key = Key.LOST_SIGHT.build(pid, uuid.uuid7())
            warning = self.record_resolved_event(
                producer_key=key,
                kind="error",
                resolved_presence=pid,
                edge_id=edge,
                payload_json={"lost_sight": True},
                schedule_wake=False,
            )
            self.outages[pid] = key
        self.schedule_push_wake(warning)
        return True

    def _record_hook_evidence(self, record: dict[str, Any]) -> None:
        worker = self.store.get_presence(record["presence_id"])
        if not worker or worker["harness"] != "codex":
            return
        key = record["producer_key"]
        turn = record["vendor_turn_id"]
        session = worker.get("vendor_session_id")
        if turn:
            record["producer_key"] = hook_evidence_key(
                key, session, turn, record["event_id"]
            )
        if worker["endpoint_kind"] == "codex_rpc" and worker.get("endpoint_addr"):
            record["wake_suppressed"] = True
            retry = getattr(self.adapters.get("codex"), "retry_permission_watch", None)
            if retry:
                retry(worker, lambda ready: self.watch_result(worker, ready))

    def _deliver_stop_wakes(
        self,
        stored: Row,
        resolved_presence: str,
        producer_key: str,
        payload_json: Row | None,
        deadline: float,
    ) -> None:
        if _can_receive_wakes(producer_key, payload_json or {}):
            pending = self.delivery.collect(resolved_presence, deadline=deadline)
            if pending:
                stored["pending_wake"] = pending
        self.delivery.stopped(resolved_presence)

    def record_event(
        self,
        *,
        producer_key: str,
        kind: str,
        presence_id: str | None = None,
        edge_id: str | None = None,
        vendor_turn_id: str | None = None,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
        payload_json: dict[str, Any] | None = None,
        schedule_wake: bool = True,
    ) -> dict[str, Any]:
        """Record a deduplicated event and return its wake message.

        A Claude tool call ends its own held request and is not stored. Nor is an
        unsupervised session's event that no wait can return.
        """
        deadline = hook_deadline.get() or stop_deadline()
        resolved_presence = self._report_presence(
            producer_key, kind, presence_id, vendor_session_id, tmux_pane
        )
        if is_tool_call(producer_key, kind):
            self._end_finished_call(resolved_presence, (payload_json or {}).get("call"))
            return _not_stored(resolved_presence, kind)
        continuing = False
        if kind == "stop" and Key.AGY.matches(producer_key):
            self._clear_agy_on_stop(resolved_presence)
            continuing = bool((payload_json or {}).get("continuationActive"))
        stored = self.record_resolved_event(
            producer_key=producer_key,
            kind=kind,
            resolved_presence=resolved_presence,
            edge_id=edge_id,
            vendor_turn_id=vendor_turn_id,
            payload_json=payload_json,
            schedule_wake=schedule_wake,
            silent=continuing,
        )

        if stored.get("edge_id") is not None:
            stored["wake_pointer"] = self.event_wake(stored, siblings=False)
        if kind != "stop" or continuing:
            return stored
        self._deliver_stop_wakes(
            stored, resolved_presence, producer_key, payload_json, deadline
        )
        return stored

    def record_resolved_event(
        self,
        *,
        producer_key: str,
        kind: str,
        resolved_presence: str,
        edge_id: str | None = None,
        vendor_turn_id: str | None = None,
        payload_json: dict[str, Any] | None = None,
        schedule_wake: bool = True,
        silent: bool = False,
    ) -> dict[str, Any]:
        """Store an event; a `silent` one is history only and never wakes."""
        resolved_edge_in = edge_id
        if resolved_edge_in is None:
            resolved_edge_in = self.context.binding.resolve_active_edge_for_supervisee(
                resolved_presence
            )
        event_id = str(uuid.uuid7())
        record = {
            "event_id": event_id,
            "producer_key": producer_key,
            "presence_id": resolved_presence,
            "edge_id": resolved_edge_in,
            "kind": kind,
            "vendor_turn_id": vendor_turn_id,
            "payload_json": dict(payload_json or {}),
            "received_at": now_iso(),
            "delivered_to_supervisor_at": None,
        }
        if kind == "permission_request" and Key.CODEX.matches(producer_key):
            self._record_hook_evidence(record)
            if record.get("wake_suppressed"):
                schedule_wake = False
        if resolved_edge_in is None:
            return self._record_unsupervised_event(record, silent=silent)
        stored, created, silent = self._store_supervised_event(
            record, resolved_edge_in, silent=silent
        )
        stored["deduplicated"] = not created
        if silent:
            return stored
        resolved_edge = stored.get("edge_id")
        self._post_record_event_side_effects(
            stored,
            kind=kind,
            resolved_edge=str(resolved_edge) if resolved_edge is not None else None,
            created=created,
            schedule_wake=schedule_wake,
        )
        return stored

    def _store_supervised_event(
        self, record: Row, resolved_edge_in: str, *, silent: bool
    ) -> tuple[Row, bool, bool]:
        """Check for an earlier answer and publish under the same binding lock."""
        resolved_presence = record["presence_id"]
        kind, producer_key = record["kind"], record["producer_key"]
        # Claude registers before publication. Serialise the audit
        # check and insert with answers from another approval's remaining list.
        # Codex offers instead hold the pending snapshot lock and reuse IDs.
        early = kind == "permission_request" and Key.CLAUDE.matches(producer_key)
        with (
            self.context.binding.binding_lock(resolved_presence)
            if early
            else contextlib.nullcontext()
        ):
            if (
                early
                and resolved_edge_in
                and (rid := record["payload_json"].get("request_id")) is not None
            ):
                ids = self.context.audit_ids(resolved_edge_in, str(rid), None)
                silent = silent or bool(
                    self.store.prior_decision(
                        resolved_edge_in, *ids, "-infinity", "infinity"
                    )
                )
            if silent:
                record["wake_suppressed"] = True
            stored, created = self.store.create_event_or_get(record)
        return stored, created, silent

    def _record_unsupervised_event(
        self, record: dict[str, Any], *, silent: bool
    ) -> dict[str, Any]:
        """Store only what `wait_presence_event` returns, without its text."""
        kind, presence_id = record["kind"], record["presence_id"]
        if silent:
            return _not_stored(presence_id, kind)
        if kind not in SESSION_WAIT_KINDS:
            self.notify_change()
            return _not_stored(presence_id, kind)
        stored, created = self.store.create_event_or_get(record | {"payload_json": {}})
        stored["deduplicated"] = not created
        self._post_record_event_side_effects(
            stored,
            kind=kind,
            resolved_edge=None,
            created=created,
        )
        return stored

    def event_wake(self, event: Mapping[str, Any], *, siblings: bool = True) -> str:
        if is_direct(event):
            return format_wake_pointer(
                event_id=event["event_id"],
                edge_id=event["payload_json"]["edge_id"],
                kind=event["kind"],
            )
        edge_id = str(event["edge_id"])
        kind = pointer_kind(event)
        render = partial(
            format_wake_pointer,
            event_id=str(event["event_id"]),
            edge_id=edge_id,
            kind=kind,
            turn_id=event.get("vendor_turn_id"),
            siblings_waiting=self.context.siblings_waiting(edge_id) if siblings else 0,
        )
        if kind == "daemon_restart":
            links = " | ".join(event["payload_json"]["links"])
            return f"{render()} Daemon restarted. Links ended: {links}"
        if kind in PERMISSION_KINDS:
            try:
                return render(request=self.permission_details(event, edge_id))
            except Exception:
                _LOGGER.exception(
                    "Permission details unavailable for %s", event["event_id"]
                )
        return render()

    def _cached_offer(
        self, worker: dict[str, Any], edge_id: str, producer_key: str
    ) -> dict[str, Any] | None:
        """Use only watcher memory, matching the same typed identity as publication."""
        recorded = getattr(self.adapters.get("codex"), "recorded_requests", None)
        if recorded:
            for req in recorded(worker):
                if offer_key(worker, req, edge_id) == producer_key:
                    return req
        return None

    def _claude_hold_status(
        self, request_id: str, pane: str, *, reminder: bool
    ) -> dict[str, Any]:
        # The original wake may still be queued when its hold ends.
        coordinator = self.permission_coordinator
        held = coordinator.get(request_id) if coordinator else None
        if reminder or (held and held.state == "expired"):
            return {
                "can_answer": False,
                "reason": (
                    "Claude hold ended. Request no longer waiting for remote approval. "
                    "Ask the human to answer in the pane."
                ),
                "pane": pane,
            }
        if not held or held.state != "pending":
            return {
                "can_answer": False,
                "reason": "request no longer waiting: no pending Claude hold",
            }
        return {}

    def _reminder_request(self, event: Mapping[str, Any]) -> dict[str, Any]:
        """The original event owns the tool input, including large edits."""
        key = reminder_source(event["producer_key"])
        source = self.store.get_event_by_producer_key(key)
        reference = event["payload_json"]
        if (
            source
            and source["payload_json"].get("request_id") == reference["request_id"]
        ):
            return source["payload_json"]
        return reference

    def permission_details(
        self, event: Mapping[str, Any], edge_id: str
    ) -> dict[str, Any]:
        reminder = pointer_kind(event) == "hold_ended"
        req = self._reminder_request(event) if reminder else event["payload_json"]
        worker = self.store.get_presence(event["presence_id"])
        if not worker or req.get("request_id") is None:
            return permission_details(
                req, {"can_answer": False, "reason": "no pending request id"}
            )
        harness = worker["harness"]
        if harness == "codex":
            if not Key.OFFER.matches(event["producer_key"]):
                return permission_details(
                    req, {"can_answer": False, "reason": "hook evidence only"}
                )
            current = self._cached_offer(worker, edge_id, event["producer_key"])
            [req] = self.context.with_request_evidence(
                {"edge_id": edge_id}, worker, [current or req]
            )
            if current is None:
                return permission_details(
                    req, {"can_answer": False, "reason": "request no longer waiting"}
                )
        grants = self.store.list_active_approval_mandates_for_edge(
            edge_id, include_revoked=True
        )
        return self.pending_permission(req, worker, grants, reminder=reminder)

    def pending_permission(
        self,
        req: dict[str, Any],
        worker: dict[str, Any],
        grants: list[dict[str, Any]],
        *,
        reminder: bool = False,
    ) -> dict[str, Any]:
        harness = worker["harness"]
        answer = self.context.request_answer(req, grants, harness)
        if answer["can_answer"]:
            grant = next(g for g in grants if g["mandate_id"] == answer["mandate_id"])
            answer.update(grant_fields(grant))
        if harness == "claude":
            answer.update(
                self._claude_hold_status(
                    req["request_id"], worker["tmux_pane"], reminder=reminder
                )
            )
        return permission_details(req, answer)

    def _post_record_event_side_effects(
        self,
        stored: dict[str, Any],
        *,
        kind: str,
        resolved_edge: str | None,
        created: bool,
        schedule_wake: bool = True,
    ) -> None:
        if created:
            self.notify_change()
            if schedule_wake and resolved_edge is not None and kind in WAIT_EVENT_KINDS:
                self.schedule_push_wake(stored)

    def _end_finished_call(self, presence_id: str, call: str | None) -> None:
        # A hook from before 0.30.2 does not say which call finished.
        if call is not None and self.permission_coordinator is not None:
            self.permission_coordinator.call_finished(presence_id, call)

    def _clear_agy_on_stop(self, presence_id: str) -> None:
        coordinator = getattr(self.adapters.get("agy"), "approval_coordinator", None)
        if coordinator and coordinator.moved_on(presence_id):
            self.notify_change()

    def _change_version(self) -> int:
        with self.condition:
            return self._change_count

    def _wait_for_change(self, before: int, deadline: float) -> None:
        # Snapshot reads may acquire other locks or make database calls.
        # A change during those reads must trigger a fresh read without sleeping.
        with self.condition:
            if before == self._change_count:
                self.condition.wait(timeout=max(0.0, deadline - time.monotonic()))

    def notify_change(self) -> None:
        with self.condition:
            self._change_count += 1
            self.condition.notify_all()

    def wait_presence_event(
        self,
        *,
        presence_id: str | None = None,
        after_event_id: str | None = None,
        approval_fingerprint: str | None = None,
        timeout: float = 25.0,
    ) -> dict[str, Any]:
        """Wait for a visible stop/error or a change to the supplied approval digest."""
        self.context.validate_presence_filter(presence_id)
        if presence_id is None and (
            approval_fingerprint is None or after_event_id is not None
        ):
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST,
                "provide a presence or an approval digest without a cursor",
            )
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            before = self._change_version()
            events = (
                self.store.list_events_for_presence(
                    presence_id,
                    kinds=SESSION_WAIT_KINDS,
                    oldest_first=True,
                    after_event_id=after_event_id,
                    wake_only=True,
                    limit=1,
                )
                if presence_id is not None
                else []
            )
            snapshot = self.context.approvals(presence_id)
            digest = snapshot["approval_fingerprint"]
            changed = (
                approval_fingerprint is not None and digest != approval_fingerprint
            )
            remaining = deadline - time.monotonic()
            if events or changed or remaining <= 0:
                return {
                    "timed_out": not events and not changed,
                    "event": events[0] if events else None,
                    "approval_fingerprint": digest,
                    "approvals_changed": changed,
                }
            self._wait_for_change(before, deadline)

    def _find_matching_wait_event(
        self, edge_id: str, after_event_id: str | None
    ) -> dict[str, Any] | None:
        events = self.store.list_events_for_edge(edge_id, limit=50, wake_only=True)
        matched = [
            ev
            for ev in events
            if ev.get("kind") in WAIT_EVENT_KINDS
            and not (
                after_event_id
                and ev["kind"] == "permission_request"
                and self.context.event_decision(ev)
            )
            and (
                str(ev["event_id"]) > after_event_id
                if after_event_id is not None
                else ev.get("delivered_to_supervisor_at") is None
            )
        ]
        if not matched:
            return None
        matched.sort(key=lambda ev: str(ev["event_id"]))
        return matched[0]

    def wait_event(
        self,
        *,
        edge_id: str,
        timeout: float = 300.0,
        after_event_id: str | None = None,
    ) -> dict[str, Any]:
        """Block one-shot until a wake-worthy event arrives or timeout expires."""
        deadline = time.monotonic() + max(0.0, float(timeout))
        if self.bound_review_start(edge_id) is None:
            self.context.binding.require_active_edge(edge_id, allow_unverified=True)
        while True:
            before = self._change_version()
            if self.bound_review_start(edge_id) is None:
                matched = self._find_matching_wait_event(edge_id, after_event_id)
                edge = self.store.get_edge(edge_id)
                if edge is None or (
                    edge["retired_at"] is not None
                    and (matched is None or pointer_kind(matched) == "hold_ended")
                ):
                    raise ProtocolError(
                        ErrorCode.EDGE_EXPIRED, f"edge expired: {edge_id}"
                    )
            else:
                matched = self.matching_bound_review_event(edge_id, after_event_id)
            if matched is not None:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"timed_out": True, "edge_id": edge_id}
            self._wait_for_change(before, deadline)
        event_id = str(matched["event_id"])
        kind = pointer_kind(matched)
        turn_id = matched.get("vendor_turn_id")
        return {
            "timed_out": False,
            "event_id": event_id,
            "edge_id": edge_id,
            "kind": kind,
            "vendor_turn_id": turn_id,
            "wake_pointer": self.event_wake(matched),
        }

    def bound_review_start(self, edge_id: str) -> dict[str, Any] | None:
        return self.store.get_event_by_producer_key(Key.REVIEW_START.build(edge_id))

    def matching_bound_review_event(
        self, edge_id: str, after_event_id: str | None = None
    ) -> dict[str, Any] | None:
        edge = self.store.get_edge(edge_id)
        if edge is None or edge.get("retired_at") is None:
            return None
        terminal = self.store.get_event_by_producer_key(Key.REVIEW_END.build(edge_id))
        return (
            terminal
            if terminal and str(terminal["event_id"]) > (after_event_id or "")
            else None
        )
