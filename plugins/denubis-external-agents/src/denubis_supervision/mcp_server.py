"""Stdlib-only Stdio JSON-RPC 2.0 MCP server for denubis-supervision."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, TextIO

from denubis_supervision import __version__
from denubis_supervision.client import SupervisionClient, default_socket_path
from denubis_supervision.protocol import COMPACT_IO_TIMEOUT, ErrorCode
from denubis_supervision.review_pass import DEFAULT_REVIEW_TIMEOUT, parse_review_timeout

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

MCP_PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {"name": "denubis-supervision", "version": __version__}
_APPROVAL_INPUT = "Supply either event_id or request_id, tool_name and request_summary."

_TOOL_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "name": "supervision_doctor",
        "description": "Check supervision health or run the startup sweep.",
        "inputSchema": {
            "type": "object",
            "properties": {"repair": {"type": "boolean", "default": False}},
        },
    },
    {
        "name": "supervision_workers",
        "annotations": {"readOnlyHint": True},
        "description": (
            "List active workers, requests and approval authority. "
            "unlinked_panes cannot distinguish panes you spawned from panes "
            "a human opened and you bound. Close only panes you spawned."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "supervision_status",
        "annotations": {"readOnlyHint": True},
        "description": "Return supervision daemon epoch and status.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "supervision_bind",
        "description": "Bind a live supervisee pane to a supervisor instance.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "instance_id": {"type": "string"},
                "supervisee_presence_id": {"type": "string"},
                "supervisee_pane": {"type": "string"},
                "mandate": {"type": "string"},
                "allowed_scope": {"type": "string"},
                "approval_mandate": {
                    "type": "object",
                    "properties": {
                        "task_statement": {"type": "string"},
                        "cwd_root": {"type": "string"},
                        "expires_at": {"type": "string"},
                    },
                    "required": ["task_statement", "cwd_root", "expires_at"],
                },
            },
            "required": ["mandate"],
        },
    },
    {
        "name": "supervision_spawn",
        "description": "Spawn a new worker pane in the current tmux window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "harness": {"type": "string"},
                "cwd": {"type": "string"},
                "model": {"type": "string"},
                "effort": {"type": "string"},
            },
            "required": ["harness", "cwd"],
        },
    },
    {
        "name": "supervision_new",
        "description": "Start a fresh session in an existing worker pane.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "edge_id": {"type": "string"},
                "cwd": {"type": "string"},
                "model": {"type": "string"},
                "effort": {"type": "string"},
            },
            "required": ["edge_id", "cwd"],
        },
    },
    {
        "name": "supervision_send",
        "description": "Send a bounded dispatch on an active supervision edge.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "edge_id": {"type": "string"},
                "mandate": {"type": "string"},
                "subject": {"type": "string"},
                "prompt_text": {"type": "string"},
            },
            "required": ["edge_id", "mandate", "subject", "prompt_text"],
        },
    },
    {
        "name": "supervision_steer",
        "description": "Send a steering message to an active supervisee.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "edge_id": {"type": "string"},
                "message": {"type": "string"},
            },
            "required": ["edge_id", "message"],
        },
    },
    {
        "name": "supervision_interrupt",
        "description": "Interrupt an active supervisee without scraping.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "edge_id": {"type": "string"},
            },
            "required": ["edge_id"],
        },
    },
    {
        "name": "supervision_compact",
        "description": "Compact supervisee context where supported (Codex/agy).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "edge_id": {"type": "string"},
            },
            "required": ["edge_id"],
        },
    },
    {
        "name": "supervision_inspect",
        "description": "Inspect an active supervision edge and recent events.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "edge_id": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": ["edge_id"],
        },
    },
    {
        "name": "supervision_tail",
        "description": "Tail recent structured events for a supervision edge.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "edge_id": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": ["edge_id"],
        },
    },
    {
        "name": "supervision_return",
        "description": "Record a structured worker return for a dispatch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dispatch_id": {"type": "string"},
                "summary": {"type": "string"},
                "artifact_manifest_sha256": {"type": "string"},
                "artifact_refs": {"type": "array", "items": {"type": "string"}},
                "vendor_turn_id": {"type": "string"},
                "findings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "line": {"type": "integer"},
                            "quote": {"type": "string"},
                        },
                        "required": ["path", "line", "quote"],
                    },
                },
            },
            "required": ["dispatch_id", "summary", "artifact_manifest_sha256"],
        },
    },
    {
        "name": "supervision_review",
        "description": "Record a supervisor review disposition for a return.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "return_id": {"type": "string"},
                "artifact_manifest_sha256": {"type": "string"},
                "disposition": {"type": "string"},
                "demonstrated_gap": {"type": "string"},
            },
            "required": ["return_id", "artifact_manifest_sha256", "disposition"],
        },
    },
    {
        "name": "supervision_review_pass",
        "description": (
            "Spawn an ephemeral review-mandate worker pass, collect its return, "
            "and tear down the worker pane."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target_harness": {"type": "string"},
                "supervisor_harness": {
                    "type": "string",
                    "enum": ["claude", "codex", "agy"],
                },
                "target_model": {"type": "string"},
                "effort": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "xhigh"],
                },
                "prompt": {"type": "string"},
                "paths": {"type": "array", "items": {"type": "string"}},
                "include_confirmed": {"type": "boolean"},
                "wait": {"type": "boolean"},
                "timeout": {
                    "type": "number",
                    "default": DEFAULT_REVIEW_TIMEOUT,
                    "exclusiveMinimum": 0,
                },
                "cwd": {"type": "string"},
                "mandate": {"type": "string", "default": "review"},
            },
            "required": ["target_harness", "prompt"],
        },
    },
    {
        "name": "supervision_review_result",
        "annotations": {"readOnlyHint": True},
        "description": (
            "Read a durable review-pass result by dispatch_id, edge_id, or pass_id "
            "(remains readable after review pane teardown)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "dispatch_id": {"type": "string"},
                "edge_id": {"type": "string"},
                "pass_id": {"type": "string"},
            },
        },
    },
    {
        "name": "supervision_approve",
        "description": f"Record a single-action approval decision. {_APPROVAL_INPUT}",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mandate_id": {"type": "string"},
                "edge_id": {"type": "string"},
                "event_id": {"type": "string"},
                "request_id": {"type": "string"},
                "tool_name": {"type": "string"},
                "request_summary": {"type": "string"},
                "decision": {"type": "string"},
                "one_line_reason": {"type": "string"},
                "vendor_request_id": {"type": "string"},
                "post_approval_message": {"type": "string"},
            },
            "required": [
                "mandate_id",
                "edge_id",
                "decision",
                "one_line_reason",
            ],
        },
    },
    {
        "name": "supervision_retire",
        "description": (
            "Retire a supervision edge, stop its watcher, terminate its worker "
            "server, and optionally close its tmux pane."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "edge_id": {"type": "string"},
                "kill_pane": {"type": "boolean", "default": True},
                "reason": {"type": "string"},
            },
            "required": ["edge_id"],
        },
    },
)

EXPECTED_TOOL_NAMES: tuple[str, ...] = tuple(tool["name"] for tool in _TOOL_DEFINITIONS)

_TOOL_TO_RPC: dict[str, str] = {
    "supervision_doctor": "doctor",
    "supervision_workers": "list_workers",
    "supervision_status": "status",
    "supervision_bind": "bind_edge",
    "supervision_spawn": "spawn_worker",
    "supervision_new": "new_session",
    "supervision_send": "create_dispatch",
    "supervision_steer": "steer_edge",
    "supervision_interrupt": "interrupt_edge",
    "supervision_compact": "compact_edge",
    "supervision_inspect": "inspect_edge",
    "supervision_tail": "tail_edge",
    "supervision_return": "record_return",
    "supervision_review": "review_return",
    "supervision_review_pass": "review_pass",
    "supervision_review_result": "review_result",
    "supervision_approve": "record_approval",
    "supervision_retire": "retire_edge",
}
TOOL_TO_RPC: Mapping[str, str] = MappingProxyType(_TOOL_TO_RPC)


def _has_approval_target(params: dict[str, Any]) -> bool:
    fields = (
        ("event_id",)
        if "event_id" in params
        else ("request_id", "tool_name", "request_summary")
    )
    return all(isinstance(params.get(k), str) and params[k].strip() for k in fields)


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


def _tool_text_result(payload: dict[str, Any], *, is_error: bool) -> dict[str, Any]:
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(payload, ensure_ascii=False, sort_keys=True),
            }
        ],
        "isError": is_error,
    }


def _infer_harness_from_env(env: Mapping[str, str] | None = None) -> str | None:
    source = os.environ if env is None else env
    if source.get("ANTIGRAVITY_CONVERSATION_ID") or source.get(
        "ANTIGRAVITY_LS_ADDRESS"
    ):
        return "agy"
    if source.get("CLAUDE_CODE_SESSION_ID") or source.get(
        "CLAUDE_CODE_MESSAGING_SOCKET"
    ):
        return "claude"
    if source.get("CODEX_THREAD_ID"):
        return "codex"
    return None


class SupervisionMCPServer:
    """Newline-delimited Stdio JSON-RPC 2.0 MCP server for supervision-daemon."""

    def __init__(
        self,
        socket_path: Path | str | None = None,
        *,
        caller_presence_id: str | None = None,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
        harness: str | None = None,
    ) -> None:
        self._client = SupervisionClient(socket_path)
        self._caller_presence_id = caller_presence_id
        self._harness = harness
        self._client_harness: str | None = None
        if caller_presence_id is None:
            self._vendor_session_id = (
                vendor_session_id
                if vendor_session_id is not None
                else (
                    os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
                    or os.environ.get("CLAUDE_CODE_SESSION_ID")
                )
            )
            self._tmux_pane = (
                tmux_pane if tmux_pane is not None else os.environ.get("TMUX_PANE")
            )
        else:
            self._vendor_session_id = vendor_session_id
            self._tmux_pane = tmux_pane

    def _resolved_harness(self) -> str | None:
        return self._harness or self._client_harness or _infer_harness_from_env()

    def _capture_client_harness(self, params: Any) -> None:
        if not isinstance(params, dict):
            return
        client_info = params.get("clientInfo")
        if not isinstance(client_info, dict):
            return
        name = str(client_info.get("name") or "").lower()
        if "antigravity" in name or name == "agy":
            self._client_harness = "agy"
        elif "claude" in name:
            self._client_harness = "claude"
        elif "codex" in name:
            self._client_harness = "codex"

    def _enrich_caller_metadata(
        self,
        rpc_params: dict[str, Any],
        *,
        rpc_method: str | None = None,
    ) -> None:
        if self._caller_presence_id is not None:
            return
        if self._vendor_session_id and "vendor_session_id" not in rpc_params:
            rpc_params["vendor_session_id"] = self._vendor_session_id
        if self._tmux_pane and "tmux_pane" not in rpc_params:
            rpc_params["tmux_pane"] = self._tmux_pane
        inferred = self._resolved_harness()
        if (
            rpc_method == "review_pass"
            and "supervisor_harness" not in rpc_params
            and inferred is not None
        ):
            rpc_params["supervisor_harness"] = inferred
        if (
            rpc_method in {"spawn_worker", "bind_edge"}
            and "caller_harness" not in rpc_params
            and inferred is not None
        ):
            rpc_params["caller_harness"] = inferred

    def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        tool_name = params.get("name")
        arguments = params.get("arguments")
        if not isinstance(tool_name, str) or tool_name not in _TOOL_TO_RPC:
            return _tool_text_result(
                {
                    "error": {
                        "code": "invalid_request",
                        "message": f"unknown tool: {tool_name}",
                    }
                },
                is_error=True,
            )
        rpc_params = dict(arguments) if isinstance(arguments, dict) else {}
        rpc_method = _TOOL_TO_RPC[tool_name]
        if rpc_method == "record_approval" and not _has_approval_target(rpc_params):
            error = {"code": ErrorCode.INVALID_REQUEST, "message": _APPROVAL_INPUT}
            return _tool_text_result({"error": error}, is_error=True)
        self._enrich_caller_metadata(rpc_params, rpc_method=rpc_method)
        io_timeout = None
        if rpc_method == "review_pass":
            try:
                timeout = parse_review_timeout(
                    rpc_params.get("timeout", DEFAULT_REVIEW_TIMEOUT)
                )
            except ValueError as exc:
                return _tool_text_result(
                    {"error": {"code": ErrorCode.INVALID_REQUEST, "message": str(exc)}},
                    is_error=True,
                )
            rpc_params["timeout"] = timeout
            rpc_params.setdefault("mandate", "review")
            io_timeout = timeout + 60.0 if rpc_params.get("wait") else 600.0
        elif rpc_method in {
            "spawn_worker",
            "new_session",
            "create_dispatch",
            "inspect_edge",
            "doctor",
            "list_workers",
            "record_approval",
        }:
            io_timeout = 30.0
        elif rpc_method == "compact_edge":
            io_timeout = COMPACT_IO_TIMEOUT
        response = self._client.call(
            rpc_method,
            rpc_params,
            caller_presence_id=self._caller_presence_id,
            io_timeout=io_timeout,
        )
        if response.ok:
            result = response.result or {}
            return _tool_text_result(
                result, is_error=rpc_method == "doctor" and not result.get("ok")
            )
        err_dict = (
            response.error.to_dict()
            if response.error is not None
            else {"code": "internal_error", "message": "unknown daemon error"}
        )
        return _tool_text_result({"error": err_dict}, is_error=True)

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 message; return None for notifications."""
        if "id" not in message:
            return None
        method = message.get("method")
        req_id = message["id"]
        if method == "initialize":
            self._capture_client_harness(message.get("params"))
            return _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                },
            )
        if method == "ping":
            return _jsonrpc_result(req_id, {})
        if method == "tools/list":
            return _jsonrpc_result(req_id, {"tools": list(_TOOL_DEFINITIONS)})
        if method == "tools/call":
            params = message.get("params")
            return (
                _jsonrpc_result(req_id, self._call_tool(params))
                if isinstance(params, dict)
                else _jsonrpc_error(req_id, -32602, "params must be an object")
            )
        return _jsonrpc_error(req_id, -32601, f"method not found: {method}")

    def serve_stdio(self, stdin: TextIO, stdout: TextIO) -> None:
        """Serve newline-delimited JSON-RPC 2.0 requests until EOF."""
        for raw_line in stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError as exc:
                err = _jsonrpc_error(None, -32700, f"parse error: {exc.msg}")
                stdout.write(json.dumps(err, separators=(",", ":")) + "\n")
                stdout.flush()
                continue
            if not isinstance(parsed, dict):
                err = _jsonrpc_error(None, -32600, "invalid request")
                stdout.write(json.dumps(err, separators=(",", ":")) + "\n")
                stdout.flush()
                continue
            response = self.handle_message(parsed)
            if response is not None:
                stdout.write(
                    json.dumps(response, ensure_ascii=False, separators=(",", ":"))
                    + "\n"
                )
                stdout.flush()


def main(argv: Sequence[str] | None = None) -> int:
    """Console entry point for supervision-mcp."""
    parser = argparse.ArgumentParser(prog="supervision-mcp")
    parser.add_argument(
        "--socket",
        type=Path,
        default=Path(os.environ["DENUBIS_SUPERVISION_SOCKET"])
        if os.environ.get("DENUBIS_SUPERVISION_SOCKET")
        else default_socket_path(),
        help="Path to supervision-daemon Unix socket",
    )
    parser.add_argument(
        "--caller-presence-id",
        default=os.environ.get("DENUBIS_SUPERVISION_PRESENCE_ID"),
        help="Caller presence UUID for role-scoped authorization",
    )
    parser.add_argument(
        "--harness",
        choices=("claude", "codex", "agy"),
        default=os.environ.get("DENUBIS_SUPERVISION_HARNESS"),
        help="Explicit host harness identity when runtime env omits vendor vars",
    )
    args = parser.parse_args(argv)
    server = SupervisionMCPServer(
        socket_path=args.socket,
        caller_presence_id=args.caller_presence_id,
        harness=args.harness,
    )
    server.serve_stdio(sys.stdin, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
