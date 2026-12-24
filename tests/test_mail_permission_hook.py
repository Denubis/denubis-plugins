"""Claude Code sessions use the five mail tools unasked; their sub-agents may not.

Each case runs the registered command in a shell with JSON on standard input, as
Claude Code does.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "denubis-external-agents"
MANIFEST = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
(SERVER,) = json.loads((PLUGIN / ".mcp.json").read_text())["mcpServers"]
# Claude Code's name for a tool of a server that a plugin brings.
PREFIX = f"mcp__plugin_{MANIFEST['name']}_{SERVER}__"
MAIL_TOOLS = [
    PREFIX + name
    for name in (
        "mail_sessions",
        "mail_send",
        "mail_read",
        "mail_withdraw",
        "mail_list",
    )
]
OTHER_TOOLS = [
    "Bash",
    "mail_send",
    "mcp__mail__mail_send",
    PREFIX + "supervision_send",
    PREFIX + "mail_send_all",
    "x" + PREFIX + "mail_send",
]


def _registration() -> dict[str, Any]:
    hooks = json.loads((PLUGIN / MANIFEST["hooks"]).read_text())["hooks"]
    (group,) = hooks["PreToolUse"]
    return group


def _run(text: str) -> str:
    if shutil.which("uv") is None:
        pytest.skip("uv unavailable")
    (handler,) = _registration()["hooks"]
    result = subprocess.run(
        ["/bin/sh", "-c", handler["command"]],
        env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(PLUGIN)},
        input=text,
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result
    assert result.stderr == ""
    return result.stdout


def _call(tool: object, **fields: object) -> str:
    return json.dumps(
        {
            "session_id": "0f4b5f5e-0000-4000-8000-000000000000",
            "hook_event_name": "PreToolUse",
            "tool_name": tool,
            "tool_input": {},
            **fields,
        }
    )


def test_the_hook_runs_for_the_five_mail_tools_and_no_other() -> None:
    matcher = _registration()["matcher"]
    # With any other character, Claude Code tests it as an unanchored expression.
    assert re.search(r"[^\w\-,| ]", matcher)
    assert [tool for tool in MAIL_TOOLS if re.search(matcher, tool)] == MAIL_TOOLS
    assert [tool for tool in OTHER_TOOLS if re.search(matcher, tool)] == []


@pytest.mark.parametrize("tool", MAIL_TOOLS)
def test_a_session_may_use_mail_unasked(tool: str) -> None:
    decision = json.loads(_run(_call(tool)))["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "allow"


@pytest.mark.parametrize("tool", MAIL_TOOLS)
def test_a_sub_agent_is_refused_and_told_what_to_do(tool: str) -> None:
    call = _call(tool, agent_id="a1b2c3", agent_type="Explore")
    decision = json.loads(_run(call))["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "deny"
    assert "final report" in decision["permissionDecisionReason"]


def test_a_session_started_as_a_named_agent_is_still_a_session() -> None:
    """`claude --agent` sets `agent_type` and no `agent_id`."""
    decision = json.loads(_run(_call(MAIL_TOOLS[0], agent_type="reviewer")))
    assert decision["hookSpecificOutput"]["permissionDecision"] == "allow"


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", id="nothing"),
        pytest.param("{", id="not JSON"),
        pytest.param("[]", id="not an object"),
        pytest.param("{}", id="no tool"),
        pytest.param(_call(["mail_send"]), id="tool name is a list"),
        pytest.param(_call(MAIL_TOOLS[0], agent_id=None), id="agent id is null"),
        pytest.param(_call(MAIL_TOOLS[0], agent_id=""), id="agent id is empty"),
        pytest.param(
            _call(MAIL_TOOLS[0], hook_event_name="PostToolUse"), id="another event"
        ),
        *(pytest.param(_call(tool), id=tool) for tool in OTHER_TOOLS),
    ],
)
def test_the_hook_says_nothing_otherwise(text: str) -> None:
    assert _run(text) == ""
