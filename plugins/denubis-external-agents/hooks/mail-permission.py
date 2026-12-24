# /// script
# requires-python = ">=3.14"
# dependencies = []
#
# [tool.ty.environment]
# python-version = "3.14"
# ///
"""Let a Claude Code session use the mail tools unasked, and refuse its sub-agents.

A session that waits for an approval before it reads its mail would be stuck. For
any other tool, or input it does not understand, the hook prints nothing and Claude
Code asks as usual.
"""

from __future__ import annotations

import json
import sys

_SERVER = "mcp__plugin_denubis-external-agents_denubis-supervision__"
_MAIL_TOOLS = frozenset(
    _SERVER + name
    for name in (
        "mail_sessions",
        "mail_send",
        "mail_read",
        "mail_withdraw",
        "mail_list",
    )
)
_REFUSAL = (
    "A sub-agent has no mail address, so it cannot use the mail tools. Put what you "
    "wanted to send or ask in your final report; the session that started you can "
    "send it."
)


def _decide(call: object) -> tuple[str, str] | None:
    """Return a permission decision with its reason, or None to say nothing."""
    if not isinstance(call, dict) or call.get("hook_event_name") != "PreToolUse":
        return None
    tool = call.get("tool_name")
    if not isinstance(tool, str) or tool not in _MAIL_TOOLS:
        return None
    if "agent_id" not in call:
        return "allow", "Sessions may use mail without asking."
    agent = call["agent_id"]
    if isinstance(agent, str) and agent:
        return "deny", _REFUSAL
    return None


def main() -> int:
    try:
        call = json.load(sys.stdin)
    except ValueError:
        return 0
    if decided := _decide(call):
        decision, reason = decided
        output = {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
        print(json.dumps({"hookSpecificOutput": output}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
