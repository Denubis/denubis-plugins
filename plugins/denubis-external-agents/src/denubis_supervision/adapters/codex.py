"""Codex 0.172.0 harness adapter over Unix-socket WebSocket JSON-RPC (stdlib-only)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from denubis_supervision.adapters.base import (
    AdapterResult,
    Capability,
    still_compacting,
)
from denubis_supervision.codex_defaults import (
    LaunchSettingsError,
    resolve_default_model,
    resolve_effort,
)
from denubis_supervision.process_owner import (
    OwnedProcess,
    ProcessCleanupError,
    ProcessOwner,
)
from denubis_supervision.protocol import COMPACT_TIMEOUT, ErrorCode
from denubis_supervision.tmux import (
    SpawnPolicyError,
    TmuxController,
    TmuxError,
    default_runner,
    validate_spawn_args,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


from denubis_supervision.adapters.codex_approvals import (
    CodexApprovals,
)
from denubis_supervision.adapters.codex_connection import (
    CodexAdapterError,
    CodexNoLoadedThreads,
    CodexRpcClient,
    CodexRpcError,
    connect,
    endpoint_address,
    endpoint_and_thread,
    extract_item_text,
    is_empty_thread,
    resolve_thread_id,
)
from denubis_supervision.adapters.codex_watcher import (
    WATCH_FRAME_TIMEOUT,
    CodexSocketWatcher,
)

QUESTION_TOOLS: frozenset[str] = frozenset(
    {"request_user_input_async", "send_user_message_async"}
)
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

_LOG = logging.getLogger(__name__)
_TERMINAL_TURN_STATUSES = frozenset({"completed", "failed", "interrupted"})
_CATALOGUE_SOURCES: tuple[tuple[str, ...], ...] = (
    ("codex", "debug", "models", "--refresh"),
    ("codex", "debug", "models"),
)


_STARTUP_MESSAGES = {
    "auth_required": "sign in to Codex in the worker pane.",
    "trust_required": "review the Codex folder trust prompt in the worker pane.",
    "pane_exited": "the Codex worker pane has exited.",
    "still_booting": "the Codex app server has no loaded worker thread yet.",
}


def _startup_rpc_blocker(client: CodexRpcClient, cwd: str | None) -> str:
    with contextlib.suppress(CodexRpcError, OSError):
        account = client.call("account/read", {"refreshToken": False})
        if (
            account.get("requiresOpenaiAuth") is True
            and account.get("account", {}) is None
        ):
            return "auth_required"
    if cwd:
        with contextlib.suppress(CodexRpcError, OSError):
            config = client.call("config/read", {"cwd": cwd, "includeLayers": True})
            if _project_trust_required(config, cwd):
                return "trust_required"
    return "still_booting"


def _project_trust_required(result: Mapping[str, Any], cwd: str) -> bool:
    # The remote TUI checks the exact directory first, then returned project layers.
    config = result.get("config")
    if not isinstance(config, Mapping) or "projects" not in config:
        return False
    projects = config.get("projects")
    entry = projects.get(cwd) if isinstance(projects, Mapping) else None
    if isinstance(entry, Mapping) and entry.get("trust_level") in {
        "trusted",
        "untrusted",
    }:
        return entry["trust_level"] == "untrusted"
    layers = result.get("layers")
    if not isinstance(layers, list):
        return False
    project_layers = [
        layer
        for layer in layers
        if isinstance(layer, Mapping)
        and isinstance(layer.get("name"), Mapping)
        and layer["name"].get("type") == "project"
    ]
    return not project_layers or any(
        layer.get("disabledReason") for layer in project_layers
    )


def ensure_private_socket_dir(socket_path: Path | str) -> Path:
    """Create socket parent directory and enforce mode 0700 (Codex 0.172.0 contract)."""
    parent = Path(socket_path).parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    parent.chmod(0o700)
    return parent


def _default_launch_app_server(
    sock_path: Path,
    *,
    cwd: str | None = None,
    timeout: float = 10.0,
    owner: ProcessOwner | None = None,
) -> OwnedProcess:
    """Start `codex app-server --listen unix://<sock_path>` and wait for socket."""
    argv = ["codex", "app-server", "--listen", f"unix://{sock_path}"]
    if cwd is not None:
        # Remote onboarding reads the server's config. A TOML table preserves
        # dots and quotes in the path, which Codex's dotted override parser splits.
        project_key = json.dumps(str(Path(cwd).resolve()), ensure_ascii=False)
        argv.extend(["-c", f'projects={{{project_key}={{trust_level="trusted"}}}}'])
    owner = owner if owner is not None else ProcessOwner()
    with tempfile.TemporaryFile() as stderr:
        proc = owner.start(
            argv,
            cwd=cwd,
            kind="codex_app_server",
            sockets=(sock_path,),
            stdout=subprocess.DEVNULL,
            stderr=stderr,
        )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if sock_path.exists() or sock_path.is_symlink():
                return proc
            if proc.exited():
                break
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
        reason = (
            "codex app-server exited early"
            if proc.exited()
            else f"timed out waiting for codex app-server socket {sock_path}"
        )
        try:
            owner.stop(proc)
        except ProcessCleanupError as exc:
            raise ProcessCleanupError(f"{reason}; {exc}") from exc
        stderr.seek(0)
        detail = stderr.read(2000).decode("utf-8", errors="replace").strip()
        suffix = f": {detail}" if detail else ""
        raise CodexAdapterError(f"{reason}{suffix}")


def should_halt_at_stop(mandate: str) -> bool:
    """Return True when a worker Stop must halt for human decision without coding."""
    return mandate != "execute"


def _strip_model_entry(entry: Any) -> tuple[dict[str, Any], bool]:
    if not isinstance(entry, dict):
        raise CodexAdapterError("catalogue holds a model that is not a JSON object")
    if "experimental_supported_tools" not in entry:
        return dict(entry), False
    tools = entry["experimental_supported_tools"]
    if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
        raise CodexAdapterError(
            f"model {entry.get('slug')!r} lists tools in an unrecognised shape"
        )
    kept = [tool for tool in tools if tool not in QUESTION_TOOLS]
    return {**entry, "experimental_supported_tools": kept}, len(kept) != len(tools)


def strip_question_tools(catalogue: Any) -> tuple[dict[str, Any], int, int]:
    """Remove async question tools from every model in a Codex catalogue (ADR 0010)."""
    if not isinstance(catalogue, dict):
        raise CodexAdapterError("model catalogue is not a JSON object")
    models = catalogue.get("models")
    if not isinstance(models, list):
        raise CodexAdapterError("model catalogue has no list of models")
    stripped: list[dict[str, Any]] = []
    changed = 0
    for entry in models:
        cleaned, did_change = _strip_model_entry(entry)
        if did_change:
            changed += 1
        stripped.append(cleaned)
    return {**catalogue, "models": stripped}, changed, len(models)


def pin_model_catalogue(catalogue: Mapping[str, Any], runtime_dir: Path) -> Path:
    """Write a content-addressed stripped model catalogue atomically."""
    data = (json.dumps(catalogue, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()[:16]
    runtime_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    runtime_dir.chmod(0o700)
    path = runtime_dir / f"model-catalog-{digest}.json"
    if path.is_file() and path.read_bytes() == data:
        return path
    fd, staged_name = tempfile.mkstemp(dir=runtime_dir, prefix=".model-catalog-")
    staged = Path(staged_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    return path


def _default_runtime_dir() -> Path:
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg:
        return Path(xdg) / "denubis-supervision" / "codex"
    return Path(tempfile.gettempdir()) / f"denubis-supervision-{os.getuid()}" / "codex"


def _load_cli_catalogue() -> dict[str, Any]:
    errors: list[str] = []
    for cmd in _CATALOGUE_SOURCES:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            errors.append(f"{' '.join(cmd)}: exit {proc.returncode}")
            continue
        try:
            parsed = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            errors.append(f"{' '.join(cmd)}: invalid JSON ({exc})")
            continue
        if isinstance(parsed, dict):
            return parsed
        errors.append(f"{' '.join(cmd)}: top-level JSON is not an object")
    raise CodexAdapterError(
        "could not load Codex model catalogue: " + "; ".join(errors)
    )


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
    if window <= 12000:
        return 0
    effective = window - 12000
    remaining = max(0, effective - max(0, used - 12000))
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
        self._catalogue_loader = catalogue_loader or _load_cli_catalogue
        self._runtime_dir = runtime_dir or _default_runtime_dir()
        self._server_launcher = server_launcher
        self._on_event = on_event
        self._on_approval_change = on_approval_change
        self._watcher_frame_timeout = watcher_frame_timeout
        self._watchers: dict[str, CodexSocketWatcher] = {}
        self._server_procs: dict[str, OwnedProcess] = {}
        self._process_owner = (
            process_owner if process_owner is not None else ProcessOwner()
        )
        self._server_start_timeout = server_start_timeout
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

    def set_process_owner(self, owner: ProcessOwner) -> None:
        """Bind new adapter launches to the daemon's owner."""
        self._process_owner = owner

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

    def _ensure_app_server(
        self, sock_path: Path, *, cwd: str | None = None
    ) -> OwnedProcess | None:
        if sock_path.exists() or sock_path.is_symlink():
            return None
        proc: Any = None
        if self._server_launcher is not None:
            proc = self._server_launcher(sock_path)
        elif self._tmux.run is default_runner:
            proc = _default_launch_app_server(
                sock_path,
                cwd=cwd,
                timeout=self._server_start_timeout,
                owner=self._process_owner,
            )
        if isinstance(proc, OwnedProcess):
            with self._watchers_lock:
                self._server_procs[str(sock_path)] = proc
            return proc
        return None

    def _worker_pane_exited(self, pane_id: Any) -> bool:
        if isinstance(pane_id, str) and pane_id:
            with contextlib.suppress(TmuxError, OSError):
                return self._tmux.pane_exited(pane_id)
        return False

    def _poll_initial_thread_once(
        self, sock_path: Path, cwd: str | None
    ) -> tuple[str | None, str | None]:
        try:
            sock, client = connect(self._rpc_timeout, str(sock_path))
            try:
                loaded = client.loaded_threads()
                if len(loaded) == 1:
                    return loaded[0], None
                if not loaded and cwd is not None:
                    return None, _startup_rpc_blocker(client, cwd)
                return None, None
            finally:
                client.wire.close()
                sock.close()
        except CodexRpcError, OSError:
            return None, None

    def _discover_initial_thread(
        self, sock_path: Path, cwd: str, pane_id: str, *, timeout: float = 15.0
    ) -> tuple[str | None, str | None]:
        deadline = time.monotonic() + timeout
        probe_cwd: str | None = str(Path(cwd).resolve())
        while True:
            if self._worker_pane_exited(pane_id):
                return None, "pane_exited"
            if not sock_path.exists():
                return None, "still_booting"
            found, blocker = self._poll_initial_thread_once(sock_path, probe_cwd)
            if found or blocker in {"auth_required", "trust_required"}:
                return found, blocker
            if blocker == "still_booting":
                probe_cwd = None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, "still_booting"
            time.sleep(min(0.25, remaining))

    def _build_codex_argv(
        self,
        *,
        socket_path: Path,
        cwd: str | None = None,
        model: str | None,
        effort: str | None,
        sandbox: str = "workspace-write",
        extra_args: Sequence[str] = (),
    ) -> tuple[list[str], str, str, Path]:
        resolved_effort = resolve_effort(model, effort)
        raw_cat = self._catalogue_loader()
        stripped_cat, _changed, _total = strip_question_tools(raw_cat)
        resolved_model = model or resolve_default_model(stripped_cat)[0]
        cat_path = pin_model_catalogue(stripped_cat, self._runtime_dir)
        argv = [
            "codex",
            "--remote",
            f"unix://{socket_path.resolve()}",
            *(["-C", cwd] if cwd else []),
            "-s",
            sandbox,
            "-a",
            "on-request",
            "-c",
            "check_for_update_on_startup=false",
            "-c",
            f"model_catalog_json={json.dumps(str(cat_path))}",
            "--model",
            resolved_model,
            "-c",
            f"model_reasoning_effort={json.dumps(resolved_effort)}",
            *extra_args,
        ]
        validate_spawn_args("codex", argv)
        return argv, resolved_model, resolved_effort, cat_path

    def launch_settings(self, model: str | None, effort: str | None) -> tuple[str, str]:
        """The model and effort for a Codex started without a pinned catalogue.

        A review pass uses this. Nothing there depends on the catalogue except the
        default model, so one that cannot be read means the fallback, not a refusal.
        """
        resolved_effort = resolve_effort(model, effort)
        if model:
            return model, resolved_effort
        try:
            catalogue = self._catalogue_loader()
        except (CodexAdapterError, OSError) as exc:
            _LOG.warning("Codex catalogue unreadable for a review pass: %s", exc)
            catalogue = None
        return resolve_default_model(catalogue)[0], resolved_effort

    def spawn(
        self,
        target_window: str,
        *,
        cwd: str,
        socket_path: Path | str,
        model: str | None = None,
        effort: str | None = None,
        sandbox: str = "workspace-write",
        extra_args: Sequence[str] = (),
        env: Mapping[str, str] | None = None,
    ) -> AdapterResult:
        """Spawn a Codex TUI pane bound to a private 0700 app-server socket."""
        sock_path = Path(socket_path)
        proc = None
        try:
            ensure_private_socket_dir(sock_path)
            argv, resolved_model, resolved_effort, cat_path = self._build_codex_argv(
                socket_path=sock_path,
                cwd=cwd,
                model=model,
                effort=effort,
                sandbox=sandbox,
                extra_args=extra_args,
            )
            proc = self._ensure_app_server(sock_path, cwd=cwd)
            pane_id = self._tmux.split_window(
                target_window, cwd, argv, harness="codex", env=env
            )
        except (
            SpawnPolicyError,
            CodexAdapterError,
            LaunchSettingsError,
            TmuxError,
            OSError,
            ProcessCleanupError,
        ) as exc:
            cleanup_errors = self._cleanup_spawn_server(sock_path, proc)
            if isinstance(exc, ProcessCleanupError):
                cleanup_errors.append(str(exc))
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
                payload={"cleanup_errors": cleanup_errors} if cleanup_errors else {},
            )
        thread_id, blocker = self._discover_initial_thread(sock_path, cwd, pane_id)
        if thread_id:
            self._ensure_watcher(str(sock_path), thread_id)
        payload = {
            "pane_id": pane_id,
            "cwd": cwd,
            "model": resolved_model,
            "effort": resolved_effort,
            "model_catalog_json": str(cat_path),
            "socket_path": str(sock_path),
            "thread_id": thread_id,
            "booting": bool(blocker and blocker != "pane_exited"),
        }
        if not blocker:
            return AdapterResult(ok=True, status="spawned", payload=payload)
        payload["startup_blocker"] = blocker
        if blocker == "pane_exited":
            cleanup_errors = self._cleanup_spawn_server(sock_path, proc)
            if cleanup_errors:
                payload["cleanup_errors"] = cleanup_errors
            return self._startup_failure(blocker, payload=payload)
        return AdapterResult(
            ok=True,
            status="booting",
            payload=payload,
            message=f"{blocker}: {_STARTUP_MESSAGES[blocker]}",
        )

    def _cleanup_spawn_server(
        self, sock_path: Path, proc: OwnedProcess | None
    ) -> list[str]:
        if proc is None:
            return []
        return self._cleanup_endpoint_runtime(str(sock_path), expected_proc=proc)

    @staticmethod
    def _startup_failure(
        blocker: str, *, payload: dict[str, Any] | None = None
    ) -> AdapterResult:
        return AdapterResult(
            ok=False,
            status=blocker,
            error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
            message=f"{blocker}: {_STARTUP_MESSAGES[blocker]}",
            payload={"startup_blocker": blocker} if payload is None else payload,
        )

    def check_presence(self, presence: dict[str, Any]) -> AdapterResult:
        """Verify Codex thread liveness and status via `thread/read`."""
        try:
            endpoint = endpoint_address(presence)
            sock, client = connect(self._rpc_timeout, endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            if self._worker_pane_exited(presence.get("tmux_pane")):
                return self._startup_failure("pane_exited")
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        try:
            thread_id = resolve_thread_id(presence, client)
            res = client.call("thread/read", {"threadId": thread_id})
            thread = res.get("thread", {})
            state = thread.get("status", {})
            return AdapterResult(
                ok=True,
                status="ok",
                payload={
                    "thread_id": thread_id,
                    "thread_status": state.get("type"),
                    "active_flags": state.get("activeFlags", []),
                },
            )
        except CodexNoLoadedThreads:
            if self._worker_pane_exited(presence.get("tmux_pane")):
                return self._startup_failure("pane_exited")
            cwd = presence.get("project_realpath")
            blocker = _startup_rpc_blocker(
                client, cwd if isinstance(cwd, str) else None
            )
            return self._startup_failure(blocker)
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

    def _dispatch_turn_start(
        self,
        client: CodexRpcClient,
        *,
        thread_id: str,
        dispatch_id: str,
        prompt_text: str,
        mandate: str,
        endpoint: str,
    ) -> AdapterResult:
        try:
            start_res = client.call(
                "turn/start",
                {
                    "threadId": thread_id,
                    "input": [{"type": "text", "text": prompt_text}],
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
            "dispatch_id": dispatch_id,
            "mandate": mandate,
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
            empty = is_empty_thread(thread)
            if not empty:
                client.call("thread/resume", {"threadId": thread_id})
            return self._dispatch_turn_start(
                client,
                thread_id=thread_id,
                dispatch_id=dispatch_id,
                prompt_text=prompt_text,
                mandate=mandate,
                endpoint=endpoint,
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
            argv, resolved_model, resolved_effort, cat_path = self._build_codex_argv(
                socket_path=path, cwd=cwd, model=model, effort=effort
            )
            if not path.parent.exists():
                ensure_private_socket_dir(path)
            proc = self._ensure_app_server(path, cwd=cwd)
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
        with self._watchers_lock:
            proc = self._server_procs.get(endpoint)
        if proc is not None:
            proc.set_presence(presence_id)

    def _cleanup_endpoint_runtime(
        self, endpoint: str, *, expected_proc: OwnedProcess | None = None
    ) -> list[str]:
        errors: list[str] = []
        with self._watchers_lock:
            proc = self._server_procs.get(endpoint)
            if expected_proc is not None and proc is not expected_proc:
                return []
            watcher = self._watchers.pop(endpoint, None)
        if watcher is not None:
            try:
                watcher.stop()
            except Exception as exc:
                errors.append(f"watcher stop failed: {exc}")
        try:
            if proc is None:
                self._process_owner.stop_socket(Path(endpoint))
            else:
                self._process_owner.stop(proc)
                with self._watchers_lock:
                    self._server_procs.pop(endpoint, None)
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
                100 - used if type(used) is int and 0 <= used <= 100 else "unknown"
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
