"""Reusable Unix-socket NDJSON supervision daemon with in-memory secret store."""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import os
import select
import signal
import socket
import socketserver
import stat
import sys
import tempfile
import threading
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.adapters.agy import AgyAdapter
from denubis_supervision.adapters.claude import (
    ClaudeAdapter,
    HeldPermissionCoordinator,
)
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.client import default_socket_path
from denubis_supervision.delivery import caller_gone
from denubis_supervision.process_owner import ProcessOwner
from denubis_supervision.protocol import (
    ProtocolError,
    Request,
    Response,
    decode_request,
    encode_message,
)
from denubis_supervision.requests import OPERATIONS, UNKNOWN
from denubis_supervision.retention import EventPruner
from denubis_supervision.schema import DEFAULT_SCHEMA
from denubis_supervision.service import SupervisionService
from denubis_supervision.store_memory import InMemoryStore
from denubis_supervision.store_postgres import PostgresStore

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from denubis_supervision.store import SupervisionStore

EPHEMERAL_SECRET_KEYS = frozenset({"antigravity_csrf_token", "antigravity_project_id"})


class DaemonAlreadyRunningError(RuntimeError):
    """Raised when another supervision-daemon already holds the socket lock."""


def _ensure_private_parent_dir(socket_path: Path) -> Path:
    """Create or verify a user-owned, non-symlink 0700 parent directory."""
    parent = socket_path.parent
    if parent == Path("/"):
        raise RuntimeError(
            f"Refusing to bind socket directly inside shared directory: {parent}"
        )
    if not parent.exists() and not parent.is_symlink():
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        parent.chmod(0o700)
    st = os.lstat(parent)
    if stat.S_ISLNK(st.st_mode):
        raise RuntimeError(f"Refusing symlink socket directory: {parent}")
    if not stat.S_ISDIR(st.st_mode):
        raise RuntimeError(f"Socket parent is not a directory: {parent}")
    if (st.st_mode & 0o022) or (st.st_mode & stat.S_ISVTX):
        mode_oct = oct(stat.S_IMODE(st.st_mode))
        raise RuntimeError(
            f"Refusing shared/unsafe socket directory {parent}: mode {mode_oct}"
        )
    if st.st_uid != os.getuid():
        raise RuntimeError(
            f"Socket directory {parent} is owned by uid {st.st_uid}, "
            f"expected {os.getuid()}"
        )
    if stat.S_IMODE(st.st_mode) != 0o700:
        parent.chmod(0o700)
    return parent


def _acquire_socket_lock(socket_path: Path) -> int:
    """Acquire an exclusive non-blocking flock next to the Unix socket."""
    lock_path = socket_path.with_name(f"{socket_path.name}.lock")
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
    fd = os.open(str(lock_path), flags, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        os.close(fd)
        raise DaemonAlreadyRunningError(
            f"Supervision daemon already running for {socket_path}"
        ) from exc
    except Exception:
        os.close(fd)
        raise
    os.fchmod(fd, 0o600)
    return fd


def _remove_stale_socket(socket_path: Path) -> None:
    """Remove an existing socket pathname only if it is actually a Unix socket."""
    try:
        st = os.lstat(socket_path)
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(st.st_mode):
        raise RuntimeError(f"Refusing to remove non-socket path: {socket_path}")
    socket_path.unlink()


def _unlink_owned_socket(
    socket_path: Path, bound_identity: tuple[int, int] | None
) -> None:
    """Unlink socket_path only if it still refers to the socket bound by this daemon."""
    if bound_identity is None:
        return
    try:
        st = os.lstat(socket_path)
    except FileNotFoundError:
        return
    if stat.S_ISSOCK(st.st_mode) and (st.st_dev, st.st_ino) == bound_identity:
        socket_path.unlink()


class EphemeralSecretStore:
    """Thread-safe RAM-only secret store; never persisted or logged."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._secrets: dict[str, dict[str, str]] = {}

    def set(self, presence_id: str, key: str, value: str) -> None:
        with self._lock:
            self._secrets.setdefault(presence_id, {})[key] = value

    def get(self, presence_id: str, key: str) -> str | None:
        with self._lock:
            return self._secrets.get(presence_id, {}).get(key)

    def clear_all(self) -> None:
        with self._lock:
            self._secrets.clear()

    def __repr__(self) -> str:
        with self._lock:
            count = len(self._secrets)
        return f"EphemeralSecretStore(presences={count}, secrets=<redacted>)"


class _UnixNDJSONServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True
    # A full queue refuses a hook at once, and the hook cannot say so.
    request_queue_size = socket.SOMAXCONN

    def __init__(
        self,
        server_address: str,
        handler_cls: type[socketserver.StreamRequestHandler],
        daemon_ref: SupervisionDaemon,
    ) -> None:
        self.daemon_ref = daemon_ref
        super().__init__(server_address, handler_cls)


def _has_gone(connection: socket.socket) -> bool:
    """Whether the caller closed its end, rather than only finished sending."""
    poll = select.poll()
    poll.register(connection, 0)
    return any(flags & select.POLLHUP for _, flags in poll.poll(0))


class _RequestHandler(socketserver.StreamRequestHandler):
    server: _UnixNDJSONServer  # type: ignore[assignment]

    def handle(self) -> None:
        raw_line = self.rfile.readline(1024 * 1024)
        if not raw_line:
            return
        with caller_gone.set(partial(_has_gone, self.connection)):
            response = self.server.daemon_ref.process_raw_line(raw_line)
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(encode_message(response).encode("utf-8"))
            self.wfile.flush()


def build_default_adapters(
    secret_store: EphemeralSecretStore,
    *,
    permission_coordinator: HeldPermissionCoordinator | None = None,
    on_event: Any | None = None,
    on_approval_change: Callable[[], None] | None = None,
    process_owner: ProcessOwner | None = None,
    claude_state_checker: Callable[[Mapping[str, Any]], str | None] | None = None,
) -> dict[str, Any]:
    """Instantiate default Codex, Antigravity, and Claude harness adapters."""
    coordinator = permission_coordinator or HeldPermissionCoordinator()
    return {
        "codex": CodexAdapter(
            on_event=on_event,
            on_approval_change=on_approval_change,
            process_owner=process_owner,
        ),
        "agy": AgyAdapter(secret_store=secret_store),
        "claude": ClaudeAdapter(
            permission_coordinator=coordinator, state_checker=claude_state_checker
        ),
    }


class SupervisionDaemon:
    """Unix-socket NDJSON server binding 0600 socket with RAM-only secret isolation."""

    def __init__(
        self,
        socket_path: Path | str,
        service: SupervisionService,
        *,
        secret_store: EphemeralSecretStore | None = None,
        adapters: Mapping[str, Any] | None = None,
        permission_coordinator: HeldPermissionCoordinator | None = None,
    ) -> None:
        self.socket_path = Path(socket_path)
        self.service = service
        self.pruner = EventPruner(service.store)
        self.process_owner = ProcessOwner(
            self.socket_path.with_name(self.socket_path.name + ".processes"),
            legacy_directory=Path(tempfile.gettempdir()) / "denubis-codex-sockets"
            if self.socket_path == default_socket_path({})
            else None,
        )
        self.service.set_process_owner(self.process_owner)
        self.secret_store = secret_store or EphemeralSecretStore()
        self.permission_coordinator = (
            permission_coordinator
            or service.permission_coordinator
            or HeldPermissionCoordinator()
        )
        if adapters is not None:
            self.service.adapters = dict(adapters)
        elif not self.service.adapters:
            self.service.adapters = build_default_adapters(
                self.secret_store,
                permission_coordinator=self.permission_coordinator,
                on_event=self.service.events.on_adapter_event,
                on_approval_change=self.service.events.notify_change,
                process_owner=self.process_owner,
                claude_state_checker=self.service.claude_state_checker,
            )
        codex = self.service.adapters.get("codex")
        if isinstance(codex, CodexAdapter):
            codex.set_process_owner(self.process_owner)
        if self.service.permission_coordinator is None:
            self.service.permission_coordinator = self.permission_coordinator
        self.service.events.wire_adapter_callbacks()
        self._ready = threading.Event()
        self._server: _UnixNDJSONServer | None = None

    def _strip_and_capture_secrets(
        self, request: Request
    ) -> tuple[Request, dict[str, str]]:
        captured: dict[str, str] = {}
        clean_params: dict[str, Any] = {}
        had_secret_key = False
        for key, value in request.params.items():
            if key in EPHEMERAL_SECRET_KEYS:
                had_secret_key = True
                if isinstance(value, str) and value:
                    captured[key] = value
            else:
                clean_params[key] = value
        if not had_secret_key:
            return request, captured
        clean_req = Request(
            method=request.method,
            params=clean_params,
            request_id=request.request_id,
            version=request.version,
            caller_presence_id=request.caller_presence_id,
        )
        return clean_req, captured

    def process_raw_line(self, raw_line: bytes) -> Response:
        """Decode one NDJSON line, isolate ephemeral secrets, and dispatch."""
        try:
            request = decode_request(raw_line)
        except ProtocolError as exc:
            return Response.failure("unknown", exc.code, exc.message)

        clean_req, secrets_map = self._strip_and_capture_secrets(request)
        response, resolved_presence_id = self.service.handle_request_with_context(
            clean_req
        )
        if (
            secrets_map
            and resolved_presence_id
            and not OPERATIONS.get(request.method, UNKNOWN).health_check
        ):
            gained_token = secrets_map.get(
                "antigravity_csrf_token"
            ) and not self.secret_store.get(
                resolved_presence_id, "antigravity_csrf_token"
            )
            for key, value in secrets_map.items():
                self.secret_store.set(resolved_presence_id, key, value)
            if gained_token:
                self.service.resume_wakes(resolved_presence_id)
        return response

    def serve_forever(self) -> None:
        """Lock socket path, bind 0600 socket, bump daemon epoch, and serve."""
        _ensure_private_parent_dir(self.socket_path)
        lock_fd = _acquire_socket_lock(self.socket_path)
        bound_identity: tuple[int, int] | None = None
        try:
            _remove_stale_socket(self.socket_path)
            old_umask = os.umask(0o177)
            try:
                self._server = _UnixNDJSONServer(
                    str(self.socket_path), _RequestHandler, self
                )
                self.socket_path.chmod(0o600)
                st = os.lstat(self.socket_path)
                bound_identity = (st.st_dev, st.st_ino)
            finally:
                os.umask(old_umask)
            try:
                self.service.start_daemon_epoch()
                for error in self.service.sweep_processes():
                    print(
                        f"supervision-daemon startup cleanup: {error}", file=sys.stderr
                    )
                self.pruner.start()
                self._ready.set()
                self._server.serve_forever(poll_interval=0.1)
            finally:
                self._server.server_close()
                self.pruner.close()
                self.service.events.delivery.close()
                for error in self.process_owner.shutdown():
                    print(
                        f"supervision-daemon shutdown cleanup: {error}", file=sys.stderr
                    )
                codex = self.service.adapters.get("codex")
                if isinstance(codex, CodexAdapter):
                    codex.close_watchers()
                self.secret_store.clear_all()
                _unlink_owned_socket(self.socket_path, bound_identity)
        finally:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)

    def wait_until_ready(self, timeout: float = 5.0) -> bool:
        """Block until the Unix socket is bound and listening."""
        return self._ready.wait(timeout=timeout)

    def shutdown(self) -> None:
        """Stop the serving loop cleanly."""
        if self._server is not None:
            self._server.shutdown()


def _resolve_store_from_args(args: argparse.Namespace) -> SupervisionStore:
    """Resolve and verify PostgresStore unless --in-memory is explicitly requested."""
    if args.in_memory:
        return InMemoryStore()
    if not args.dsn:
        raise RuntimeError(
            "PostgreSQL DSN required (pass --dsn or set DENUBIS_SUPERVISION_DSN / "
            "AGENT_RECORD_DSN; pass --in-memory only for isolated tests)."
        )
    store = PostgresStore(args.dsn, schema_name=args.schema)
    store.ping_database()
    return store


def main(
    argv: Sequence[str] | None = None,
    *,
    claude_state_checker: Any | None = None,
) -> int:
    """CLI entry point for supervision-daemon."""
    parser = argparse.ArgumentParser(prog="supervision-daemon")
    parser.add_argument(
        "--socket",
        type=Path,
        default=default_socket_path(),
        help="Unix socket path (0600)",
    )
    parser.add_argument(
        "--dsn",
        default=os.environ.get("DENUBIS_SUPERVISION_DSN")
        or os.environ.get("AGENT_RECORD_DSN"),
        help="Postgres DSN for agent_record (required unless --in-memory is passed)",
    )
    parser.add_argument(
        "--schema",
        default=DEFAULT_SCHEMA,
        help="Postgres schema name (default: %(default)s)",
    )
    parser.add_argument(
        "--in-memory",
        action="store_true",
        help="Use volatile in-memory store (tests only; never for production)",
    )
    args = parser.parse_args(argv)

    try:
        store = _resolve_store_from_args(args)
    except Exception as exc:
        print(f"supervision-daemon: refusing startup: {exc}", file=sys.stderr)
        return 2
    service = SupervisionService(store, claude_state_checker=claude_state_checker)
    for failure in service.check_environment()["failures"]:
        print(
            "supervision-daemon environment:",
            " ".join(failure.splitlines()),
            file=sys.stderr,
        )
    daemon = SupervisionDaemon(args.socket, service)

    def _handle_signal(_signum: int, _frame: Any) -> None:
        threading.Thread(target=daemon.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    try:
        daemon.serve_forever()
    except RuntimeError as exc:
        print(f"supervision-daemon: {exc}", file=sys.stderr)
        return 2
    return 0
