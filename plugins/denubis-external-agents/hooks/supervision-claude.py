# /// script
# requires-python = ">=3.14"
# dependencies = []
#
# [tool.ty.environment]
# python-version = "3.14"
# ///
"""Claude Code single-call fail-open supervision hook (stdlib-only, ADR 0046).

Correlates events strictly by `session_id` from stdin JSON (never
`$CLAUDE_CODE_SESSION_ID`). On `SessionStart`, registers live presence with
`supervision-daemon`. Suppresses `compact-nag` wake prompts during active
compaction/handover so ~80 s compaction is not nudged prematurely.
"""

from __future__ import annotations

import importlib
import json
import os
import socket
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

_PLUGIN_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _PLUGIN_SRC not in sys.path:
    sys.path.insert(0, _PLUGIN_SRC)
_tmux = importlib.import_module("denubis_supervision.tmux")

_CONNECT_TIMEOUT = 0.35
_IO_TIMEOUT = 0.45
_PERMISSION_IO_TIMEOUT = 295.0

_CLAUDE_CAPABILITIES: list[str] = [
    "presence",
    "send",
    "wake",
    "status",
    "tail",
    "new",
    "steer",
    "interrupt",
    "approve",
]
_EVENT_KIND_MAP: dict[str, str] = {
    "Stop": "stop",
    "PermissionRequest": "permission_request",
    "PostToolUse": "completion",
    "PostToolUseFailure": "error",
}
# The daemon only needs to know that the session has moved on.
_TOOL_CALL_EVENTS = frozenset({"PostToolUse", "PostToolUseFailure"})
_DECISION_MAP: dict[str, str] = {
    "allow": "allow",
    "accept": "allow",
    "deny": "deny",
    "decline": "deny",
}


def _socket_path() -> Path:
    override = os.environ.get("DENUBIS_SUPERVISION_SOCKET")
    if override and override.strip():
        return Path(override.strip())
    return (
        Path(tempfile.gettempdir()) / f"denubis-supervision-{os.getuid()}" / "hub.sock"
    )


def _send_ndjson_once(
    method: str,
    params: dict[str, Any],
    *,
    io_timeout: float = _IO_TIMEOUT,
) -> dict[str, Any] | None:
    """Single-call Unix-socket NDJSON client (<500 ms connect, fail-open)."""
    req = {
        "version": 1,
        "request_id": str(uuid.uuid7()),
        "method": method,
        "params": params,
    }
    line = (
        json.dumps(req, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        + "\n"
    ).encode("utf-8")
    sock_path = _socket_path()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(_CONNECT_TIMEOUT)
            sock.connect(str(sock_path))
            sock.settimeout(io_timeout)
            sock.sendall(line)
            sock.shutdown(socket.SHUT_WR)
            raw = sock.recv(65536)
    except OSError:
        return None
    if not raw:
        return None
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict) or not parsed.get("ok"):
        return None
    result = parsed.get("result")
    return result if isinstance(result, dict) else None


def _read_stdin_payload() -> dict[str, Any] | None:
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return None
        parsed = json.loads(raw)
    except OSError, json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _handle_session_start(payload: dict[str, Any], session_id: str) -> None:
    target = _tmux.registration_target(os.environ)
    if not target["tmux_pane"]:
        return
    cwd = payload.get("cwd") or str(Path.cwd())
    params: dict[str, Any] = {
        "harness": "claude",
        "vendor_session_id": session_id,
        "project_realpath": os.path.realpath(str(cwd)),
        **target,
        "endpoint_kind": "claude_inbox",
        "endpoint_addr": os.environ.get("CLAUDE_CODE_MESSAGING_SOCKET"),
        "capabilities": list(_CLAUDE_CAPABILITIES),
    }
    _send_ndjson_once("register_presence", params)


def _is_compaction_handover(
    payload: dict[str, Any], result: dict[str, Any] | None
) -> bool:
    """Return True when Stop occurs during compaction/handover."""
    if payload.get("compact_in_progress") or payload.get("compacting"):
        return True
    stop_reason = payload.get("stop_reason")
    if isinstance(stop_reason, str) and "compact" in stop_reason.casefold():
        return True
    return bool(isinstance(result, dict) and result.get("compact_nag_suppressed"))


def _format_permission_output(result: dict[str, Any]) -> dict[str, Any] | None:
    raw_decision = result.get("decision")
    if not isinstance(raw_decision, str):
        return None
    behavior = _DECISION_MAP.get(raw_decision)
    if behavior is None:
        return None
    decision_obj: dict[str, Any] = {"behavior": behavior}
    reason = result.get("reason")
    if behavior == "deny" and isinstance(reason, str) and reason.strip():
        decision_obj["message"] = reason.strip()
    return {
        "hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": decision_obj,
        }
    }


def _session_params(
    payload: dict[str, Any],
    *,
    event_name: str,
    kind: str,
    session_id: str,
) -> dict[str, Any]:
    """Say which session an event came from, and nothing about its content."""
    turn_id = payload.get("turn_id")
    vendor_turn_id = turn_id if isinstance(turn_id, str) and turn_id else None
    req_token = (
        str(payload.get("request_id"))
        if payload.get("request_id") is not None
        else (vendor_turn_id or str(uuid.uuid7()))
    )
    params: dict[str, Any] = {
        "producer_key": f"claude:{session_id}:{event_name}:{req_token}",
        "vendor_session_id": session_id,
        "kind": kind,
    }
    if vendor_turn_id is not None:
        params["vendor_turn_id"] = vendor_turn_id
    presence_id = payload.get("presence_id")
    if isinstance(presence_id, str) and presence_id:
        params["presence_id"] = presence_id
    edge_id = payload.get("edge_id")
    if isinstance(edge_id, str) and edge_id:
        params["edge_id"] = edge_id
    return params


def _event_payload(
    payload: dict[str, Any], *, event_name: str, session_id: str
) -> dict[str, Any]:
    event_payload: dict[str, Any] = {
        "session_id": session_id,
        "hook_event": event_name,
    }
    for key in (
        "tool_name",
        "tool_input",
        "cwd",
        "model",
        "stop_reason",
        "compact_in_progress",
        "compacting",
        "last_assistant_message",
    ):
        if key in payload:
            event_payload[key] = payload[key]
    return event_payload


def _handle_permission_request(
    payload: dict[str, Any], params: dict[str, Any], session_id: str
) -> None:
    tool_input = payload.get("tool_input")
    hold_params: dict[str, Any] = {
        "producer_key": params["producer_key"],
        "vendor_session_id": session_id,
        "tmux_pane": os.environ.get("TMUX_PANE"),
        "tool_name": str(payload.get("tool_name") or ""),
        "tool_input": tool_input if isinstance(tool_input, dict) else {},
        "payload_json": params["payload_json"],
    }
    if "presence_id" in params:
        hold_params["presence_id"] = params["presence_id"]
    if "edge_id" in params:
        hold_params["edge_id"] = params["edge_id"]
    result = _send_ndjson_once(
        "hold_permission_request", hold_params, io_timeout=_PERMISSION_IO_TIMEOUT
    )
    if isinstance(result, dict):
        output = _format_permission_output(result)
        if output is not None:
            print(json.dumps(output, ensure_ascii=False))


def _dispatch_event(payload: dict[str, Any], event_name: str, session_id: str) -> None:
    if event_name == "SessionStart":
        _handle_session_start(payload, session_id)
        return
    kind = _EVENT_KIND_MAP.get(event_name)
    if kind is None:
        return
    params = _session_params(
        payload, event_name=event_name, kind=kind, session_id=session_id
    )
    if event_name not in _TOOL_CALL_EVENTS:
        params["payload_json"] = _event_payload(
            payload, event_name=event_name, session_id=session_id
        )
    if event_name == "PermissionRequest":
        _handle_permission_request(payload, params, session_id)
        return
    result = _send_ndjson_once("record_event", params, io_timeout=_IO_TIMEOUT)
    if not isinstance(result, dict) or event_name != "Stop":
        return
    if _is_compaction_handover(payload, result):
        return
    pending_wake = result.get("pending_wake")
    if isinstance(pending_wake, str) and pending_wake.strip():
        print(
            json.dumps(
                {"decision": "block", "reason": pending_wake},
                ensure_ascii=False,
            )
        )


def main() -> int:
    payload = _read_stdin_payload()
    if payload is None:
        return 0
    event_name = payload.get("hook_event_name") or payload.get("event")
    # Strict stdin session_id correlation: never read $CLAUDE_CODE_SESSION_ID.
    session_id = payload.get("session_id")
    if isinstance(event_name, str) and isinstance(session_id, str) and session_id:
        _dispatch_event(payload, event_name, session_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
