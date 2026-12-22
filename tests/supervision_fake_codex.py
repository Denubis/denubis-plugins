"""A real Codex adapter whose model catalogue is fixed, for review-pass tests."""

from __future__ import annotations

from denubis_supervision.adapters.codex import CodexAdapter


def codex_reviewer_adapter(newest: str = "gpt-6.3-astra") -> CodexAdapter:
    """The review pass asks this for its settings; nothing reads the live catalogue."""
    models = [{"slug": newest, "visibility": "list", "priority": 1}]
    return CodexAdapter(catalogue_loader=lambda: {"models": models})
