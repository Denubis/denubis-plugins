"""Codex 0.172.0 harness adapter over Unix-socket WebSocket JSON-RPC (stdlib-only)."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import logging
import os
import re
import shlex
import socket
import struct
import subprocess
import tempfile
import threading
import time
from collections import deque
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from denubis_supervision.adapters.base import (
    AdapterResult,
    Capability,
    is_within_cwd_root,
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
    _default_runner,
    validate_spawn_args,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

DEFAULT_MODEL_FAMILY = "-sol"
FALLBACK_MODEL = "gpt-6-sol"
DEFAULT_REASONING_EFFORT = "xhigh"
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

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_MAX_FRAME = 64 * 1024 * 1024
_MAX_MESSAGE = 64 * 1024 * 1024
_WATCH_IDLE_TIMEOUT = 0.2
_WATCH_RESUME_INTERVAL = 1.0
_WATCH_FRAME_TIMEOUT = 10.0
_WATCH_RECONNECT_DELAY = 0.25
_LOG = logging.getLogger(__name__)
_MAX_PAGES = 100
_TERMINAL_TURN_STATUSES = frozenset({"completed", "failed", "interrupted"})
_ALLOWED_APPROVAL_DECISIONS = frozenset({"accept", "decline"})
_APPROVAL_METHODS = frozenset(
    {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
    }
)
_USER_INPUT_METHOD = "item/tool/requestUserInput"
_COMMAND_METHOD = "item/commandExecution/requestApproval"
_FILE_CHANGE_METHOD = "item/fileChange/requestApproval"
_FILE_CHANGE_ITEM_EVENTS = frozenset(
    {"item/started", "item/completed", "item/fileChange/patchUpdated"}
)
_MAX_LINEAGE_DEPTH = 64
_NOT_VISIBLE = (
    "not visible to the daemon since its connection to the worker was restored; "
    "it may already be answered. Pass it to the human in the worker's pane"
)
_CATALOGUE_SOURCES: tuple[tuple[str, ...], ...] = (
    ("codex", "debug", "models", "--refresh"),
    ("codex", "debug", "models"),
)


class CodexAdapterError(RuntimeError):
    """Domain or policy error raised by Codex adapter helpers."""


class CodexRpcError(RuntimeError):
    """Transport, framing, or JSON-RPC error talking to `codex app-server`."""

    def __init__(self, status: str, message: str, *, incomplete: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.incomplete = incomplete


class CodexNoLoadedThreads(CodexAdapterError):
    """The app server has no thread for a presence awaiting its first thread ID."""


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


def resolve_effort(model: str | None, requested: str | None) -> str:
    """Resolve reasoning effort: xhigh default for Sol; ask-first for Astra/Fable."""
    if (
        requested is None
        and model is not None
        and any(name in model.casefold() for name in ("astra", "fable"))
    ):
        raise CodexAdapterError(
            "Astra/Fable require an explicit effort from the human request (ADR 0006)"
        )
    return requested if requested is not None else DEFAULT_REASONING_EFFORT


def default_sol_model(catalogue: Mapping[str, Any] | None) -> str | None:
    """Return the listed `-sol` slug with the lowest numeric priority (ADR 0027)."""
    if not isinstance(catalogue, Mapping):
        return None
    models = catalogue.get("models")
    if not isinstance(models, list):
        return None
    best: tuple[float, str] | None = None
    for entry in models:
        if not isinstance(entry, Mapping):
            continue
        slug = entry.get("slug")
        priority = entry.get("priority")
        if (
            not isinstance(slug, str)
            or DEFAULT_MODEL_FAMILY not in slug
            or entry.get("visibility") != "list"
            or isinstance(priority, bool)
            or not isinstance(priority, int | float)
        ):
            continue
        if best is None or priority < best[0]:
            best = (float(priority), slug)
    return best[1] if best is not None else None


def resolve_model(
    catalogue: Mapping[str, Any] | None,
    requested: str | None = None,
) -> tuple[str, str]:
    """Resolve the model slug and a one-line explanation."""
    if requested is not None:
        return requested, f"explicit model: {requested}"
    chosen = default_sol_model(catalogue)
    if chosen is not None:
        return chosen, f"default model: {chosen} (lowest-priority listed -sol slug)"
    return FALLBACK_MODEL, f"default model: {FALLBACK_MODEL} (fallback)"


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


def _id_key(value: Any) -> tuple[str, int | str]:
    if type(value) not in (int, str):
        raise CodexRpcError("protocol_error", f"invalid RPC id: {value!r}")
    return type(value).__name__, value


def _parse_vendor_request_id(raw: str | int) -> int | str:
    if not isinstance(raw, str):
        return raw
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    if type(parsed) in (int, str):
        return parsed
    return raw


class CodexRpcWire:
    """Minimal RFC 6455 WebSocket-over-Unix-socket framing for `codex app-server`."""

    def __init__(self, sock: socket.socket, deadline: float) -> None:
        self._sock = sock
        self.deadline = deadline
        self.upgraded = False

    def _set_timeout(self, deadline: float | None = None) -> None:
        limit = min(self.deadline, deadline) if deadline is not None else self.deadline
        remaining = limit - time.monotonic()
        if remaining <= 0:
            raise CodexRpcError("timed_out", "RPC deadline expired")
        self._sock.settimeout(remaining)

    def _read_exact(self, count: int, deadline: float | None = None) -> bytes:
        buf = bytearray()
        while len(buf) < count:
            self._set_timeout(deadline)
            try:
                chunk = self._sock.recv(min(count - len(buf), 65536))
            except TimeoutError as exc:
                raise CodexRpcError(
                    "timed_out", "read timed out", incomplete=bool(buf)
                ) from exc
            except OSError as exc:
                raise CodexRpcError(
                    "disconnected", str(exc), incomplete=bool(buf)
                ) from exc
            if not chunk:
                raise CodexRpcError(
                    "disconnected", "EOF on Unix socket", incomplete=bool(buf)
                )
            buf.extend(chunk)
        return bytes(buf)

    def _send_all(self, data: bytes) -> None:
        self._set_timeout()
        try:
            self._sock.sendall(data)
        except TimeoutError as exc:
            raise CodexRpcError("timed_out", "write timed out") from exc
        except OSError as exc:
            raise CodexRpcError("disconnected", str(exc)) from exc

    def handshake(self) -> None:
        """Perform HTTP/1.1 101 WebSocket upgrade handshake."""
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            "GET / HTTP/1.1\r\n"
            "Host: localhost\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            f"Sec-WebSocket-Key: {key}\r\n\r\n"
        ).encode("ascii")
        self._send_all(req)
        raw = bytearray()
        while not raw.endswith(b"\r\n\r\n"):
            if len(raw) >= 16384:
                raise CodexRpcError("protocol_error", "oversized WebSocket upgrade")
            raw.extend(self._read_exact(1))
        self._validate_upgrade(raw.decode("ascii"), key)
        self.upgraded = True

    def _validate_upgrade(self, text: str, key: str) -> None:
        lines = text.split("\r\n")
        status = lines[0].split()
        if len(status) < 2 or status[:2] != ["HTTP/1.1", "101"]:
            raise CodexRpcError("protocol_error", "WebSocket upgrade requires 101")
        headers: dict[str, str] = {}
        for line in lines[1:-2]:
            if ":" not in line:
                raise CodexRpcError("protocol_error", "malformed upgrade header")
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
        expected = base64.b64encode(
            hashlib.sha1(
                (key + _WS_GUID).encode("ascii"), usedforsecurity=False
            ).digest()
        ).decode("ascii")
        if headers.get("sec-websocket-accept") != expected:
            raise CodexRpcError("protocol_error", "invalid Sec-WebSocket-Accept")

    def send_frame(self, payload: bytes, opcode: int = 1) -> None:
        """Send one masked RFC 6455 client frame."""
        if len(payload) > _MAX_FRAME:
            raise CodexRpcError("refused", "outgoing WebSocket frame exceeds limit")
        first = bytes([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header = first + bytes([0x80 | length])
        elif length < 65536:
            header = first + b"\xfe" + struct.pack(">H", length)
        else:
            header = first + b"\xff" + struct.pack(">Q", length)
        mask = os.urandom(4)
        masked = bytes(val ^ mask[idx % 4] for idx, val in enumerate(payload))
        self._send_all(header + mask + masked)

    def send_json(self, message: Mapping[str, Any]) -> None:
        """Encode and send a JSON-RPC object as a text WebSocket frame."""
        raw = json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_frame(raw, opcode=1)

    def _read_frame(
        self, deadline: float | None, frame_timeout: float | None
    ) -> tuple[bool, int, bytes]:
        first = self._read_exact(1, deadline)[0]
        if frame_timeout is not None:
            deadline = time.monotonic() + frame_timeout
        try:
            payload = self._read_payload(deadline)
        except CodexRpcError as exc:
            exc.incomplete = True
            raise
        return bool(first & 0x80), first & 0x0F, payload

    def _read_payload(self, deadline: float | None) -> bytes:
        length_byte = self._read_exact(1, deadline)[0]
        if length_byte & 0x80:
            raise CodexRpcError("protocol_error", "masked server frame is invalid")
        length = length_byte
        if length == 126:
            length = struct.unpack(">H", self._read_exact(2, deadline))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._read_exact(8, deadline))[0]
        if length > _MAX_FRAME:
            raise CodexRpcError("protocol_error", "incoming frame exceeds limit")
        return self._read_exact(length, deadline)

    def recv_json(
        self, deadline: float | None = None, *, frame_timeout: float | None = None
    ) -> dict[str, Any]:
        """Receive JSON, optionally giving a started frame its own read budget."""
        chunks = bytearray()
        fragmented = False
        while True:
            try:
                final, opcode, payload = self._read_frame(deadline, frame_timeout)
            except CodexRpcError as exc:
                exc.incomplete |= fragmented
                raise
            if opcode == 9:
                self.send_frame(payload, opcode=10)
                continue
            if opcode == 10:
                continue
            if opcode == 8:
                self.upgraded = False
                raise CodexRpcError("disconnected", "server closed WebSocket")
            chunks.extend(payload)
            if len(chunks) > _MAX_MESSAGE:
                raise CodexRpcError("protocol_error", "message exceeds size limit")
            if final:
                return self._decode_message(chunks)
            fragmented = True
            if frame_timeout is not None:
                deadline = self.deadline

    @staticmethod
    def _decode_message(chunks: bytearray) -> dict[str, Any]:
        try:
            parsed = json.loads(chunks.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise CodexRpcError(
                "protocol_error", "invalid WebSocket JSON message"
            ) from exc
        if not isinstance(parsed, dict):
            raise CodexRpcError("protocol_error", "RPC message is not object")
        return parsed

    def close(self) -> None:
        """Send a normal close frame if upgraded."""
        if self.upgraded:
            with contextlib.suppress(CodexRpcError):
                self.send_frame(struct.pack(">H", 1000), opcode=8)
            self.upgraded = False


class CodexRpcClient:
    """JSON-RPC client over `CodexRpcWire` tracking events and server requests."""

    def __init__(self, wire: CodexRpcWire) -> None:
        self.wire = wire
        self._seq = 0
        self.events: list[dict[str, Any]] = []
        self.pending: dict[tuple[str, int | str], dict[str, Any]] = {}

    def initialize(self) -> dict[str, Any]:
        """Perform required Codex 0.172.0 initialize + initialized handshake."""
        result = self.call(
            "initialize",
            {
                "clientInfo": {"name": "denubis-supervision", "version": "0.1.0"},
                "capabilities": {"experimentalApi": True},
            },
        )
        self.wire.send_json({"method": "initialized"})
        return result

    def ingest(self, message: dict[str, Any]) -> None:
        """Record a server notification or server-initiated request."""
        method = message.get("method")
        if not isinstance(method, str):
            raise CodexRpcError("protocol_error", "unexpected unsolicited message")
        params = message.get("params", {})
        if not isinstance(params, dict):
            raise CodexRpcError("protocol_error", "notification params must be object")
        self.events.append(message)
        if "id" in message:
            self.pending[_id_key(message["id"])] = dict(
                message, observed=time.monotonic()
            )
        elif method == "serverRequest/resolved":
            req_id = params.get("requestId")
            if type(req_id) in (int, str):
                key = _id_key(req_id)
                existing = self.pending.get(key)
                if existing and existing.get("params", {}).get(
                    "threadId"
                ) == params.get("threadId"):
                    self.pending.pop(key, None)

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Send one JSON-RPC request and return its result object."""
        self._seq += 1
        request_id = f"sup-{self._seq}"
        self.wire.send_json({"id": request_id, "method": method, "params": params})
        while True:
            msg = self.wire.recv_json()
            if "method" in msg:
                self.ingest(msg)
                continue
            if _id_key(msg.get("id")) != _id_key(request_id):
                raise CodexRpcError("protocol_error", "mismatched response id")
            if "error" in msg:
                err = msg["error"]
                detail = err.get("message", str(err)) if isinstance(err, dict) else err
                raise CodexRpcError("rpc_error", f"RPC {method} failed: {detail}")
            result = msg.get("result", {})
            if not isinstance(result, dict):
                raise CodexRpcError("protocol_error", f"{method} result not object")
            return result

    def drain(self, seconds: float) -> None:
        """Read any queued notifications or server requests for up to `seconds`."""
        until = min(self.wire.deadline, time.monotonic() + seconds)
        while time.monotonic() < until:
            try:
                msg = self.wire.recv_json(deadline=until)
            except CodexRpcError as exc:
                if exc.status == "timed_out" and not exc.incomplete:
                    return
                raise
            self.ingest(msg)

    def loaded_threads(self) -> list[str]:
        """Return all currently loaded thread IDs via paginated thread/loaded/list."""
        threads: list[str] = []
        cursor: str | None = None
        seen: set[str] = set()
        for _ in range(_MAX_PAGES):
            params: dict[str, Any] = {} if cursor is None else {"cursor": cursor}
            res = self.call("thread/loaded/list", params)
            data = res.get("data", [])
            if not isinstance(data, list):
                raise CodexRpcError("protocol_error", "loaded threads not a list")
            threads.extend(str(item) for item in data)
            next_cursor = res.get("nextCursor")
            if next_cursor is None:
                return threads
            cursor = str(next_cursor)
            if cursor in seen:
                raise CodexRpcError("protocol_error", "repeated loaded-list cursor")
            seen.add(cursor)
        raise CodexRpcError("protocol_error", "loaded-list page limit exceeded")


def _validate_approval_mandate(
    mandate: Mapping[str, Any] | None,
) -> tuple[bool, str | None]:
    error: str | None = None
    if not isinstance(mandate, Mapping):
        error = "missing active cross-family approval_mandate"
    elif mandate.get("revoked_at") is not None:
        error = "approval_mandate has been revoked"
    elif (
        not mandate.get("supervisor_harness")
        or not mandate.get("supervisee_harness")
        or mandate.get("supervisor_harness") == mandate.get("supervisee_harness")
    ):
        error = "approval_mandate must be cross-family"
    elif (
        not isinstance(mandate.get("task_statement"), str)
        or not str(mandate["task_statement"]).strip()
    ):
        error = "approval_mandate missing task_statement"
    elif (
        not isinstance(mandate.get("cwd_root"), str)
        or not str(mandate["cwd_root"]).strip()
    ):
        error = "approval_mandate missing cwd_root"
    elif not isinstance(mandate.get("expires_at"), str):
        error = "approval_mandate missing expires_at"
    else:
        exp = datetime.fromisoformat(mandate["expires_at"])
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        if exp <= datetime.now(UTC):
            error = "approval_mandate has expired"
    return (error is None), error


def _listing_request(req: Mapping[str, Any], changes: Sequence[Any]) -> dict[str, Any]:
    return {
        **_format_pending_approval(req),
        "params": req["params"],
        "changes": changes,
        "age_seconds": time.monotonic() - req["observed"],
    }


def _format_pending_approval(request: Mapping[str, Any]) -> dict[str, Any]:
    params = request.get("params", {})
    if not isinstance(params, Mapping):
        params = {}
    command = (
        params.get("command")
        if params.get("command") is not None
        else (params.get("parsedCmd") or params.get("parsed_cmd"))
    )
    return {
        **({"turn_id": params["turnId"]} if params.get("turnId") else {}),
        "thread_id": params.get("threadId"),
        "request_id": request.get("id"),
        **({"item_id": params["itemId"]} if "itemId" in params else {}),
        "method": request.get("method"),
        "command": command,
        "cwd": params.get("cwd"),
        "reason": params.get("reason"),
    }


_SHELL_WRAPPERS = frozenset({"sh", "bash", "zsh", "dash", "fish"})
_EMBEDDED_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.:-])(?:/[A-Za-z0-9._+/-]+|~/[A-Za-z0-9._+/-]+|\.\.(?:/[A-Za-z0-9._+/-]*)?)"
)
_SHELL_SPLIT_RE = re.compile(
    r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|(?P<separator>&&|\|\||[;|\n])""",
    re.DOTALL,
)
_BENIGN_DEVICE_PATHS = frozenset({"/dev/null"})


def _unwrap_shell_script(tokens: list[str]) -> str | None:
    if not tokens or Path(tokens[0]).name not in _SHELL_WRAPPERS:
        return None
    for idx, tok in enumerate(tokens[1:], start=1):
        if tok.startswith("-") and "c" in tok[1:] and idx + 1 < len(tokens):
            return tokens[idx + 1]
    return None


def _scan_embedded_paths(text: str) -> list[str]:
    found: list[str] = []
    for match in _EMBEDDED_PATH_RE.findall(text):
        cleaned = match.rstrip(".,;:)'\"`")
        if cleaned and cleaned not in _BENIGN_DEVICE_PATHS:
            found.append(cleaned)
    return found


def _extract_paths_from_arg(raw: str) -> list[str]:
    token = raw.split("=", 1)[1] if raw.startswith("-") and "=" in raw else raw
    token = token.lstrip("<>")
    if not token or token.startswith("-") or token in _BENIGN_DEVICE_PATHS:
        return []
    is_path_like = (
        token.startswith(("/", "~")) or ".." in Path(token).parts or "/" in token
    )
    if not is_path_like:
        return []
    if " " in token or "'" in token or '"' in token:
        return _scan_embedded_paths(token)
    return [] if "://" in token else [token]


def _collect_tokens_from_subcommand(sub: str, depth: int) -> list[str]:
    tokens = shlex.split(sub)
    if not tokens:
        return []
    inner = _unwrap_shell_script(tokens) if depth < 3 else None
    if inner is not None:
        return _extract_command_path_tokens(inner, _depth=depth + 1)
    candidates: list[str] = []
    for raw in tokens[1:]:
        candidates.extend(_extract_paths_from_arg(raw))
    return candidates


def _extract_command_path_tokens(command: str, *, _depth: int = 0) -> list[str]:
    """Paths named in a command; ValueError when the shell text cannot be split."""
    top_tokens = shlex.split(command)
    inner = _unwrap_shell_script(top_tokens) if _depth < 3 else None
    if inner is not None:
        return _extract_command_path_tokens(inner, _depth=_depth + 1)
    candidates: list[str] = []
    start = 0
    for match in _SHELL_SPLIT_RE.finditer(command):
        if match.group("separator"):
            candidates.extend(
                _collect_tokens_from_subcommand(command[start : match.start()], _depth)
            )
            start = match.end()
    candidates.extend(_collect_tokens_from_subcommand(command[start:], _depth))
    return candidates


def _command_paths_outside(
    command: str, req_cwd: str, cwd_root: str
) -> tuple[list[str], bool]:
    """Each named path outside the grant, and whether any path could not be read."""
    base = Path(req_cwd).expanduser().resolve()
    outside: list[str] = []
    unreadable = False
    for token in _extract_command_path_tokens(command):
        try:
            resolved = str((base / Path(token).expanduser()).resolve())
        except RuntimeError, ValueError, OSError:
            unreadable = True
            continue
        shown = token if resolved == token else f"{token} ({resolved})"
        if not is_within_cwd_root(resolved, cwd_root) and shown not in outside:
            outside.append(shown)
    return outside, unreadable


def command_outside_paths(request: Mapping[str, Any], cwd_root: str) -> str | None:
    """Name a command's paths outside the folder and temporary directories.

    The supervisor judges them. None when the command names none.
    """
    params = request.get("params")
    if request.get("method") != _COMMAND_METHOD or not isinstance(params, Mapping):
        return None
    command, cwd = params.get("command"), params.get("cwd")
    if not isinstance(command, str) or not isinstance(cwd, str):
        return None
    try:
        outside, unreadable = _command_paths_outside(command, cwd, cwd_root)
    except RuntimeError, ValueError, OSError:
        return "The paths in the command could not be read."
    parts = ["Some paths in the command could not be read."] if unreadable else []
    if outside:
        parts.append(
            "Outside the folder and temporary directories: " + ", ".join(outside)
        )
    return " ".join(parts) or None


def _extract_item_path(item: Any) -> str | None:
    if isinstance(item, str) and item.strip():
        return item.strip()
    if isinstance(item, Mapping):
        raw = item.get("path") or item.get("filePath")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return None


def _extract_file_change_raw_paths(params: Mapping[str, Any]) -> list[str]:
    raw_paths: list[str] = []
    for key in ("path", "filePath", "file_path"):
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            raw_paths.append(val.strip())
    for key in ("paths", "files"):
        items = params.get(key)
        if isinstance(items, list):
            raw_paths.extend(
                path for item in items if (path := _extract_item_path(item)) is not None
            )
    return raw_paths


def _file_change_identity(params: Mapping[str, Any]) -> tuple[Any, ...] | None:
    identity = tuple(params.get(key) for key in ("threadId", "turnId", "itemId"))
    return (
        identity
        if all(isinstance(value, str) and value for value in identity)
        else None
    )


def _file_change_events(
    events: Sequence[Mapping[str, Any]], params: Mapping[str, Any]
) -> list[Any]:
    identity = _file_change_identity(params)
    if identity is None:
        return []
    for event in reversed(events):
        changes = _matching_file_change(event, identity)
        if changes is not None:
            return changes
    return []


def _matching_file_change(
    event: Mapping[str, Any], identity: tuple[Any, ...]
) -> list[Any] | None:
    thread, turn, item_id = identity
    data = event.get("params")
    if not isinstance(data, Mapping) or (data.get("threadId"), data.get("turnId")) != (
        thread,
        turn,
    ):
        return None
    method = event.get("method")
    if method == "item/fileChange/patchUpdated" and data.get("itemId") == item_id:
        changes = data.get("changes")
        return changes if isinstance(changes, list) else []
    item = data.get("item")
    if (
        method in {"item/started", "item/completed"}
        and isinstance(item, Mapping)
        and item.get("id") == item_id
        and item.get("type") == "fileChange"
    ):
        changes = item.get("changes")
        return changes if isinstance(changes, list) else []
    return None


def _patch_target_paths(changes: Sequence[Any]) -> list[str] | None:
    paths = []
    for change in changes:
        path = _extract_item_path(change)
        if path is None:
            return None
        paths.append(path)
        kind = change.get("kind") if isinstance(change, Mapping) else None
        move = kind.get("move_path") if isinstance(kind, Mapping) else None
        if move is not None:
            if not isinstance(move, str) or not move.strip():
                return None
            paths.append(move)
    return paths


def _file_change_targets(
    params: Mapping[str, Any], changes: Sequence[Any]
) -> list[str] | None:
    """Every path a file change writes, move targets included; None if unresolved."""
    reported_changes = params.get("changes", [])
    native_paths = (
        _patch_target_paths([*changes, *reported_changes])
        if isinstance(reported_changes, list)
        else None
    )
    if native_paths is None:
        return None
    return [*_extract_file_change_raw_paths(params), *native_paths]


def _check_file_change_paths(
    params: Mapping[str, Any], cwd_root: str, changes: Sequence[Any]
) -> str | None:
    paths = _file_change_targets(params, changes)
    if paths is None:
        return "file approval has an unresolved target path"
    if not paths:
        return "file approval has no verified target paths"
    cwd = params.get("cwd")
    base = (
        Path(cwd).resolve()
        if isinstance(cwd, str) and Path(cwd).is_absolute()
        else None
    )
    if base is not None and not is_within_cwd_root(str(base), cwd_root):
        return f"approval cwd {cwd!r} is outside mandate cwd_root {cwd_root!r}"
    for raw in paths:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            if base is None:
                return "file approval has a relative target without a verified cwd"
            path = base / path
        resolved = path.resolve()
        if not is_within_cwd_root(str(resolved), cwd_root):
            return f"file change path {raw!r} is outside mandate cwd_root {cwd_root!r}"
    return None


def _check_command_cwd(params: Mapping[str, Any], cwd_root: str) -> str | None:
    """A command's own directory bounds it; paths in its text are the supervisor's."""
    req_cwd = params.get("cwd")
    if not isinstance(req_cwd, str) or not req_cwd.strip():
        return "approval request missing cwd; refusing fail-closed"
    if not is_within_cwd_root(req_cwd, cwd_root):
        return f"approval cwd {req_cwd!r} is outside mandate cwd_root {cwd_root!r}"
    return None


def _check_affirmable(
    request: Mapping[str, Any], cwd_root: str, *, changes: Sequence[Any] = ()
) -> str | None:
    method = request.get("method")
    params = request.get("params", {})
    reason: str | None = None
    if method not in _APPROVAL_METHODS:
        reason = "request is not a plain command or file approval"
    elif method == "item/commandExecution/requestApproval" and (
        params.get("kind", "command") != "command"
    ):
        reason = "non-command approval requires human handling"
    elif method == "item/commandExecution/requestApproval" and (
        not isinstance(params.get("command"), str) or not params["command"]
    ):
        reason = "command approval has no command text"
    elif any(
        params.get(key) is not None
        for key in ("networkApprovalContext", "additionalPermissions", "grantRoot")
    ):
        reason = "network or broader permission approval requires human handling"
    elif not _offers_single_accept(method, params):
        reason = "single-action accept is not offered by server"
    else:
        try:
            if method == _FILE_CHANGE_METHOD:
                reason = _check_file_change_paths(params, cwd_root, changes)
            else:
                reason = _check_command_cwd(params, cwd_root)
        except RuntimeError, ValueError, OSError:
            reason = "unresolvable path outside mandate cwd_root"
    return reason


def _offers_single_accept(method: Any, params: Mapping[str, Any]) -> bool:
    if method == _FILE_CHANGE_METHOD and "availableDecisions" not in params:
        # The native file-change RPC defines accept in its response enum.
        return _file_change_identity(params) is not None
    offered = params.get("availableDecisions")
    return isinstance(offered, list) and "accept" in offered


def _extract_item_text(item: Mapping[str, Any]) -> str:
    text = item.get("text")
    if isinstance(text, str):
        return text
    content = item.get("content")
    if not isinstance(content, list):
        return ""
    parts = [
        part["text"]
        for part in content
        if isinstance(part, Mapping) and isinstance(part.get("text"), str)
    ]
    return "\n".join(parts)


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


def _is_empty_thread(thread: Mapping[str, Any]) -> bool:
    if thread.get("hasRollout") is False:
        return True
    turns = thread.get("turns")
    return isinstance(turns, list) and len(turns) == 0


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


def _inspect_post_approval_event(
    event: Mapping[str, Any], thread_id: str
) -> tuple[str, str | None]:
    params = event.get("params", {})
    if params.get("threadId") != thread_id:
        return "continue", None
    method = event.get("method")
    if method == "item/completed":
        item = params.get("item", {})
        if isinstance(item, Mapping) and item.get("type") == "agentMessage":
            text = _extract_item_text(item)
            if text:
                return "message", text
    if method == "turn/completed":
        return "done", None
    return "continue", None


def _scan_post_approval_events(
    events: Sequence[Mapping[str, Any]], thread_id: str
) -> tuple[str, str | None]:
    for event in events:
        state, text = _inspect_post_approval_event(event, thread_id)
        if state != "continue":
            return state, text
    return "continue", None


def _recv_until_deadline(
    client: CodexRpcClient, deadline: float
) -> dict[str, Any] | None:
    if time.monotonic() >= deadline:
        return None
    try:
        return client.wire.recv_json(deadline=deadline)
    except CodexRpcError as exc:
        if exc.status == "timed_out" and not exc.incomplete:
            return None
        raise


def _recorded_parent(thread: Mapping[str, Any]) -> str | None:
    """Return the one parent Codex's thread record names, else None.

    Codex sets `parentThreadId` only on a subagent thread and also names the
    parent in `source.subAgent.thread_spawn`. A record naming no parent, two
    different parents, or a subagent without a parent ends the chain.
    """
    source = thread.get("source")
    agent = source.get("subAgent") if isinstance(source, Mapping) else None
    spawn = agent.get("thread_spawn") if isinstance(agent, Mapping) else None
    named = [
        parent
        for parent in (
            thread.get("parentThreadId"),
            spawn.get("parent_thread_id") if isinstance(spawn, Mapping) else None,
        )
        if parent is not None
    ]
    if not named or any(not isinstance(p, str) or p != named[0] for p in named):
        return None
    return named[0] or None


class _ThreadLineage:
    """Which threads belong to a worker, from Codex's own thread records.

    A thread belongs to a bound worker thread when it is that thread, or when
    its recorded parent chain reaches that thread at any depth. A thread Codex
    has not yet described leaves the answer open; a record naming no parent,
    an unreadable record, or a cycle ends the chain and the answer is no.
    """

    def __init__(self) -> None:
        self._parents: dict[str, str | None] = {}

    def remember(self, thread: Any) -> None:
        if isinstance(thread, Mapping) and isinstance(thread.get("id"), str):
            self._parents[thread["id"]] = _recorded_parent(thread)

    def record(self, thread_id: str, thread: Any) -> None:
        """Store Codex's answer to reading `thread_id`; no record ends the chain."""
        if isinstance(thread, Mapping) and thread.get("id") == thread_id:
            self.remember(thread)
        else:
            self._parents[thread_id] = None

    def parent(self, thread_id: str) -> str | None:
        return self._parents.get(thread_id)

    def _walk(self, thread_id: Any, bound: str) -> tuple[bool | None, str | None]:
        current, seen = thread_id, set()
        while current != bound:
            if not isinstance(current, str) or not current:
                return False, None
            if current in seen or len(seen) >= _MAX_LINEAGE_DEPTH:
                return False, None
            seen.add(current)
            if current not in self._parents:
                return None, current
            current = self._parents[current]
        return True, None

    def belongs(self, thread_id: Any, bound: str) -> bool | None:
        """True if shown to belong, False if not, None while a link is unread."""
        return self._walk(thread_id, bound)[0]

    def unread_link(self, thread_id: Any, bound: str) -> str | None:
        """The next thread whose record the answer still needs."""
        return self._walk(thread_id, bound)[1]


def _read_thread(client: CodexRpcClient, thread_id: str) -> Any:
    """Codex's record of one thread; None when the app-server has none."""
    try:
        return client.call("thread/read", {"threadId": thread_id}).get("thread")
    except CodexRpcError as exc:
        if exc.status != "rpc_error":
            raise
        return None


def _belongs_on_connection(
    client: CodexRpcClient, lineage: _ThreadLineage, thread_id: Any, bound: str
) -> bool:
    """Read every missing link on a direct connection, then answer."""
    while (link := lineage.unread_link(thread_id, bound)) is not None:
        lineage.record(link, _read_thread(client, link))
    return lineage.belongs(thread_id, bound) is True


def _request_thread(request: Mapping[str, Any]) -> Any:
    params = request.get("params")
    return params.get("threadId") if isinstance(params, Mapping) else None


type _PendingView = Literal["offer", "inspect", "details", "human"]


def _pending_entry(
    request: Mapping[str, Any],
    *,
    belongs: bool,
    bound: str,
    changes: Sequence[Any],
    view: _PendingView,
    visible: bool = True,
) -> dict[str, Any]:
    """Show one held request as the supervisor sees it."""
    entry = (
        _listing_request(request, changes)
        if view in ("details", "human")
        else _format_pending_approval(request)
    )
    thread = _request_thread(request)
    entry["lineage"] = (
        "worker" if thread == bound else "helper" if belongs else "unverified"
    )
    if not belongs:
        entry["escalate_to_human"] = True
    if request.get("method") == _FILE_CHANGE_METHOD:
        params = request.get("params", {})
        targets = _file_change_targets(params, changes)
        entry["target_paths"] = targets or "unavailable"
        if view == "inspect":
            entry["changes"] = changes
    if view == "human":
        entry["occurrence"] = request["occurrence"]
        entry["can_answer"] = (
            visible
            and belongs
            and not request["uncertain"]
            and request.get("method") in _APPROVAL_METHODS
        )
    if not visible:
        entry["not_visible"] = _NOT_VISIBLE
    return entry


def _not_shown_refusal(request_id: str) -> AdapterResult:
    return AdapterResult(
        ok=False,
        status="escalated",
        error_code=ErrorCode.REFUSED.value,
        message=(
            "Codex's thread records do not show that this request's thread "
            "descends from the supervised worker; pass it to the human"
        ),
        payload={"escalate_to_human": True, "request_id": request_id},
    )


def _permission_event(
    msg: Mapping[str, Any], socket_path: str, thread_id: str
) -> dict[str, Any]:
    return {
        "socket_path": socket_path,
        "thread_id": thread_id,
        "kind": "permission_request",
        "vendor_request_id": str(msg["id"]),
        "payload": _format_pending_approval(msg),
    }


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


def _offer_identity(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        row.get("thread_id"),
        row["request_id"],
        row.get("item_id"),
        row.get("turn_id"),
    )


def _supervisor_can_approve(
    row: Mapping[str, Any], mandates: Sequence[Mapping[str, Any]]
) -> bool:
    return row["can_answer"] and any(
        _validate_approval_mandate(mandate)[0]
        and _check_affirmable(row, mandate["cwd_root"], changes=row["changes"]) is None
        for mandate in mandates
    )


def _human_approval_entry(
    presence_id: str, edge_id: str, row: Mapping[str, Any]
) -> dict[str, Any]:
    method = row["method"]
    summary = {
        _COMMAND_METHOD: "Command execution",
        _FILE_CHANGE_METHOD: "File change",
        _USER_INPUT_METHOD: "User input",
    }.get(method)
    target = row.get("command")
    if method == _FILE_CHANGE_METHOD:
        paths = row.get("target_paths")
        target = ", ".join(paths) if isinstance(paths, list) else None
    return {
        "request_id": json.dumps(
            [presence_id, edge_id, row["request_id"], row["occurrence"]],
            separators=(",", ":"),
        ),
        "edge_id": edge_id,
        "tool_name": method,
        "summary": summary,
        "command_or_path": target,
        "approver_reason": row.get("reason"),
        "age_seconds": row["age_seconds"],
        "can_answer": row["can_answer"],
    }


def _watched_approval_error(
    exc: CodexRpcError | OSError, *, human_override: bool = True
) -> AdapterResult:
    if not human_override:
        return AdapterResult(
            ok=False,
            status="refused",
            error_code=ErrorCode.REFUSED.value,
            message=str(exc),
        )
    status = exc.status if isinstance(exc, CodexRpcError) else "disconnected"
    if status == "already_settled":
        return AdapterResult(ok=False, status=status, message=str(exc))
    transport = status not in {"refused", "escalated"}
    return AdapterResult(
        ok=False,
        status=status,
        error_code=(
            ErrorCode.SERVICE_UNAVAILABLE if transport else ErrorCode.REFUSED
        ).value,
        message=str(exc),
    )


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
        frame_timeout: float = _WATCH_FRAME_TIMEOUT,
    ) -> None:
        self.socket_path = str(socket_path)
        self.thread_id = thread_id
        self._on_event = on_event
        self._on_approval_change = on_approval_change
        self._rpc_timeout = rpc_timeout
        self._frame_timeout = frame_timeout
        self._lock = threading.Lock()
        self._state_lock = threading.RLock()
        # Held by the worker's one reconnect loop; `reporter` hears its attempts.
        self._reconnecting = threading.Lock()
        self.reporter: Callable[[bool], bool] | None = None
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._client: CodexRpcClient | None = None
        self._subscribed = False
        self._resume_at = 0.0
        # Guarded by _state_lock. Lineage facts survive reconnects; requests do not.
        self._lineage = _ThreadLineage()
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
                if _request_thread(req) not in (None, self.thread_id):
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
                        self._lineage.unread_link(_request_thread(req), self.thread_id),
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
            thread = _read_thread(client, str(link))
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
            _offer_identity(_format_pending_approval(req)),
            req["occurrence"],
            bool(req.get("uncertain")),
        )

    def _record_request(self, msg: dict[str, Any]) -> None:
        changes = self._file_changes_seen(msg)
        key = _id_key(msg["id"])
        identity = _offer_identity(_format_pending_approval(msg))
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
                            _id_key(req_id), params.get("threadId")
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
                params = _format_pending_approval(req)
                if (key in self._unseen and thread == self.thread_id) or (
                    turn
                    and _request_thread(req) == thread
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
        if request.get("method") != _FILE_CHANGE_METHOD or self._client is None:
            return []
        return _file_change_events(self._client.events, request.get("params", {}))

    def _update_file_changes(self, event: Mapping[str, Any]) -> None:
        # Shown paths follow the item; approval rechecks the socket's own record.
        changed = False
        with self._state_lock:
            for req in self._pending.values():
                identity = (
                    _file_change_identity(req.get("params", {}))
                    if req.get("method") == _FILE_CHANGE_METHOD
                    else None
                )
                changes = _matching_file_change(event, identity) if identity else None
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
        view: _PendingView = "offer",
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
                    self._lineage.belongs(_request_thread(req), target),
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
                _pending_entry(
                    req,
                    belongs=bool(belongs),
                    bound=target,
                    changes=req.get("changes", []),
                    view=view,
                    visible=visible,
                )
            )
        return entries

    def unavailable_approval(self, request_id: str | int) -> str | None:
        """Keep the direct approval path from bypassing a reconnect's guard."""
        with self._state_lock:
            key = _id_key(request_id)
            if key in self._unseen:
                return _NOT_VISIBLE
            replay = self._replaying.get(key)
            if replay is not None and replay[2]:
                return "previous approval response was not confirmed"
            return None

    def get_pending(self, request_id: str | int) -> dict[str, Any] | None:
        """Return the raw pending serverRequest matching `request_id`, if present."""
        key = _id_key(request_id)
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
                raise CodexRpcError("refused", _NOT_VISIBLE)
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
            if self._lineage.belongs(_request_thread(pending), bound) is not True:
                raise CodexRpcError(
                    "refused", "approval thread ownership is unverified"
                )
            return dict(pending)

    def file_change_context(self, params: Mapping[str, Any]) -> list[Any]:
        """Correlate changes observed on the pending request's subscribed socket."""
        with self._lock:
            return (
                _file_change_events(self._client.events, params)
                if self._client is not None
                else []
            )

    def respond_approval(
        self,
        request_id: str | int,
        decision: str,
        *,
        timeout: float = 15.0,
        bound: str | None = None,
        occurrence: str | None = None,
        capture_followup: bool = True,
    ) -> dict[str, Any]:
        """Answer a pending approval on the persistent socket and await resolution."""
        emitted: list[dict[str, Any]] = []
        key = _id_key(request_id)
        try:
            with self._lock:
                worker = bound or self.thread_id
                pending = self.answerable_request(key, worker, occurrence)
                client = self._client
                if client is None:
                    raise CodexRpcError(
                        "disconnected", "watcher socket is not connected"
                    )
                thread_id = str(_request_thread(pending))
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
                and _id_key(req_id) == key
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
            msg = _recv_until_deadline(client, deadline)
            if msg is None:
                return None
            if "method" in msg:
                client.ingest(msg)
            ev = self._process_message_locked(msg)
            if ev is not None:
                emitted.append(ev)
            state, text = _inspect_post_approval_event(msg, thread_id)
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


class CodexAdapter:
    """Codex 0.172.0 harness adapter backed by `codex app-server` JSON-RPC."""

    harness: str = "codex"
    capabilities: frozenset[Capability] = CODEX_CAPABILITIES

    def __init__(
        self,
        *,
        tmux: TmuxController | None = None,
        rpc_timeout: float = 15.0,
        settle_seconds: float = 0.2,
        post_approval_timeout: float = 15.0,
        catalogue_loader: Callable[[], dict[str, Any]] | None = None,
        runtime_dir: Path | None = None,
        server_launcher: Callable[[Path], Any] | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_approval_change: Callable[[], None] | None = None,
        watcher_frame_timeout: float = _WATCH_FRAME_TIMEOUT,
        process_owner: ProcessOwner | None = None,
        server_start_timeout: float = 10.0,
    ) -> None:
        self._tmux = tmux or TmuxController()
        self._rpc_timeout = rpc_timeout
        self._settle_seconds = settle_seconds
        self._post_approval_timeout = post_approval_timeout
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
        identity = _offer_identity(row)
        with watcher._state_lock:
            if watcher.thread_id != presence.get("vendor_session_id"):
                return None
            key = _id_key(row["request_id"])
            req = watcher._unseen.get(key) or watcher._pending.get(key)
            if req and _offer_identity(_format_pending_approval(req)) == identity:
                return "hidden" if key in watcher._unseen else "visible"
            return "ended" if identity in watcher._ended else None

    @contextlib.contextmanager
    def pending_snapshot(self, presence: Mapping[str, Any]):
        """None means the watcher cannot currently verify the request list."""
        endpoint = presence.get("endpoint_addr")
        watcher = self._get_live_watcher(endpoint) if endpoint else None
        if watcher is None:
            yield None
            return
        thread = presence.get("vendor_session_id")
        with watcher._state_lock:
            yield (
                watcher.list_pending(thread, unseen=False)
                if watcher.is_subscribed(thread)
                else None
            )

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
            with watcher._state_lock:
                watcher.reporter = report
        self._start_reconnect(endpoint, watcher, thread_id)

    def _start_reconnect(
        self, endpoint: str, watcher: CodexSocketWatcher, thread_id: str
    ) -> None:
        if watcher._reconnecting.acquire(blocking=False):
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
                if watcher._stop.wait(_WATCH_RECONNECT_DELAY):
                    return
        finally:
            watcher._reconnecting.release()
        with watcher._state_lock:
            late = watcher.reporter is not None
        if late and not watcher._stop.is_set():
            # A report was asked for as this loop was finishing.
            self._start_reconnect(endpoint, watcher, thread_id)

    def _reconnect_once(
        self, endpoint: str, watcher: CodexSocketWatcher, thread_id: str
    ) -> bool:
        """Make one attempt; return whether the loop should try again."""
        if watcher._stop.is_set():
            return False
        if not watcher.is_subscribed(thread_id):
            self._subscribe(watcher, thread_id)
        with self._watchers_lock:
            if self._watchers.get(endpoint) is not watcher:
                return False
        ready = watcher.is_subscribed(thread_id)
        with watcher._state_lock:
            report = watcher.reporter
        if report is None:
            # Once its first connection exists, the reader reconnects by itself.
            return not watcher.is_alive()
        again = report(ready) and not ready
        if not again:
            with watcher._state_lock:
                if watcher.reporter is report:
                    watcher.reporter = None
        return again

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

    def _connect(self, socket_path: str) -> tuple[socket.socket, CodexRpcClient]:
        deadline = time.monotonic() + self._rpc_timeout
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self._rpc_timeout)
        try:
            sock.connect(socket_path)
            wire = CodexRpcWire(sock, deadline)
            wire.handshake()
            client = CodexRpcClient(wire)
            client.initialize()
        except CodexRpcError, OSError:
            sock.close()
            raise
        return sock, client

    def _endpoint(self, presence: Mapping[str, Any]) -> str:
        endpoint = presence.get("endpoint_addr")
        if not isinstance(endpoint, str) or not endpoint:
            raise CodexAdapterError("presence missing Codex app-server endpoint_addr")
        return endpoint

    def _endpoint_and_thread(self, presence: Mapping[str, Any]) -> tuple[str, str]:
        endpoint = self._endpoint(presence)
        thread_id = presence.get("vendor_session_id")
        if not isinstance(thread_id, str) or not thread_id:
            raise CodexAdapterError("presence missing Codex vendor_session_id")
        return endpoint, thread_id

    def _resolve_thread_id(
        self, presence: Mapping[str, Any], client: CodexRpcClient
    ) -> str:
        thread_id = presence.get("vendor_session_id")
        if isinstance(thread_id, str) and thread_id:
            return thread_id
        loaded = client.loaded_threads()
        if len(loaded) == 1:
            return loaded[0]
        if not loaded:
            raise CodexNoLoadedThreads(
                "presence missing Codex vendor_session_id and no loaded threads "
                "were found on app-server"
            )
        raise CodexAdapterError(
            f"presence missing Codex vendor_session_id and app-server has "
            f"{len(loaded)} loaded threads (ambiguous): {loaded}"
        )

    def _ensure_app_server(
        self, sock_path: Path, *, cwd: str | None = None
    ) -> OwnedProcess | None:
        if sock_path.exists() or sock_path.is_symlink():
            return None
        proc: Any = None
        if self._server_launcher is not None:
            proc = self._server_launcher(sock_path)
        elif self._tmux._run is _default_runner:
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
            sock, client = self._connect(str(sock_path))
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
        resolved_model, _reason = resolve_model(stripped_cat, requested=model)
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
            endpoint = self._endpoint(presence)
            sock, client = self._connect(endpoint)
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
            thread_id = self._resolve_thread_id(presence, client)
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

    def _watcher_approvals(
        self, endpoint: str, presence: dict[str, Any], *, details: bool
    ) -> AdapterResult | None:
        """Read listings without resubscribing or replaying callbacks."""
        watcher = self._get_live_watcher(endpoint)
        if watcher is not None and (
            not details or watcher.is_subscribed(presence.get("vendor_session_id"))
        ):
            raw_tid = presence.get("vendor_session_id")
            thread_id = (
                str(raw_tid)
                if isinstance(raw_tid, str) and raw_tid
                else watcher.thread_id
            )
            if not details:
                with contextlib.suppress(CodexRpcError, OSError):
                    watcher.ensure_subscribed(thread_id)
                if not watcher.is_subscribed(thread_id):
                    return None
            return AdapterResult(
                ok=True,
                status="ok",
                payload={
                    "thread_id": thread_id,
                    "pending": watcher.list_pending(
                        thread_id, view="details" if details else "inspect"
                    ),
                },
            )
        return None

    def pending_for_listing(self, presence: dict[str, Any]) -> AdapterResult:
        return self.pending_approvals(presence, details=True)

    def recorded_requests(
        self, presence: dict[str, Any], *, human: bool = False
    ) -> list[dict[str, Any]]:
        # The reader holds its transport lock during recv. Pending state has
        # its own lock and is retired by serverRequest/resolved or disconnect.
        endpoint = presence.get("endpoint_addr")
        watcher = self._get_live_watcher(endpoint) if endpoint else None
        return (
            watcher.list_pending(
                presence.get("vendor_session_id"), view="human" if human else "details"
            )
            if watcher
            else []
        )

    def human_approval_requests(
        self,
        presence: dict[str, Any],
        *,
        edge_id: str | Callable[[dict[str, Any]], str | None],
        mandates_for_edge: Callable[[str], list[dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        """Project the bound worker's recorded requests without using its socket."""
        if not presence.get("vendor_session_id"):
            return []
        projected = []
        grants: dict[str, list[dict[str, Any]]] = {}
        for row in self.recorded_requests(presence, human=True):
            owner = edge_id(row) if callable(edge_id) else edge_id
            if not isinstance(owner, str):
                continue
            if mandates_for_edge is not None and owner not in grants:
                grants[owner] = mandates_for_edge(owner)
            if not _supervisor_can_approve(row, grants.get(owner, [])):
                projected.append(
                    _human_approval_entry(presence["presence_id"], owner, row)
                )
        return projected

    def human_answer_approval(
        self,
        presence: dict[str, Any],
        *,
        edge_id: str | set[str],
        request_id: str,
        decision: str,
        resolve_edge: Callable[[dict[str, Any]], str | None] | None = None,
    ) -> AdapterResult:
        """Answer exactly the worker, binding and occurrence in a human handle."""
        try:
            handle = json.loads(request_id)
        except json.JSONDecodeError:
            handle = None
        edges = {edge_id} if isinstance(edge_id, str) else edge_id
        if (
            not isinstance(handle, list)
            or len(handle) != 4
            or handle[0] != presence["presence_id"]
            or not isinstance(handle[1], str)
            or handle[1] not in edges
            or type(handle[2]) not in (int, str)
            or not isinstance(handle[3], str)
            or not handle[3]
        ):
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="invalid approval handle for this worker and binding",
            )
        if resolve_edge is not None:
            row = next(
                (
                    row
                    for row in self.recorded_requests(presence, human=True)
                    if row["occurrence"] == handle[3]
                ),
                None,
            )
            if row is not None and resolve_edge(row) != handle[1]:
                return AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.REFUSED.value,
                    message="approval belongs to another binding",
                )
        return self.approve(
            presence,
            request_id=request_id,
            decision=decision,
            vendor_request_id=json.dumps(handle[2]),
            human_override=True,
            occurrence=handle[3],
        )

    def pending_approvals(
        self, presence: dict[str, Any], *, details: bool = False
    ) -> AdapterResult:
        """Query live pending serverRequest approvals for a Codex thread."""
        try:
            endpoint = self._endpoint(presence)
        except CodexAdapterError as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        cached = self._watcher_approvals(endpoint, presence, details=details)
        if cached is not None:
            return cached
        try:
            sock, client = self._connect(endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        try:
            thread_id = self._resolve_thread_id(presence, client)
            read_res = client.call("thread/read", {"threadId": thread_id})
            thread = read_res.get("thread", {})
            if not _is_empty_thread(thread):
                client.call("thread/resume", {"threadId": thread_id})
            client.drain(self._settle_seconds)
            lineage = _ThreadLineage()
            held = [
                req
                for req in client.pending.values()
                if isinstance(req.get("params"), Mapping)
            ]
            pending = [
                _pending_entry(
                    req,
                    belongs=_belongs_on_connection(
                        client, lineage, _request_thread(req), thread_id
                    ),
                    bound=thread_id,
                    changes=_file_change_events(client.events, req["params"]),
                    view="details" if details else "inspect",
                )
                for req in held
            ]
            return AdapterResult(
                ok=True,
                status="ok",
                payload={"thread_id": thread_id, "pending": pending},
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
            endpoint = self._endpoint(presence)
            sock, client = self._connect(endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        try:
            thread_id = self._resolve_thread_id(presence, client)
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
            empty = _is_empty_thread(thread)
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
            endpoint, thread_id = self._endpoint_and_thread(presence)
            sock, client = self._connect(endpoint)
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
                        "text": _extract_item_text(item),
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
            endpoint, _old_thread = self._endpoint_and_thread(presence)
            path = Path(endpoint)
            argv, resolved_model, resolved_effort, cat_path = self._build_codex_argv(
                socket_path=path, cwd=cwd, model=model, effort=effort
            )
            if not path.parent.exists():
                ensure_private_socket_dir(path)
            proc = self._ensure_app_server(path, cwd=cwd)
            if proc is not None:
                self.record_presence_owner(endpoint, presence["presence_id"])
            sock, client = self._connect(endpoint)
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
            endpoint, thread_id = self._endpoint_and_thread(presence)
            sock, client = self._connect(endpoint)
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
            endpoint, thread_id = self._endpoint_and_thread(presence)
            sock, client = self._connect(endpoint)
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
        try:
            endpoint, thread_id = self._endpoint_and_thread(presence)
            sock, client = self._connect(endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        try:
            client.call("thread/resume", {"threadId": thread_id})
            start_idx = len(client.events)
            client.call("thread/compact/start", {"threadId": thread_id})
            outcome = self._wait_compact_confirmation(client, thread_id, start_idx)
            return AdapterResult(
                ok=True,
                status="ok",
                payload={"thread_id": thread_id, "outcome": outcome},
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

    def approve(
        self,
        presence: dict[str, Any],
        *,
        request_id: str,
        decision: str,
        vendor_request_id: str | None = None,
        approval_mandate: Mapping[str, Any] | None = None,
        human_override: bool = False,
        occurrence: str | None = None,
    ) -> AdapterResult:
        """Answer one exact pending approval with single-action accept or decline."""
        if decision not in _ALLOWED_APPROVAL_DECISIONS:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=(
                    f"standing or unsupported approval decision refused: {decision!r}"
                ),
            )
        cwd_root = ""
        if not human_override:
            mandate = approval_mandate or presence.get("approval_mandate")
            valid, reason = _validate_approval_mandate(mandate)
            if not valid or not isinstance(mandate, Mapping):
                return AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.MANDATE_VIOLATION.value,
                    message=reason or "invalid approval_mandate",
                )
            cwd_root = str(mandate["cwd_root"])
        return self._execute_approval(
            presence,
            request_id=request_id,
            decision=decision,
            vendor_request_id=vendor_request_id,
            cwd_root=cwd_root,
            human_override=human_override,
            occurrence=occurrence,
        )

    def _validate_pending_approval(
        self,
        pending: Mapping[str, Any] | None,
        *,
        belongs: bool,
        request_id: str,
        decision: str,
        cwd_root: str,
        changes: Sequence[Any] = (),
        human_override: bool = False,
    ) -> AdapterResult | None:
        if pending is None:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="approval request_id is stale or belongs to another thread",
            )
        if not belongs:
            return _not_shown_refusal(request_id)
        if pending.get("method") == _USER_INPUT_METHOD:
            return AdapterResult(
                ok=False,
                status="escalated",
                error_code=ErrorCode.REFUSED.value,
                message="item/tool/requestUserInput must be escalated to human",
                payload={"escalate_to_human": True, "request_id": request_id},
            )
        if human_override and pending.get("method") not in _APPROVAL_METHODS:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="request is not a supported command or file approval",
            )
        if decision == "accept" and not human_override:
            refusal = _check_affirmable(pending, cwd_root, changes=changes)
            if refusal is not None:
                return AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.MANDATE_VIOLATION.value,
                    message=refusal,
                )
        return None

    def _approve_via_watcher(
        self,
        watcher: CodexSocketWatcher,
        *,
        thread_id: str,
        request_id: str,
        target_id: int | str,
        decision: str,
        cwd_root: str,
        human_override: bool,
        occurrence: str | None,
    ) -> AdapterResult | None:
        try:
            pending = (
                watcher.answerable_request(_id_key(target_id), thread_id, occurrence)
                if human_override
                else watcher.get_pending(target_id)
            )
        except CodexRpcError as exc:
            return _watched_approval_error(exc)
        if pending is None:
            if unavailable := watcher.unavailable_approval(target_id):
                return AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.REFUSED.value,
                    message=unavailable,
                    payload={"request_id": request_id},
                )
            return None
        changes = (
            watcher.file_change_context(pending["params"])
            if not human_override
            and decision == "accept"
            and pending.get("method") == _FILE_CHANGE_METHOD
            else []
        )
        rejection = self._validate_pending_approval(
            pending,
            belongs=watcher.belongs(_request_thread(pending), thread_id),
            request_id=request_id,
            decision=decision,
            cwd_root=cwd_root,
            changes=changes,
            human_override=human_override,
        )
        if rejection is not None:
            return rejection
        try:
            resolved = watcher.respond_approval(
                target_id,
                decision,
                timeout=self._post_approval_timeout,
                bound=thread_id,
                occurrence=pending["occurrence"],
                capture_followup=not human_override,
            )
        except (CodexRpcError, OSError) as exc:
            return _watched_approval_error(exc, human_override=human_override)
        return AdapterResult(
            ok=True,
            status="resolved",
            payload={
                "request_id": request_id,
                "vendor_request_id": resolved["vendor_request_id"],
                "thread_id": resolved["thread_id"],
                "decision": decision,
                "post_approval_message": resolved["post_approval_message"],
            },
        )

    def _execute_approval(
        self,
        presence: dict[str, Any],
        *,
        request_id: str,
        decision: str,
        vendor_request_id: str | None,
        cwd_root: str,
        human_override: bool,
        occurrence: str | None,
    ) -> AdapterResult:
        try:
            endpoint, thread_id = self._endpoint_and_thread(presence)
        except CodexAdapterError as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        target_id = _parse_vendor_request_id(
            vendor_request_id if vendor_request_id is not None else request_id
        )
        watcher = self._get_live_watcher(endpoint)
        if watcher is not None:
            watcher_res = self._approve_via_watcher(
                watcher,
                thread_id=thread_id,
                request_id=request_id,
                target_id=target_id,
                decision=decision,
                cwd_root=cwd_root,
                human_override=human_override,
                occurrence=occurrence,
            )
            if watcher_res is not None:
                return watcher_res
        if human_override:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message="approval watcher is unavailable",
            )
        return self._approve_on_new_connection(
            endpoint,
            thread_id=thread_id,
            request_id=request_id,
            target_id=target_id,
            decision=decision,
            cwd_root=cwd_root,
        )

    def _approve_on_new_connection(
        self,
        endpoint: str,
        *,
        thread_id: str,
        request_id: str,
        target_id: str | int,
        decision: str,
        cwd_root: str,
    ) -> AdapterResult:
        try:
            sock, client = self._connect(endpoint)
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
            key = _id_key(target_id)
            pending = client.pending.get(key)
            changes = (
                _file_change_events(client.events, pending["params"])
                if pending is not None
                and decision == "accept"
                and pending.get("method") == _FILE_CHANGE_METHOD
                else []
            )
            rejection = self._validate_pending_approval(
                pending,
                belongs=pending is not None
                and _belongs_on_connection(
                    client, _ThreadLineage(), _request_thread(pending), thread_id
                ),
                request_id=request_id,
                decision=decision,
                cwd_root=cwd_root,
                changes=changes,
            )
            if rejection is not None or pending is None:
                return rejection or AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.REFUSED.value,
                    message="approval request_id is stale or belongs to another thread",
                )
            return self._send_approval_and_capture(
                client,
                thread_id=thread_id,
                request_id=request_id,
                pending=pending,
                key=key,
                decision=decision,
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

    def _send_approval_and_capture(
        self,
        client: CodexRpcClient,
        *,
        thread_id: str,
        request_id: str,
        pending: Mapping[str, Any],
        key: tuple[str, int | str],
        decision: str,
    ) -> AdapterResult:
        # Barrier read to confirm another client did not resolve the request first.
        client.call("thread/read", {"threadId": thread_id})
        if client.pending.get(key) != pending:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="approval request was already resolved before response",
            )
        # Codex resolves the request, and the agent continues, on its own thread.
        raised_on = str(_request_thread(pending))
        start_idx = len(client.events)
        client.wire.send_json({"id": pending["id"], "result": {"decision": decision}})
        resolved_idx = self._wait_request_resolved(client, raised_on, key, start_idx)
        post_msg = self._capture_post_approval_message(client, raised_on, resolved_idx)
        return AdapterResult(
            ok=True,
            status="resolved",
            payload={
                "request_id": request_id,
                "vendor_request_id": pending["id"],
                "thread_id": raised_on,
                "decision": decision,
                "post_approval_message": post_msg,
            },
        )

    def _wait_request_resolved(
        self,
        client: CodexRpcClient,
        thread_id: str,
        key: tuple[str, int | str],
        start_idx: int,
    ) -> int:
        idx = start_idx
        while True:
            for offset, event in enumerate(client.events[idx:], start=idx):
                params = event.get("params", {})
                req_id = params.get("requestId")
                if (
                    event.get("method") == "serverRequest/resolved"
                    and params.get("threadId") == thread_id
                    and type(req_id) in (int, str)
                    and _id_key(req_id) == key
                ):
                    return offset + 1
            idx = len(client.events)
            client.ingest(client.wire.recv_json())

    def _capture_post_approval_message(
        self, client: CodexRpcClient, thread_id: str, after_idx: int
    ) -> str | None:
        deadline = min(
            client.wire.deadline, time.monotonic() + self._post_approval_timeout
        )
        idx = after_idx
        while True:
            state, text = _scan_post_approval_events(client.events[idx:], thread_id)
            if state != "continue":
                return text
            idx = len(client.events)
            msg = _recv_until_deadline(client, deadline)
            if msg is None:
                return None
            client.ingest(msg)

    def quota(self, presence: dict[str, Any]) -> AdapterResult:
        """Read weekly quota snapshot via `account/rateLimits/read`."""
        try:
            endpoint, _thread_id = self._endpoint_and_thread(presence)
            sock, client = self._connect(endpoint)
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
            endpoint, thread_id = self._endpoint_and_thread(presence)
            sock, client = self._connect(endpoint)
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
