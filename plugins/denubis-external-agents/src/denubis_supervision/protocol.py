"""Versioned Unix-socket NDJSON request/response protocol (stdlib-only)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

PROTOCOL_VERSION = 1

# How long an adapter waits for a worker to compact. The longest of 59 Codex
# compactions recorded from October to December 2026 took 228 seconds.
COMPACT_TIMEOUT = 270.0
# The clients wait a little longer, to receive the adapter's answer. Codex gives up on
# an MCP tool after 300 seconds unless its server entry sets tool_timeout_sec.
COMPACT_IO_TIMEOUT = COMPACT_TIMEOUT + 15.0


class ErrorCode(StrEnum):
    """Structured error codes returned over the supervision Unix socket."""

    SERVICE_UNAVAILABLE = "service_unavailable"
    EDGE_EXPIRED = "edge_expired"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"
    REFUSED = "refused"
    MANDATE_VIOLATION = "mandate_violation"
    INVALID_REQUEST = "invalid_request"
    NOT_FOUND = "not_found"
    INTERNAL_ERROR = "internal_error"


class ProtocolError(Exception):
    """Structured domain or wire error carrying a typed ErrorCode."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details) if details is not None else {}


@dataclass(frozen=True)
class ErrorPayload:
    """Wire representation of a protocol error."""

    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


@dataclass(frozen=True)
class Request:
    """Single-call NDJSON request sent to supervision-daemon."""

    method: str
    params: dict[str, Any] = field(default_factory=dict)
    request_id: str = field(default_factory=lambda: str(uuid.uuid7()))
    version: int = PROTOCOL_VERSION
    caller_presence_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "version": self.version,
            "request_id": self.request_id,
            "method": self.method,
            "params": self.params,
        }
        if self.caller_presence_id is not None:
            payload["caller_presence_id"] = self.caller_presence_id
        return payload


@dataclass(frozen=True)
class Response:
    """Single-call NDJSON response returned by supervision-daemon."""

    ok: bool
    request_id: str
    result: dict[str, Any] | None = None
    error: ErrorPayload | None = None
    version: int = PROTOCOL_VERSION

    @classmethod
    def success(cls, request_id: str, result: dict[str, Any]) -> Response:
        return cls(ok=True, request_id=request_id, result=result, error=None)

    @classmethod
    def failure(
        cls,
        request_id: str,
        code: ErrorCode | str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> Response:
        code_str = code.value if isinstance(code, ErrorCode) else str(code)
        return cls(
            ok=False,
            request_id=request_id,
            result=None,
            error=ErrorPayload(code=code_str, message=message, details=details or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "version": self.version,
            "request_id": self.request_id,
            "ok": self.ok,
        }
        if self.ok:
            payload["result"] = self.result if self.result is not None else {}
        elif self.error is not None:
            payload["error"] = self.error.to_dict()
        return payload

    def tool_payload(self) -> dict[str, Any]:
        """Return what a model sees: the result, or the error, without the envelope."""
        if self.error is not None:
            return {"error": self.error.to_dict()}
        return self.result or {}


def encode_message(message: Request | Response) -> str:
    """Encode a Request or Response as a single ASCII NDJSON line.

    The escapes carry any text, including half of a surrogate pair, which UTF-8 cannot.
    """
    return json.dumps(message.to_dict(), separators=(",", ":"), sort_keys=True) + "\n"


def _parse_json_object(raw: str | bytes) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        parsed = json.loads(text)
    except UnicodeDecodeError as exc:
        raise ProtocolError(ErrorCode.INVALID_REQUEST, "message must be UTF-8") from exc
    except json.JSONDecodeError as exc:
        raise ProtocolError(
            ErrorCode.INVALID_REQUEST, f"malformed JSON: {exc.msg}"
        ) from exc
    if not isinstance(parsed, dict):
        raise ProtocolError(ErrorCode.INVALID_REQUEST, "message must be a JSON object")
    if parsed.get("version") != PROTOCOL_VERSION:
        raise ProtocolError(
            ErrorCode.INVALID_REQUEST,
            f"unsupported protocol version: {parsed.get('version')!r}",
        )
    return parsed


def decode_request(raw: str | bytes) -> Request:
    """Decode and validate an incoming NDJSON Request line."""
    data = _parse_json_object(raw)
    method = data.get("method")
    request_id = data.get("request_id")
    params = data.get("params", {})
    caller_presence_id = data.get("caller_presence_id")
    if not isinstance(method, str) or not method:
        raise ProtocolError(
            ErrorCode.INVALID_REQUEST, "method must be a non-empty string"
        )
    if not isinstance(request_id, str) or not request_id:
        raise ProtocolError(
            ErrorCode.INVALID_REQUEST, "request_id must be a non-empty string"
        )
    if not isinstance(params, dict):
        raise ProtocolError(ErrorCode.INVALID_REQUEST, "params must be a JSON object")
    if caller_presence_id is not None and not isinstance(caller_presence_id, str):
        raise ProtocolError(
            ErrorCode.INVALID_REQUEST, "caller_presence_id must be a string or null"
        )
    return Request(
        method=method,
        params=params,
        request_id=request_id,
        version=PROTOCOL_VERSION,
        caller_presence_id=caller_presence_id,
    )


def decode_response(raw: str | bytes) -> Response:
    """Decode and validate an incoming NDJSON Response line."""
    data = _parse_json_object(raw)
    ok = data.get("ok")
    request_id = data.get("request_id")
    if not isinstance(ok, bool):
        raise ProtocolError(ErrorCode.INVALID_REQUEST, "ok must be a boolean")
    if not isinstance(request_id, str) or not request_id:
        raise ProtocolError(
            ErrorCode.INVALID_REQUEST, "request_id must be a non-empty string"
        )
    if ok:
        result = data.get("result", {})
        if not isinstance(result, dict):
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, "result must be a JSON object"
            )
        return Response.success(request_id, result)
    err = data.get("error")
    if not isinstance(err, dict):
        raise ProtocolError(ErrorCode.INVALID_REQUEST, "error must be a JSON object")
    code = err.get("code")
    message = err.get("message")
    details = err.get("details", {})
    if not isinstance(code, str) or not isinstance(message, str):
        raise ProtocolError(
            ErrorCode.INVALID_REQUEST, "error code and message must be strings"
        )
    if not isinstance(details, dict):
        raise ProtocolError(
            ErrorCode.INVALID_REQUEST, "error details must be a JSON object"
        )
    return Response.failure(request_id, code, message, details=details)
