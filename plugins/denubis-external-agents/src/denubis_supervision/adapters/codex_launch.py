"""Codex model catalogues, private sockets, app servers and worker startup."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import secrets
import subprocess
import tempfile
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.adapters.codex_connection import (
    CodexAdapterError,
    CodexNoLoadedThreads,
    CodexRpcClient,
    CodexRpcError,
    connect,
    endpoint_address,
    resolve_thread_id,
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
from denubis_supervision.protocol import ErrorCode
from denubis_supervision.tmux import (
    SpawnPolicyError,
    TmuxController,
    TmuxError,
    default_runner,
    validate_spawn_args,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

QUESTION_TOOLS: frozenset[str] = frozenset(
    {"request_user_input_async", "send_user_message_async"}
)
_LOG = logging.getLogger(__name__)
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


@dataclass(frozen=True, kw_only=True)
class CodexOptions:
    model: str | None
    effort: str | None
    sandbox: str = "workspace-write"
    extra_args: Sequence[str] = ()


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


def default_runtime_dir() -> Path:
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg:
        return Path(xdg) / "denubis-supervision" / "codex"
    return Path(tempfile.gettempdir()) / f"denubis-supervision-{os.getuid()}" / "codex"


def load_cli_catalogue() -> dict[str, Any]:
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


def private_socket_path() -> Path:
    sock_dir = Path(tempfile.gettempdir()) / f"denubis-codexw-{os.getuid()}"
    sock_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    sock_dir.chmod(0o700)
    token = secrets.token_hex(6)
    return sock_dir / f"codexw-{os.getpid()}-{token}.sock"


@dataclass(kw_only=True, eq=False)
class CodexLaunch:
    """Start and probe workers using the adapter's process owner."""

    tmux: TmuxController
    rpc_timeout: float
    catalogue_loader: Callable[[], dict[str, Any]]
    runtime_dir: Path
    server_launcher: Callable[[Path], Any] | None
    server_start_timeout: float
    process_owner: ProcessOwner
    ensure_watcher: Callable[[str, str], object]
    cleanup_spawn_server: Callable[[Path, OwnedProcess | None], list[str]]
    _server_procs: dict[str, OwnedProcess] = field(init=False, default_factory=dict)
    _servers_lock: threading.Lock = field(init=False, default_factory=threading.Lock)

    def server_for(self, endpoint: str) -> OwnedProcess | None:
        with self._servers_lock:
            return self._server_procs.get(endpoint)

    def stop_server(self, endpoint: str, proc: OwnedProcess | None) -> None:
        """Stop the selected process before forgetting its registration."""
        if proc is None:
            self.process_owner.stop_socket(Path(endpoint))
        else:
            self.process_owner.stop(proc)
            with self._servers_lock:
                self._server_procs.pop(endpoint, None)

    def ensure_app_server(
        self, sock_path: Path, *, cwd: str | None = None
    ) -> OwnedProcess | None:
        if sock_path.exists() or sock_path.is_symlink():
            return None
        proc: Any = None
        if self.server_launcher is not None:
            proc = self.server_launcher(sock_path)
        elif self.tmux.run is default_runner:
            proc = _default_launch_app_server(
                sock_path,
                cwd=cwd,
                timeout=self.server_start_timeout,
                owner=self.process_owner,
            )
        if isinstance(proc, OwnedProcess):
            with self._servers_lock:
                self._server_procs[str(sock_path)] = proc
            return proc
        return None

    def _worker_pane_exited(self, pane_id: Any) -> bool:
        if isinstance(pane_id, str) and pane_id:
            with contextlib.suppress(TmuxError, OSError):
                return self.tmux.pane_exited(pane_id)
        return False

    def _poll_initial_thread_once(
        self, sock_path: Path, cwd: str | None
    ) -> tuple[str | None, str | None]:
        try:
            sock, client = connect(self.rpc_timeout, str(sock_path))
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

    def build_codex_argv(
        self, *, socket_path: Path, cwd: str | None = None, options: CodexOptions
    ) -> tuple[list[str], str, str, Path]:
        resolved_effort = resolve_effort(options.model, options.effort)
        raw_cat = self.catalogue_loader()
        stripped_cat, _changed, _total = strip_question_tools(raw_cat)
        resolved_model = options.model or resolve_default_model(stripped_cat)[0]
        cat_path = pin_model_catalogue(stripped_cat, self.runtime_dir)
        argv = [
            "codex",
            "--remote",
            f"unix://{socket_path.resolve()}",
            *(["-C", cwd] if cwd else []),
            "-s",
            options.sandbox,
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
            *options.extra_args,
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
            catalogue = self.catalogue_loader()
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
            argv, resolved_model, resolved_effort, cat_path = self.build_codex_argv(
                socket_path=sock_path,
                cwd=cwd,
                options=CodexOptions(
                    model=model, effort=effort, sandbox=sandbox, extra_args=extra_args
                ),
            )
            proc = self.ensure_app_server(sock_path, cwd=cwd)
            pane_id = self.tmux.split_window(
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
            cleanup_errors = self.cleanup_spawn_server(sock_path, proc)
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
            self.ensure_watcher(str(sock_path), thread_id)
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
            cleanup_errors = self.cleanup_spawn_server(sock_path, proc)
            if cleanup_errors:
                payload["cleanup_errors"] = cleanup_errors
            return self._startup_failure(blocker, payload=payload)
        return AdapterResult(
            ok=True,
            status="booting",
            payload=payload,
            message=f"{blocker}: {_STARTUP_MESSAGES[blocker]}",
        )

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
            sock, client = connect(self.rpc_timeout, endpoint)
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
