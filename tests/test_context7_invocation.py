"""Regression checks for the authenticated Context7 invocation path."""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PROJECT_INSTRUCTIONS = REPO_ROOT / "AGENTS.md"


def _tool_registry(path: Path) -> dict[str, dict[str, str]]:
    """Read each `### <tool>` section's `- Key: value` lines."""
    registry: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("### "):
            current = registry.setdefault(line.removeprefix("### "), {})
        elif line.startswith("## "):
            current = None
        elif current is not None and line.startswith("- "):
            key, value = line.removeprefix("- ").split(":", 1)
            current[key] = value.strip()
    return registry


def _code_values(entry: str) -> list[str]:
    """Return the backquoted values in one registry line."""
    return re.findall(r"`([^`]+)`", entry)


def test_project_instructions_use_authenticated_context7_mcp() -> None:
    context7 = _tool_registry(PROJECT_INSTRUCTIONS)["Context7"]
    assert _code_values(context7["Claude Code"]) == [
        "mcp__context7__resolve-library-id",
        "mcp__context7__query-docs",
    ]
    assert _code_values(context7["Codex"]) == [
        "mcp__context7__resolve_library_id",
        "mcp__context7__query_docs",
    ]
    assert _code_values(context7["Prohibited"]) == ["npx ctx7"]
