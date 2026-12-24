"""Stdlib-only Stdio JSON-RPC 2.0 MCP server for denubis-supervision."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import traceback
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, TextIO

from denubis_supervision import __version__
from denubis_supervision.client import SupervisionClient, default_socket_path
from denubis_supervision.protocol import ErrorCode
from denubis_supervision.requests import (
    APPROVAL_INPUT,
    OPERATIONS,
    tool_definitions,
    tool_methods,
)
from denubis_supervision.review_pass import DEFAULT_REVIEW_TIMEOUT, parse_review_timeout

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

MCP_PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {"name": "denubis-supervision", "version": __version__}
EXPECTED_TOOL_NAMES = tuple(tool["name"] for tool in tool_definitions())
TOOL_TO_RPC: Mapping[str, str] = MappingProxyType(tool_methods())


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


def _messages(
    stdin: TextIO, write: Callable[[dict[str, Any]], None]
) -> Iterator[dict[str, Any]]:
    for line in stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            write(_jsonrpc_error(None, -32700, f"parse error: {exc.msg}"))
            continue
        if isinstance(message, dict):
            yield message
        else:
            write(_jsonrpc_error(None, -32600, "invalid request"))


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
        harness_field: str | None,
    ) -> None:
        if self._caller_presence_id is not None:
            return
        if self._vendor_session_id and "vendor_session_id" not in rpc_params:
            rpc_params["vendor_session_id"] = self._vendor_session_id
        if self._tmux_pane and "tmux_pane" not in rpc_params:
            rpc_params["tmux_pane"] = self._tmux_pane
        inferred = self._resolved_harness()
        if harness_field and inferred is not None:
            rpc_params.setdefault(harness_field, inferred)

    def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        tool_name = params.get("name")
        arguments = params.get("arguments")
        methods = tool_methods()
        if not isinstance(tool_name, str) or tool_name not in methods:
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
        rpc_method = methods[tool_name]
        row = OPERATIONS[rpc_method]
        if row.approval and not _has_approval_target(rpc_params):
            error = {"code": ErrorCode.INVALID_REQUEST, "message": APPROVAL_INPUT}
            return _tool_text_result({"error": error}, is_error=True)
        self._enrich_caller_metadata(rpc_params, harness_field=row.harness_field)
        if row.review_timeout:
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
        for key, value in row.defaults:
            rpc_params.setdefault(key, value)
        response = self._client.call(
            rpc_method,
            rpc_params,
            caller_presence_id=self._caller_presence_id,
            io_timeout=row.timeout(rpc_params),
        )
        if response.ok:
            result = response.result or {}
            return _tool_text_result(
                result, is_error=row.health_check and not result.get("ok")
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
            return _jsonrpc_result(req_id, {"tools": tool_definitions()})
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
        output_lock = threading.Lock()
        calls: set[threading.Thread] = set()

        def write(response: dict[str, Any]) -> None:
            line = json.dumps(response, ensure_ascii=False, separators=(",", ":"))
            with output_lock:
                stdout.write(line + "\n")
                stdout.flush()

        def answer(message: dict[str, Any]) -> None:
            try:
                response = self.handle_message(message)
            except Exception:
                traceback.print_exc()
                response = _jsonrpc_error(message["id"], -32603, "Internal error")
            if response is not None:
                write(response)

        try:
            for parsed in _messages(stdin, write):
                if parsed.get("method") == "tools/call" and "id" in parsed:
                    calls = {call for call in calls if call.is_alive()}
                    call = threading.Thread(target=answer, args=(parsed,))
                    call.start()
                    calls.add(call)
                else:
                    answer(parsed)
        finally:
            for call in calls:
                call.join()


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
