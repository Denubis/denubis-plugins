"""Serialise delivery per supervisor. Only the events table holds waiting messages."""

from __future__ import annotations

import json
import logging
import threading
from contextvars import Context, ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING, Any

from denubis_supervision.event_keys import Key
from denubis_supervision.wake import MAX_STOP_BLOCK_BYTES

if TYPE_CHECKING:
    from collections.abc import Callable

    from denubis_supervision.events import Events
    from denubis_supervision.store import SupervisionStore

_LOG = logging.getLogger(__name__)

# Standalone hooks (Claude, Codex, Antigravity). The contract test loads all three.
STOP_HOOK_TIMEOUTS = (0.45, 0.45, 0.4)
_STOP_RESERVE = min(STOP_HOOK_TIMEOUTS) / 4
# A hook can give up while its request waits in the socket's queue, which no
# deadline measures, so ask whether it has gone just before claiming its wakes.
caller_gone: ContextVar[Callable[[], bool]] = ContextVar(
    "caller_gone", default=lambda: False
)


_UNCERTAIN_CHECKS = 3


def stop_deadline() -> float:
    """Reserve the last quarter of the shortest read timeout for the reply."""
    return monotonic() + min(STOP_HOOK_TIMEOUTS) - _STOP_RESERVE


@dataclass
class _Receiver:
    delivery: threading.Lock = field(default_factory=threading.Lock)
    ready: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    backoff: float = 1
    acknowledged: str | None = None
    retries: dict[str, tuple[float, float]] = field(default_factory=dict)
    busy: float = 0
    route_changed: bool = False

    def reset_route(self, uncertain: dict[str, Any]) -> None:
        # A new socket can fix a refusal, but cannot prove a lost reply.
        self.busy = 0
        self.route_changed = False
        for eid in self.retries.keys() - uncertain.keys():
            self.retries.pop(eid)

    def retry_delay(self) -> float:
        delay = self.backoff
        self.backoff = min(delay * 2, 30)
        return delay


class WakeDelivery:
    """One serial consumer per supervisor, shared by push and Stop."""

    def __init__(
        self,
        events: Events,
        synchronous: bool,
        *,
        store: SupervisionStore,
        adapters: dict[str, Any],
        live_presence: Callable[[str], dict[str, Any] | None],
    ) -> None:
        self.events = events
        self.store = store
        self.adapters = adapters
        self.live_presence = live_presence
        self.synchronous = synchronous
        self._lock = threading.Lock()
        self._receivers: dict[str | None, _Receiver] = {}
        self._failures: dict[str, dict[str, Any]] = {}
        self._uncertain: dict[str, dict[str, Any]] = {}
        self.closed = threading.Event()

    def failures(self) -> list[dict[str, Any]]:
        with self._lock:
            reports = [*self._failures.values(), *self._uncertain.values()]
        blocked = []
        for owner in {report["presence_id"] for report in reports}:
            presence = self.store.get_presence(owner)
            if not presence or presence["ended_at"]:
                continue
            pending = {
                row["event_id"]
                for row in self.store.pending_wakes(owner)
                if self.events.request_waiting(row) is not False
            }
            blocked.extend(
                report
                for report in reports
                if report["presence_id"] == owner
                and pending
                and (report["event_id"] is None or report["event_id"] in pending)
            )
        return blocked

    def stopped(self, owner: str) -> None:
        with self._lock:
            receiver = self._receivers.get(owner)
            if receiver and (receiver.busy or receiver.delivery.locked()):
                receiver.busy = 0
                receiver.ready.set()

    def _receiver(self, owner: str | None) -> _Receiver:
        with self._lock:
            return self._receivers.setdefault(owner, _Receiver())

    def notify(self, owner: str | None, *, route_changed: bool = False) -> None:
        if self.synchronous and owner is not None:
            self.drain(owner)
            return
        receiver = self._receiver(owner)
        with self._lock:
            if self.closed.is_set():
                return
            receiver.route_changed |= route_changed
            receiver.ready.set()
            if not receiver.thread or not receiver.thread.is_alive():
                receiver.thread = threading.Thread(
                    target=self._run,
                    args=(owner, receiver),
                    daemon=True,
                    name="wake-delivery",
                    context=Context(),
                )
                receiver.thread.start()

    def _run(self, owner: str | None, receiver: _Receiver) -> None:
        delay = None
        while not self.closed.is_set():
            receiver.ready.wait(30 if delay is None else delay)
            with self._lock:
                if delay is None and not receiver.ready.is_set():
                    receiver.thread = None
                    return
                receiver.ready.clear()
                if receiver.route_changed:
                    receiver.reset_route(self._uncertain)
            if self.closed.is_set():
                return
            delay = self.drain(owner) if owner else self._recover_routes(receiver)

    def _recover_routes(self, receiver: _Receiver) -> float | None:
        """Coalesce failed routing reads into one scan, only after a store error."""
        try:
            for presence in self.store.list_active_presences():
                if self.closed.is_set():
                    break
                self.events.resume_wakes(presence["presence_id"])
        except Exception:
            if receiver.backoff == 1:
                _LOG.exception("Cannot recover queued wake destinations")
            return receiver.retry_delay()
        receiver.backoff = 1
        return None

    def close(self) -> None:
        with self._lock:
            self.closed.set()
            threads = []
            for receiver in self._receivers.values():
                receiver.ready.set()
                if receiver.thread:
                    threads.append(receiver.thread)
        deadline = monotonic() + 3
        for thread in threads:
            thread.join(max(0, deadline - monotonic()))
            if thread.is_alive():
                _LOG.warning("Wake adapter still in flight at daemon shutdown")

    def _failed(
        self, owner: str, event_id: str | None, reason: str, *, traceback: bool = False
    ) -> None:
        with self._lock:
            key = event_id or owner
            first = not any(f["presence_id"] == owner for f in self._failures.values())
            self._failures[key] = {
                "presence_id": owner,
                "event_id": event_id,
                "reason": reason,
                "at": datetime.now(UTC).isoformat(),
            }
        if first:
            _LOG.warning(
                "Wake delivery failed for %s, event %s",
                owner,
                event_id,
                exc_info=traceback,
            )

    def _claim(self, eid: str) -> bool:
        return self.store.claim_event_for_supervisor(eid, datetime.now(UTC).isoformat())

    def _ack(self, owner: str, receiver: _Receiver) -> None:
        if receiver.acknowledged:
            self._claim(receiver.acknowledged)
            with self._lock:
                self._uncertain.pop(receiver.acknowledged, None)
                self._failures.pop(receiver.acknowledged, None)
                self._failures.pop(owner, None)
            receiver.acknowledged = None
            receiver.backoff = 1

    def _confirmed(self, presence: dict[str, Any], eid: str) -> bool:
        """Look for positive evidence before replaying a lost turn/start."""
        self._uncertain[eid]["checks"] += 1
        history = self.adapters[presence["harness"]].tail(presence)
        return history.ok and any(
            item["type"] == "userMessage"
            and item["text"].startswith(f"[supervision] event={eid} ")
            for item in history.payload["items"]
        )

    def _prepare(
        self, owner: str, event: dict[str, Any], *, siblings: bool
    ) -> tuple[str, bool | None]:
        # Replay or disconnect during rendering can invalidate the answer instructions.
        offer = Key.OFFER.matches(event["producer_key"])
        before = self.events.offer_state(event) if offer else None
        pointer = self.events.event_wake(event, siblings=siblings)
        relevant = self.events.wake_relevant(owner, event)
        if relevant and offer and before != self.events.offer_state(event):
            return pointer, None
        return pointer, relevant

    def _push(
        self,
        owner: str,
        event: dict[str, Any],
        presence: dict[str, Any],
    ) -> str:
        eid = event["event_id"]
        pointer, relevant = self._prepare(owner, event, siblings=True)
        if not relevant:
            return "defer" if relevant is None else "skip"
        if eid in self._uncertain:
            return "sent" if self._confirmed(presence, eid) else "uncertain"
        result = self.adapters[presence["harness"]].wake(presence, pointer=pointer)
        if getattr(result, "busy", False):
            return "busy"
        if getattr(result, "status", None) == "uncertain":
            with self._lock:
                self._failures.pop(eid, None)
                self._uncertain[eid] = {
                    "presence_id": owner,
                    "event_id": eid,
                    "reason": "Unconfirmed turn/start. Checking history.",
                    "checks": 0,
                    "at": datetime.now(UTC).isoformat(),
                }
            return "uncertain"
        if not getattr(result, "ok", True):
            self._failed(owner, eid, result.message or "wake refused")
            return "failed"
        return "sent"

    def _attempt(self, owner: str, receiver: _Receiver, event: dict[str, Any]) -> str:
        presence = self.live_presence(owner)
        if not presence or not self.events.has_push_wake_endpoint(presence):
            return "park"
        try:
            result = self._push(owner, event, presence)
        except Exception as exc:
            if event["event_id"] in self._uncertain:
                _LOG.debug("Wake history unavailable", exc_info=True)
                return "uncertain"
            # A malformed row must not strand the rest of this supervisor's queue.
            self._failed(owner, event["event_id"], str(exc), traceback=True)
            return "defer"
        if result == "sent":
            # If writing the receipt fails, retry the receipt alone.
            receiver.acknowledged = event["event_id"]
            self._ack(owner, receiver)
        return result

    def _deliver(
        self, owner: str, receiver: _Receiver, event: dict[str, Any]
    ) -> float | None:
        eid = event["event_id"]
        _, previous = receiver.retries.pop(eid, (0, 0))
        outcome = self._attempt(owner, receiver, event)
        if (
            outcome == "uncertain"
            and self._uncertain[eid]["checks"] >= _UNCERTAIN_CHECKS
        ):
            with self._lock:
                self._uncertain.pop(eid)
            outcome = self._attempt(owner, receiver, event)
            previous = 0
        if outcome == "park":
            return None
        if outcome == "busy":
            receiver.busy = min(4, receiver.busy * 2 or 0.5)
            return receiver.busy
        receiver.busy = 0
        if outcome in ("sent", "skip"):
            return 0
        delay = min(30, previous * 2 or 1)
        if outcome == "uncertain":
            delay = (2, 2, 4)[self._uncertain[eid]["checks"]]
        receiver.retries[eid] = (monotonic() + delay, delay)
        return delay

    def drain(self, owner: str) -> float | None:
        """Return the next retry interval, or park until a producer signals."""
        receiver = self._receiver(owner)
        with receiver.delivery:
            eid = receiver.acknowledged
            delays = []
            try:
                self._ack(owner, receiver)
                rows = self.store.pending_wakes(owner)
                pending = {event["event_id"] for event in rows}
                with self._lock:
                    for stale in receiver.retries.keys() - pending:
                        receiver.retries.pop(stale)
                        self._uncertain.pop(stale, None)
                        self._failures.pop(stale, None)
                for event in rows:
                    if self.closed.is_set():
                        return None
                    eid = event["event_id"]
                    due = receiver.retries.get(eid, (0, 0))[0]
                    remaining = due - monotonic()
                    if remaining > 0 and not self.synchronous:
                        delays.append(remaining)
                        continue
                    delay = self._deliver(owner, receiver, event)
                    if delay is None:
                        return None
                    if delay:
                        delays.append(delay)
                    if receiver.busy:
                        break
            except Exception as exc:
                self._failed(owner, eid, str(exc), traceback=True)
                return receiver.retry_delay()
            return min(delays, default=None)

    def _stop_messages(self, owner: str, deadline: float) -> dict[str, str]:
        """Prepare an ordered prefix without claiming anything we plan to send."""
        messages = {}
        size = len(json.dumps({"decision": "block", "reason": ""}))
        eid = None
        try:
            for event in self.store.pending_wakes(owner):
                # Allow the oldest eligible row to use the full preparation window.
                # Reserve another quarter for finishing the batch and writing receipts.
                if monotonic() >= (deadline - _STOP_RESERVE if messages else deadline):
                    break
                eid = event["event_id"]
                if eid in self._uncertain:
                    continue
                # An optional sibling probe alone can take half the hook timeout.
                pointer, relevant = self._prepare(owner, event, siblings=False)
                if not relevant:
                    continue
                # The two JSON string quotes cost the same as an escaped newline.
                size += len(json.dumps(pointer)) - (0 if messages else 2)
                if messages and size > MAX_STOP_BLOCK_BYTES:
                    break
                messages[eid] = pointer
        except Exception as exc:
            self._failed(owner, eid, str(exc), traceback=True)
        return messages

    def collect(self, owner: str, *, deadline: float | None = None) -> str | None:
        """A Stop hook cannot wait behind a slow adapter or claim its in-flight row."""
        if deadline is None:
            deadline = stop_deadline()
        receiver = self._receiver(owner)
        if monotonic() >= deadline or not receiver.delivery.acquire(blocking=False):
            return None
        try:
            self._ack(owner, receiver)
            messages = self._stop_messages(owner, deadline)
            if not messages or monotonic() >= deadline or caller_gone.get()():
                return None
            claimed = self.store.claim_stop_batch(
                owner, list(messages), datetime.now(UTC).isoformat(), deadline=deadline
            )
            return (
                "\n".join(msg for eid, msg in messages.items() if eid in claimed)
                or None
            )
        except Exception as exc:
            self._failed(owner, receiver.acknowledged, str(exc), traceback=True)
            return None
        finally:
            receiver.delivery.release()
