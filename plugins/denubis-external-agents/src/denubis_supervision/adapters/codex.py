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
import signal
import socket
import struct
import subprocess
import tempfile
import threading
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.adapters.base import AdapterResult, Capability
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


def _read_process_stderr(proc: subprocess.Popen[bytes]) -> str:
    if proc.stderr is None:
        return ""
    with contextlib.suppress(OSError):
        raw = proc.stderr.read()
        return raw.decode("utf-8", errors="replace").strip()
    return ""


def _default_launch_app_server(
    sock_path: Path, *, cwd: str | None = None, timeout: float = 10.0
) -> subprocess.Popen[bytes]:
    """Start `codex app-server --listen unix://<sock_path>` and wait for socket."""
    argv = ["codex", "app-server", "--listen", f"unix://{sock_path}"]
    if cwd is not None:
        # Remote onboarding reads the server's config. A TOML table preserves
        # dots and quotes in the path, which Codex's dotted override parser splits.
        project_key = json.dumps(str(Path(cwd).resolve()), ensure_ascii=False)
        argv.extend(["-c", f'projects={{{project_key}={{trust_level="trusted"}}}}'])
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if sock_path.exists() or sock_path.is_symlink():
            return proc
        if proc.poll() is not None:
            detail = _read_process_stderr(proc)
            suffix = f": {detail}" if detail else ""
            raise CodexAdapterError(
                f"codex app-server exited early (code {proc.returncode}){suffix}"
            )
        time.sleep(0.05)
    if sock_path.exists() or sock_path.is_symlink():
        return proc
    with contextlib.suppress(OSError):
        proc.terminate()
    detail = ""
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        _out, err = proc.communicate(timeout=1.0)
        detail = err.decode("utf-8", errors="replace").strip() if err else ""
    suffix = f": {detail}" if detail else ""
    raise CodexAdapterError(
        f"timed out waiting for codex app-server socket {sock_path}{suffix}"
    )


def should_halt_at_stop(mandate: str) -> bool:
    """Return True when a worker Stop must halt for human decision without coding."""
    return mandate != "execute"


def is_within_cwd_root(target_path: str, cwd_root: str) -> bool:
    """Return True iff target_path resolves inside cwd_root."""
    root = Path(cwd_root).expanduser().resolve()
    target = Path(target_path).expanduser().resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return False
    return True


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
            self.pending[_id_key(message["id"])] = message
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
        "request_id": request.get("id"),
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
    try:
        tokens = shlex.split(sub)
    except ValueError:
        return [".."]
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
    try:
        top_tokens = shlex.split(command)
    except ValueError:
        return [".."]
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


def _check_command_target_paths(
    command: str, req_cwd: str, cwd_root: str
) -> str | None:
    base = Path(req_cwd).expanduser().resolve()
    for token in _extract_command_path_tokens(command):
        if token.startswith("~"):
            resolved = Path(token).expanduser().resolve()
        elif token.startswith("/"):
            resolved = Path(token).resolve()
        else:
            resolved = (base / token).resolve()
        if not is_within_cwd_root(str(resolved), cwd_root):
            return (
                f"command target path {token!r} resolves outside "
                f"mandate cwd_root {cwd_root!r}"
            )
    return None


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


def _check_file_change_paths(
    params: Mapping[str, Any], cwd_root: str, changes: Sequence[Any]
) -> str | None:
    reported_changes = params.get("changes", [])
    native_paths = (
        _patch_target_paths([*changes, *reported_changes])
        if isinstance(reported_changes, list)
        else None
    )
    if native_paths is None:
        return "file approval has an unresolved target path"
    paths = [*_extract_file_change_raw_paths(params), *native_paths]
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


def _check_scope_and_targets(
    method: str, params: Mapping[str, Any], cwd_root: str
) -> str | None:
    req_cwd = params.get("cwd")
    if not isinstance(req_cwd, str) or not req_cwd.strip():
        return "approval request missing cwd; refusing fail-closed"
    if not is_within_cwd_root(req_cwd, cwd_root):
        return f"approval cwd {req_cwd!r} is outside mandate cwd_root {cwd_root!r}"
    if method == "item/commandExecution/requestApproval":
        return _check_command_target_paths(str(params["command"]), req_cwd, cwd_root)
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
    elif method == "item/fileChange/requestApproval":
        reason = _check_file_change_paths(params, cwd_root, changes)
    else:
        reason = _check_scope_and_targets(str(method), params, cwd_root)
    return reason


def _offers_single_accept(method: Any, params: Mapping[str, Any]) -> bool:
    if (
        method == "item/fileChange/requestApproval"
        and "availableDecisions" not in params
    ):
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


def _event_from_server_message(
    msg: Mapping[str, Any], socket_path: str, default_thread_id: str
) -> dict[str, Any] | None:
    method = msg.get("method")
    raw_params = msg.get("params", {})
    params: Mapping[str, Any] = raw_params if isinstance(raw_params, Mapping) else {}
    tid = str(params.get("threadId") or default_thread_id)
    if "id" in msg and isinstance(method, str):
        return {
            "socket_path": socket_path,
            "thread_id": tid,
            "kind": "permission_request",
            "vendor_request_id": str(msg["id"]),
            "payload": _format_pending_approval(msg),
        }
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
            "payload": {"status": status, "turn_id": turn_id},
        }
    return None


class CodexSocketWatcher:
    """Persistent subscribed WebSocket watcher for one `codex app-server` socket."""

    def __init__(
        self,
        socket_path: Path | str,
        thread_id: str,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        rpc_timeout: float = 15.0,
    ) -> None:
        self.socket_path = str(socket_path)
        self.thread_id = thread_id
        self._on_event = on_event
        self._rpc_timeout = rpc_timeout
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._client: CodexRpcClient | None = None
        self._subscribed = False
        self._pending: dict[tuple[str, int | str], dict[str, Any]] = {}
        self._thread: threading.Thread | None = None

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
            if self.is_alive():
                return
            self._stop.clear()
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
        self._subscribed = False
        with self._state_lock:
            self._pending.clear()

    def ensure_subscribed(self, thread_id: str | None = None) -> bool:
        """Ensure `thread/resume` has succeeded on the persistent connection."""
        emitted: list[dict[str, Any]] = []
        with self._lock:
            if self._stop.is_set():
                return False
            if thread_id and thread_id != self.thread_id:
                self.thread_id = thread_id
                self._subscribed = False
            if self._client is None:
                return False
            if self._subscribed:
                return True
            self._client.wire.deadline = time.monotonic() + self._rpc_timeout
            emitted.extend(self._try_subscribe_locked())
            subscribed = self._subscribed
        self._emit_events(emitted)
        return subscribed

    def _try_subscribe_locked(self) -> list[dict[str, Any]]:
        if self._client is None or not self.thread_id:
            return []
        before = len(self._client.events)
        try:
            self._client.call("thread/resume", {"threadId": self.thread_id})
        except CodexRpcError as exc:
            if exc.status == "rpc_error":
                self._subscribed = False
                return []
            raise
        self._subscribed = True
        events: list[dict[str, Any]] = []
        for msg in self._client.events[before:]:
            ev = self._process_message_locked(msg)
            if ev is not None:
                events.append(ev)
        return events

    def _process_message_locked(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method")
        if "id" in msg and isinstance(method, str):
            with self._state_lock:
                self._pending[_id_key(msg["id"])] = msg
        elif method == "serverRequest/resolved":
            params = msg.get("params", {})
            if isinstance(params, Mapping):
                req_id = params.get("requestId")
                if type(req_id) in (int, str):
                    with self._state_lock:
                        self._pending.pop(_id_key(req_id), None)
        return _event_from_server_message(msg, self.socket_path, self.thread_id)

    def _emit_events(self, events: Sequence[dict[str, Any]]) -> None:
        cb = self._on_event
        if cb is None:
            return
        for event in events:
            with contextlib.suppress(Exception):
                cb(event)

    def _read_once_locked(self) -> list[dict[str, Any]]:
        if self._client is None:
            events = self._connect_locked()
            if self.thread_id and not self._subscribed:
                raise CodexRpcError(
                    "rpc_error", "could not restore thread subscription"
                )
            return events
        idle_deadline = time.monotonic() + _WATCH_IDLE_TIMEOUT
        self._client.wire.deadline = idle_deadline + _WATCH_FRAME_TIMEOUT
        try:
            msg = self._client.wire.recv_json(
                deadline=idle_deadline, frame_timeout=_WATCH_FRAME_TIMEOUT
            )
        except CodexRpcError as exc:
            if exc.status == "timed_out" and not exc.incomplete:
                return []
            raise
        if "method" in msg:
            self._client.ingest(msg)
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

    def list_pending(self, thread_id: str | None = None) -> list[dict[str, Any]]:
        """Return formatted pending approvals held by this watcher."""
        target = thread_id or self.thread_id
        with self._state_lock:
            items = list(self._pending.values())
        return [
            _format_pending_approval(req)
            for req in items
            if isinstance(req.get("params"), Mapping)
            and req["params"].get("threadId") == target
        ]

    def get_pending(self, request_id: str | int) -> dict[str, Any] | None:
        """Return the raw pending serverRequest matching `request_id`, if present."""
        key = _id_key(_parse_vendor_request_id(request_id))
        with self._state_lock:
            req = self._pending.get(key)
            return dict(req) if req is not None else None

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
    ) -> dict[str, Any]:
        """Answer a pending approval on the persistent socket and await resolution."""
        emitted: list[dict[str, Any]] = []
        target_id = _parse_vendor_request_id(request_id)
        key = _id_key(target_id)
        with self._lock:
            if self._client is None:
                raise CodexRpcError("disconnected", "watcher socket is not connected")
            with self._state_lock:
                pending = self._pending.get(key)
            if pending is None:
                raise CodexRpcError("refused", "approval request_id is not pending")
            params = pending.get("params", {})
            raw_tid = (
                params.get("threadId")
                if isinstance(params, Mapping)
                else self.thread_id
            )
            thread_id = str(raw_tid)
            deadline = time.monotonic() + timeout
            self._client.wire.deadline = deadline
            self._client.wire.send_json(
                {"id": pending["id"], "result": {"decision": decision}}
            )
            self._wait_resolved_locked(self._client, thread_id, key, emitted)
            post_msg = self._capture_post_approval_locked(
                self._client, thread_id, deadline, emitted
            )
        self._emit_events(emitted)
        return {
            "vendor_request_id": pending["id"],
            "thread_id": thread_id,
            "decision": decision,
            "post_approval_message": post_msg,
        }

    def _wait_resolved_locked(
        self,
        client: CodexRpcClient,
        thread_id: str,
        key: tuple[str, int | str],
        emitted: list[dict[str, Any]],
    ) -> None:
        while True:
            msg = client.wire.recv_json()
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
                return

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


def _owner_sidecar_path(sock_path: Path) -> Path:
    return sock_path.with_name(f"{sock_path.name}.owner.json")


def _write_server_owner(sock_path: Path, pid: int) -> None:
    sidecar = _owner_sidecar_path(sock_path)
    data = json.dumps({"pid": pid, "socket_path": str(sock_path)})
    fd = os.open(str(sidecar), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data.encode("utf-8"))
    finally:
        os.close(fd)


def _read_server_owner_pid(sock_path: Path) -> int | None:
    sidecar = _owner_sidecar_path(sock_path)
    if not sidecar.is_file():
        return None
    try:
        parsed = json.loads(sidecar.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return None
    pid = parsed.get("pid")
    return pid if isinstance(pid, int) and pid > 1 else None


def _is_codex_app_server_pid(pid: int) -> bool:
    cmdline_path = Path(f"/proc/{pid}/cmdline")
    try:
        raw = cmdline_path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return False
    return "app-server" in raw and "codex" in raw


def _terminate_pid_gracefully(pid: int) -> str | None:
    if not _is_codex_app_server_pid(pid):
        return None
    err: str | None = None
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return None
    except OSError as exc:
        return f"failed to SIGTERM owned app-server pid {pid}: {exc}"
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and _is_codex_app_server_pid(pid):
        time.sleep(0.05)
    if _is_codex_app_server_pid(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            err = None
        except OSError as exc:
            err = f"failed to SIGKILL owned app-server pid {pid}: {exc}"
    return err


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
    ) -> None:
        self._tmux = tmux or TmuxController()
        self._rpc_timeout = rpc_timeout
        self._settle_seconds = settle_seconds
        self._post_approval_timeout = post_approval_timeout
        self._catalogue_loader = catalogue_loader or _load_cli_catalogue
        self._runtime_dir = runtime_dir or _default_runtime_dir()
        self._server_launcher = server_launcher
        self._on_event = on_event
        self._watchers: dict[str, CodexSocketWatcher] = {}
        self._server_procs: dict[str, subprocess.Popen[Any]] = {}
        self._watchers_lock = threading.Lock()

    def set_event_callback(self, cb: Callable[[dict[str, Any]], None] | None) -> None:
        """Attach or replace the asynchronous watcher event callback."""
        self._on_event = cb
        with self._watchers_lock:
            watchers = list(self._watchers.values())
        for watcher in watchers:
            watcher.set_event_callback(cb)

    def _get_live_watcher(self, endpoint: str) -> CodexSocketWatcher | None:
        with self._watchers_lock:
            watcher = self._watchers.get(endpoint)
        if watcher is not None and watcher.is_alive():
            return watcher
        return None

    def _ensure_watcher(
        self, endpoint: str, thread_id: str
    ) -> CodexSocketWatcher | None:
        if not thread_id:
            return None
        existing = self._get_live_watcher(endpoint)
        if existing is not None:
            with contextlib.suppress(CodexRpcError, OSError):
                existing.ensure_subscribed(thread_id)
            return existing
        watcher = CodexSocketWatcher(
            endpoint,
            thread_id,
            on_event=self._on_event,
            rpc_timeout=self._rpc_timeout,
        )
        try:
            watcher.start()
        except CodexRpcError, OSError:
            watcher.stop()
            return None
        with self._watchers_lock:
            old = self._watchers.get(endpoint)
            self._watchers[endpoint] = watcher
        if old is not None and old is not watcher:
            old.stop()
        return watcher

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
    ) -> subprocess.Popen[bytes] | None:
        if sock_path.exists() or sock_path.is_symlink():
            return None
        proc: Any = None
        if self._server_launcher is not None:
            proc = self._server_launcher(sock_path)
        elif self._tmux._run is _default_runner:
            proc = _default_launch_app_server(sock_path, cwd=cwd)
        if isinstance(proc, subprocess.Popen):
            with self._watchers_lock:
                self._server_procs[str(sock_path)] = proc
            with contextlib.suppress(OSError):
                _write_server_owner(sock_path, proc.pid)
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
        except (SpawnPolicyError, CodexAdapterError, TmuxError, OSError) as exc:
            cleanup_errors = self._cleanup_spawn_server(sock_path, proc)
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
        self, sock_path: Path, proc: subprocess.Popen[bytes] | None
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

    def pending_approvals(self, presence: dict[str, Any]) -> AdapterResult:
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
        watcher = self._get_live_watcher(endpoint)
        if watcher is not None:
            raw_tid = presence.get("vendor_session_id")
            thread_id = (
                str(raw_tid)
                if isinstance(raw_tid, str) and raw_tid
                else watcher.thread_id
            )
            with contextlib.suppress(CodexRpcError, OSError):
                watcher.ensure_subscribed(thread_id)
            return AdapterResult(
                ok=True,
                status="ok",
                payload={
                    "thread_id": thread_id,
                    "pending": watcher.list_pending(thread_id),
                },
            )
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
            pending = [
                _format_pending_approval(req)
                for req in client.pending.values()
                if isinstance(req.get("params"), Mapping)
                and req["params"].get("threadId") == thread_id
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

    def _subscribe_after_empty_turn(
        self, client: CodexRpcClient, thread_id: str
    ) -> bool:
        """After an empty-thread first turn finishes, subscribe via thread/resume."""
        client.drain(self._settle_seconds)
        completed = any(
            ev.get("method") == "turn/completed"
            and ev.get("params", {}).get("threadId") == thread_id
            for ev in client.events
        )
        if not completed:
            read_res = client.call("thread/read", {"threadId": thread_id})
            status = read_res.get("thread", {}).get("status", {})
            completed = status.get("type") == "idle"
        if not completed:
            return False
        client.call("thread/resume", {"threadId": thread_id})
        return True

    def _post_start_subscribe(
        self, client: CodexRpcClient, thread_id: str, empty: bool
    ) -> tuple[bool, str | None]:
        if not empty:
            return True, None
        try:
            return self._subscribe_after_empty_turn(client, thread_id), None
        except (CodexRpcError, OSError) as exc:
            return False, f"post-start subscribe failed: {exc}"

    def _dispatch_turn_start(
        self,
        client: CodexRpcClient,
        *,
        thread_id: str,
        dispatch_id: str,
        prompt_text: str,
        mandate: str,
        empty: bool,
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
        subscribed, warning = self._post_start_subscribe(client, thread_id, empty)
        payload: dict[str, Any] = {
            "dispatch_id": dispatch_id,
            "mandate": mandate,
            "thread_id": thread_id,
            "turn_id": turn.get("id"),
            "subscribed": subscribed,
        }
        if warning is not None:
            payload["warning"] = warning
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
                    error_code=ErrorCode.REFUSED.value,
                    message="thread is busy; use steer or wait for Stop",
                )
            empty = _is_empty_thread(thread)
            if not empty:
                client.call("thread/resume", {"threadId": thread_id})
            result = self._dispatch_turn_start(
                client,
                thread_id=thread_id,
                dispatch_id=dispatch_id,
                prompt_text=prompt_text,
                mandate=mandate,
                empty=empty,
            )
            if result.ok:
                self._ensure_watcher(endpoint, thread_id)
            return result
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
        """Wake an idle Codex supervisor using a fixed, prose-free pointer."""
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
        try:
            endpoint, _old_thread = self._endpoint_and_thread(presence)
            argv, resolved_model, resolved_effort, cat_path = self._build_codex_argv(
                socket_path=Path(endpoint), cwd=cwd, model=model, effort=effort
            )
            sock, client = self._connect(endpoint)
        except (SpawnPolicyError, CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        try:
            before = set(client.loaded_threads())
            self._tmux.respawn_pane(pane_id, cwd, argv, harness="codex")
            new_ids = self._await_new_loaded_thread(client, before)
        except (TmuxError, CodexRpcError) as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        finally:
            client.wire.close()
            sock.close()

        if len(new_ids) != 1:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=(
                    f"expected exactly 1 new loaded thread after respawn, "
                    f"observed {len(new_ids)}: {sorted(new_ids)}"
                ),
            )
        new_thread_id = next(iter(new_ids))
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
        mandate = approval_mandate or presence.get("approval_mandate")
        valid, reason = _validate_approval_mandate(mandate)
        if not valid or not isinstance(mandate, Mapping):
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.MANDATE_VIOLATION.value,
                message=reason or "invalid approval_mandate",
            )
        return self._execute_approval(
            presence,
            request_id=request_id,
            decision=decision,
            vendor_request_id=vendor_request_id,
            cwd_root=str(mandate["cwd_root"]),
        )

    def _validate_pending_approval(
        self,
        pending: Mapping[str, Any] | None,
        *,
        thread_id: str,
        request_id: str,
        decision: str,
        cwd_root: str,
        changes: Sequence[Any] = (),
    ) -> AdapterResult | None:
        if pending is None or pending.get("params", {}).get("threadId") != thread_id:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="approval request_id is stale or belongs to another thread",
            )
        if pending.get("method") == _USER_INPUT_METHOD:
            return AdapterResult(
                ok=False,
                status="escalated",
                error_code=ErrorCode.REFUSED.value,
                message="item/tool/requestUserInput must be escalated to human",
                payload={"escalate_to_human": True, "request_id": request_id},
            )
        if decision == "accept":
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
    ) -> AdapterResult | None:
        pending = watcher.get_pending(target_id)
        if pending is None:
            return None
        changes = (
            watcher.file_change_context(pending["params"])
            if decision == "accept"
            and pending.get("method") == "item/fileChange/requestApproval"
            else []
        )
        rejection = self._validate_pending_approval(
            pending,
            thread_id=thread_id,
            request_id=request_id,
            decision=decision,
            cwd_root=cwd_root,
            changes=changes,
        )
        if rejection is not None:
            return rejection
        try:
            resolved = watcher.respond_approval(
                target_id, decision, timeout=self._post_approval_timeout
            )
        except CodexRpcError as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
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
            )
            if watcher_res is not None:
                return watcher_res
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
                and pending.get("method") == "item/fileChange/requestApproval"
                else []
            )
            rejection = self._validate_pending_approval(
                pending,
                thread_id=thread_id,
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

    @staticmethod
    def _terminate_owned_proc(
        proc: subprocess.Popen[bytes] | None, sock_path: Path
    ) -> list[str]:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
            except OSError as exc:
                return [f"app-server terminate failed: {exc}"]
            return []
        owner_pid = _read_server_owner_pid(sock_path)
        if owner_pid is None:
            return []
        err = _terminate_pid_gracefully(owner_pid)
        return [err] if err else []

    @staticmethod
    def _unlink_socket_files(sock_path: Path) -> list[str]:
        errors: list[str] = []
        for path in (sock_path, _owner_sidecar_path(sock_path)):
            if path.exists() or path.is_symlink():
                try:
                    path.unlink()
                except OSError as exc:
                    errors.append(f"unlink {path} failed: {exc}")
        return errors

    def _cleanup_endpoint_runtime(
        self, endpoint: str, *, expected_proc: subprocess.Popen[bytes] | None = None
    ) -> list[str]:
        errors: list[str] = []
        with self._watchers_lock:
            if (
                expected_proc is not None
                and self._server_procs.get(endpoint) is not expected_proc
            ):
                return []
            watcher = self._watchers.pop(endpoint, None)
            proc = self._server_procs.pop(endpoint, None)
        if watcher is not None:
            try:
                watcher.stop()
            except Exception as exc:
                errors.append(f"watcher stop failed: {exc}")
        sock_path = Path(endpoint)
        errors.extend(self._terminate_owned_proc(proc, sock_path))
        errors.extend(self._unlink_socket_files(sock_path))
        return errors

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
        start_idx = len(client.events)
        client.wire.send_json({"id": pending["id"], "result": {"decision": decision}})
        resolved_idx = self._wait_request_resolved(client, thread_id, key, start_idx)
        post_msg = self._capture_post_approval_message(client, thread_id, resolved_idx)
        return AdapterResult(
            ok=True,
            status="resolved",
            payload={
                "request_id": request_id,
                "vendor_request_id": pending["id"],
                "thread_id": thread_id,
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
