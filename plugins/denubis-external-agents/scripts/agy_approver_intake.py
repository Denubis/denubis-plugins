#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = []
#
# [tool.ty.environment]
# python-version = "3.14"
# ///
"""Thin ADR 0012:50 pass-through intake wrapper around agy_approver.py.

Runs the configured agy_approver.py completely unchanged, forwards its exact
stdout bytes, stderr bytes, and exit code to Antigravity without altering any
decision, and then fail-open reports structured PreToolUse/PostToolUse outcomes to
supervision-daemon. Missing, ambiguous, or bare-allow (no-opinion) decisions
never confer auto-allow.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

APPROVER = Path.home() / ".claude/hooks/approver"
DEFAULT_APPROVER_PYTHON = str(APPROVER / ".venv/bin/python3")
DEFAULT_APPROVER_SCRIPT = str(APPROVER / "agy_approver.py")
CONNECT_TIMEOUT = 0.25
IO_TIMEOUT = 0.25


def classify_effective_decision(
    raw_stdout: bytes,
) -> tuple[str, dict[str, Any] | None, dict[str, Any]]:
    """Map agy_approver.py JSON stdout to a verdict, overwrite and native output.

    Only explicit ``{"decision": "auto_approve", ...}`` maps to ``'allow'``.
    Bare ``{"decision": "allow"}`` (file-tool no-opinion), ``force_ask``,
    empty, or malformed outputs conservatively map to ``'ask'``.
    """
    try:
        parsed = json.loads(raw_stdout.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        return "ask", None, {}
    if not isinstance(parsed, dict):
        return "ask", None, {}
    output = {key: parsed[key] for key in ("decision", "reason") if key in parsed}
    raw_decision = parsed.get("decision")
    overwrite = parsed.get("overwrite")
    rewritten = dict(overwrite) if isinstance(overwrite, dict) else None
    if raw_decision == "auto_approve":
        return "allow", rewritten, output
    if raw_decision == "deny":
        return "deny", rewritten, output
    return "ask", rewritten, output


def _notify_daemon(method: str, params: dict[str, Any]) -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    if not (src / "denubis_supervision/client.py").is_file():
        return
    sys.path.insert(0, str(src))
    client = importlib.import_module("denubis_supervision.client")
    client.call_fail_open(
        None, method, params, connect_timeout=CONNECT_TIMEOUT, io_timeout=IO_TIMEOUT
    )


def _report_to_daemon(event_name: str, stdin_bytes: bytes, stdout_bytes: bytes) -> None:
    try:
        payload = json.loads(stdin_bytes.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        return
    if not isinstance(payload, dict):
        return
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return
    tool_call_id = tool_call.get("id")
    if not isinstance(tool_call_id, str) or not tool_call_id:
        return
    conv_id = payload.get("conversationId") or os.environ.get(
        "ANTIGRAVITY_CONVERSATION_ID"
    )
    tmux_pane = os.environ.get("TMUX_PANE")
    if event_name == "PostToolUse":
        _notify_daemon(
            "report_agy_post_tool_use",
            {
                "tool_call_id": tool_call_id,
                "conversation_id": str(conv_id) if conv_id else None,
                "tmux_pane": tmux_pane,
            },
        )
        return
    effective, rewritten, output = classify_effective_decision(stdout_bytes)
    args = tool_call.get("args")
    tool_args = dict(args) if isinstance(args, dict) else {}
    if isinstance(payload.get("cwd"), str) and "cwd" not in tool_args:
        tool_args["cwd"] = payload["cwd"]
    _notify_daemon(
        "report_agy_pre_tool_use",
        {
            "tool_call_id": tool_call_id,
            "tool_name": str(tool_call.get("name") or ""),
            "tool_args": tool_args,
            "effective_decision": effective,
            "approver_output": output,
            "rewritten_args": rewritten,
            "conversation_id": str(conv_id) if conv_id else None,
            "tmux_pane": tmux_pane,
        },
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agy_approver_intake.py")
    parser.add_argument(
        "--event", choices=("PreToolUse", "PostToolUse"), default="PreToolUse"
    )
    parser.add_argument(
        "--approver-python",
        default=os.environ.get("DENUBIS_AGY_APPROVER_PYTHON", DEFAULT_APPROVER_PYTHON),
    )
    parser.add_argument(
        "--approver-script",
        default=os.environ.get("DENUBIS_AGY_APPROVER_SCRIPT", DEFAULT_APPROVER_SCRIPT),
    )
    args = parser.parse_args(argv)

    stdin_bytes = sys.stdin.buffer.read()
    cmd = [args.approver_python, args.approver_script]
    if args.event == "PostToolUse":
        cmd.extend(["--event", "PostToolUse"])
    completed = subprocess.run(
        cmd,
        input=stdin_bytes,
        capture_output=True,
        check=False,
    )
    if completed.stderr:
        sys.stderr.buffer.write(completed.stderr)
        sys.stderr.buffer.flush()
    if completed.stdout:
        sys.stdout.buffer.write(completed.stdout)
        sys.stdout.buffer.flush()
    # Antigravity reads the answer when this program ends, and ignores a deny whose exit
    # status is not 0. So nothing in the report may change the status either.
    with contextlib.suppress(Exception):
        _report_to_daemon(args.event, stdin_bytes, completed.stdout)
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
