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
correlation under a shared daemon. On `SessionStart`, registers standalone or
`codexw` presence when `DENUBIS_CODEX_SOCKET` or `TMUX_PANE` is available.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

_CONNECT_TIMEOUT = 0.35
_IO_TIMEOUT = 0.45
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


def _socket_path() -> Path:
    override = os.environ.get("DENUBIS_SUPERVISION_SOCKET")
    if override and override.strip():
        return Path(override.strip())
    return (
        Path(tempfile.gettempdir()) / f"denubis-supervision-{os.getuid()}" / "hub.sock"
    )


def _send_ndjson_once(method: str, params: dict[str, Any]) -> dict[str, Any] | None:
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
            sock.settimeout(_IO_TIMEOUT)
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


def _resolve_tmux_context() -> tuple[int, str, str]:
    pane = os.environ.get("TMUX_PANE", "")
    if pane:
        try:
            proc = subprocess.run(
                [
                    "tmux",
                    "display-message",
                    "-p",
                    "-t",
                    pane,
                    "#{pid}\t#{window_id}\t#{pane_id}",
                ],
                capture_output=True,
                text=True,
                timeout=0.3,
                check=False,
            )
            if proc.returncode == 0:
                parts = proc.stdout.strip().split("\t")
                if len(parts) == 3:
                    return int(parts[0]), parts[1], parts[2]
        except OSError, ValueError, subprocess.SubprocessError:
            pass
    return max(os.getppid(), 1), "@0", pane or "%0"


def _handle_session_start(payload: dict[str, Any], session_id: str) -> None:
    codex_socket = os.environ.get("DENUBIS_CODEX_SOCKET")
    if codex_socket or os.environ.get("TMUX_PANE"):
        server_pid, window_id, pane_id = _resolve_tmux_context()
        cwd = payload.get("cwd") or str(Path.cwd())
        _send_ndjson_once(
            "register_presence",
            {
                "harness": "codex",
                "vendor_session_id": session_id,
                "project_realpath": os.path.realpath(str(cwd)),
                "tmux_server_pid": server_pid,
                "tmux_window": window_id,
                "tmux_pane": pane_id,
                "pid": max(os.getppid(), 1),
                "endpoint_kind": "codex_rpc" if codex_socket else "none",
                "endpoint_addr": codex_socket,
                "capabilities": list(_CODEX_CAPABILITIES),
            },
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
    result = _send_ndjson_once("record_event", params)
    if kind == "stop" and isinstance(result, dict):
        pending_wake = result.get("pending_wake")
        if isinstance(pending_wake, str) and pending_wake.strip():
            print(
                json.dumps(
                    {"decision": "block", "reason": pending_wake},
                    ensure_ascii=False,
                )
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
