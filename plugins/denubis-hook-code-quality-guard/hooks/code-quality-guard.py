#!/usr/bin/env python3
# /// script
# requires-python = ">=3.14"
# dependencies = []
# [tool.ty.environment]
# python-version = "3.14"
# ///

"""Block concrete code writes that bypass user-facing tests or migrations."""

import json
import re
import sys

_USER_SURFACE_TEST = re.compile(
    r"tests?/(?:e2e|playwright|integration)/.*\.(?:py|ts|js)$"
)
_JAVASCRIPT_INJECTION = tuple(
    re.compile(pattern)
    for pattern in (
        r"\bpage\.evaluate\(",
        r"\bui\.run_javascript\(",
        r"\bpage\.add_script_tag\(",
        r"\bpage\.add_init_script\(",
    )
)
_DIRECT_SCHEMA_CREATION = re.compile(r"\b(?:SQLModel\.)?metadata\.create_all\(")
_PATCH_FILE_HEADER = re.compile(r"^\*\*\* (?:Add|Update) File: (.+)$")
_PATCH_MOVE_HEADER = re.compile(r"^\*\*\* Move to: (.+)$")


def _patch_writes(command: str) -> list[tuple[str, str]]:
    """Each file a patch adds or updates, under its new name, with the added lines."""
    writes: list[tuple[str, list[str]]] = []
    additions: list[str] | None = None
    for line in command.splitlines():
        if file_match := _PATCH_FILE_HEADER.match(line):
            additions = []
            writes.append((file_match.group(1), additions))
        elif additions is None:
            continue
        elif move_match := _PATCH_MOVE_HEADER.match(line):
            writes[-1] = (move_match.group(1), additions)
        elif line.startswith("*** Delete File:") or line == "*** End Patch":
            additions = None
        elif line.startswith("+"):
            additions.append(line[1:])
    return [(file_path, "\n".join(lines)) for file_path, lines in writes]


def _writes(input_data: dict) -> list[tuple[str, str]]:
    tool_input = input_data.get("tool_input")
    if not isinstance(tool_input, dict):
        return []
    if input_data.get("tool_name") == "apply_patch":
        command = tool_input.get("command")
        return _patch_writes(command) if isinstance(command, str) else []

    file_path = tool_input.get("file_path", "")
    new_text = tool_input.get("content", "") or tool_input.get("new_string", "")
    if not isinstance(file_path, str) or not isinstance(new_text, str):
        return []
    return [(file_path, new_text)]


def _javascript_injection_reason(file_path: str, new_text: str) -> str | None:
    if not _USER_SURFACE_TEST.search(file_path):
        return None
    if not any(pattern.search(new_text) for pattern in _JAVASCRIPT_INJECTION):
        return None

    return """BLOCKED: JavaScript injection in a user-surface test.

Use Playwright's native mouse, keyboard, locator, and assertion APIs so the test
exercises the browser event pipeline. page.evaluate(), run_javascript(), and script
injection bypass the interaction being tested and can pass for the wrong reason."""


def _direct_schema_creation_reason(file_path: str, new_text: str) -> str | None:
    if "alembic/versions/" in file_path:
        return None
    if not _DIRECT_SCHEMA_CREATION.search(new_text):
        return None

    return """BLOCKED: metadata.create_all() outside an Alembic migration.

Direct schema creation bypasses migration history and can cause schema drift. Create,
review, apply, and reversal-test an Alembic migration instead."""


def _deny(reason: str, *, include_system_message: bool) -> dict:
    output = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        },
    }
    if include_system_message:
        output["systemMessage"] = reason
    return output


def main() -> int:
    try:
        input_data = json.load(sys.stdin)
    except json.JSONDecodeError, EOFError:
        return 0

    if not isinstance(input_data, dict) or input_data.get("tool_name") not in {
        "Write",
        "Edit",
        "apply_patch",
    }:
        return 0

    codex_input = input_data.get("tool_name") == "apply_patch"
    for file_path, new_text in _writes(input_data):
        for check in (_javascript_injection_reason, _direct_schema_creation_reason):
            reason = check(file_path, new_text)
            if reason:
                print(json.dumps(_deny(reason, include_system_message=not codex_input)))
                return 0 if codex_input else 2

    return 0


if __name__ == "__main__":
    sys.exit(main())
