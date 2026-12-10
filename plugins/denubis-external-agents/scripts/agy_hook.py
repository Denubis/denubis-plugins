#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = []
#
# [tool.ty.environment]
# python-version = "3.14"
# ///
"""Antigravity SessionStart and Stop lifecycle hook for denubis-supervision.

Stdlib-only, fail-open within <500 ms, and guaranteed to emit valid JSON on
stdout (never empty stdout) even when supervision-daemon is unavailable.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = 1
CONNECT_TIMEOUT = 0.4
IO_TIMEOUT = 0.4
MAX_RESPONSE_BYTES = 65536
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


def _default_socket_path() -> Path:
    override = os.environ.get("DENUBIS_SUPERVISION_SOCKET")
    if override and override.strip():
        return Path(override.strip())
    return (
        Path(tempfile.gettempdir()) / f"denubis-supervision-{os.getuid()}" / "hub.sock"
    )


def _rpc_call_fail_open(
    socket_path: Path,
    method: str,
    params: dict[str, Any],
    *,
    caller_presence_id: str | None = None,
) -> dict[str, Any] | None:
    req: dict[str, Any] = {
        "version": PROTOCOL_VERSION,
        "request_id": str(uuid.uuid7()),
        "method": method,
        "params": params,
    }
    if caller_presence_id:
        req["caller_presence_id"] = caller_presence_id
    payload = (json.dumps(req, separators=(",", ":")) + "\n").encode("utf-8")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(CONNECT_TIMEOUT)
            sock.connect(str(socket_path))
            sock.settimeout(IO_TIMEOUT)
            sock.sendall(payload)
            sock.shutdown(socket.SHUT_WR)
            chunks: list[bytes] = []
            total = 0
            while total < MAX_RESPONSE_BYTES:
                chunk = sock.recv(16384)
                if not chunk:
                    break
                nl = chunk.find(b"\n")
                if nl != -1:
                    chunks.append(chunk[: nl + 1])
                    break
                chunks.append(chunk)
                total += len(chunk)
    except OSError:
        return None
    if not chunks:
        return None
    try:
        parsed = json.loads(b"".join(chunks).decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        return None
    if isinstance(parsed, dict) and parsed.get("ok") is True:
        result = parsed.get("result")
        return result if isinstance(result, dict) else {}
    return None


def _resolve_tmux_context() -> tuple[int, str, str]:
    pane = os.environ.get("TMUX_PANE", "")
    env_pid = os.environ.get("DENUBIS_SUPERVISION_TMUX_SERVER_PID")
    env_win = os.environ.get("DENUBIS_SUPERVISION_TMUX_WINDOW")
    if env_pid and env_win and pane:
        try:
            return int(env_pid), env_win, pane
        except ValueError:
            pass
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


def _read_stdin_payload() -> dict[str, Any]:
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return {}
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except OSError, json.JSONDecodeError:
        return {}


def _handle_session_start(payload: dict[str, Any], socket_path: Path) -> dict[str, Any]:
    server_pid, window_id, pane_id = _resolve_tmux_context()
    cwd = payload.get("cwd") or str(Path.cwd())
    project_realpath = os.path.realpath(str(cwd))
    conv_id = payload.get("conversationId") or os.environ.get(
        "ANTIGRAVITY_CONVERSATION_ID"
    )
    params: dict[str, Any] = {
        "harness": "agy",
        "project_realpath": project_realpath,
        "tmux_server_pid": server_pid,
        "tmux_window": window_id,
        "tmux_pane": pane_id,
        "pid": os.getppid() or os.getpid(),
        "endpoint_kind": "agy_agentapi",
        "endpoint_addr": os.environ.get("ANTIGRAVITY_LS_ADDRESS"),
        "vendor_session_id": str(conv_id) if conv_id else None,
        "capabilities": AGY_CAPABILITIES,
    }
    csrf_token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
    if csrf_token:
        params["antigravity_csrf_token"] = csrf_token
    _rpc_call_fail_open(socket_path, "register_presence", params)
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


def _handle_stop(payload: dict[str, Any], socket_path: Path) -> dict[str, Any]:
    if payload.get("continuationActive"):
        return {"decision": "stop"}
    presence_id = os.environ.get("DENUBIS_SUPERVISION_PRESENCE_ID")
    conv_id = payload.get("conversationId") or os.environ.get(
        "ANTIGRAVITY_CONVERSATION_ID"
    )
    producer_key = f"agy:stop:{uuid.uuid7()}"
    params: dict[str, Any] = {
        "producer_key": producer_key,
        "kind": "stop",
        "vendor_session_id": str(conv_id) if conv_id else None,
        "tmux_pane": os.environ.get("TMUX_PANE"),
        "edge_id": os.environ.get("DENUBIS_SUPERVISION_EDGE_ID"),
        "payload_json": {
            "terminationReason": payload.get("terminationReason"),
            "fullyIdle": payload.get("fullyIdle"),
        },
    }
    if presence_id:
        params["presence_id"] = presence_id
    result = _rpc_call_fail_open(
        socket_path,
        "record_event",
        params,
        caller_presence_id=presence_id,
    )
    wake_reason = _extract_wake_reason(result)
    if wake_reason:
        return {"decision": "continue", "reason": wake_reason}
    return {"decision": "stop"}


def _handle_post_tool_use(payload: dict[str, Any], socket_path: Path) -> dict[str, Any]:
    tool_call = payload.get("toolCall")
    tool_call_id = (
        str(tool_call["id"])
        if isinstance(tool_call, dict) and tool_call.get("id")
        else None
    )
    conv_id = payload.get("conversationId") or os.environ.get(
        "ANTIGRAVITY_CONVERSATION_ID"
    )
    params: dict[str, Any] = {
        "tool_call_id": tool_call_id,
        "conversation_id": str(conv_id) if conv_id else None,
        "tmux_pane": os.environ.get("TMUX_PANE"),
    }
    presence_id = os.environ.get("DENUBIS_SUPERVISION_PRESENCE_ID")
    if presence_id:
        params["presence_id"] = presence_id
    _rpc_call_fail_open(
        socket_path,
        "report_agy_post_tool_use",
        params,
        caller_presence_id=presence_id,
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
    socket_path = _default_socket_path()

    if event_name == "SessionStart":
        output = _handle_session_start(payload, socket_path)
    elif event_name == "Stop":
        output = _handle_stop(payload, socket_path)
    elif event_name == "PostToolUse":
        output = _handle_post_tool_use(payload, socket_path)
    else:
        output = {}

    sys.stdout.write(json.dumps(output, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
