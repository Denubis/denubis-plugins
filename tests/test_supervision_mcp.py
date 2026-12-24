"""Tests for stdlib-only Stdio JSON-RPC 2.0 supervision MCP server."""

from __future__ import annotations

import io
import json
import socket
import threading
from importlib.metadata import version
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from denubis_supervision import __version__
from denubis_supervision.build import build_service
from denubis_supervision.cli import main as ctl_main
from denubis_supervision.client import SupervisionClient
from denubis_supervision.daemon import SupervisionDaemon
from denubis_supervision.mcp_server import EXPECTED_TOOL_NAMES, SupervisionMCPServer
from denubis_supervision.protocol import COMPACT_TIMEOUT, ErrorCode, Response
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_codex import codex_reviewer_adapter
from supervision_fake_tmux import FakeTmux

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

ALL_TOOLS = frozenset(
    {
        "supervision_status",
        "supervision_workers",
        "supervision_doctor",
        "supervision_bind",
        "supervision_spawn",
        "supervision_new",
        "supervision_send",
        "supervision_steer",
        "supervision_interrupt",
        "supervision_compact",
        "supervision_inspect",
        "supervision_tail",
        "supervision_return",
        "supervision_review",
        "supervision_review_pass",
        "supervision_review_result",
        "supervision_approve",
        "supervision_retire",
        "mail_sessions",
        "mail_send",
        "mail_read",
        "mail_withdraw",
        "mail_list",
    }
)


def _run_mcp_exchange(
    server: SupervisionMCPServer,
    messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    stdin = io.StringIO("\n".join(json.dumps(m) for m in messages) + "\n")
    output = io.BytesIO()
    stdout = io.TextIOWrapper(output, encoding="utf-8")
    server.serve_stdio(stdin, stdout)
    lines = [line for line in output.getvalue().splitlines() if line.strip()]
    replies = [json.loads(line) for line in lines]
    if all(m["method"] == "tools/call" for m in messages):
        ids = [m["id"] for m in messages if "id" in m]
        replies.sort(key=lambda reply: ids.index(reply["id"]))
        assert [reply["id"] for reply in replies] == ids
    return replies


def test_mcp_answers_text_that_utf8_cannot_carry(tmp_path: Path) -> None:
    server = SupervisionMCPServer(socket_path=tmp_path / "unused.sock")
    [reply] = _run_mcp_exchange(
        server, [{"jsonrpc": "2.0", "id": 1, "method": "\ud83d"}]
    )
    assert reply["error"]["message"] == "method not found: \ud83d"


def test_mcp_initialize_and_tools_list(tmp_path: Path) -> None:
    server = SupervisionMCPServer(socket_path=tmp_path / "unused.sock")
    responses = _run_mcp_exchange(
        server,
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test-client", "version": "1.0"},
                },
            },
            {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
            },
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/list",
                "params": {},
            },
        ],
    )

    # Notification produces no response; only id=1 and id=2 respond
    assert [r["id"] for r in responses] == [1, 2]
    init_result = responses[0]["result"]
    assert (
        init_result["serverInfo"]["version"]
        == __version__
        == version("denubis-supervision")
    )
    assert "protocolVersion" in init_result
    assert "tools" in init_result["capabilities"]

    tools = responses[1]["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names == ALL_TOOLS
    assert frozenset(EXPECTED_TOOL_NAMES) == ALL_TOOLS
    for tool in tools:
        assert tool.get("description")
        assert tool["inputSchema"]["type"] == "object"
        assert {"oneOf", "allOf", "anyOf"}.isdisjoint(tool["inputSchema"]), tool["name"]

    review_pass = next(t for t in tools if t["name"] == "supervision_review_pass")
    rp_props = set(review_pass["inputSchema"]["properties"])
    assert {
        "target_harness",
        "target_model",
        "effort",
        "prompt",
        "paths",
        "include_confirmed",
        "cwd",
        "mandate",
    }.issubset(rp_props)
    assert review_pass["inputSchema"]["properties"]["effort"] == {
        "type": "string",
        "enum": ["low", "medium", "high", "xhigh"],
    }
    assert review_pass["inputSchema"]["properties"]["timeout"] == {
        "type": "number",
        "default": 1800.0,
        "exclusiveMinimum": 0,
    }

    bind_tool = next(t for t in tools if t["name"] == "supervision_bind")
    assert "supervisee_pane" in bind_tool["inputSchema"]["properties"]
    assert bind_tool["inputSchema"]["required"] == ["mandate"]


def test_mcp_workers_explains_pane_ownership() -> None:
    [reply] = _run_mcp_exchange(
        SupervisionMCPServer(), [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}]
    )
    tools = {t["name"]: t["description"] for t in reply["result"]["tools"]}
    description = tools["supervision_workers"]
    assert "unlinked_panes" in description and "human" in description
    assert "Close only panes you spawned" in description


def test_mcp_approve_requires_event_or_complete_request(tmp_path: Path) -> None:
    server = SupervisionMCPServer(socket_path=tmp_path / "unused.sock")
    args = {
        "edge_id": "e",
        "mandate_id": "m",
        "decision": "accept",
        "one_line_reason": "in scope",
        "request_id": "r",
        "tool_name": "Write",
    }
    result = server._call_tool({"name": "supervision_approve", "arguments": args})
    assert result["isError"]
    error = json.loads(result["content"][0]["text"])["error"]
    assert error["code"] == "invalid_request"
    for key in ("event_id", "request_id", "tool_name", "request_summary"):
        assert key in error["message"]


def test_mcp_review_pass_timeout_controls_wait_and_rejects_invalid_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, float, float | None]] = []

    def call(
        client: SupervisionClient,
        method: str,
        params: dict[str, Any],
        **kwargs: Any,
    ) -> Response:
        calls.append((method, params["timeout"], kwargs["io_timeout"]))
        return Response.success("review", {"ok": True})

    monkeypatch.setattr(SupervisionClient, "call", call)
    server = SupervisionMCPServer(harness="claude")
    arguments = {"target_harness": "codex", "prompt": "Review", "wait": True}
    for timeout in ({}, {"timeout": 12.5}):
        result = server._call_tool(
            {"name": "supervision_review_pass", "arguments": {**arguments, **timeout}}
        )
        assert not result["isError"]
    assert calls == [("review_pass", 1800.0, 1860.0), ("review_pass", 12.5, 72.5)]

    result = server._call_tool(
        {"name": "supervision_review_pass", "arguments": {**arguments, "timeout": -1}}
    )
    assert result["isError"]
    assert (
        json.loads(result["content"][0]["text"])["error"]["code"] == "invalid_request"
    )
    assert len(calls) == 2


def test_mcp_wait_given_to_the_client_for_every_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []

    def call(
        client: SupervisionClient,
        method: str,
        params: dict[str, Any],
        **kwargs: Any,
    ) -> Response:
        override = kwargs["io_timeout"]
        waits.append(client.io_timeout if override is None else override)
        return Response.success("wait", {"ok": True})

    monkeypatch.setattr(SupervisionClient, "call", call)
    expected: list[tuple[str, dict[str, Any], float]] = [
        ("supervision_doctor", {}, 30.0),
        ("supervision_workers", {}, 30.0),
        ("supervision_status", {}, 5.0),
        ("supervision_bind", {}, 5.0),
        ("supervision_spawn", {}, 30.0),
        ("supervision_new", {}, 30.0),
        ("supervision_send", {}, 30.0),
        ("supervision_steer", {}, 5.0),
        ("supervision_interrupt", {}, 5.0),
        ("supervision_compact", {}, 285.0),
        ("supervision_inspect", {}, 30.0),
        ("supervision_tail", {}, 25.0),
        ("supervision_return", {}, 5.0),
        ("supervision_review", {}, 5.0),
        ("supervision_review_pass", {"timeout": 100.0}, 600.0),
        ("supervision_review_pass", {"timeout": 100.0, "wait": True}, 160.0),
        ("supervision_review_result", {}, 5.0),
        ("supervision_approve", {"event_id": "event"}, 30.0),
        ("supervision_retire", {}, 5.0),
        ("mail_sessions", {}, 30.0),
        ("mail_send", {}, 5.0),
        ("mail_read", {}, 5.0),
        ("mail_withdraw", {}, 5.0),
        ("mail_list", {}, 30.0),
    ]
    assert {name for name, _arguments, _wait in expected} == ALL_TOOLS

    server = SupervisionMCPServer(harness="claude")
    for name, arguments, _wait in expected:
        result = server._call_tool({"name": name, "arguments": arguments})
        assert not result["isError"], (name, result)

    actual = [
        (name, arguments, wait)
        for (name, arguments, _wait), wait in zip(expected, waits, strict=True)
    ]
    assert actual == expected


def test_ctl_and_mcp_both_wait_for_compact_longer_than_the_adapter(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[str, str, float]] = []

    def call(
        _client: SupervisionClient,
        method: str,
        params: dict[str, Any],
        *,
        io_timeout: float,
        **_kwargs: Any,
    ) -> Response:
        calls.append((method, params["edge_id"], io_timeout))
        return Response.success("compact", {"ok": True})

    monkeypatch.setattr(SupervisionClient, "call", call)
    assert ctl_main(["--no-auto-caller", "compact", "--edge-id", "edge"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"]
    result = SupervisionMCPServer(harness="claude")._call_tool(
        {"name": "supervision_compact", "arguments": {"edge_id": "edge"}}
    )
    assert not result["isError"]

    from_ctl, from_mcp = calls
    assert from_ctl == from_mcp
    method, edge_id, wait = from_ctl
    assert (method, edge_id) == ("compact_edge", "edge")
    assert wait > COMPACT_TIMEOUT


def test_mcp_rpc_method_dispatch_and_unset_presence_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sock_path = tmp_path / "rpc-capture.sock"
    captured: list[dict[str, Any]] = []
    ready = threading.Event()
    stop = threading.Event()

    def _serve() -> None:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
            srv.bind(str(sock_path))
            srv.listen(5)
            srv.settimeout(0.1)
            ready.set()
            while not stop.is_set():
                try:
                    conn, _ = srv.accept()
                except TimeoutError:
                    continue
                with conn:
                    req = json.loads(conn.recv(65536).decode("utf-8"))
                    captured.append(req)
                    resp = {
                        "version": 1,
                        "request_id": req["request_id"],
                        "ok": True,
                        "result": {"dispatched_method": req["method"]},
                    }
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()
    ready.wait(timeout=2.0)

    try:
        monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "conv-fallback-9")
        monkeypatch.setenv("TMUX_PANE", "%91")
        server = SupervisionMCPServer(socket_path=sock_path, caller_presence_id=None)

        calls = [
            ("supervision_spawn", {"harness": "agy", "cwd": "/repo"}, "spawn_worker"),
            ("supervision_new", {"edge_id": "e1", "cwd": "/repo"}, "new_session"),
            ("supervision_steer", {"edge_id": "e1", "message": "go"}, "steer_edge"),
            ("supervision_interrupt", {"edge_id": "e1"}, "interrupt_edge"),
            (
                "supervision_review_pass",
                {"target_harness": "codex", "prompt": "review diff"},
                "review_pass",
            ),
        ]
        messages = [
            {
                "jsonrpc": "2.0",
                "id": idx + 1,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": args},
            }
            for idx, (tool_name, args, _expected_rpc) in enumerate(calls)
        ]
        resps = _run_mcp_exchange(server, messages)
        assert len(resps) == len(calls)
        assert sorted(req["method"] for req in captured) == sorted(c[2] for c in calls)
        assert [
            json.loads(reply["result"]["content"][0]["text"])["dispatched_method"]
            for reply in resps
        ] == [c[2] for c in calls]
        by_method = {req["method"]: req for req in captured}
        assert by_method["spawn_worker"]["params"]["caller_harness"] == "agy"
        assert by_method["review_pass"]["params"]["mandate"] == "review"
        assert by_method["review_pass"]["params"]["supervisor_harness"] == "agy"
        for req in captured:
            assert req["params"]["vendor_session_id"] == "conv-fallback-9"
            assert req["params"]["tmux_pane"] == "%91"
    finally:
        stop.set()
        thread.join(timeout=2.0)


def test_mcp_tools_call_end_to_end_and_review_mandate_scoping(
    tmp_path: Path,
) -> None:
    sock_path = tmp_path / "run" / "hub.sock"
    store = InMemoryStore()
    service = build_service(
        sock_path, store, tmux=FakeTmux(500, {"%1": ("@1", 1001), "%2": ("@1", 1002)})
    )
    daemon = SupervisionDaemon(sock_path, service)

    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)

    try:
        client = SupervisionClient(sock_path)
        sup = client.call(
            "register_presence",
            {
                "harness": "agy",
                "project_realpath": "/repo",
                "tmux_server_pid": 500,
                "tmux_window": "@1",
                "tmux_pane": "%1",
                "pid": 1001,
                "endpoint_kind": "agy_agentapi",
            },
        ).result
        worker = client.call(
            "register_presence",
            {
                "harness": "codex",
                "project_realpath": "/repo",
                "tmux_server_pid": 500,
                "tmux_window": "@1",
                "tmux_pane": "%2",
                "pid": 1002,
                "endpoint_kind": "codex_rpc",
            },
        ).result
        assert sup is not None and worker is not None

        inst = client.call(
            "start_supervisor",
            {"supervisor_presence_id": sup["presence_id"], "granted_by": "brian"},
        ).result
        assert inst is not None

        # Supervisor MCP server calls status, bind, send, inspect, tail
        sup_mcp = SupervisionMCPServer(
            socket_path=sock_path,
            caller_presence_id=sup["presence_id"],
        )
        sup_resps = _run_mcp_exchange(
            sup_mcp,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {"name": "supervision_status", "arguments": {}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_bind",
                        "arguments": {
                            "instance_id": inst["instance_id"],
                            "supervisee_presence_id": worker["presence_id"],
                            "mandate": "review",
                        },
                    },
                },
            ],
        )
        status_payload = json.loads(sup_resps[0]["result"]["content"][0]["text"])
        assert sup_resps[0]["result"]["isError"] is False
        assert status_payload["daemon_epoch"] == 1

        bind_payload = json.loads(sup_resps[1]["result"]["content"][0]["text"])
        assert sup_resps[1]["result"]["isError"] is False
        edge_id = bind_payload["edge_id"]

        send_resps = _run_mcp_exchange(
            sup_mcp,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_send",
                        "arguments": {
                            "edge_id": edge_id,
                            "mandate": "review",
                            "subject": "review PR",
                            "prompt_text": "Review changes carefully",
                        },
                    },
                },
            ],
        )
        send_payload = json.loads(send_resps[0]["result"]["content"][0]["text"])
        assert send_resps[0]["result"]["isError"] is False
        dispatch_id = send_payload["dispatch_id"]

        # Review-mandate worker MCP server:
        # supervision_send and supervision_spawn must be refused;
        # supervision_return must succeed.
        worker_mcp = SupervisionMCPServer(
            socket_path=sock_path,
            caller_presence_id=worker["presence_id"],
        )
        worker_resps = _run_mcp_exchange(
            worker_mcp,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 20,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_send",
                        "arguments": {
                            "edge_id": edge_id,
                            "mandate": "execute",
                            "subject": "rogue",
                            "prompt_text": "must be refused",
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 21,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_spawn",
                        "arguments": {"harness": "codex", "cwd": "/repo"},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 22,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_return",
                        "arguments": {
                            "dispatch_id": dispatch_id,
                            "summary": "All checks passed",
                            "artifact_manifest_sha256": "abc123def456",
                            "artifact_refs": ["report.md"],
                        },
                    },
                },
            ],
        )

        assert worker_resps[0]["result"]["isError"] is True
        err_send = json.loads(worker_resps[0]["result"]["content"][0]["text"])
        assert err_send["error"]["code"] == ErrorCode.MANDATE_VIOLATION.value

        assert worker_resps[1]["result"]["isError"] is True
        err_spawn = json.loads(worker_resps[1]["result"]["content"][0]["text"])
        assert err_spawn["error"]["code"] == ErrorCode.MANDATE_VIOLATION.value

        assert worker_resps[2]["result"]["isError"] is False
        ret_payload = json.loads(worker_resps[2]["result"]["content"][0]["text"])
        return_id = ret_payload["return_id"]

        # Supervisor accepts return via supervision_review
        review_resps = _run_mcp_exchange(
            sup_mcp,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 30,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_review",
                        "arguments": {
                            "return_id": return_id,
                            "artifact_manifest_sha256": "abc123def456",
                            "disposition": "accepted",
                        },
                    },
                },
            ],
        )
        assert review_resps[0]["result"]["isError"] is False
        review_payload = json.loads(review_resps[0]["result"]["content"][0]["text"])
        assert review_payload["review_disposition"] == "accepted"
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_mcp_unset_presence_id_resolves_caller_without_param_leakage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When caller_presence_id is None, env metadata resolves caller and is stripped."""
    sock_path = tmp_path / "run" / "hub.sock"
    store = InMemoryStore()
    service = build_service(
        sock_path, store, tmux=FakeTmux(600, {"%10": ("@2", 2001), "%11": ("@2", 2002)})
    )
    daemon = SupervisionDaemon(sock_path, service)

    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)

    try:
        client = SupervisionClient(sock_path)
        sup = client.call(
            "register_presence",
            {
                "harness": "agy",
                "project_realpath": "/repo",
                "tmux_server_pid": 600,
                "tmux_window": "@2",
                "tmux_pane": "%10",
                "pid": 2001,
                "endpoint_kind": "agy_agentapi",
                "vendor_session_id": "conv-sup-1",
            },
        ).result
        worker = client.call(
            "register_presence",
            {
                "harness": "codex",
                "project_realpath": "/repo",
                "tmux_server_pid": 600,
                "tmux_window": "@2",
                "tmux_pane": "%11",
                "pid": 2002,
                "endpoint_kind": "codex_rpc",
                "vendor_session_id": "conv-worker-1",
            },
        ).result
        assert sup is not None and worker is not None

        inst = client.call(
            "start_supervisor",
            {"supervisor_presence_id": sup["presence_id"], "granted_by": "brian"},
        ).result
        assert inst is not None

        # Supervisor MCP with caller_presence_id=None and env metadata set
        monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "conv-sup-1")
        monkeypatch.setenv("TMUX_PANE", "%10")
        sup_mcp = SupervisionMCPServer(socket_path=sock_path, caller_presence_id=None)

        bind_resps = _run_mcp_exchange(
            sup_mcp,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_bind",
                        "arguments": {
                            "instance_id": inst["instance_id"],
                            "supervisee_presence_id": worker["presence_id"],
                            "mandate": "review",
                        },
                    },
                },
            ],
        )
        assert bind_resps[0]["result"]["isError"] is False, bind_resps[0]
        edge_id = json.loads(bind_resps[0]["result"]["content"][0]["text"])["edge_id"]

        send_resps = _run_mcp_exchange(
            sup_mcp,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_send",
                        "arguments": {
                            "edge_id": edge_id,
                            "mandate": "review",
                            "subject": "audit PR",
                            "prompt_text": "Inspect diff",
                        },
                    },
                },
            ],
        )
        assert send_resps[0]["result"]["isError"] is False, send_resps[0]
        dispatch_id = json.loads(send_resps[0]["result"]["content"][0]["text"])[
            "dispatch_id"
        ]

        # Worker MCP with caller_presence_id=None and env metadata set:
        # mandate="review" must refuse supervision_send and allow supervision_return.
        monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "conv-worker-1")
        monkeypatch.setenv("TMUX_PANE", "%11")
        worker_mcp = SupervisionMCPServer(
            socket_path=sock_path, caller_presence_id=None
        )
        worker_resps = _run_mcp_exchange(
            worker_mcp,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_send",
                        "arguments": {
                            "edge_id": edge_id,
                            "mandate": "execute",
                            "subject": "rogue",
                            "prompt_text": "must fail",
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_return",
                        "arguments": {
                            "dispatch_id": dispatch_id,
                            "summary": "Review complete",
                            "artifact_manifest_sha256": "deadbeef1234",
                            "artifact_refs": ["review.md"],
                        },
                    },
                },
            ],
        )
        assert worker_resps[0]["result"]["isError"] is True
        err_payload = json.loads(worker_resps[0]["result"]["content"][0]["text"])
        assert err_payload["error"]["code"] == ErrorCode.MANDATE_VIOLATION.value

        assert worker_resps[1]["result"]["isError"] is False, worker_resps[1]
        return_id = json.loads(worker_resps[1]["result"]["content"][0]["text"])[
            "return_id"
        ]

        # Supervisor reviews the return with caller_presence_id=None
        review_resps = _run_mcp_exchange(
            sup_mcp,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_review",
                        "arguments": {
                            "return_id": return_id,
                            "artifact_manifest_sha256": "deadbeef1234",
                            "disposition": "accepted",
                        },
                    },
                },
            ],
        )
        assert review_resps[0]["result"]["isError"] is False, review_resps[0]
        review_payload = json.loads(review_resps[0]["result"]["content"][0]["text"])
        assert review_payload["review_disposition"] == "accepted"
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_mcp_review_pass_infers_supervisor_harness_and_refuses_same_harness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without SessionStart presence, ANTIGRAVITY_CONVERSATION_ID blocks agy->agy."""
    sock_path = tmp_path / "run" / "hub.sock"
    service = build_service(sock_path, InMemoryStore())
    daemon = SupervisionDaemon(sock_path, service)

    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)

    try:
        monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "unregistered-agy-conv")
        monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
        monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
        server = SupervisionMCPServer(socket_path=sock_path, caller_presence_id=None)

        resps = _run_mcp_exchange(
            server,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_review_pass",
                        "arguments": {
                            "target_harness": "agy",
                            "prompt": "self-review attempt",
                            "cwd": str(tmp_path),
                        },
                    },
                },
            ],
        )
        assert resps[0]["result"]["isError"] is True
        err_payload = json.loads(resps[0]["result"]["content"][0]["text"])
        assert err_payload["error"]["code"] == ErrorCode.REFUSED.value
        assert "same-harness" in err_payload["error"]["message"]
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_mcp_spawn_bind_by_pane_and_send_without_manual_uuids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MCP spawn -> bind(supervisee_pane) -> status -> send works with zero UUIDs."""
    from denubis_supervision.adapters.base import AdapterResult

    sent: list[dict[str, Any]] = []

    class _FakeCodexAdapter:
        harness = "codex"

        def spawn(
            self,
            target_window: str,
            *,
            cwd: str,
            model: str | None = None,
            effort: str | None = None,
            socket_path: Path | str | None = None,
        ) -> AdapterResult:
            _ = (target_window, model, effort)
            return AdapterResult(
                ok=True,
                status="spawned",
                payload={
                    "pane_id": "%667",
                    "cwd": cwd,
                    "socket_path": str(socket_path or tmp_path / "codex.sock"),
                },
            )

        def send(
            self,
            presence: dict[str, Any],
            *,
            dispatch_id: str,
            prompt_text: str,
            mandate: str,
        ) -> AdapterResult:
            sent.append(
                {
                    "presence_id": presence["presence_id"],
                    "dispatch_id": dispatch_id,
                    "prompt_text": prompt_text,
                    "mandate": mandate,
                }
            )
            return AdapterResult(
                ok=True,
                status="confirmed",
                payload={"turn_id": "turn-mcp-1"},
            )

    sock_path = tmp_path / "run" / "hub.sock"
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(600, {"%100": ("@2", 2100), "%667": ("@2", 2667)}),
        adapters={"codex": _FakeCodexAdapter()},
    )
    daemon = SupervisionDaemon(sock_path, service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)

    try:
        monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "agy-conv-ergonomic")
        monkeypatch.setenv("TMUX_PANE", "%100")
        server = SupervisionMCPServer(socket_path=sock_path, caller_presence_id=None)

        messages: list[dict[str, Any]] = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "supervision_spawn",
                    "arguments": {"harness": "codex", "cwd": str(tmp_path)},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "supervision_bind",
                    "arguments": {"supervisee_pane": "%667", "mandate": "execute"},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "supervision_status", "arguments": {}},
            },
        ]
        # Each action depends on the preceding reply.
        resps = [_run_mcp_exchange(server, [message])[0] for message in messages]
        assert resps[0]["result"]["isError"] is False, resps[0]
        spawn_out = json.loads(resps[0]["result"]["content"][0]["text"])
        assert spawn_out["supervisee_presence_id"]
        assert spawn_out["instance_id"]

        assert resps[1]["result"]["isError"] is False, resps[1]
        bind_out = json.loads(resps[1]["result"]["content"][0]["text"])
        edge_id = bind_out["edge_id"]

        assert resps[2]["result"]["isError"] is False, resps[2]
        status_out = json.loads(resps[2]["result"]["content"][0]["text"])
        assert status_out["daemon_epoch"] == 1
        assert len(status_out["active_edges"]) == 1
        assert len(status_out["presences"]) == 2
        assert len(status_out["supervisor_instances"]) == 1

        send_resps = _run_mcp_exchange(
            server,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_send",
                        "arguments": {
                            "edge_id": edge_id,
                            "mandate": "execute",
                            "subject": "hello",
                            "prompt_text": "Say hi",
                        },
                    },
                },
            ],
        )
        assert send_resps[0]["result"]["isError"] is False, send_resps[0]
        send_out = json.loads(send_resps[0]["result"]["content"][0]["text"])
        assert send_out["delivery_state"] == "confirmed"
        assert send_out["vendor_turn_id"] == "turn-mcp-1"
        assert len(sent) == 1 and sent[0]["prompt_text"] == "Say hi"
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_mcp_harness_flag_and_client_info_resolve_without_env_or_session_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit --harness and initialize clientInfo resolve supervisor_harness."""
    for key in (
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_LS_ADDRESS",
        "CLAUDE_CODE_SESSION_ID",
        "CLAUDE_CODE_MESSAGING_SOCKET",
        "CODEX_THREAD_ID",
    ):
        monkeypatch.delenv(key, raising=False)

    sock_path = tmp_path / "run" / "hub.sock"
    seen: list[dict[str, object]] = []

    def fake_review_pass(**kwargs: object) -> dict[str, object]:
        seen.append(dict(kwargs))
        return {
            "ok": True,
            "mandate": "review",
            "supervisor_harness": kwargs["supervisor_harness"],
            "reviewer_harness": kwargs["reviewer_harness"],
            "pane_id": None,
            "staging_dir": str(tmp_path),
            "edge_id": None,
            "review_output": {"text": "CRITIQUE_OK", "returncode": 0},
            "provenance": None,
        }

    service = SupervisionService(
        InMemoryStore(),
        adapters={"codex": codex_reviewer_adapter(), "claude": object()},
        review_pass_runner=fake_review_pass,
    )
    daemon = SupervisionDaemon(sock_path, service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=2.0)

    try:
        # 1. Explicit harness="agy" (matches mcp_config.json --harness agy)
        srv_flag = SupervisionMCPServer(
            socket_path=sock_path, caller_presence_id=None, harness="agy"
        )
        resps = _run_mcp_exchange(
            srv_flag,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_review_pass",
                        "arguments": {
                            "target_harness": "codex",
                            "effort": "medium",
                            "prompt": "Review this",
                            "cwd": str(tmp_path),
                        },
                    },
                },
            ],
        )
        assert resps[0]["result"]["isError"] is False, resps[0]
        assert seen[-1]["supervisor_harness"] == "agy"
        assert seen[-1]["effort"] == "medium"

        # 2. Fallback via MCP initialize clientInfo.name (no flag, no env)
        srv_client = SupervisionMCPServer(
            socket_path=sock_path, caller_presence_id=None
        )
        resps2 = _run_mcp_exchange(
            srv_client,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"clientInfo": {"name": "antigravity-cli"}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_review_pass",
                        "arguments": {
                            "target_harness": "claude",
                            "effort": "medium",
                            "prompt": "Review this too",
                            "cwd": str(tmp_path),
                        },
                    },
                },
            ],
        )
        assert resps2[1]["result"]["isError"] is False, resps2[1]
        assert seen[-1]["supervisor_harness"] == "agy"
    finally:
        daemon.shutdown()
        thread.join(timeout=2.0)


def test_stdio_answers_second_call_while_first_waits_and_drains_at_eof(
    tmp_path: Path,
) -> None:
    path = tmp_path / "held.sock"
    server = SupervisionMCPServer(socket_path=path)
    answered = threading.Event()

    class Output(io.StringIO):
        def flush(self) -> None:
            super().flush()
            if any(
                json.loads(line)["id"] == 2 for line in self.getvalue().splitlines()
            ):
                answered.set()

    output = Output()
    calls = [
        {"id": i, "method": "tools/call", "params": {"name": name}}
        for i, name in enumerate(("supervision_compact", "supervision_status"), 1)
    ]

    def answer(conn: socket.socket, method: str) -> None:
        with conn.makefile("rb") as stream:
            request = json.loads(stream.readline())
        assert request["method"] == method
        response = Response.success(request["request_id"], {"method": method})
        conn.sendall((json.dumps(response.to_dict()) + "\n").encode())

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as daemon:
        daemon.bind(str(path))
        daemon.listen()
        daemon.settimeout(2)
        reader, writer = socket.socketpair()
        with reader, writer, reader.makefile("r") as source:
            thread = threading.Thread(target=server.serve_stdio, args=(source, output))
            thread.start()
            try:
                writer.sendall((json.dumps(calls[0]) + "\n").encode())
                with daemon.accept()[0] as first:
                    writer.sendall((json.dumps(calls[1]) + "\n").encode())
                    writer.shutdown(socket.SHUT_WR)
                    try:
                        with daemon.accept()[0] as second:
                            answer(second, "status")
                        assert answered.wait(2)
                        assert thread.is_alive()
                    finally:
                        answer(first, "compact_edge")
            finally:
                writer.close()
                thread.join(3)
    assert not thread.is_alive()
    replies = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [reply["id"] for reply in replies] == [2, 1]
    assert all(not reply["result"]["isError"] for reply in replies)


def test_stdio_answers_do_not_run_into_each_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    second_tried = threading.Event()

    class Lock:
        """A lock that says when an answer has to wait for it."""

        def __init__(self) -> None:
            self.lock = threading.Lock()

        def __enter__(self) -> None:
            if not self.lock.acquire(blocking=False):
                second_tried.set()
                self.lock.acquire()

        def __exit__(self, *_exc: object) -> None:
            self.lock.release()

    class Output(io.StringIO):
        """Holds the first write half done until the second answer has tried."""

        first = True

        def write(self, text: str) -> int:
            if not self.first:
                super().write(text)
                second_tried.set()
                return len(text)
            self.first = False
            half = len(text) // 2
            super().write(text[:half])
            second_tried.wait(5)
            super().write(text[half:])
            return len(text)

    def call(
        _client: SupervisionClient, method: str, _params: dict[str, Any], **_kwargs: Any
    ) -> Response:
        return Response.success("status", {"method": method})

    monkeypatch.setattr(SupervisionClient, "call", call)
    monkeypatch.setattr(
        "denubis_supervision.mcp_server.threading",
        SimpleNamespace(Lock=Lock, Thread=threading.Thread),
    )
    calls = [
        {"id": i, "method": "tools/call", "params": {"name": "supervision_status"}}
        for i in (1, 2)
    ]
    output = Output()
    SupervisionMCPServer().serve_stdio(
        io.StringIO("".join(json.dumps(call) + "\n" for call in calls)), output
    )
    assert second_tried.is_set()
    replies = [json.loads(line) for line in output.getvalue().splitlines()]
    assert sorted(reply["id"] for reply in replies) == [1, 2]


def test_stdio_answers_client_exception_and_next_call(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def call(
        _client: SupervisionClient, method: str, _params: dict[str, Any], **_kwargs: Any
    ) -> Response:
        if method == "compact_edge":
            raise RuntimeError("unexpected client failure")
        return Response.success("status", {"method": method})

    monkeypatch.setattr(SupervisionClient, "call", call)
    failed, following = _run_mcp_exchange(
        SupervisionMCPServer(),
        [
            {
                "id": "broken",
                "method": "tools/call",
                "params": {"name": "supervision_compact"},
            },
            {
                "id": "next",
                "method": "tools/call",
                "params": {"name": "supervision_status"},
            },
        ],
    )
    assert failed["id"] == "broken"
    assert failed["error"]["code"] == -32603
    assert following["id"] == "next"
    assert json.loads(following["result"]["content"][0]["text"]) == {"method": "status"}
    stderr = capsys.readouterr().err
    assert "Traceback (most recent call last)" in stderr
    assert "RuntimeError: unexpected client failure" in stderr
