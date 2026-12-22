"""What the supervision record keeps. Everything stored has a reader."""

from __future__ import annotations


def is_tool_call(producer_key: str, kind: str) -> bool:
    """A Claude hook reports each finished tool call.

    The report can settle a held permission request. Nothing reads it afterwards.
    """
    return kind in {"completion", "error"} and producer_key.startswith("claude:")
