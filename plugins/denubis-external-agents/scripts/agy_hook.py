#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = []
#
# [tool.ty.environment]
# python-version = "3.14"
# ///
"""Antigravity SessionStart and Stop lifecycle hook for denubis-supervision.

Stdlib-only, fail-open with 400 ms socket waits, and guaranteed to emit valid JSON on
stdout (never empty stdout) even when supervision-daemon is unavailable.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import uuid
from functools import partial
from pathlib import Path
from typing import Any

_PLUGIN_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _PLUGIN_SRC not in sys.path:
    sys.path.insert(0, _PLUGIN_SRC)
_client = importlib.import_module("denubis_supervision.client")
_tmux = importlib.import_module("denubis_supervision.tmux")

CONNECT_TIMEOUT = 0.4
IO_TIMEOUT = 0.4
_call = partial(
    _client.call_fail_open, None, connect_timeout=CONNECT_TIMEOUT, io_timeout=IO_TIMEOUT
)
AGY_CAPABILITIES = [
    "presence",
    "send",
    "wake",
    "status",
    "tail",
    "new",
    "steer",
    "interrupt",
    "compact",
]


def _read_stdin_payload() -> dict[str, Any]:
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return {}
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except OSError, json.JSONDecodeError:
        return {}


def _conversation(payload: dict[str, Any]) -> str | None:
    named = payload.get("conversationId") or os.environ.get(
        "ANTIGRAVITY_CONVERSATION_ID"
    )
    return str(named) if named else None


def _registration(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Say which conversation runs in which pane, or None outside a pane."""
    target = _tmux.registration_target(os.environ)
    if not target["tmux_pane"]:
        return None
    return {
        "harness": "agy",
        "project_realpath": os.path.realpath(str(payload.get("cwd") or Path.cwd())),
        **target,
        "endpoint_kind": "agy_agentapi",
        "endpoint_addr": os.environ.get("ANTIGRAVITY_LS_ADDRESS"),
        "vendor_session_id": _conversation(payload),
        "capabilities": AGY_CAPABILITIES,
    }


def _handle_session_start(payload: dict[str, Any]) -> dict[str, Any]:
    params = _registration(payload)
    if params is None:
        return {}
    csrf_token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
    if csrf_token:
        params["antigravity_csrf_token"] = csrf_token
    _call("register_presence", params)
    return {}


def _extract_wake_reason(result: dict[str, Any] | None) -> str | None:
    if not result:
        return None
    for key in ("pending_wake", "undelivered_wake"):
        value = result.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    if result.get("has_undelivered_wake") and isinstance(
        result.get("wake_pointer"), str
    ):
        pointer = result["wake_pointer"].strip()
        if pointer:
            return pointer
    return None


def _handle_stop(payload: dict[str, Any]) -> dict[str, Any]:
    presence_id = os.environ.get("DENUBIS_SUPERVISION_PRESENCE_ID")
    conversation = _conversation(payload)
    producer_key = f"agy:stop:{uuid.uuid7()}"
    params: dict[str, Any] = {
        "producer_key": producer_key,
        "kind": "stop",
        "vendor_session_id": conversation,
        "edge_id": os.environ.get("DENUBIS_SUPERVISION_EDGE_ID"),
        "payload_json": {
            "continuationActive": bool(payload.get("continuationActive")),
            "terminationReason": payload.get("terminationReason"),
            "fullyIdle": payload.get("fullyIdle"),
        },
    }
    if conversation:
        # In it the service finds a clear that it missed. A pane named beside it would
        # record the stop of a sub-agent's conversation on the pane's session.
        params["registration"] = _registration(payload)
    else:
        params["tmux_pane"] = os.environ.get("TMUX_PANE")
    if presence_id:
        params["presence_id"] = presence_id
    result = _call(
        "record_event",
        params,
        caller_presence_id=presence_id or None,
    )
    if payload.get("continuationActive"):
        return {"decision": "stop"}
    wake_reason = _extract_wake_reason(result)
    if wake_reason:
        return {"decision": "continue", "reason": wake_reason}
    return {"decision": "stop"}


def _handle_post_tool_use(payload: dict[str, Any]) -> dict[str, Any]:
    tool_call = payload.get("toolCall")
    tool_call_id = (
        str(tool_call["id"])
        if isinstance(tool_call, dict) and tool_call.get("id")
        else None
    )
    params: dict[str, Any] = {
        "tool_call_id": tool_call_id,
        "conversation_id": _conversation(payload),
        "tmux_pane": os.environ.get("TMUX_PANE"),
    }
    presence_id = os.environ.get("DENUBIS_SUPERVISION_PRESENCE_ID")
    if presence_id:
        params["presence_id"] = presence_id
    _call(
        "report_agy_post_tool_use",
        params,
        caller_presence_id=presence_id or None,
    )
    return {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agy_hook.py")
    parser.add_argument(
        "--event", choices=("SessionStart", "Stop", "PostToolUse"), default=None
    )
    args = parser.parse_args(argv)

    payload = _read_stdin_payload()
    event_name = args.event or str(payload.get("hookEventName", ""))

    if event_name == "SessionStart":
        output = _handle_session_start(payload)
    elif event_name == "Stop":
        output = _handle_stop(payload)
    elif event_name == "PostToolUse":
        output = _handle_post_tool_use(payload)
    else:
        output = {}

    sys.stdout.write(json.dumps(output) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
