"""Capability-negotiated harness adapters."""

from __future__ import annotations

from denubis_supervision.adapters.base import (
    UNIVERSAL_CAPABILITIES,
    Adapter,
    AdapterResult,
    Capability,
    refused_unsupported,
)

__all__ = [
    "UNIVERSAL_CAPABILITIES",
    "Adapter",
    "AdapterResult",
    "Capability",
    "refused_unsupported",
]
