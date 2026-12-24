"""Tell each session what waits for it, one text at a time.

A `Source` knows what waits, and its record is the only place that holds it. This
module knows when to push, when to try again, and that a push and a stop of one
session never run at once.
"""

from __future__ import annotations

import json
import logging
import threading
from contextvars import Context, ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Any, Literal, Protocol

from denubis_supervision.wake import MAX_STOP_BLOCK_BYTES

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping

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
# Called after a request with whether its caller was sent the result, in full and not
# an error. None where nobody can say so.
after_reply: ContextVar[list[Callable[[bool], None]] | None] = ContextVar(
    "after_reply", default=None
)


_UNCERTAIN_CHECKS = 3
_STOP_ANSWER_BYTES = len(json.dumps({"decision": "block", "reason": ""}))


def stop_deadline() -> float:
    """Reserve the last quarter of the shortest read timeout for the reply."""
    return monotonic() + min(STOP_HOOK_TIMEOUTS) - _STOP_RESERVE


@dataclass(frozen=True)
class Telling:
    """A text for a session, and what its source marks once the program took it.

    `evidence` is how the text begins in the conversation's history.
    """

    text: str = field(repr=False)
    evidence: str = field(repr=False)
    told: Any = field(repr=False)


class Source(Protocol):
    """What one part of the service has to tell the sessions, by registration."""

    def waiting(self, owner: str) -> dict[str, Any]:
        """Return what a push would tell, oldest first, each under an id of its own."""
        ...

    def outstanding(self, owner: str) -> Collection[str]:
        """Return the ids for which a failed push still matters. Change nothing."""
        ...

    def prepare(self, owner: str, item: Any) -> Telling | Literal["skip", "defer"]:
        """Look again, now, and word it. Skip what is settled, defer what is unclear."""
        ...

    def push(self, presence: dict[str, Any], telling: Telling) -> Any:
        """Give the text to the program, and return its adapter's result."""
        ...

    def taken(self, owner: str, told: Any, deadline: float | None) -> None:
        """Record that the session was told exactly this.

        Within a hook, what mail records has a deadline, and supervision has none.
        """
        ...


class StopSource(Source, Protocol):
    """A source whose texts a stop hook can carry too, claimed before it answers.

    A claimed text is lost if the hook goes in that moment, so this is for texts that
    the session can also find elsewhere. An `OfferSource` marks after the answer.
    """

    def prepare_for_stop(
        self, owner: str, item: Any
    ) -> Telling | Literal["skip", "defer"]:
        """Word it within the time that a hook has."""
        ...

    def claim_at_stop(
        self, owner: str, keys: list[str], *, deadline: float
    ) -> Collection[str]:
        """Mark these as told, unless the time is up, and return which were."""
        ...


class OfferSource(Source, Protocol):
    """A source whose text a hook can carry, marked once the answer is written.

    A session may hear such a text twice, if the service ends between the answer and
    the mark, and never misses it.
    """

    def at_stop(self, owner: str, deadline: float) -> tuple[str, Telling] | None:
        """Word all that this session was not told yet, under the id of a push."""
        ...

    def at_start(self, owner: str, deadline: float) -> tuple[str, Telling] | None:
        """Word all that is open, for a session that may have lost what it was told."""
        ...

    def tell_again(self, owner: str, deadline: float | None) -> None:
        """Count what is open as not told."""
        ...


@dataclass(frozen=True)
class _Waiting:
    source: Source
    key: str
    item: Any


@dataclass(frozen=True)
class _Taken:
    """What a session took, or may take, and its source is to record then."""

    source: Source
    key: str
    telling: Telling


@dataclass(frozen=True)
class _Lost:
    """A push whose reply was lost, and what `failures` reports of it."""

    telling: Telling
    report: dict[str, Any]


@dataclass
class _Receiver:
    delivery: threading.Lock = field(default_factory=threading.Lock)
    ready: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    backoff: float = 1
    # What each source has still to record.
    acknowledged: dict[Source, _Taken] = field(default_factory=dict)
    # The source that has to record, in place of that, that its texts are to be told
    # again: the conversation began again and may have lost them.
    again: OfferSource | None = None
    # The source whose text a hook's answer holds, until that is written or lost.
    on_offer: Source | None = None
    retries: dict[str, tuple[float, float]] = field(default_factory=dict)
    busy: float = 0
    route_changed: bool = False
    failures: dict[str | None, dict[str, Any]] = field(default_factory=dict)
    uncertain: dict[str, _Lost] = field(default_factory=dict)

    def reset_route(self) -> None:
        # A new socket can fix a refusal, but cannot prove a lost reply.
        self.busy = 0
        self.route_changed = False
        for key in self.retries.keys() - self.uncertain.keys():
            self.retries.pop(key)

    def forget(self, key: str) -> None:
        self.uncertain.pop(key, None)
        self.failures.pop(key, None)

    def retry_delay(self) -> float:
        delay = self.backoff
        self.backoff = min(delay * 2, 30)
        return delay


@dataclass(kw_only=True, eq=False)
class WakeDelivery:
    """One serial consumer per session, shared by push and Stop.

    An attempt asks one of `sources` after another, each when everything of the one
    before it was tried. `supervision`, the first, also tells at a stop, and below it
    `offering`, which tells at a start too.
    """

    supervision: StopSource
    synchronous: bool
    store: SupervisionStore
    adapters: dict[str, Any]
    live_presence: Callable[[str], dict[str, Any] | None]
    can_wake: Callable[[Mapping[str, Any] | None], bool]
    sources: list[Source] = field(init=False)
    offering: OfferSource | None = field(init=False, default=None)
    closed: threading.Event = field(init=False, default_factory=threading.Event)
    _lock: threading.Lock = field(init=False, default_factory=threading.Lock)
    _receivers: dict[str | None, _Receiver] = field(init=False, default_factory=dict)

    def __post_init__(self) -> None:
        self.sources = [self.supervision]

    def also_tell(self, offering: OfferSource) -> None:
        self.sources.append(offering)
        self.offering = offering

    def failures(self) -> list[dict[str, Any]]:
        with self._lock:
            reports = {
                owner: [
                    *receiver.failures.values(),
                    *(lost.report for lost in receiver.uncertain.values()),
                ]
                for owner, receiver in self._receivers.items()
                if owner is not None
            }
        blocked = []
        for owner, reported in reports.items():
            presence = self.store.get_presence(owner) if reported else None
            if not presence or presence["ended_at"]:
                continue
            pending = {
                key for source in self.sources for key in source.outstanding(owner)
            }
            blocked.extend(
                report
                for report in reported
                if pending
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

    def resume(self, owner: str) -> None:
        """Push what waited until this session could be reached."""
        if self.can_wake(self.store.get_presence(owner)):
            self.notify(owner, route_changed=True)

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
                    receiver.reset_route()
            if self.closed.is_set():
                return
            delay = self.drain(owner) if owner else self._recover_routes(receiver)

    def _recover_routes(self, receiver: _Receiver) -> float | None:
        """Coalesce failed routing reads into one scan, only after a store error."""
        try:
            for presence in self.store.list_active_presences():
                if self.closed.is_set():
                    break
                self.resume(presence["presence_id"])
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
        self, owner: str, key: str | None, reason: str, *, traceback: bool = False
    ) -> None:
        receiver = self._receiver(owner)
        with self._lock:
            first = not receiver.failures
            receiver.failures[key] = {
                "presence_id": owner,
                "event_id": key,
                "reason": reason,
                "at": datetime.now(UTC).isoformat(),
            }
        if first:
            _LOG.warning(
                "Wake delivery failed for %s, event %s",
                owner,
                key,
                exc_info=traceback,
            )

    def _ack(
        self,
        owner: str,
        receiver: _Receiver,
        source: Source,
        deadline: float | None = None,
    ) -> None:
        """Have a source record what is still to record, before it is asked again."""
        taken = receiver.acknowledged.get(source)
        again = receiver.again
        if again is not None and again is source:
            again.tell_again(owner, deadline)
            receiver.again = None
        elif taken is not None:
            source.taken(owner, taken.telling.told, deadline)
        else:
            return
        receiver.acknowledged.pop(source, None)
        with self._lock:
            if taken is not None:
                receiver.forget(taken.key)
            receiver.failures.pop(None, None)
        receiver.backoff = 1

    def _confirmed(
        self, receiver: _Receiver, presence: dict[str, Any], lost: _Lost
    ) -> Telling | Literal["uncertain"]:
        """Look for positive evidence of the text that was pushed before a replay."""
        lost.report["checks"] += 1
        pushed = lost.telling
        history = self.adapters[presence["harness"]].tail(presence)
        if history.ok and any(
            item["type"] == "userMessage" and item["text"].startswith(pushed.evidence)
            for item in history.payload["items"]
        ):
            # More may have come since that text was made, so look again at once.
            receiver.ready.set()
            return pushed
        return "uncertain"

    def _push(
        self,
        owner: str,
        receiver: _Receiver,
        waiting: _Waiting,
        presence: dict[str, Any],
    ) -> Telling | str:
        """Return what the program took, or why it took nothing."""
        telling = waiting.source.prepare(owner, waiting.item)
        if isinstance(telling, str):
            return telling
        if lost := receiver.uncertain.get(waiting.key):
            return self._confirmed(receiver, presence, lost)
        if self.closed.is_set():
            return "park"
        result = waiting.source.push(presence, telling)
        return self._refusal(owner, receiver, waiting.key, telling, result) or telling

    def _refusal(
        self, owner: str, receiver: _Receiver, key: str, telling: Telling, result: Any
    ) -> str | None:
        """Read an adapter's result, and keep what a later attempt has to know."""
        if getattr(result, "busy", False):
            return "busy"
        if getattr(result, "status", None) == "uncertain":
            with self._lock:
                receiver.failures.pop(key, None)
                report = {
                    "presence_id": owner,
                    "event_id": key,
                    "reason": "Unconfirmed turn/start. Checking history.",
                    "checks": 0,
                    "at": datetime.now(UTC).isoformat(),
                }
                receiver.uncertain[key] = _Lost(telling, report)
            return "uncertain"
        if not getattr(result, "ok", True):
            self._failed(owner, key, result.message or "wake refused")
            return "failed"
        return None

    def _attempt(self, owner: str, receiver: _Receiver, waiting: _Waiting) -> str:
        presence = self.live_presence(owner)
        if not presence or not self.can_wake(presence):
            return "park"
        try:
            result = self._push(owner, receiver, waiting, presence)
        except Exception as exc:
            if waiting.key in receiver.uncertain:
                _LOG.debug("Wake history unavailable", exc_info=True)
                return "uncertain"
            # A malformed row must not strand the rest of this session's queue.
            self._failed(owner, waiting.key, str(exc), traceback=True)
            return "defer"
        if isinstance(result, str):
            return result
        # If writing the receipt fails, retry the receipt alone.
        taken = _Taken(waiting.source, waiting.key, result)
        receiver.acknowledged[waiting.source] = taken
        self._ack(owner, receiver, waiting.source)
        return "sent"

    def _deliver(
        self, owner: str, receiver: _Receiver, waiting: _Waiting
    ) -> float | None:
        key = waiting.key
        _, previous = receiver.retries.pop(key, (0, 0))
        outcome = self._attempt(owner, receiver, waiting)
        if (
            outcome == "uncertain"
            and receiver.uncertain[key].report["checks"] >= _UNCERTAIN_CHECKS
        ):
            with self._lock:
                receiver.forget(key)
            outcome = self._attempt(owner, receiver, waiting)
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
            delay = (2, 2, 4)[receiver.uncertain[key].report["checks"]]
        receiver.retries[key] = (monotonic() + delay, delay)
        return delay

    def _waiting(self, owner: str, receiver: _Receiver) -> Iterator[_Waiting]:
        """Ask a source only when everything of the one before it was tried."""
        for source in self.sources:
            # In this order: an answer that was written becomes a receipt.
            if receiver.on_offer is source:
                continue
            self._ack(owner, receiver, source)
            for key, item in source.waiting(owner).items():
                yield _Waiting(source, key, item)

    def _forget_settled(self, receiver: _Receiver, found: set[str]) -> None:
        """Drop the retries of what no source has waiting any more."""
        with self._lock:
            for settled in receiver.retries.keys() - found:
                receiver.retries.pop(settled)
                receiver.forget(settled)

    def drain(self, owner: str) -> float | None:
        """Return the next retry interval, or park until a producer signals."""
        receiver = self._receiver(owner)
        with receiver.delivery:
            key = None
            delays = []
            found = set()
            try:
                for waiting in self._waiting(owner, receiver):
                    if self.closed.is_set():
                        return None
                    found.add(waiting.key)
                    due = receiver.retries.get(waiting.key, (0, 0))[0]
                    remaining = due - monotonic()
                    if remaining > 0 and not self.synchronous:
                        delays.append(remaining)
                        continue
                    key = waiting.key
                    delay = self._deliver(owner, receiver, waiting)
                    # What fails between two texts is the look for the next one.
                    key = None
                    if delay is None:
                        return None
                    if delay:
                        delays.append(delay)
                    if receiver.busy:
                        break
                else:
                    self._forget_settled(receiver, found)
            except Exception as exc:
                self._failed(
                    owner, key or _unrecorded(receiver), str(exc), traceback=True
                )
                return receiver.retry_delay()
            return min(delays, default=None)

    def _stop_messages(
        self, owner: str, receiver: _Receiver, deadline: float
    ) -> dict[str, str]:
        """Prepare an ordered prefix without claiming anything we plan to send."""
        messages = {}
        size = _STOP_ANSWER_BYTES
        key = None
        try:
            self._ack(owner, receiver, self.supervision)
            for key, item in self.supervision.waiting(owner).items():
                # Allow the oldest eligible row to use the full preparation window.
                # Reserve another quarter for finishing the batch and writing receipts.
                if monotonic() >= (deadline - _STOP_RESERVE if messages else deadline):
                    break
                if key in receiver.uncertain:
                    continue
                telling = self.supervision.prepare_for_stop(owner, item)
                if isinstance(telling, str):
                    continue
                size += _size_in_answer(telling.text, first=not messages)
                if messages and size > MAX_STOP_BLOCK_BYTES:
                    break
                messages[key] = telling.text
        except Exception as exc:
            self._failed(owner, key or _unrecorded(receiver), str(exc), traceback=True)
        return messages

    def _claimed(self, owner: str, messages: dict[str, str], deadline: float) -> str:
        """Claim what was prepared, as the last step before the answer."""
        if not messages or monotonic() >= deadline or caller_gone.get()():
            return ""
        try:
            claimed = self.supervision.claim_at_stop(
                owner, list(messages), deadline=deadline
            )
        except Exception as exc:
            self._failed(owner, None, str(exc), traceback=True)
            return ""
        return "\n".join(text for key, text in messages.items() if key in claimed)

    def _look_for_offer(
        self,
        owner: str,
        receiver: _Receiver,
        deadline: float,
        speaks_for: Callable[[str, float], bool],
        *,
        starts: bool = False,
    ) -> _Taken | None:
        """Word what a hook's answer can hold beside what supervision tells.

        A failure here costs nothing else: what there is to tell waits for the next
        ping or stop. So does what a push may have told, while that is being found out.
        """
        source = self.offering
        # In this order: an answer that was sent becomes a receipt.
        if source is None or receiver.on_offer or monotonic() >= deadline:
            return None
        try:
            self._ack(owner, receiver, source, deadline)
            look = source.at_start if starts else source.at_stop
            found = look(owner, deadline)
            if (
                found is None
                or found[0] in receiver.uncertain
                or not speaks_for(owner, deadline)
            ):
                return None
        except Exception as exc:
            self._failed(owner, None, str(exc), traceback=True)
            return None
        return _Taken(source, *found)

    def _put_on_offer(self, owner: str, receiver: _Receiver, offer: _Taken) -> str:
        """Hold back the pushes of this source until the answer with its text is sent.

        If nobody can say whether it is, there is no text.
        """
        replies = after_reply.get()
        if replies is None:
            return ""
        receiver.on_offer = offer.source
        replies.append(partial(self._answered, owner, receiver, offer))
        return offer.telling.text

    def _answered(
        self, owner: str, receiver: _Receiver, offer: _Taken, sent: bool
    ) -> None:
        with self._lock:
            if sent:
                receiver.acknowledged[offer.source] = offer
            receiver.on_offer = None
        # Record it. More may have come since, and what was not sent is still to tell.
        self.notify(owner)

    def collect(
        self,
        owner: str,
        *,
        deadline: float | None = None,
        speaks_for: Callable[[str, float], bool] = lambda _owner, _deadline: False,
    ) -> str | None:
        """A Stop hook cannot wait behind a slow adapter or claim its in-flight row.

        Only supervision tells unless the caller `speaks_for` this session, which costs
        time and is asked only when `offering` has something to tell.
        """
        if deadline is None:
            deadline = stop_deadline()
        receiver = self._receiver(owner)
        if monotonic() >= deadline or not receiver.delivery.acquire(blocking=False):
            return None
        try:
            messages = self._stop_messages(owner, receiver, deadline)
            # The time that supervision needs for its claim is kept for it.
            until = deadline - _STOP_RESERVE if messages else deadline
            offer = self._look_for_offer(owner, receiver, until, speaks_for)
            texts = [self._claimed(owner, messages, deadline)]
            if offer and _fits(texts[0], offer.telling.text):
                texts.append(self._put_on_offer(owner, receiver, offer))
            return "\n".join(filter(None, texts)) or None
        finally:
            receiver.delivery.release()

    def tell_again(self, owner: str, deadline: float | None = None) -> None:
        """Have the next stop or ping tell what is open, whatever was told before.

        If this cannot be recorded now, it is before the next look for what to tell.
        """
        if self.offering is None:
            return
        receiver = self._receiver(owner)
        receiver.again = self.offering
        if not receiver.delivery.acquire(blocking=False):
            return
        try:
            # The text of an answer on its way counts as not told too, so this waits
            # for its end.
            if not receiver.on_offer:
                self._ack(owner, receiver, self.offering, deadline)
        except Exception as exc:
            self._failed(owner, None, str(exc), traceback=True)
        finally:
            receiver.delivery.release()

    def collect_at_start(
        self, owner: str, deadline: float, speaks_for: Callable[[str, float], bool]
    ) -> str | None:
        """Return what a start hook adds to a conversation that was begun before.

        What it says may repeat what was told before. So that is first counted as not
        told, whoever asks: if this answer does not arrive, the next stop or ping
        tells it. Nobody can say whether the text of a push that is on its way reaches
        the conversation before or after it began again. So that counts as not told
        too, and the session may hear it twice.
        """
        if self.offering is None:
            return None
        receiver = self._receiver(owner)
        receiver.again = self.offering
        if not receiver.delivery.acquire(timeout=max(0, deadline - monotonic())):
            return None
        try:
            offer = self._look_for_offer(
                owner, receiver, deadline, speaks_for, starts=True
            )
            return self._put_on_offer(owner, receiver, offer) if offer else None
        finally:
            receiver.delivery.release()


def _unrecorded(receiver: _Receiver) -> str | None:
    """Return the id of what a session took and no source could record."""
    return next((taken.key for taken in receiver.acknowledged.values()), None)


def _size_in_answer(text: str, *, first: bool) -> int:
    """Return the bytes that a text adds to the JSON of a stop's answer.

    The two JSON string quotes cost the same as an escaped newline.
    """
    return len(json.dumps(text)) - (2 if first else 0)


def _fits(claimed: str, text: str) -> bool:
    size = _STOP_ANSWER_BYTES + _size_in_answer(claimed, first=True)
    return (
        not claimed or size + _size_in_answer(text, first=False) <= MAX_STOP_BLOCK_BYTES
    )
