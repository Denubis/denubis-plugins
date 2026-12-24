"""Single-call Unix-socket NDJSON client for commands and fail-open hooks."""

from __future__ import annotations

import os
import socket
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.protocol import (
    ErrorCode,
    ProtocolError,
    Request,
    Response,
    decode_response,
    encode_message,
)
from denubis_supervision.requests import DEFAULT_IO_TIMEOUT, OPERATIONS, UNKNOWN

if TYPE_CHECKING:
    from collections.abc import Mapping

DEFAULT_CONNECT_TIMEOUT = 0.4
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_LARGE_RESPONSE_BYTES = 64 * 1024 * 1024


def default_socket_path(env: Mapping[str, str] | None = None) -> Path:
    """Resolve the shared default Unix-socket path for supervision-daemon.

    Honours DENUBIS_SUPERVISION_SOCKET when set; otherwise binds a user-private
    0700 directory under /tmp (/tmp/denubis-supervision-<uid>/hub.sock) so all
    harnesses — including Antigravity Standard Sandbox Mode — share one socket.
    """
    mapping = os.environ if env is None else env
    override = mapping.get("DENUBIS_SUPERVISION_SOCKET")
    if override and override.strip():
        return Path(override.strip())
    return (
        Path(tempfile.gettempdir()) / f"denubis-supervision-{os.getuid()}" / "hub.sock"
    )


def _read_ndjson_line(sock: socket.socket, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while total < limit:
        chunk = sock.recv(min(65536, limit - total))
        if not chunk:
            break
        nl = chunk.find(b"\n")
        if nl != -1:
            chunks.append(chunk[: nl + 1])
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)


class SupervisionClient:
    """Single-call Unix-socket client for supervision-daemon."""

    def __init__(
        self,
        socket_path: Path | str | None = None,
        *,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
        io_timeout: float = DEFAULT_IO_TIMEOUT,
    ) -> None:
        self.socket_path = (
            Path(socket_path) if socket_path is not None else default_socket_path()
        )
        self.connect_timeout = connect_timeout
        self.io_timeout = io_timeout

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        caller_presence_id: str | None = None,
        io_timeout: float | None = None,
    ) -> Response:
        """Execute one NDJSON RPC call against supervision-daemon."""
        req = Request(
            method=method,
            params=params or {},
            caller_presence_id=caller_presence_id,
        )
        payload = encode_message(req).encode("utf-8")
        read_timeout = self.io_timeout if io_timeout is None else io_timeout
        response_limit = (
            MAX_LARGE_RESPONSE_BYTES
            if OPERATIONS.get(method, UNKNOWN).large_reply
            else MAX_RESPONSE_BYTES
        )
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(self.connect_timeout)
                sock.connect(str(self.socket_path))
                sock.settimeout(read_timeout)
                sock.sendall(payload)
                sock.shutdown(socket.SHUT_WR)
                raw = _read_ndjson_line(sock, response_limit)
        except OSError as exc:
            message = f"supervision-daemon unavailable at {self.socket_path}: {exc}"
            if isinstance(exc, (FileNotFoundError, ConnectionRefusedError)):
                message += (
                    ". Check daemon stderr or, for the permission-queue user service, "
                    "run journalctl --user -u "
                    "permission-queue-supervision-daemon.service -n 50"
                )
            return Response.failure(
                req.request_id, ErrorCode.SERVICE_UNAVAILABLE, message
            )
        if not raw:
            return Response.failure(
                req.request_id,
                ErrorCode.SERVICE_UNAVAILABLE,
                "supervision-daemon closed connection without response",
            )
        try:
            return decode_response(raw)
        except ProtocolError as exc:
            return Response.failure(req.request_id, exc.code, exc.message)


def call_fail_open(
    socket_path: Path | str | None,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
    io_timeout: float = 0.5,
    caller_presence_id: str | None = None,
) -> dict[str, Any] | None:
    """Return the result, or None after any failure, within the supplied timeouts."""
    try:
        client = SupervisionClient(
            socket_path,
            connect_timeout=min(connect_timeout, 0.49),
            io_timeout=io_timeout,
        )
        response = client.call(method, params, caller_presence_id=caller_presence_id)
    except Exception:
        # A hook has its own answer to give, whatever became of this call.
        return None
    if not response.ok:
        return None
    return response.result
