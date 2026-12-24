"""Codex 0.172.0 harness adapter over Unix-socket WebSocket JSON-RPC (stdlib-only)."""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from denubis_supervision.adapters.base import (
    AdapterResult,
    Capability,
    still_compacting,
)
from denubis_supervision.adapters.codex_approvals import CodexApprovals
from denubis_supervision.adapters.codex_connection import (
    CodexAdapterError,
    CodexRpcClient,
    CodexRpcError,
    connect,
    endpoint_address,
    endpoint_and_thread,
    extract_item_text,
    is_empty_thread,
    resolve_thread_id,
)
from denubis_supervision.adapters.codex_launch import (
    CodexLaunch,
    CodexOptions,
    default_runtime_dir,
    ensure_private_socket_dir,
    load_cli_catalogue,
)
from denubis_supervision.adapters.codex_watcher import (
    WATCH_FRAME_TIMEOUT,
    CodexSocketWatcher,
)
from denubis_supervision.codex_defaults import LaunchSettingsError
from denubis_supervision.process_owner import (
    OwnedProcess,
    ProcessCleanupError,
    ProcessOwner,
)
from denubis_supervision.protocol import COMPACT_TIMEOUT, ErrorCode
from denubis_supervision.tmux import SpawnPolicyError, TmuxController, TmuxError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

CODEX_CAPABILITIES: frozenset[Capability] = frozenset(
    {
        Capability.PRESENCE,
        Capability.SEND,
        Capability.WAKE,
        Capability.STATUS,
        Capability.TAIL,
        Capability.NEW,
        Capability.STEER,
        Capability.INTERRUPT,
        Capability.COMPACT,
        Capability.APPROVE,
        Capability.QUOTA,
        Capability.CONTEXT,
    }
)

_RESERVED_TOKENS = 12000
_FULL_PERCENT = 100


@dataclass(frozen=True, kw_only=True)
class _Dispatch:
    dispatch_id: str
    prompt_text: str
    mandate: str


def _find_active_turn_id(thread: Mapping[str, Any]) -> str | None:
    status = thread.get("status", {})
    if not isinstance(status, Mapping) or status.get("type") != "active":
        return None
    turns = thread.get("turns", [])
    if not isinstance(turns, list) or not turns:
        return None
    last = turns[-1]
    if isinstance(last, Mapping) and last.get("status") == "inProgress":
        turn_id = last.get("id")
        return str(turn_id) if isinstance(turn_id, str) and turn_id else None
    return None


def _context_percent_left(usage: Mapping[str, Any] | None) -> int | str:
    if not isinstance(usage, Mapping):
        return "unknown"
    last = usage.get("last")
    used = last.get("totalTokens") if isinstance(last, Mapping) else None
    window = usage.get("modelContextWindow")
    if type(used) is not int or type(window) is not int or used < 0 or window <= 0:
        return "unknown"
    if window <= _RESERVED_TOKENS:
        return 0
    effective = window - _RESERVED_TOKENS
    remaining = max(0, effective - max(0, used - _RESERVED_TOKENS))
    return (200 * remaining + effective) // (2 * effective)


class CodexAdapter:
    """Codex 0.172.0 harness adapter backed by `codex app-server` JSON-RPC."""

    harness: str = "codex"
    capabilities: frozenset[Capability] = CODEX_CAPABILITIES

    def __init__(
        self,
        *,
        tmux: TmuxController | None = None,
        rpc_timeout: float = 15.0,
        compact_timeout: float = COMPACT_TIMEOUT,
        settle_seconds: float = 0.2,
        post_approval_timeout: float = 15.0,
        catalogue_loader: Callable[[], dict[str, Any]] | None = None,
        runtime_dir: Path | None = None,
        server_launcher: Callable[[Path], Any] | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_approval_change: Callable[[], None] | None = None,
        watcher_frame_timeout: float = WATCH_FRAME_TIMEOUT,
        process_owner: ProcessOwner | None = None,
        server_start_timeout: float = 10.0,
    ) -> None:
        self._tmux = tmux or TmuxController()
        self._rpc_timeout = rpc_timeout
        self._compact_timeout = compact_timeout
        self._settle_seconds = settle_seconds
        self._on_event = on_event
        self._on_approval_change = on_approval_change
        self._watcher_frame_timeout = watcher_frame_timeout
        self._watchers: dict[str, CodexSocketWatcher] = {}
        self._watchers_lock = threading.Lock()
        self._approvals = CodexApprovals(
            get_live_watcher=self._get_live_watcher,
            rpc_timeout=rpc_timeout,
            settle_seconds=settle_seconds,
            post_approval_timeout=post_approval_timeout,
        )
        self.pending_for_listing = self._approvals.pending_for_listing
        self.recorded_requests = self._approvals.recorded_requests
        self.human_approval_requests = self._approvals.human_approval_requests
        self.human_answer_approval = self._approvals.human_answer_approval
        self.pending_approvals = self._approvals.pending_approvals
        self.approve = self._approvals.approve

        self._launch = CodexLaunch(
            tmux=self._tmux,
            rpc_timeout=rpc_timeout,
            catalogue_loader=catalogue_loader or load_cli_catalogue,
            runtime_dir=runtime_dir or default_runtime_dir(),
            server_launcher=server_launcher,
            server_start_timeout=server_start_timeout,
            process_owner=process_owner
            if process_owner is not None
            else ProcessOwner(),
            ensure_watcher=self._ensure_watcher,
            cleanup_spawn_server=self._cleanup_spawn_server,
        )
        self.spawn = self._launch.spawn
        self.launch_settings = self._launch.launch_settings
        self.check_presence = self._launch.check_presence

    def set_event_callback(self, cb: Callable[[dict[str, Any]], None] | None) -> None:
        """Attach or replace the asynchronous watcher event callback."""
        self._on_event = cb
        with self._watchers_lock:
            watchers = list(self._watchers.values())
        for watcher in watchers:
            watcher.set_event_callback(cb)

    def set_approval_change_callback(self, cb: Callable[[], None] | None) -> None:
        """Attach the service's approval snapshot notification callback."""
        self._on_approval_change = cb

    def _notify_approval_change(self) -> None:
        cb = self._on_approval_change
        if cb is not None:
            cb()

    def _get_live_watcher(self, endpoint: str) -> CodexSocketWatcher | None:
        with self._watchers_lock:
            watcher = self._watchers.get(endpoint)
        if watcher is not None and watcher.is_alive():
            return watcher
        return None

    def has_live_subscription(self, presence: Mapping[str, Any]) -> bool:
        endpoint = presence.get("endpoint_addr")
        thread_id = presence.get("vendor_session_id")
        watcher = self._get_live_watcher(endpoint) if endpoint else None
        return bool(thread_id and watcher and watcher.is_subscribed(thread_id))

    def is_helper_thread(self, presence: Mapping[str, Any], thread_id: Any) -> bool:
        """True only when Codex's records show `thread_id` is the worker's helper.

        A thread with no record, the worker's own thread, or a worker whose
        session is not yet known is not shown to be a helper.
        """
        endpoint = presence.get("endpoint_addr")
        bound = presence.get("vendor_session_id")
        watcher = self._get_live_watcher(endpoint) if endpoint else None
        if watcher is None or not bound or not thread_id or thread_id == bound:
            return False
        return watcher.belongs(thread_id, bound)

    def retry_permission_watch(
        self, presence: Mapping[str, Any], report: Callable[[bool], bool]
    ) -> None:
        """Reconnect the worker's reader, telling `report` what each attempt saw.

        `report` returns whether the outage is still worth watching. The
        worker's one reconnect loop stops when it is not, or once subscribed.
        """
        endpoint = presence["endpoint_addr"]
        thread_id = presence.get("vendor_session_id")
        if not thread_id:
            report(False)
            return
        self._keep_watching(endpoint, thread_id, report)

    def offer_state(
        self, presence: Mapping[str, Any], row: Mapping[str, Any]
    ) -> Literal["hidden", "visible", "ended"] | None:
        endpoint = presence.get("endpoint_addr")
        watcher = self._get_live_watcher(endpoint) if endpoint else None
        if not watcher:
            return None
        return watcher.offer_state(presence.get("vendor_session_id"), row)

    @contextlib.contextmanager
    def pending_snapshot(self, presence: Mapping[str, Any]):
        """None means the watcher cannot currently verify the request list."""
        endpoint = presence.get("endpoint_addr")
        watcher = self._get_live_watcher(endpoint) if endpoint else None
        if watcher is None:
            yield None
            return
        thread = presence.get("vendor_session_id")
        with watcher.pending_snapshot(thread) as snapshot:
            yield snapshot

    def watch_bound_worker(self, presence: Mapping[str, Any]) -> None:
        endpoint = presence.get("endpoint_addr")
        thread_id = presence.get("vendor_session_id")
        if endpoint and thread_id and not self.has_live_subscription(presence):
            self._keep_watching(endpoint, thread_id)

    def _keep_watching(
        self,
        endpoint: str,
        thread_id: str,
        report: Callable[[bool], bool] | None = None,
    ) -> None:
        """Start the worker's one reconnect loop unless it is already running."""
        watcher = self._reserve_reader(endpoint, thread_id)
        if report is not None:
            watcher.set_reconnect_reporter(report)
        self._start_reconnect(endpoint, watcher, thread_id)

    def _start_reconnect(
        self, endpoint: str, watcher: CodexSocketWatcher, thread_id: str
    ) -> None:
        if watcher.begin_reconnect():
            threading.Thread(
                target=self._reconnect,
                args=(endpoint, watcher, thread_id),
                name=f"codex-reconnect:{endpoint}",
                daemon=True,
            ).start()

    def _reconnect(
        self, endpoint: str, watcher: CodexSocketWatcher, thread_id: str
    ) -> None:
        try:
            while self._reconnect_once(endpoint, watcher, thread_id):
                if watcher.stopped_before_retry():
                    return
        finally:
            watcher.finish_reconnect()
        if watcher.report_due():
            # A report was asked for as this loop was finishing.
            self._start_reconnect(endpoint, watcher, thread_id)

    def _reconnect_once(
        self, endpoint: str, watcher: CodexSocketWatcher, thread_id: str
    ) -> bool:
        """Make one attempt; return whether the loop should try again."""
        if watcher.stopping():
            return False
        if not watcher.is_subscribed(thread_id):
            self._subscribe(watcher, thread_id)
        with self._watchers_lock:
            if self._watchers.get(endpoint) is not watcher:
                return False
        return watcher.retry_after_report(watcher.is_subscribed(thread_id))

    def _reserve_reader(self, endpoint: str, thread_id: str) -> CodexSocketWatcher:
        # Reserve the reader before bind returns so sends and retirement share it.
        with self._watchers_lock:
            watcher = self._watchers.get(endpoint)
            if watcher is None:
                watcher = self._watchers[endpoint] = CodexSocketWatcher(
                    endpoint,
                    thread_id,
                    on_event=self._on_event,
                    on_approval_change=self._notify_approval_change,
                    rpc_timeout=self._rpc_timeout,
                    frame_timeout=self._watcher_frame_timeout,
                )
        return watcher

    def _ensure_watcher(
        self, endpoint: str, thread_id: str
    ) -> CodexSocketWatcher | None:
        if not thread_id:
            return None
        return self._subscribe(self._reserve_reader(endpoint, thread_id), thread_id)

    @staticmethod
    def _subscribe(
        watcher: CodexSocketWatcher, thread_id: str
    ) -> CodexSocketWatcher | None:
        try:
            if watcher.is_alive():
                watcher.ensure_subscribed(thread_id)
            else:
                watcher.start()
        except CodexRpcError, OSError:
            return None
        return watcher if watcher.is_subscribed(thread_id) else None

    def _dispatch_turn_start(
        self,
        client: CodexRpcClient,
        *,
        thread_id: str,
        endpoint: str,
        dispatch: _Dispatch,
    ) -> AdapterResult:
        try:
            start_res = client.call(
                "turn/start",
                {
                    "threadId": thread_id,
                    "input": [{"type": "text", "text": dispatch.prompt_text}],
                },
            )
        except CodexRpcError as exc:
            if exc.status in {"timed_out", "disconnected"}:
                return AdapterResult(
                    ok=False,
                    status="uncertain",
                    error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                    message=str(exc),
                )
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        turn = start_res.get("turn", {})
        subscribed = self._ensure_watcher(endpoint, thread_id) is not None
        payload: dict[str, Any] = {
            "dispatch_id": dispatch.dispatch_id,
            "mandate": dispatch.mandate,
            "thread_id": thread_id,
            "turn_id": turn.get("id"),
            "subscribed": subscribed,
        }
        if not subscribed:
            payload["warning"] = "Post-start reader subscription pending"
        return AdapterResult(ok=True, status="confirmed", payload=payload)

    def send(
        self,
        presence: dict[str, Any],
        *,
        dispatch_id: str,
        prompt_text: str,
        mandate: str,
    ) -> AdapterResult:
        """Start a turn on an idle Codex thread; refuse if busy (zero mutation)."""
        return self._start_turn(
            presence,
            _Dispatch(
                dispatch_id=dispatch_id, prompt_text=prompt_text, mandate=mandate
            ),
        )

    def _start_turn(
        self, presence: dict[str, Any], dispatch: _Dispatch, *, alone: bool = False
    ) -> AdapterResult:
        try:
            endpoint = endpoint_address(presence)
            sock, client = connect(self._rpc_timeout, endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        try:
            thread_id = resolve_thread_id(presence, client)
            read_res = client.call("thread/read", {"threadId": thread_id})
            thread = read_res.get("thread", {})
            state = thread.get("status", {}).get("type")
            if state == "systemError":
                return AdapterResult(
                    ok=False,
                    status="system_error",
                    error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                    message="Codex reported thread status systemError.",
                    payload={"thread_status": state},
                )
            if state != "idle":
                return AdapterResult(
                    ok=False,
                    status="refused",
                    busy=state == "active",
                    error_code=ErrorCode.REFUSED.value,
                    message="thread is busy; use steer or wait for Stop",
                )
            if alone and client.user_conversations() != [thread_id]:
                return AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.REFUSED.value,
                    message="the app server does not show this conversation alone",
                )
            empty = is_empty_thread(thread)
            if not empty:
                client.call("thread/resume", {"threadId": thread_id})
            return self._dispatch_turn_start(
                client, thread_id=thread_id, endpoint=endpoint, dispatch=dispatch
            )
        except (CodexAdapterError, CodexRpcError) as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        finally:
            client.wire.close()
            sock.close()

    def wake(self, presence: dict[str, Any], *, pointer: str) -> AdapterResult:
        """Wake an idle Codex supervisor with the supervision message."""
        return self.send(
            presence,
            dispatch_id="wake",
            prompt_text=pointer,
            mandate="investigate",
        )

    def wake_alone(self, presence: dict[str, Any], *, pointer: str) -> AdapterResult:
        """Wake an idle conversation, unless a person has another one loaded.

        After a clear the server shows the cleared conversation and the new one, until
        it unloads the first a minute later.
        """
        dispatch = _Dispatch(
            dispatch_id="wake", prompt_text=pointer, mandate="investigate"
        )
        return self._start_turn(presence, dispatch, alone=True)

    def tail(self, presence: dict[str, Any], *, limit: int = 20) -> AdapterResult:
        """Read recent conversation items via `thread/items/list`."""
        try:
            endpoint, thread_id = endpoint_and_thread(presence)
            sock, client = connect(self._rpc_timeout, endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        try:
            res = client.call(
                "thread/items/list",
                {"threadId": thread_id, "limit": limit, "sortDirection": "desc"},
            )
            entries = res.get("data", [])
            items = []
            for entry in reversed(entries):
                item = entry.get("item", entry) if isinstance(entry, dict) else {}
                items.append(
                    {
                        "id": item.get("id"),
                        "type": item.get("type"),
                        "text": extract_item_text(item),
                    }
                )
            return AdapterResult(
                ok=True,
                status="ok",
                payload={"thread_id": thread_id, "items": items},
            )
        except CodexRpcError as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        finally:
            client.wire.close()
            sock.close()

    def new(
        self,
        presence: dict[str, Any],
        *,
        cwd: str,
        model: str | None = None,
        effort: str | None = None,
    ) -> AdapterResult:
        """Respawn TUI with fresh cwd/model/effort and diff `thread/loaded/list`."""
        pane_id = presence.get("tmux_pane")
        if not isinstance(pane_id, str) or not pane_id:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="presence missing tmux_pane for respawn",
            )
        proc = None
        try:
            endpoint, _old_thread = endpoint_and_thread(presence)
            path = Path(endpoint)
            argv, resolved_model, resolved_effort, cat_path = (
                self._launch.build_codex_argv(
                    socket_path=path,
                    cwd=cwd,
                    options=CodexOptions(model=model, effort=effort),
                )
            )
            if not path.parent.exists():
                ensure_private_socket_dir(path)
            proc = self._launch.ensure_app_server(path, cwd=cwd)
            if proc is not None:
                self.record_presence_owner(endpoint, presence["presence_id"])
            sock, client = connect(self._rpc_timeout, endpoint)
            try:
                before = set(client.loaded_threads())
                self._tmux.respawn_pane(pane_id, cwd, argv, harness="codex")
                new_ids = self._await_new_loaded_thread(client, before)
            finally:
                client.wire.close()
                sock.close()
            if len(new_ids) != 1:
                raise CodexAdapterError(
                    f"expected exactly 1 new loaded thread after respawn, "
                    f"observed {len(new_ids)}: {sorted(new_ids)}"
                )
        except (
            SpawnPolicyError,
            CodexAdapterError,
            CodexRpcError,
            LaunchSettingsError,
            OSError,
            ProcessCleanupError,
            TmuxError,
        ) as exc:
            errors = self._cleanup_spawn_server(path, proc) if proc is not None else []
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
                payload={"cleanup_errors": errors} if errors else {},
            )
        new_thread_id = next(iter(new_ids))
        # Bind may already be retrying the previous thread on this socket.
        with self._watchers_lock:
            previous = self._watchers.pop(endpoint, None)
        if previous is not None:
            previous.stop()
        self._ensure_watcher(endpoint, new_thread_id)
        return AdapterResult(
            ok=True,
            status="ok",
            payload={
                "thread_id": new_thread_id,
                "cwd": cwd,
                "model": resolved_model,
                "effort": resolved_effort,
                "model_catalog_json": str(cat_path),
            },
        )

    def _await_new_loaded_thread(
        self, client: CodexRpcClient, before: set[str]
    ) -> set[str]:
        deadline = min(client.wire.deadline, time.monotonic() + 2.0)
        while time.monotonic() < deadline:
            after = set(client.loaded_threads())
            diff = after - before
            if diff:
                return diff
            time.sleep(0.05)
        return set(client.loaded_threads()) - before

    def steer(self, presence: dict[str, Any], *, message: str) -> AdapterResult:
        """Steer an active in-progress turn via `turn/steer`."""
        try:
            endpoint, thread_id = endpoint_and_thread(presence)
            sock, client = connect(self._rpc_timeout, endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        try:
            resumed = client.call("thread/resume", {"threadId": thread_id})
            turn_id = _find_active_turn_id(resumed.get("thread", {}))
            if turn_id is None:
                return AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.REFUSED.value,
                    message="no active inProgress turn to steer",
                )
            res = client.call(
                "turn/steer",
                {
                    "threadId": thread_id,
                    "expectedTurnId": turn_id,
                    "input": [{"type": "text", "text": message}],
                },
            )
            return AdapterResult(
                ok=True,
                status="ok",
                payload={"thread_id": thread_id, "turn_id": res.get("turnId", turn_id)},
            )
        except CodexRpcError as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        finally:
            client.wire.close()
            sock.close()

    def interrupt(self, presence: dict[str, Any]) -> AdapterResult:
        """Interrupt an active in-progress turn via `turn/interrupt`."""
        try:
            endpoint, thread_id = endpoint_and_thread(presence)
            sock, client = connect(self._rpc_timeout, endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        try:
            resumed = client.call("thread/resume", {"threadId": thread_id})
            turn_id = _find_active_turn_id(resumed.get("thread", {}))
            if turn_id is None:
                return AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.REFUSED.value,
                    message="no active inProgress turn to interrupt",
                )
            client.call("turn/interrupt", {"threadId": thread_id, "turnId": turn_id})
            return AdapterResult(
                ok=True,
                status="ok",
                payload={"thread_id": thread_id, "turn_id": turn_id},
            )
        except CodexRpcError as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        finally:
            client.wire.close()
            sock.close()

    def compact(self, presence: dict[str, Any]) -> AdapterResult:
        """Compact thread; confirm via contextCompaction+turn/completed or compacted."""
        deadline = time.monotonic() + self._compact_timeout
        try:
            endpoint, thread_id = endpoint_and_thread(presence)
            sock, client = connect(self._rpc_timeout, endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        started = False
        try:
            client.call("thread/resume", {"threadId": thread_id})
            start_idx = len(client.events)
            client.call("thread/compact/start", {"threadId": thread_id})
            started = True
            client.wire.deadline = deadline
            outcome = self._wait_compact_confirmation(client, thread_id, start_idx)
            return AdapterResult(
                ok=True,
                status="ok",
                payload={"thread_id": thread_id, "outcome": outcome},
            )
        except CodexRpcError as exc:
            if started and exc.status == "timed_out":
                return still_compacting(self._compact_timeout, {"thread_id": thread_id})
            if exc.status in {"timed_out", "disconnected"}:
                return AdapterResult(
                    ok=False,
                    status="uncertain",
                    error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                    message=str(exc),
                )
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        finally:
            client.wire.close()
            sock.close()

    def _wait_compact_confirmation(
        self, client: CodexRpcClient, thread_id: str, start_idx: int
    ) -> str:
        saw_compaction_item = False
        idx = start_idx
        while True:
            for event in client.events[idx:]:
                result = self._check_compact_event(
                    event, thread_id, saw_compaction_item
                )
                if result == "item":
                    saw_compaction_item = True
                elif result == "compacted":
                    return "compacted"
            idx = len(client.events)
            client.ingest(client.wire.recv_json())

    def _check_compact_event(
        self,
        event: Mapping[str, Any],
        thread_id: str,
        saw_compaction_item: bool,
    ) -> str | None:
        params = event.get("params", {})
        if params.get("threadId") != thread_id:
            return None
        method = event.get("method")
        if method == "thread/compacted":
            return "compacted"
        if (
            method in {"item/started", "item/completed"}
            and isinstance(params.get("item"), Mapping)
            and params["item"].get("type") == "contextCompaction"
        ):
            return "item"
        if method == "turn/completed":
            turn = params.get("turn", {})
            status = turn.get("status")
            if status == "completed" and saw_compaction_item:
                return "compacted"
            if status in {"failed", "interrupted"}:
                raise CodexRpcError("refused", f"compaction turn {status}")
        if method == "error" and not params.get("willRetry", False):
            raise CodexRpcError("refused", "compaction failed with error notification")
        return None

    def record_presence_owner(self, endpoint: str, presence_id: str) -> None:
        """Associate a newly registered presence with its app-server."""
        proc = self._launch.server_for(endpoint)
        if proc is None:
            self._launch.process_owner.assign_socket(Path(endpoint), presence_id)
        else:
            proc.set_presence(presence_id)

    def _cleanup_spawn_server(
        self, sock_path: Path, proc: OwnedProcess | None
    ) -> list[str]:
        if proc is None:
            return []
        return self._cleanup_endpoint_runtime(str(sock_path), expected_proc=proc)

    def _cleanup_endpoint_runtime(
        self, endpoint: str, *, expected_proc: OwnedProcess | None = None
    ) -> list[str]:
        errors: list[str] = []
        with self._watchers_lock:
            # Keep the watcher stable across the server check and removal.
            proc = self._launch.server_for(endpoint)
            if expected_proc is not None and proc is not expected_proc:
                return []
            watcher = self._watchers.pop(endpoint, None)
        if watcher is not None:
            try:
                watcher.stop()
            except Exception as exc:
                errors.append(f"watcher stop failed: {exc}")
        try:
            self._launch.stop_server(endpoint, proc)
        except ProcessCleanupError as exc:
            errors.append(str(exc))
        return errors

    def close_watchers(self) -> None:
        with self._watchers_lock:
            watchers = tuple(self._watchers.values())
            self._watchers.clear()
        for watcher in watchers:
            watcher.stop()

    def retire(
        self, presence: Mapping[str, Any], *, kill_pane: bool = True
    ) -> AdapterResult:
        """Stop watcher, terminate owned app-server across restarts, close pane."""
        cleanup_errors: list[str] = []
        endpoint = presence.get("endpoint_addr")
        if isinstance(endpoint, str) and endpoint:
            cleanup_errors.extend(self._cleanup_endpoint_runtime(endpoint))
        pane_id = presence.get("tmux_pane")
        if kill_pane and isinstance(pane_id, str) and pane_id:
            try:
                self._tmux.kill_pane(pane_id)
            except (TmuxError, OSError) as exc:
                cleanup_errors.append(f"kill_pane {pane_id} failed: {exc}")
        return AdapterResult(
            ok=len(cleanup_errors) == 0,
            status="retired" if not cleanup_errors else "partial_cleanup",
            error_code=ErrorCode.SERVICE_UNAVAILABLE.value if cleanup_errors else None,
            message="; ".join(cleanup_errors) if cleanup_errors else None,
            payload={
                "pane_id": pane_id,
                "endpoint_addr": endpoint,
                "cleanup_errors": cleanup_errors,
            },
        )

    def quota(self, presence: dict[str, Any]) -> AdapterResult:
        """Read weekly quota snapshot via `account/rateLimits/read`."""
        try:
            endpoint, _thread_id = endpoint_and_thread(presence)
            sock, client = connect(self._rpc_timeout, endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        try:
            res = client.call("account/rateLimits/read", {})
            snapshot = res.get("rateLimits", {})
            weekly = _extract_weekly_window(snapshot)
            if weekly is None:
                return AdapterResult(
                    ok=True,
                    status="ok",
                    payload={
                        "weekly_percent_left": "unknown",
                        "resets_at": "unknown",
                    },
                )
            used = weekly.get("usedPercent")
            left: int | str = (
                _FULL_PERCENT - used
                if type(used) is int and 0 <= used <= _FULL_PERCENT
                else "unknown"
            )
            return AdapterResult(
                ok=True,
                status="ok",
                payload={
                    "weekly_percent_left": left,
                    "resets_at": weekly.get("resetsAt"),
                },
            )
        except CodexRpcError as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        finally:
            client.wire.close()
            sock.close()

    def context(self, presence: dict[str, Any]) -> AdapterResult:
        """Read remaining context percentage from `thread/tokenUsage/updated`."""
        try:
            endpoint, thread_id = endpoint_and_thread(presence)
            sock, client = connect(self._rpc_timeout, endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        try:
            client.call("thread/resume", {"threadId": thread_id})
            client.drain(self._settle_seconds)
            usage = _latest_token_usage(client.events, thread_id)
            window = (
                usage["modelContextWindow"]
                if isinstance(usage, Mapping)
                and type(usage.get("modelContextWindow")) is int
                and usage["modelContextWindow"] > 0
                else "unknown"
            )
            return AdapterResult(
                ok=True,
                status="ok",
                payload={
                    "thread_id": thread_id,
                    "window": window,
                    "percent_left": _context_percent_left(usage),
                    "token_usage": usage,
                },
            )
        except CodexRpcError as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        finally:
            client.wire.close()
            sock.close()


def _extract_weekly_window(snapshot: Any) -> Mapping[str, Any] | None:
    if not isinstance(snapshot, Mapping):
        return None
    windows = [
        win
        for name in ("primary", "secondary")
        if isinstance(win := snapshot.get(name), Mapping)
        and win.get("windowDurationMins") == 7 * 24 * 60
    ]
    return windows[0] if len(windows) == 1 else None


def _latest_token_usage(
    events: Sequence[Mapping[str, Any]], thread_id: str
) -> Mapping[str, Any] | None:
    usage: Mapping[str, Any] | None = None
    for event in events:
        params = event.get("params", {})
        if params.get("threadId") != thread_id:
            continue
        method = event.get("method")
        if method in {"thread/compacted", "thread/settings/updated"} or (
            method in {"item/started", "item/completed"}
            and isinstance(params.get("item"), Mapping)
            and params["item"].get("type") == "contextCompaction"
        ):
            usage = None
        if method == "thread/tokenUsage/updated" and isinstance(
            params.get("tokenUsage"), Mapping
        ):
            usage = params["tokenUsage"]
    return usage
