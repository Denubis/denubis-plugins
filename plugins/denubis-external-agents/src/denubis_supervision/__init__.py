"""Core library for the any-to-any tmux supervision loop."""

from __future__ import annotations

from denubis_supervision.protocol import (
    PROTOCOL_VERSION,
    ErrorCode,
    ErrorPayload,
    ProtocolError,
    Request,
    Response,
)

__version__ = "0.24.5"

__all__ = [
    "PROTOCOL_VERSION",
    "ErrorCode",
    "ErrorPayload",
    "ProtocolError",
    "Request",
    "Response",
    "__version__",
]
