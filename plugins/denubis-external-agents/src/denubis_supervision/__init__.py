"""Core library for the any-to-any tmux supervision loop."""

from __future__ import annotations

import importlib

from denubis_supervision.protocol import (
    PROTOCOL_VERSION,
    ErrorCode,
    ErrorPayload,
    ProtocolError,
    Request,
    Response,
)


def __getattr__(name: str) -> str:
    """Source-only hooks import this package without installed distribution metadata."""
    if name == "__version__":
        return importlib.import_module("importlib.metadata").version(
            "denubis-supervision"
        )
    raise AttributeError(name)


__all__ = [
    "PROTOCOL_VERSION",
    "ErrorCode",
    "ErrorPayload",
    "ProtocolError",
    "Request",
    "Response",
    "__version__",
]
