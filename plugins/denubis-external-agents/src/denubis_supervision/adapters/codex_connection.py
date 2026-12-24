"""WebSocket framing, JSON-RPC calls and Codex thread records."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import socket
import struct
import time
from collections.abc import Mapping
from typing import Any

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_MAX_FRAME = 64 * 1024 * 1024
_MAX_MESSAGE = 64 * 1024 * 1024
_MAX_PAGES = 100


_MAX_UPGRADE_BYTES = 16384
_STATUS_FIELDS = 2
_LENGTH_16 = 126
_LENGTH_64 = 127
_LENGTH_16_LIMIT = 65536
_PING = 9
_PONG = 10
_CLOSE = 8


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


def id_key(value: Any) -> tuple[str, int | str]:
    if type(value) not in (int, str):
        raise CodexRpcError("protocol_error", f"invalid RPC id: {value!r}")
    return type(value).__name__, value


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
            if len(raw) >= _MAX_UPGRADE_BYTES:
                raise CodexRpcError("protocol_error", "oversized WebSocket upgrade")
            raw.extend(self._read_exact(1))
        self._validate_upgrade(raw.decode("ascii"), key)
        self.upgraded = True

    def _validate_upgrade(self, text: str, key: str) -> None:
        lines = text.split("\r\n")
        status = lines[0].split()
        if len(status) < _STATUS_FIELDS or status[:_STATUS_FIELDS] != [
            "HTTP/1.1",
            "101",
        ]:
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
        if length < _LENGTH_16:
            header = first + bytes([0x80 | length])
        elif length < _LENGTH_16_LIMIT:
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
        if length == _LENGTH_16:
            length = struct.unpack(">H", self._read_exact(2, deadline))[0]
        elif length == _LENGTH_64:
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
            if opcode == _PING:
                self.send_frame(payload, opcode=_PONG)
                continue
            if opcode == _PONG:
                continue
            if opcode == _CLOSE:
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
            self.pending[id_key(message["id"])] = dict(
                message, observed=time.monotonic()
            )
        elif method == "serverRequest/resolved":
            req_id = params.get("requestId")
            if type(req_id) in (int, str):
                key = id_key(req_id)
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
            if id_key(msg.get("id")) != id_key(request_id):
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

    def read_thread(self, thread_id: str) -> Any:
        """Return Codex's record of one thread, or None when the server has none."""
        try:
            return self.call("thread/read", {"threadId": thread_id}).get("thread")
        except CodexRpcError as exc:
            if exc.status != "rpc_error":
                raise
            return None

    def user_conversations(self) -> list[str]:
        """Return the loaded threads that a person began, in the order of loading.

        The server also holds sub-agents and what other plugins start in it.
        """
        return [
            thread_id
            for thread_id in self.loaded_threads()
            if isinstance(thread := self.read_thread(thread_id), Mapping)
            and thread.get("threadSource") in (None, "user")
            and thread.get("parentThreadId") is None
        ]


def connect(
    rpc_timeout: float, socket_path: str
) -> tuple[socket.socket, CodexRpcClient]:
    deadline = time.monotonic() + rpc_timeout
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(rpc_timeout)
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


def endpoint_address(presence: Mapping[str, Any]) -> str:
    endpoint = presence.get("endpoint_addr")
    if not isinstance(endpoint, str) or not endpoint:
        raise CodexAdapterError("presence missing Codex app-server endpoint_addr")
    return endpoint


def endpoint_and_thread(presence: Mapping[str, Any]) -> tuple[str, str]:
    endpoint = endpoint_address(presence)
    thread_id = presence.get("vendor_session_id")
    if not isinstance(thread_id, str) or not thread_id:
        raise CodexAdapterError("presence missing Codex vendor_session_id")
    return endpoint, thread_id


def resolve_thread_id(presence: Mapping[str, Any], client: CodexRpcClient) -> str:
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


def extract_item_text(item: Mapping[str, Any]) -> str:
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


def is_empty_thread(thread: Mapping[str, Any]) -> bool:
    if thread.get("hasRollout") is False:
        return True
    turns = thread.get("turns")
    return isinstance(turns, list) and len(turns) == 0


def recv_until_deadline(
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
