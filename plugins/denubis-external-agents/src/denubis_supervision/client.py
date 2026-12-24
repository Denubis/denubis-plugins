"""Unix-socket NDJSON client for tools, commands and fail-open hooks."""

from __future__ import annotations

import json
import os
import socket
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from denubis_supervision import mail_text
from denubis_supervision.operation import DEFAULT_IO_TIMEOUT
from denubis_supervision.protocol import (
    ErrorCode,
    ProtocolError,
    Request,
    Response,
    decode_response,
    encode_message,
)
from denubis_supervision.requests import OPERATIONS, UNKNOWN

if TYPE_CHECKING:
    from collections.abc import Mapping

DEFAULT_CONNECT_TIMEOUT = 0.4
MAX_REQUEST_BYTES = 1024 * 1024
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


class _Try(NamedTuple):
    """What became of a request that was written to the socket once."""

    response: Response
    # The service has the request, and may have done what it asks.
    written: bool
    # The response is the service's own, and says what it did.
    answered: bool


class SupervisionClient:
    """Ask supervision-daemon, with a connection for each request."""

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
        """Execute one NDJSON RPC call against supervision-daemon.

        Where the table says so, a message is named and sent again, and what was read
        is confirmed. The caller sees neither.
        """
        row = OPERATIONS.get(method, UNKNOWN)
        params = params or {}
        if row.names_message:
            # A name of the caller's own could be that of an older message.
            params = {**params, "message_id": mail_text.new_message_id()}
        req = Request(
            method=method, params=params, caller_presence_id=caller_presence_id
        )
        read_timeout = self.io_timeout if io_timeout is None else io_timeout
        if row.names_message:
            return self._send_message(req, read_timeout)
        response = self._try(req, read_timeout).response
        result = response.result or {}
        messages, no_answer = result.get("messages"), result.get("no_answer")
        if row.confirm_with and (messages or no_answer):
            held = {
                "message_ids": [message["message_id"] for message in messages or ()]
            }
            if no_answer:
                held["no_answer"] = no_answer
            # If this fails, the mail stays unread, and its reader gets it once more.
            self._try(Request(row.confirm_with, held), read_timeout)
        return response

    def _send_message(self, req: Request, read_timeout: float) -> Response:
        """Send a message, once more if no answer comes, and say if it may be stored."""
        if len(encode_message(req)) >= MAX_REQUEST_BYTES:
            # The service closes the line on so long a request, without a word.
            try:
                mail_text.check_body(str(req.params.get("body", "")))
            except ValueError as exc:
                code = ErrorCode.INVALID_REQUEST
                return Response.failure(req.request_id, code, str(exc))
        first = self._try(req, read_timeout)
        error = first.response.error
        if first.answered or error is None:
            return first.response
        if first.written:
            return self._send_again(req, read_timeout)
        return Response.failure(
            req.request_id,
            ErrorCode.SERVICE_UNAVAILABLE,
            mail_text.not_sent(error.message),
        )

    def _send_again(self, req: Request, read_timeout: float) -> Response:
        """Send a message whose first try got no answer, and may have been stored."""
        message_id = req.params["message_id"]
        second = self._try(req, read_timeout)
        error = second.response.error
        if error is None:
            return second.response
        if not second.answered:
            return Response.failure(
                req.request_id,
                ErrorCode.SERVICE_UNAVAILABLE,
                mail_text.may_be_stored(message_id),
                details=error.details,
            )
        # The service may refuse a sender before it looks for the message.
        return Response.failure(
            req.request_id,
            error.code,
            mail_text.second_try_refused(message_id, error.message),
            details=error.details,
        )

    def _try(self, req: Request, read_timeout: float) -> _Try:
        payload = encode_message(req).encode("utf-8")
        response_limit = (
            MAX_LARGE_RESPONSE_BYTES
            if OPERATIONS.get(req.method, UNKNOWN).large_reply
            else MAX_RESPONSE_BYTES
        )
        written = False
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(self.connect_timeout)
                sock.connect(str(self.socket_path))
                sock.settimeout(read_timeout)
                sock.sendall(payload)
                written = True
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
            response = Response.failure(
                req.request_id, ErrorCode.SERVICE_UNAVAILABLE, message
            )
            return _Try(response, written, answered=False)
        if not raw:
            response = Response.failure(
                req.request_id,
                ErrorCode.SERVICE_UNAVAILABLE,
                "supervision-daemon closed connection without response",
            )
            return _Try(response, written, answered=False)
        try:
            response = decode_response(raw)
        except ProtocolError as exc:
            response = Response.failure(req.request_id, exc.code, exc.message)
            return _Try(response, written, answered=False)
        # A service that failed on the way cannot say how far it came.
        failed = response.error and response.error.code == ErrorCode.INTERNAL_ERROR
        return _Try(response, written, answered=not failed)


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


def print_waiting_mail(registered: Any) -> None:
    """Print, as a start hook, what the answer to a registration says of open mail."""
    waiting = registered.get("mail_waiting") if isinstance(registered, dict) else None
    if isinstance(waiting, str) and waiting:
        added = {"hookEventName": "SessionStart", "additionalContext": waiting}
        print(json.dumps({"hookSpecificOutput": added}))
