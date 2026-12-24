"""Listen to a Codex worker and track its requests across reconnects.

The reconnect loop claims _reconnecting before subscribing. When locks nest,
take the transport lock (_lock) before the pending-state RLock (_state_lock).
Read and send under the transport lock. Change requests under the state lock.
Snapshots retain only the state lock across the service's offer recording.
Release the adapter registry lock before entering the watcher or joining its reader.
"""

from __future__ import annotations

import contextlib
import logging
import socket
import threading
import time
from collections import deque
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from denubis_supervision.adapters.codex_approvals import (
    FILE_CHANGE_METHOD,
    NOT_VISIBLE,
    ApprovalTarget,
    PendingView,
    RequestLineage,
    format_pending_approval,
    inspect_post_approval_event,
    pending_entry,
    request_thread,
)
from denubis_supervision.adapters.codex_connection import (
    CodexRpcClient,
    CodexRpcError,
    CodexRpcWire,
    id_key,
    recv_until_deadline,
)
from denubis_supervision.adapters.codex_paths import (
    file_change_events,
    file_change_identity,
    matching_file_change,
)
from denubis_supervision.adapters.codex_threads import ThreadLineage, read_thread

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

_LOG = logging.getLogger(__name__)
_WATCH_IDLE_TIMEOUT = 0.2
_WATCH_RESUME_INTERVAL = 1.0
WATCH_FRAME_TIMEOUT = 10.0
_WATCH_RECONNECT_DELAY = 0.25
_CURRENT_WORKER = ApprovalTarget()
_FILE_CHANGE_ITEM_EVENTS = frozenset(
    {"item/started", "item/completed", "item/fileChange/patchUpdated"}
)


def _permission_event(
    msg: Mapping[str, Any], socket_path: str, thread_id: str
) -> dict[str, Any]:
    return {
        "socket_path": socket_path,
        "thread_id": thread_id,
        "kind": "permission_request",
        "vendor_request_id": str(msg["id"]),
        "payload": format_pending_approval(msg),
    }


def _offer_identity(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        row.get("thread_id"),
        row["request_id"],
        row.get("item_id"),
        row.get("turn_id"),
    )


def _event_from_server_message(
    msg: Mapping[str, Any], socket_path: str, default_thread_id: str
) -> dict[str, Any] | None:
    method = msg.get("method")
    raw_params = msg.get("params", {})
    params: Mapping[str, Any] = raw_params if isinstance(raw_params, Mapping) else {}
    tid = str(params.get("threadId") or default_thread_id)
    if "id" in msg and isinstance(method, str):
        return _permission_event(msg, socket_path, tid)
    if method == "turn/completed":
        raw_turn = params.get("turn", {})
        turn: Mapping[str, Any] = raw_turn if isinstance(raw_turn, Mapping) else {}
        raw_turn_id = turn.get("id") or params.get("turnId")
        turn_id = str(raw_turn_id) if raw_turn_id is not None else None
        status = str(turn.get("status") or params.get("status") or "completed")
        return {
            "socket_path": socket_path,
            "thread_id": tid,
            "kind": "stop",
            "vendor_turn_id": turn_id,
            "payload": {
                "status": status,
                "turn_id": turn_id,
                "thread_id": params.get("threadId"),
                "parent_thread_id": params.get("parentThreadId"),
            },
        }
    return None


_OFFER_HISTORY = 1024

type _RequestKey = tuple[str, int | str]
type _RequestReplay = tuple[tuple[Any, ...], str, bool]


class CodexSocketWatcher:
    """Persistent subscribed WebSocket watcher for one `codex app-server` socket."""

    def __init__(
        self,
        socket_path: Path | str,
        thread_id: str,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_approval_change: Callable[[], None] | None = None,
        rpc_timeout: float = 15.0,
        frame_timeout: float = WATCH_FRAME_TIMEOUT,
    ) -> None:
        self.socket_path = str(socket_path)
        self.thread_id = thread_id
        self._on_event = on_event
        self._on_approval_change = on_approval_change
        self._rpc_timeout = rpc_timeout
        self._frame_timeout = frame_timeout
        self._lock = threading.Lock()
        self._state_lock = threading.RLock()
        # Held by the worker's one reconnect loop; `_reporter` hears its attempts.
        self._reconnecting = threading.Lock()
        self._reporter: Callable[[bool], bool] | None = None
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._client: CodexRpcClient | None = None
        self._subscribed = False
        self._resume_at = 0.0
        # Guarded by _state_lock. Lineage facts survive reconnects; requests do not.
        self._lineage = ThreadLineage()
        self._pending: dict[tuple[str, int | str], dict[str, Any]] = {}
        # Another thread's request held when the connection dropped. Resuming the
        # worker does not replay it, so its last row stays until it is replayed,
        # resolved or the worker's own turn ends.
        self._unseen: dict[tuple[str, int | str], dict[str, Any]] = {}
        # Keep only identifiers across gaps in the worker's replay. Eviction
        # means unknown, never answered. Neither cache holds commands or edits.
        self._replaying: dict[_RequestKey, _RequestReplay] = {}
        self._ended: deque[tuple[Any, ...]] = deque(maxlen=_OFFER_HISTORY)
        self._ended_approvals: deque[tuple[_RequestKey, str]] = deque(
            maxlen=_OFFER_HISTORY
        )
        self._thread: threading.Thread | None = None

    def _notify_approval_change(self, changed: bool = True) -> None:
        if changed and self._on_approval_change is not None:
            self._on_approval_change()

    def set_event_callback(self, cb: Callable[[dict[str, Any]], None] | None) -> None:
        """Update the asynchronous event callback."""
        self._on_event = cb

    def is_alive(self) -> bool:
        """Return True while the background reader runs, including reconnects."""
        return (
            not self._stop.is_set()
            and self._thread is not None
            and self._thread.is_alive()
        )

    def start(self) -> None:
        """Connect, initialize, attempt `thread/resume`, and start reader thread."""
        emitted: list[dict[str, Any]] = []
        with self._lock:
            if self._stop.is_set() or self.is_alive():
                return
            try:
                emitted.extend(self._connect_locked())
            except CodexRpcError, OSError:
                self._disconnect_locked()
                raise
            self._thread = threading.Thread(
                target=self._run_loop,
                name=f"codex-watcher-{self.thread_id}",
                daemon=True,
            )
            self._thread.start()
        self._emit_events(emitted)

    def _connect_locked(self) -> list[dict[str, Any]]:
        deadline = time.monotonic() + self._rpc_timeout
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock = sock
        if self._stop.is_set():
            raise CodexRpcError("disconnected", "watcher stopped")
        sock.settimeout(self._rpc_timeout)
        sock.connect(self.socket_path)
        wire = CodexRpcWire(sock, deadline)
        wire.handshake()
        client = CodexRpcClient(wire)
        client.initialize()
        self._client = client
        return self._try_subscribe_locked()

    def _disconnect_locked(self) -> None:
        if self._sock is not None:
            self._sock.close()
        self._sock = None
        self._client = None
        with self._state_lock:
            self._subscribed = False
            changed = bool(self._pending)
            for key, req in self._pending.items():
                if request_thread(req) not in (None, self.thread_id):
                    self._unseen[key] = req
                else:
                    self._replaying[key] = self._replay_record(req)
                    if len(self._replaying) > _OFFER_HISTORY:
                        del self._replaying[next(iter(self._replaying))]
            self._pending.clear()
        self._notify_approval_change(changed)

    def is_subscribed(self, thread_id: object) -> bool:
        with self._state_lock:
            return self._subscribed and (not thread_id or thread_id == self.thread_id)

    def ensure_subscribed(self, thread_id: str | None = None) -> bool:
        """Ensure `thread/resume` has succeeded on the persistent connection."""
        emitted: list[dict[str, Any]] = []
        with self._lock:
            if self._stop.is_set():
                return False
            if thread_id and thread_id != self.thread_id:
                with self._state_lock:
                    changed = bool(self._pending or self._unseen)
                    self.thread_id = thread_id
                    self._subscribed = False
                    self._pending.clear()
                    self._unseen.clear()
                    self._replaying.clear()
                    self._ended.clear()
                    self._ended_approvals.clear()
                self._notify_approval_change(changed)
            if self._client is None:
                return False
            if self._subscribed:
                return True
            emitted.extend(self._try_subscribe_locked())
            subscribed = self._subscribed
        self._emit_events(emitted)
        return subscribed

    def _try_subscribe_locked(self) -> list[dict[str, Any]]:
        if self._client is None or not self.thread_id:
            return []
        self._client.wire.deadline = time.monotonic() + self._rpc_timeout
        before = len(self._client.events)
        try:
            resumed = self._client.call("thread/resume", {"threadId": self.thread_id})
        except CodexRpcError as exc:
            if exc.status == "rpc_error":
                self._resume_at = time.monotonic() + _WATCH_RESUME_INTERVAL
                with self._state_lock:
                    self._subscribed = False
                return []
            raise
        with self._state_lock:
            self._lineage.remember(resumed.get("thread"))
            changed = bool(self._pending) and not self._subscribed
            self._subscribed = True
        self._notify_approval_change(changed)
        events: list[dict[str, Any]] = []
        for msg in self._client.events[before:]:
            ev = self._process_message_locked(msg)
            if ev is not None:
                events.append(ev)
        return events + self._read_lineage_locked()

    def _read_lineage_locked(self) -> list[dict[str, Any]]:
        """Ask Codex for each thread a held request's lineage still needs.

        Runs on the reader with the transport lock held and the pending-state
        lock released, so an offer never waits on the app-server. A request is
        offered once its answer is known: its event is emitted again then.
        """
        events: list[dict[str, Any]] = []
        decided: dict[tuple[str, int | str], dict[str, Any]] = {}
        while (client := self._client) is not None:
            with self._state_lock:
                links = {
                    key: (
                        req,
                        self._lineage.unread_link(request_thread(req), self.thread_id),
                    )
                    for key, req in self._pending.items()
                }
            unread = {key: pair for key, pair in links.items() if pair[1] is not None}
            decided.update({key: req for key, (req, _) in unread.items()})
            if not unread:
                break
            link = next(iter(unread.values()))[1]
            before = len(client.events)
            client.wire.deadline = time.monotonic() + self._rpc_timeout
            thread = read_thread(client, str(link))
            with self._state_lock:
                self._lineage.record(str(link), thread)
            self._notify_approval_change()
            for msg in client.events[before:]:
                if (ev := self._process_message_locked(msg)) is not None:
                    events.append(ev)
        return events + [self._request_event(req) for req in decided.values()]

    def _request_event(self, request: Mapping[str, Any]) -> dict[str, Any]:
        # A held request wakes the bound worker's offer, whichever thread raised it.
        return _permission_event(request, self.socket_path, self.thread_id)

    def belongs(self, thread_id: Any, bound: str) -> bool:
        """True only when Codex's records show `thread_id` is `bound` or its helper."""
        with self._state_lock:
            return self._lineage.belongs(thread_id, bound) is True

    @staticmethod
    def _replay_record(req: Mapping[str, Any]) -> _RequestReplay:
        return (
            _offer_identity(format_pending_approval(req)),
            req["occurrence"],
            bool(req.get("uncertain")),
        )

    def _record_request(self, msg: dict[str, Any]) -> None:
        changes = self._file_changes_seen(msg)
        key = id_key(msg["id"])
        identity = _offer_identity(format_pending_approval(msg))
        with self._state_lock:
            previous = self._pending.get(key)
            unseen = self._unseen.pop(key, None)
            replay = self._replaying.pop(key, None)
            earlier = previous or unseen
            if earlier is not None:
                replay = self._replay_record(earlier)
            same_live_request = (
                previous is not None
                and previous.get("method") == msg.get("method")
                and previous.get("params") == msg.get("params")
            )
            replaced = previous is not None and not same_live_request
            if replay is not None and (replaced or replay[0] != identity):
                self._ended_approvals.append((key, replay[1]))
            occurrence = previous["occurrence"] if same_live_request else uuid4().hex
            self._pending[key] = dict(
                msg,
                observed=time.monotonic(),
                changes=changes,
                occurrence=occurrence,
                uncertain=bool(replay and replay[0] == identity and replay[2]),
            )
        self._notify_approval_change()

    def _process_message_locked(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method")
        if "id" in msg and isinstance(method, str):
            self._record_request(msg)
            return self._request_event(msg)
        params = msg.get("params", {})
        if method == "serverRequest/resolved":
            if isinstance(params, Mapping):
                req_id = params.get("requestId")
                if type(req_id) in (int, str):
                    with self._state_lock:
                        changed = self._finish_request(
                            id_key(req_id), params.get("threadId")
                        )
                    self._notify_approval_change(changed)
        elif method == "thread/started" and isinstance(params, Mapping):
            with self._state_lock:
                self._lineage.remember(params.get("thread"))
                changed = bool(self._pending or self._unseen)
            self._notify_approval_change(changed)
        elif method in _FILE_CHANGE_ITEM_EVENTS:
            self._update_file_changes(msg)
        event = _event_from_server_message(msg, self.socket_path, self.thread_id)
        if event and event["kind"] == "stop":
            self._note_stop(event)
        return event

    def _finish_request(self, key: _RequestKey, thread: str | None = None) -> bool:
        req = self._pending.get(key) or self._unseen.get(key)
        replay = self._replay_record(req) if req else self._replaying.get(key)
        if replay is None:
            return False
        identity, occurrence, _ = replay
        if thread and thread != (identity[0] or self.thread_id):
            return False
        self._pending.pop(key, None)
        self._unseen.pop(key, None)
        self._replaying.pop(key, None)
        self._ended.append(identity)
        self._ended_approvals.append((key, occurrence))
        return True

    def _note_stop(self, event: dict[str, Any]) -> None:
        """Name a stop's parent; the worker's own turn ending retires hidden rows."""
        payload = event["payload"]
        changed = False
        with self._state_lock:
            thread, turn = event["thread_id"], event["vendor_turn_id"]
            for key, req in [*self._pending.items(), *self._unseen.items()]:
                params = format_pending_approval(req)
                if (key in self._unseen and thread == self.thread_id) or (
                    turn
                    and request_thread(req) == thread
                    and params.get("turn_id") == turn
                ):
                    changed |= self._finish_request(key)
            for key, (identity, _, _) in list(self._replaying.items()):
                if (
                    turn
                    and (identity[0] or self.thread_id) == thread
                    and identity[3] == turn
                ):
                    changed |= self._finish_request(key)
            if not payload["parent_thread_id"]:
                payload["parent_thread_id"] = self._lineage.parent(payload["thread_id"])
        self._notify_approval_change(changed)

    def _file_changes_seen(self, request: Mapping[str, Any]) -> list[Any]:
        if request.get("method") != FILE_CHANGE_METHOD or self._client is None:
            return []
        return file_change_events(self._client.events, request.get("params", {}))

    def _update_file_changes(self, event: Mapping[str, Any]) -> None:
        # Shown paths follow the item; approval rechecks the socket's own record.
        changed = False
        with self._state_lock:
            for req in self._pending.values():
                identity = (
                    file_change_identity(req.get("params", {}))
                    if req.get("method") == FILE_CHANGE_METHOD
                    else None
                )
                changes = matching_file_change(event, identity) if identity else None
                if changes is not None and changes != req["changes"]:
                    req["changes"] = changes
                    changed = True
        self._notify_approval_change(changed)

    def _emit_events(self, events: Sequence[dict[str, Any]]) -> None:
        cb = self._on_event
        if cb is None:
            return
        for event in events:
            with contextlib.suppress(Exception):
                cb(event)

    def _read_once_locked(self) -> list[dict[str, Any]]:
        if self._client is None:
            return self._connect_locked()
        # A fresh thread can lack a rollout while the socket stays connected.
        if (
            self.thread_id
            and not self._subscribed
            and time.monotonic() >= self._resume_at
        ):
            return self._try_subscribe_locked()
        # Requests held while an approval owned the transport are read here.
        if events := self._read_lineage_locked():
            return events
        idle_deadline = time.monotonic() + _WATCH_IDLE_TIMEOUT
        self._client.wire.deadline = idle_deadline + self._frame_timeout
        try:
            msg = self._client.wire.recv_json(
                deadline=idle_deadline, frame_timeout=self._frame_timeout
            )
        except CodexRpcError as exc:
            if exc.status == "timed_out" and not exc.incomplete:
                return []
            raise
        if "method" in msg:
            self._client.ingest(msg)
            if (
                not self._subscribed
                and msg["method"] == "thread/status/changed"
                and msg.get("params", {}).get("threadId") == self.thread_id
            ):
                return self._try_subscribe_locked()
        ev = self._process_message_locked(msg)
        return [ev] if ev is not None else []

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                with self._lock:
                    was_connected = self._client is not None
                    try:
                        events = self._read_once_locked()
                    except CodexRpcError, OSError:
                        self._disconnect_locked()
                        raise
            except (CodexRpcError, OSError) as exc:
                if not self._stop.is_set():
                    log = _LOG.warning if was_connected else _LOG.debug
                    log("Codex watcher for %s will reconnect: %s", self.thread_id, exc)
                self._stop.wait(_WATCH_RECONNECT_DELAY)
                continue
            if events:
                self._emit_events(events)
            else:
                self._stop.wait(0.01)

    def list_pending(
        self,
        thread_id: str | None = None,
        *,
        view: PendingView = "offer",
        unseen: bool = True,
    ) -> list[dict[str, Any]]:
        """Return the held requests of `thread_id`'s worker, helpers included.

        A request whose thread Codex has not yet described is left out until
        the reader has read it; one whose descent is not shown is marked for
        the human. With `unseen`, a request a reconnect hid keeps its last row,
        marked as answerable only in the worker's pane.
        """
        target = thread_id or self.thread_id
        with self._state_lock:
            if view == "human" and target != self.thread_id:
                return []
            held = [
                (
                    dict(req),
                    self._lineage.belongs(request_thread(req), target),
                    visible and (view != "human" or self._subscribed),
                )
                for requests, visible in (
                    (self._pending, True),
                    (self._unseen if unseen else {}, False),
                )
                for req in requests.values()
                if isinstance(req.get("params"), Mapping)
            ]
        entries = []
        for req, belongs, visible in held:
            if belongs is None and view != "human":
                continue
            entries.append(
                pending_entry(
                    req,
                    changes=req.get("changes", []),
                    view=view,
                    visible=visible,
                    lineage=RequestLineage(belongs=bool(belongs), bound=target),
                )
            )
        return entries

    def unavailable_approval(self, request_id: str | int) -> str | None:
        """Keep the direct approval path from bypassing a reconnect's guard."""
        with self._state_lock:
            key = id_key(request_id)
            if key in self._unseen:
                return NOT_VISIBLE
            replay = self._replaying.get(key)
            if replay is not None and replay[2]:
                return "previous approval response was not confirmed"
            return None

    def get_pending(self, request_id: str | int) -> dict[str, Any] | None:
        """Return the raw pending serverRequest matching `request_id`, if present."""
        key = id_key(request_id)
        with self._state_lock:
            req = self._pending.get(key)
            return dict(req) if req is not None else None

    def answerable_request(
        self, key: _RequestKey, bound: str, occurrence: str | None
    ) -> dict[str, Any]:
        """Read the occurrence that can still be answered on this subscription."""
        with self._state_lock:
            if bound != self.thread_id:
                raise CodexRpcError("refused", "approval belongs to another worker")
            if occurrence is not None and (key, occurrence) in self._ended_approvals:
                raise CodexRpcError("already_settled", "approval is already closed")
            if key in self._unseen:
                raise CodexRpcError("refused", NOT_VISIBLE)
            if not self._subscribed:
                raise CodexRpcError("disconnected", "approval watcher is disconnected")
            pending = self._pending.get(key)
            if pending is None or (
                occurrence is not None and occurrence != pending["occurrence"]
            ):
                raise CodexRpcError(
                    "refused", "approval occurrence is no longer visible"
                )
            if pending["uncertain"]:
                raise CodexRpcError(
                    "uncertain", "previous approval response was not confirmed"
                )
            if self._lineage.belongs(request_thread(pending), bound) is not True:
                raise CodexRpcError(
                    "refused", "approval thread ownership is unverified"
                )
            return dict(pending)

    def file_change_context(self, params: Mapping[str, Any]) -> list[Any]:
        """Correlate changes observed on the pending request's subscribed socket."""
        with self._lock:
            return (
                file_change_events(self._client.events, params)
                if self._client is not None
                else []
            )

    def respond_approval(
        self,
        request_id: str | int,
        decision: str,
        *,
        timeout: float = 15.0,
        capture_followup: bool = True,
        target: ApprovalTarget = _CURRENT_WORKER,
    ) -> dict[str, Any]:
        """Answer a pending approval on the persistent socket and await resolution."""
        emitted: list[dict[str, Any]] = []
        key = id_key(request_id)
        try:
            with self._lock:
                worker = target.bound or self.thread_id
                pending = self.answerable_request(key, worker, target.occurrence)
                client = self._client
                if client is None:
                    raise CodexRpcError(
                        "disconnected", "watcher socket is not connected"
                    )
                thread_id = str(request_thread(pending))
                deadline = time.monotonic() + timeout
                client.wire.deadline = deadline
                self._approval_barrier(client, thread_id, emitted)
                self.answerable_request(key, worker, pending["occurrence"])
                self._send_watched_approval(
                    client,
                    thread_id,
                    key,
                    pending["occurrence"],
                    decision=decision,
                    emitted=emitted,
                )
                post_msg = (
                    self._post_watched_approval(client, thread_id, deadline, emitted)
                    if capture_followup
                    else None
                )
        finally:
            self._emit_events(emitted)
        return {
            "vendor_request_id": pending["id"],
            "thread_id": thread_id,
            "decision": decision,
            "post_approval_message": post_msg,
        }

    def _approval_barrier(
        self, client: CodexRpcClient, thread_id: str, emitted: list[dict[str, Any]]
    ) -> None:
        # Process native resolution already queued on the owning connection.
        before = len(client.events)
        try:
            try:
                client.call("thread/read", {"threadId": thread_id})
            finally:
                for msg in client.events[before:]:
                    if (ev := self._process_message_locked(msg)) is not None:
                        emitted.append(ev)
        except CodexRpcError, OSError:
            self._disconnect_locked()
            raise

    def _send_watched_approval(
        self,
        client: CodexRpcClient,
        thread_id: str,
        key: _RequestKey,
        occurrence: str,
        *,
        decision: str,
        emitted: list[dict[str, Any]],
    ) -> None:
        try:
            client.wire.send_json({"id": key[1], "result": {"decision": decision}})
            self._wait_resolved_locked(client, thread_id, key, occurrence, emitted)
        except (CodexRpcError, OSError) as exc:
            with self._state_lock:
                pending = self._pending.get(key)
                if pending is not None and pending["occurrence"] == occurrence:
                    pending["uncertain"] = True
            self._disconnect_locked()
            raise CodexRpcError(
                "uncertain", f"approval response was not confirmed: {exc}"
            ) from exc

    def _post_watched_approval(
        self,
        client: CodexRpcClient,
        thread_id: str,
        deadline: float,
        emitted: list[dict[str, Any]],
    ) -> str | None:
        try:
            return self._capture_post_approval_locked(
                client, thread_id, deadline, emitted
            )
        except (CodexRpcError, OSError) as exc:
            self._disconnect_locked()
            _LOG.debug(
                "Codex approval confirmed before post-approval transport ended: %s", exc
            )
            return None

    def _wait_resolved_locked(
        self,
        client: CodexRpcClient,
        thread_id: str,
        key: _RequestKey,
        occurrence: str,
        emitted: list[dict[str, Any]],
    ) -> None:
        while True:
            msg = client.wire.recv_json()
            with self._state_lock:
                pending = self._pending.get(key)
            if "method" in msg:
                client.ingest(msg)
            ev = self._process_message_locked(msg)
            if ev is not None:
                emitted.append(ev)
            params = msg.get("params", {})
            req_id = params.get("requestId") if isinstance(params, Mapping) else None
            if (
                msg.get("method") == "serverRequest/resolved"
                and isinstance(params, Mapping)
                and params.get("threadId") == thread_id
                and type(req_id) in (int, str)
                and id_key(req_id) == key
            ):
                if pending is not None and pending["occurrence"] == occurrence:
                    return
                raise CodexRpcError("refused", "approval changed before confirmation")

    def _capture_post_approval_locked(
        self,
        client: CodexRpcClient,
        thread_id: str,
        deadline: float,
        emitted: list[dict[str, Any]],
    ) -> str | None:
        while True:
            msg = recv_until_deadline(client, deadline)
            if msg is None:
                return None
            if "method" in msg:
                client.ingest(msg)
            ev = self._process_message_locked(msg)
            if ev is not None:
                emitted.append(ev)
            state, text = inspect_post_approval_event(msg, thread_id)
            if state != "continue":
                return text

    def stop(self) -> None:
        """Stop the reader thread and close the persistent WebSocket."""
        self._stop.set()
        sock = self._sock
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                sock.close()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        with self._lock:
            self._disconnect_locked()

    def offer_state(
        self, thread: str | None, row: Mapping[str, Any]
    ) -> Literal["hidden", "visible", "ended"] | None:
        identity = _offer_identity(row)
        with self._state_lock:
            if self.thread_id != thread:
                return None
            key = id_key(row["request_id"])
            req = self._unseen.get(key) or self._pending.get(key)
            if req and _offer_identity(format_pending_approval(req)) == identity:
                return "hidden" if key in self._unseen else "visible"
            return "ended" if identity in self._ended else None

    @contextlib.contextmanager
    def pending_snapshot(self, thread: str | None):
        """Keep visible requests stable until the service finishes recording offers."""
        with self._state_lock:
            yield (
                self.list_pending(thread, unseen=False)
                if self.is_subscribed(thread)
                else None
            )

    def set_reconnect_reporter(self, report: Callable[[bool], bool]) -> None:
        with self._state_lock:
            self._reporter = report

    def begin_reconnect(self) -> bool:
        return self._reconnecting.acquire(blocking=False)

    def finish_reconnect(self) -> None:
        self._reconnecting.release()

    def stopping(self) -> bool:
        return self._stop.is_set()

    def stopped_before_retry(self) -> bool:
        return self._stop.wait(_WATCH_RECONNECT_DELAY)

    def report_due(self) -> bool:
        with self._state_lock:
            late = self._reporter is not None
        return late and not self._stop.is_set()

    def retry_after_report(self, ready: bool) -> bool:
        with self._state_lock:
            report = self._reporter
        if report is None:
            # Once its first connection exists, the reader reconnects by itself.
            return not self.is_alive()
        again = report(ready) and not ready
        if not again:
            with self._state_lock:
                if self._reporter is report:
                    self._reporter = None
        return again
