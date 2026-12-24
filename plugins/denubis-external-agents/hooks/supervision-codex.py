# /// script
# requires-python = ">=3.14"
# dependencies = []
#
# [tool.ty.environment]
# python-version = "3.14"
# ///
"""Codex single-call fail-open supervision hook (stdlib-only, ADR 0046).

Correlates Stop/PermissionRequest strictly by `session_id` (Codex thread ID)
from stdin JSON; never trusts `TMUX_PANE` from hook environment for event
correlation under a shared daemon. On `SessionStart`, asks the service to register
the session of the pane in `TMUX_PANE`, says why the session started, and tells it of
its open mail. `Stop` describes the session again, so that the service finds a `/clear`
that it missed. The service refuses both below a shared daemon.
"""

from __future__ import annotations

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

_CONNECT_TIMEOUT = 0.35
_IO_TIMEOUT = 0.45
_call = partial(
    _client.call_fail_open,
    None,
    connect_timeout=_CONNECT_TIMEOUT,
    io_timeout=_IO_TIMEOUT,
)
_EVENT_KIND_MAP: dict[str, str] = {
    "SessionStart": "session_start",
    "Stop": "stop",
    "PermissionRequest": "permission_request",
}
_CODEX_CAPABILITIES: list[str] = [
    "presence",
    "send",
    "wake",
    "status",
    "tail",
    "new",
    "steer",
    "interrupt",
    "compact",
    "approve",
    "quota",
    "context",
]


def _read_stdin_payload() -> dict[str, Any] | None:
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return None
        parsed = json.loads(raw)
    except OSError, json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _registration(payload: dict[str, Any], session_id: str) -> dict[str, Any]:
    """Describe this session. Below a server that the service started it has no pane."""
    codex_socket = os.environ.get("DENUBIS_CODEX_SOCKET")
    cwd = payload.get("cwd") or str(Path.cwd())
    return {
        "harness": "codex",
        "vendor_session_id": session_id,
        "project_realpath": os.path.realpath(str(cwd)),
        **_tmux.registration_target(os.environ),
        "endpoint_kind": "codex_rpc" if codex_socket else "none",
        "endpoint_addr": codex_socket,
        "capabilities": list(_CODEX_CAPABILITIES),
    }


def _handle_session_start(payload: dict[str, Any], session_id: str) -> None:
    transcript = payload.get("transcript_path", "")
    session = _tmux.codex_session(transcript)
    # Codex sends null for a run that keeps no transcript, such as `exec --ephemeral`.
    if transcript is None or session == "other":
        return
    registration = _registration(payload, session_id)
    if registration["tmux_pane"] or session == "pane":
        _client.print_waiting_mail(
            _call("register_presence", registration | {"source": payload.get("source")})
        )


def _build_event_params(
    payload: dict[str, Any], *, kind: str, session_id: str
) -> dict[str, Any]:
    turn_id = payload.get("turn_id")
    vendor_turn_id = turn_id if isinstance(turn_id, str) and turn_id else None
    req_token = (
        str(payload.get("request_id"))
        if payload.get("request_id") is not None
        else (vendor_turn_id or str(uuid.uuid7()))
    )
    event_payload: dict[str, Any] = {"session_id": session_id}
    for key in ("tool_name", "tool_input", "cwd", "model", "last_assistant_message"):
        if key in payload:
            event_payload[key] = payload[key]
    params: dict[str, Any] = {
        "producer_key": f"codex:{session_id}:{kind}:{req_token}",
        "vendor_session_id": session_id,
        "kind": kind,
        "vendor_turn_id": vendor_turn_id,
        "payload_json": event_payload,
    }
    for opt_key in ("presence_id", "edge_id"):
        val = payload.get(opt_key)
        if isinstance(val, str) and val:
            params[opt_key] = val
    return params


def main() -> int:
    payload = _read_stdin_payload()
    if payload is None:
        return 0
    event_name = payload.get("hook_event_name") or payload.get("event")
    if not isinstance(event_name, str) or event_name not in _EVENT_KIND_MAP:
        return 0
    raw_sid = payload.get("session_id") or os.environ.get("CODEX_THREAD_ID")
    if not isinstance(raw_sid, str) or not raw_sid:
        return 0
    if event_name == "SessionStart":
        _handle_session_start(payload, raw_sid)
        return 0
    kind = _EVENT_KIND_MAP[event_name]
    params = _build_event_params(payload, kind=kind, session_id=raw_sid)
    if kind == "stop" and _tmux.codex_session(payload.get("transcript_path")) == "pane":
        params["registration"] = _registration(payload, raw_sid)
    result = _call("record_event", params)
    if kind == "stop" and isinstance(result, dict):
        pending_wake = result.get("pending_wake")
        if isinstance(pending_wake, str) and pending_wake.strip():
            print(json.dumps({"decision": "block", "reason": pending_wake}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
