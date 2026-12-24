"""Fake app-server, spawn policy, hook fail-open, and static checks for Codex."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import socket
import socketserver
import stat
import struct
import subprocess
import sys
import threading
import time
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from supervision_fake_tmux import FakeTmux

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

from denubis_supervision.adapters.base import Adapter, AdapterResult, Capability
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.adapters.codex_connection import (
    CodexAdapterError,
    CodexRpcClient,
)
from denubis_supervision.adapters.codex_launch import (
    _default_launch_app_server,
    ensure_private_socket_dir,
    pin_model_catalogue,
    strip_question_tools,
)
from denubis_supervision.adapters.codex_watcher import CodexSocketWatcher
from denubis_supervision.client import SupervisionClient
from denubis_supervision.daemon import SupervisionDaemon
from denubis_supervision.process_owner import ProcessOwner
from denubis_supervision.protocol import ErrorCode, Request, Response
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.tmux import TmuxController, TmuxError

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_REPO_ROOT = Path(__file__).resolve().parents[1]
_CODEX_HOOK_SCRIPT = (
    _REPO_ROOT
    / "plugins"
    / "denubis-external-agents"
    / "hooks"
    / "supervision-codex.py"
)


def _ws_read_exact(conn: socket.socket, count: int) -> bytes:
    buf = bytearray()
    while len(buf) < count:
        chunk = conn.recv(count - len(buf))
        if not chunk:
            raise EOFError("client closed socket")
        buf.extend(chunk)
    return bytes(buf)


def _ws_server_handshake(conn: socket.socket) -> None:
    raw = bytearray()
    while not raw.endswith(b"\r\n\r\n"):
        chunk = conn.recv(1)
        if not chunk:
            raise EOFError("EOF during handshake")
        raw.extend(chunk)
    lines = raw.decode("ascii").split("\r\n")
    headers: dict[str, str] = {}
    for line in lines[1:-2]:
        k, v = line.split(":", 1)
        headers[k.strip().lower()] = v.strip()
    key = headers["sec-websocket-key"]
    accept = base64.b64encode(
        hashlib.sha1((key + _WS_GUID).encode("ascii"), usedforsecurity=False).digest()
    ).decode("ascii")
    resp = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
    ).encode("ascii")
    conn.sendall(resp)


def _ws_server_recv_json(conn: socket.socket) -> dict[str, Any] | None:
    header = _ws_read_exact(conn, 2)
    opcode = header[0] & 0x0F
    masked = bool(header[1] & 0x80)
    length = header[1] & 0x7F
    if length == 126:
        length = struct.unpack(">H", _ws_read_exact(conn, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", _ws_read_exact(conn, 8))[0]
    mask = _ws_read_exact(conn, 4) if masked else b""
    payload = _ws_read_exact(conn, length)
    if masked:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    if opcode == 8:
        return None
    return json.loads(payload.decode("utf-8"))


def _ws_server_send_json(conn: socket.socket, obj: dict[str, Any]) -> None:
    payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    first = bytes([0x81])
    length = len(payload)
    if length < 126:
        header = first + bytes([length])
    elif length < 65536:
        header = first + b"\x7e" + struct.pack(">H", length)
    else:
        header = first + b"\x7f" + struct.pack(">Q", length)
    conn.sendall(header + payload)


class FakeCodexAppServer:
    """In-process Unix-socket WebSocket fake `codex app-server`."""

    def __init__(self, socket_path: Path) -> None:
        self.socket_path = socket_path
        self.lock = threading.Lock()
        self.received: list[dict[str, Any]] = []
        self.client_responses: list[dict[str, Any]] = []
        self.threads: dict[str, dict[str, Any]] = {}
        # A thread's record is not sent until its event here is set.
        self.held_reads: dict[str, threading.Event] = {}
        self.loaded_threads: list[str] = []
        self.account: dict[str, Any] = {
            "account": {"type": "chatgpt"},
            "requiresOpenaiAuth": True,
        }
        self.config: dict[str, Any] = {"config": {"projects": None}, "layers": []}
        self.items: dict[str, list[dict[str, Any]]] = {}
        self.pending_on_resume: dict[str, list[dict[str, Any]]] = {}
        self.pushed_requests: list[dict[str, Any]] = []
        self.compact_mode: str = "contextCompaction"
        self.compact_turn_status: str = "completed"
        self.post_approval_message: str = "POST_APPROVAL_OK"
        self.post_approval_delay: float = 0.0
        self.complete_first_turn_immediately: bool = True
        self.drop_on_turn_start: bool = False
        self.fail_resume_after_turn_start: bool = False
        self.drop_approval_response: bool = False
        self.rate_limits: dict[str, Any] = {
            "primary": {"windowDurationMins": 300, "usedPercent": 10},
            "secondary": {
                "windowDurationMins": 7 * 24 * 60,
                "usedPercent": 25,
                "resetsAt": "2026-12-13T00:00:00Z",
            },
        }
        self.token_usage_on_resume: dict[str, dict[str, Any]] = {}
        self._subscribed_conns: dict[str, list[socket.socket]] = {}
        self._server: socketserver.ThreadingUnixStreamServer | None = None
        self._thread: threading.Thread | None = None

    def push_to_subscribers(self, thread_id: str, msg: dict[str, Any]) -> int:
        """Push an asynchronous notification or serverRequest to subscribed clients."""
        with self.lock:
            conns = list(self._subscribed_conns.get(thread_id, []))
            if "id" in msg:
                self.pushed_requests.append(msg)
        sent = 0
        for conn in conns:
            try:
                _ws_server_send_json(conn, msg)
                sent += 1
            except OSError:
                continue
        return sent

    def start(self) -> None:
        ensure_private_socket_dir(self.socket_path)
        if self.socket_path.exists():
            self.socket_path.unlink()
        fake = self

        class _Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                conn = self.request
                conn.settimeout(5.0)
                try:
                    _ws_server_handshake(conn)
                    while True:
                        msg = _ws_server_recv_json(conn)
                        if msg is None:
                            break
                        fake._handle_message(conn, msg)
                except EOFError, OSError, TimeoutError:
                    return
                finally:
                    with fake.lock:
                        for conns in fake._subscribed_conns.values():
                            if conn in conns:
                                conns.remove(conn)

        class _Server(socketserver.ThreadingUnixStreamServer):
            daemon_threads = True
            allow_reuse_address = True

        self._server = _Server(str(self.socket_path), _Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self.socket_path.exists():
            self.socket_path.unlink()

    def _handle_message(self, conn: socket.socket, msg: dict[str, Any]) -> None:
        with self.lock:
            self.received.append(msg)
        if "method" not in msg:
            # Client response to a server request (e.g. approval decision).
            with self.lock:
                self.client_responses.append(msg)
            if self.drop_approval_response:
                conn.shutdown(socket.SHUT_RDWR)
                return
            req_id = msg.get("id")
            decision = msg.get("result", {}).get("decision")
            thread_id = self._find_pending_thread(req_id)
            _ws_server_send_json(
                conn,
                {
                    "method": "serverRequest/resolved",
                    "params": {"threadId": thread_id, "requestId": req_id},
                },
            )
            if decision in {"accept", "decline"}:
                if self.post_approval_delay > 0:
                    time.sleep(self.post_approval_delay)
                _ws_server_send_json(
                    conn,
                    {
                        "method": "item/completed",
                        "params": {
                            "threadId": thread_id,
                            "item": {
                                "id": "item-post-1",
                                "type": "agentMessage",
                                "text": self.post_approval_message,
                            },
                        },
                    },
                )
            return

        method = msg["method"]
        req_id = msg.get("id")
        params = msg.get("params", {})
        if req_id is None:
            return  # notification like "initialized"

        handlers = {
            "initialize": self._rpc_initialize,
            "thread/read": self._rpc_thread_read,
            "thread/resume": self._rpc_thread_resume,
            "thread/loaded/list": self._rpc_loaded_list,
            "thread/items/list": self._rpc_items_list,
            "turn/start": self._rpc_turn_start,
            "turn/steer": self._rpc_turn_steer,
            "turn/interrupt": self._rpc_turn_interrupt,
            "thread/compact/start": self._rpc_compact_start,
            "account/rateLimits/read": self._rpc_rate_limits,
            "account/read": self._rpc_account,
            "config/read": self._rpc_config,
        }
        handler = handlers.get(method)
        if handler is None:
            _ws_server_send_json(
                conn,
                {
                    "id": req_id,
                    "error": {"code": -32601, "message": f"unknown {method}"},
                },
            )
            return
        handler(conn, req_id, params)

    def _rpc_account(
        self, conn: socket.socket, req_id: Any, _params: dict[str, Any]
    ) -> None:
        _ws_server_send_json(conn, {"id": req_id, "result": self.account})

    def _rpc_config(
        self, conn: socket.socket, req_id: Any, _params: dict[str, Any]
    ) -> None:
        _ws_server_send_json(conn, {"id": req_id, "result": self.config})

    def _find_pending_thread(self, req_id: Any) -> str:
        # Codex resolves a request on the thread that raised it.
        with self.lock:
            pushed = list(self.pushed_requests)
        replayed = [
            (tid, req) for tid, reqs in self.pending_on_resume.items() for req in reqs
        ]
        for tid, req in (*replayed, *((None, req) for req in pushed)):
            if "id" in req and req["id"] == req_id:
                return str(req.get("params", {}).get("threadId") or tid)
        return next(iter(self.threads), "thr-unknown")

    def _rpc_initialize(
        self, conn: socket.socket, req_id: Any, params: dict[str, Any]
    ) -> None:
        if not params.get("capabilities", {}).get("experimentalApi"):
            _ws_server_send_json(
                conn,
                {
                    "id": req_id,
                    "error": {"code": -32602, "message": "experimentalApi required"},
                },
            )
            return
        _ws_server_send_json(
            conn, {"id": req_id, "result": {"serverInfo": {"version": "0.172.0"}}}
        )

    def _rpc_thread_read(
        self, conn: socket.socket, req_id: Any, params: dict[str, Any]
    ) -> None:
        tid = params["threadId"]
        if held := self.held_reads.get(tid):
            held.wait(timeout=5)
        thread = self.threads.get(tid)
        if thread is None:
            _ws_server_send_json(
                conn,
                {
                    "id": req_id,
                    "error": {"code": -32000, "message": "thread not found"},
                },
            )
            return
        _ws_server_send_json(conn, {"id": req_id, "result": {"thread": thread}})

    def _rpc_thread_resume(
        self, conn: socket.socket, req_id: Any, params: dict[str, Any]
    ) -> None:
        tid = params["threadId"]
        thread = self.threads.get(tid)
        if (
            thread is None
            or not thread.get("hasRollout", True)
            or self.fail_resume_after_turn_start
        ):
            _ws_server_send_json(
                conn,
                {
                    "id": req_id,
                    "error": {"code": -32000, "message": "no rollout found"},
                },
            )
            return
        with self.lock:
            conns = self._subscribed_conns.setdefault(tid, [])
            if conn not in conns:
                conns.append(conn)
        _ws_server_send_json(
            conn,
            {
                "id": req_id,
                "result": {
                    "thread": thread,
                    "model": thread.get("model", "gpt-6.2-sol"),
                },
            },
        )
        for pending in self.pending_on_resume.get(tid, []):
            # Codex 0.177.1 replays only the resumed thread's own open requests.
            if pending.get("params", {}).get("threadId", tid) == tid:
                _ws_server_send_json(conn, pending)
        if tid in self.token_usage_on_resume:
            _ws_server_send_json(
                conn,
                {
                    "method": "thread/tokenUsage/updated",
                    "params": {
                        "threadId": tid,
                        "tokenUsage": self.token_usage_on_resume[tid],
                    },
                },
            )

    def _rpc_rate_limits(
        self, conn: socket.socket, req_id: Any, _params: dict[str, Any]
    ) -> None:
        _ws_server_send_json(
            conn, {"id": req_id, "result": {"rateLimits": self.rate_limits}}
        )

    def _rpc_loaded_list(
        self, conn: socket.socket, req_id: Any, _params: dict[str, Any]
    ) -> None:
        _ws_server_send_json(
            conn,
            {
                "id": req_id,
                "result": {"data": list(self.loaded_threads), "nextCursor": None},
            },
        )

    def _rpc_items_list(
        self, conn: socket.socket, req_id: Any, params: dict[str, Any]
    ) -> None:
        tid = params["threadId"]
        limit = int(params.get("limit", 20))
        entries = list(reversed(self.items.get(tid, [])))[:limit]
        _ws_server_send_json(
            conn, {"id": req_id, "result": {"data": entries, "nextCursor": None}}
        )

    def _rpc_turn_start(
        self, conn: socket.socket, req_id: Any, params: dict[str, Any]
    ) -> None:
        if self.drop_on_turn_start:
            conn.close()
            return
        tid = params["threadId"]
        thread = self.threads[tid]
        turn_id = f"turn-{len(thread.get('turns', [])) + 1}"
        turn = {
            "id": turn_id,
            "status": "completed"
            if self.complete_first_turn_immediately
            else "inProgress",
        }
        thread.setdefault("turns", []).append(turn)
        thread["hasRollout"] = True
        thread["status"] = {
            "type": "idle" if self.complete_first_turn_immediately else "active"
        }
        _ws_server_send_json(conn, {"id": req_id, "result": {"turn": turn}})

    def _rpc_turn_steer(
        self, conn: socket.socket, req_id: Any, params: dict[str, Any]
    ) -> None:
        _ws_server_send_json(
            conn, {"id": req_id, "result": {"turnId": params["expectedTurnId"]}}
        )

    def _rpc_turn_interrupt(
        self, conn: socket.socket, req_id: Any, params: dict[str, Any]
    ) -> None:
        tid = params["threadId"]
        self.threads[tid]["status"] = {"type": "idle"}
        _ws_server_send_json(
            conn,
            {
                "id": req_id,
                "result": {"turnId": params["turnId"], "status": "interrupted"},
            },
        )

    def _rpc_compact_start(
        self, conn: socket.socket, req_id: Any, params: dict[str, Any]
    ) -> None:
        tid = params["threadId"]
        if self.compact_mode == "no answer":
            conn.shutdown(socket.SHUT_RDWR)
            return
        if self.compact_mode == "rejected":
            _ws_server_send_json(
                conn, {"id": req_id, "error": {"code": -32600, "message": "busy"}}
            )
            return
        _ws_server_send_json(conn, {"id": req_id, "result": {"started": True}})
        if self.compact_mode == "connection lost":
            conn.shutdown(socket.SHUT_RDWR)
        elif self.compact_mode == "contextCompaction":
            _ws_server_send_json(
                conn,
                {
                    "method": "item/completed",
                    "params": {
                        "threadId": tid,
                        "item": {"id": "cmp-1", "type": "contextCompaction"},
                    },
                },
            )
            _ws_server_send_json(
                conn,
                {
                    "method": "turn/completed",
                    "params": {
                        "threadId": tid,
                        "turn": {
                            "id": "cmp-turn-1",
                            "status": self.compact_turn_status,
                        },
                    },
                },
            )
        elif self.compact_mode == "thread/compacted":
            _ws_server_send_json(
                conn, {"method": "thread/compacted", "params": {"threadId": tid}}
            )


@pytest.fixture
def fake_server(tmp_path: Path) -> Iterator[FakeCodexAppServer]:
    sock_path = tmp_path / "app-server" / "codex.sock"
    server = FakeCodexAppServer(sock_path)
    server.start()
    yield server
    server.stop()


def _valid_mandate(cwd_root: str = "/workspace/repo") -> dict[str, Any]:
    return {
        "mandate_id": "mandate-1",
        "edge_id": "edge-1",
        "supervisor_harness": "agy",
        "supervisee_harness": "codex",
        "task_statement": "Run bounded tests inside repo",
        "cwd_root": cwd_root,
        "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).isoformat(),
        "revoked_at": None,
    }


def _presence(
    server: FakeCodexAppServer,
    thread_id: str,
    *,
    pane: str = "%5",
    mandate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "presence_id": "pres-codex-1",
        "harness": "codex",
        "vendor_session_id": thread_id,
        "endpoint_kind": "codex_rpc",
        "endpoint_addr": str(server.socket_path),
        "tmux_pane": pane,
        "project_realpath": "/workspace/repo",
    }
    if mandate is not None:
        rec["approval_mandate"] = mandate
    return rec


def test_codex_adapter_conforms_to_protocol() -> None:
    adapter = CodexAdapter()
    assert isinstance(adapter, Adapter)
    assert adapter.harness == "codex"
    assert Capability.APPROVE in adapter.capabilities
    assert Capability.COMPACT in adapter.capabilities
    assert Capability.STEER in adapter.capabilities


def _bind_codex_rpc_edge(
    service: SupervisionService, server: FakeCodexAppServer, *, codex_supervisor: bool
) -> tuple[dict[str, Any], dict[str, Any]]:
    presences = []
    for pane, is_codex in enumerate((codex_supervisor, not codex_supervisor), start=1):
        presences.append(
            service.register_presence(
                harness="codex" if is_codex else "claude",
                project_realpath="/workspace/repo",
                tmux_server_pid=100,
                tmux_window="@1",
                tmux_pane=f"%{pane}",
                pid=200 + pane,
                vendor_session_id="rpc-thread" if is_codex else None,
                endpoint_kind="codex_rpc" if is_codex else "none",
                endpoint_addr=str(server.socket_path) if is_codex else None,
            )
        )
    supervisor, worker = presences
    instance = service.start_supervisor_instance(
        supervisor["presence_id"], granted_by="human"
    )
    return (
        service.bind_edge(
            instance["instance_id"], worker["presence_id"], mandate="execute"
        ),
        supervisor if codex_supervisor else worker,
    )


def test_tail_edge_returns_recent_codex_items_in_conversation_order(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.items["rpc-thread"] = [
        {"id": "older", "type": "agentMessage", "text": "older item"},
        {
            "item": {
                "id": "user",
                "type": "userMessage",
                "content": [{"text": "Question"}],
            }
        },
        {"id": "agent", "type": "agentMessage", "text": "Answer"},
    ]
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(100, {"%1": ("@1", 201), "%2": ("@1", 202)}),
        adapters={"codex": CodexAdapter()},
    )
    edge, _ = _bind_codex_rpc_edge(service, fake_server, codex_supervisor=False)
    reply = service.handle_request(
        Request(method="tail_edge", params={"edge_id": edge["edge_id"], "limit": 2})
    )
    assert reply.ok and reply.result is not None
    assert reply.result["items"] == [
        {"id": "user", "type": "userMessage", "text": "Question"},
        {"id": "agent", "type": "agentMessage", "text": "Answer"},
    ]
    [call] = [
        item
        for item in fake_server.received
        if item.get("method") == "thread/items/list"
    ]
    assert call["params"] == {
        "threadId": "rpc-thread",
        "limit": 2,
        "sortDirection": "desc",
    }


def test_worker_event_wakes_codex_supervisor_with_the_event_pointer(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.threads["rpc-thread"] = {
        "id": "rpc-thread",
        "status": {"type": "idle"},
        "turns": [],
        "hasRollout": False,
    }
    store = InMemoryStore()
    adapter = CodexAdapter()
    service = SupervisionService(
        store,
        tmux=FakeTmux(100, {"%1": ("@1", 201), "%2": ("@1", 202)}),
        adapters={"codex": adapter},
        sync_push_wake=True,
    )
    edge, supervisor = _bind_codex_rpc_edge(service, fake_server, codex_supervisor=True)
    params = {
        "producer_key": "worker-completion",
        "kind": "completion",
        "presence_id": edge["supervisee_presence_id"],
        "edge_id": edge["edge_id"],
        "payload_json": {"summary": "Worker prose must not become a wake instruction"},
    }
    try:
        reply = service.handle_request(Request(method="record_event", params=params))
        assert reply.ok and reply.result is not None
        repeated = service.handle_request(Request(method="record_event", params=params))
        assert repeated.ok and repeated.result and repeated.result["deduplicated"]
        [call] = [
            item for item in fake_server.received if item.get("method") == "turn/start"
        ]
        assert call["params"]["threadId"] == "rpc-thread"
        assert call["params"]["input"] == [
            {"type": "text", "text": reply.result["wake_pointer"]}
        ]
        stored = store.get_event_by_producer_key("worker-completion")
        assert stored is not None and stored["delivered_to_supervisor_at"] is not None
    finally:
        assert adapter.retire(supervisor, kill_pane=False).ok


def test_socket_parent_dir_enforces_0700(tmp_path: Path) -> None:
    parent = tmp_path / "wide-dir"
    parent.mkdir(mode=0o755)
    parent.chmod(0o755)
    sock = parent / "codex.sock"
    ensure_private_socket_dir(sock)
    assert stat.S_IMODE(parent.stat().st_mode) == 0o700


def test_empty_thread_first_send_skips_resume_then_subscribes(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.threads["thr-empty"] = {
        "id": "thr-empty",
        "status": {"type": "idle"},
        "turns": [],
        "hasRollout": False,
    }
    adapter = CodexAdapter()
    result = adapter.send(
        _presence(fake_server, "thr-empty"),
        dispatch_id="disp-1",
        prompt_text="Say hello",
        mandate="execute",
    )
    assert result.ok, result
    assert result.payload["subscribed"] is True
    methods = [m["method"] for m in fake_server.received if "method" in m]
    assert methods[0] == "initialize"
    assert methods[1] == "initialized"
    # thread/resume MUST NOT appear before turn/start on an empty thread.
    turn_start_idx = methods.index("turn/start")
    assert "thread/resume" not in methods[:turn_start_idx]
    assert "thread/resume" in methods[turn_start_idx + 1 :]


def test_busy_send_refused_with_zero_mutation(fake_server: FakeCodexAppServer) -> None:
    fake_server.threads["thr-busy"] = {
        "id": "thr-busy",
        "status": {"type": "active"},
        "turns": [{"id": "turn-1", "status": "inProgress"}],
        "hasRollout": True,
    }
    adapter = CodexAdapter()
    result = adapter.send(
        _presence(fake_server, "thr-busy"),
        dispatch_id="disp-busy",
        prompt_text="Do more work",
        mandate="execute",
    )
    assert not result.ok
    assert result.status == "refused"
    assert result.busy is True
    assert result.error_code == ErrorCode.REFUSED.value
    methods = [m.get("method") for m in fake_server.received]
    assert "turn/start" not in methods


def test_steer_and_interrupt_target_active_turn(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.threads["thr-act"] = {
        "id": "thr-act",
        "status": {"type": "active"},
        "turns": [{"id": "turn-42", "status": "inProgress"}],
        "hasRollout": True,
    }
    adapter = CodexAdapter()
    steer_res = adapter.steer(
        _presence(fake_server, "thr-act"),
        message="Focus on unit tests first",
    )
    assert steer_res.ok, steer_res
    assert steer_res.payload["turn_id"] == "turn-42"

    int_res = adapter.interrupt(_presence(fake_server, "thr-act"))
    assert int_res.ok, int_res
    assert int_res.payload["turn_id"] == "turn-42"


def _compact(server: FakeCodexAppServer, adapter: CodexAdapter) -> AdapterResult:
    server.threads["thr-cmp"] = {
        "id": "thr-cmp",
        "status": {"type": "idle"},
        "turns": [{"id": "turn-1", "status": "completed"}],
        "hasRollout": True,
    }
    return adapter.compact(_presence(server, "thr-cmp"))


def test_compact_confirms_on_context_compaction_and_turn_completed(
    fake_server: FakeCodexAppServer,
) -> None:
    result = _compact(fake_server, CodexAdapter())
    assert result.ok, result
    assert result.payload["outcome"] == "compacted"


def test_compact_may_outlast_the_ordinary_rpc_limit_once_acknowledged(
    fake_server: FakeCodexAppServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    skipped = 0.0
    call = CodexRpcClient.call

    def call_then_wait(
        client: CodexRpcClient, method: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        nonlocal skipped
        result = call(client, method, params)
        if method == "thread/compact/start":
            skipped = 60.0
        return result

    clock = SimpleNamespace(monotonic=lambda: time.monotonic() + skipped)
    monkeypatch.setattr("denubis_supervision.adapters.codex.time", clock)
    monkeypatch.setattr("denubis_supervision.adapters.codex_connection.time", clock)
    monkeypatch.setattr(CodexRpcClient, "call", call_then_wait)
    result = _compact(fake_server, CodexAdapter())
    assert result.ok, result
    assert result.payload["outcome"] == "compacted"


def test_compact_past_its_limit_reports_that_it_is_still_running(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.compact_mode = "silent"
    result = _compact(fake_server, CodexAdapter(compact_timeout=0.05))
    assert (result.ok, result.status, result.error_code) == (True, "running", None)
    assert result.payload == {"thread_id": "thr-cmp"}
    assert "still running after 0.05 seconds" in str(result.message)


@pytest.mark.parametrize(
    ("mode", "turn_status"),
    [
        ("rejected", "completed"),
        ("contextCompaction", "failed"),
        ("contextCompaction", "interrupted"),
    ],
)
def test_compact_that_codex_rejects_or_ends_early_is_refused(
    fake_server: FakeCodexAppServer, mode: str, turn_status: str
) -> None:
    fake_server.compact_mode = mode
    fake_server.compact_turn_status = turn_status
    result = _compact(fake_server, CodexAdapter())
    assert (result.ok, result.status, result.error_code) == (
        False,
        "refused",
        "refused",
    )


@pytest.mark.parametrize("mode", ["no answer", "connection lost"])
def test_compact_that_loses_codex_is_uncertain_not_refused(
    fake_server: FakeCodexAppServer, mode: str
) -> None:
    fake_server.compact_mode = mode
    result = _compact(fake_server, CodexAdapter())
    assert (result.ok, result.status) == (False, "uncertain")


def test_new_respawns_tui_and_diffs_loaded_list(
    fake_server: FakeCodexAppServer, tmp_path: Path
) -> None:
    fake_server.loaded_threads = ["thr-old"]
    tmux_calls: list[tuple[str, ...]] = []

    def fake_tmux_runner(cmd: tuple[str, ...]) -> str:
        tmux_calls.append(cmd)
        if cmd[:2] == ("tmux", "respawn-pane"):
            fake_server.loaded_threads.append("thr-new-1")
        return ""

    catalogue = {
        "models": [
            {
                "slug": "gpt-6.2-sol",
                "visibility": "list",
                "priority": 1,
                "experimental_supported_tools": [
                    "request_user_input_async",
                    "send_user_message_async",
                    "shell",
                ],
            }
        ]
    }
    adapter = CodexAdapter(
        tmux=TmuxController(runner=fake_tmux_runner),
        catalogue_loader=lambda: catalogue,
        runtime_dir=tmp_path / "rt",
    )
    res = adapter.new(
        _presence(fake_server, "thr-old", pane="%9"),
        cwd=str(tmp_path),
        model="gpt-6.2-sol",
        effort="high",
    )
    assert res.ok, res
    assert res.payload["thread_id"] == "thr-new-1"
    assert res.payload["cwd"] == str(tmp_path)
    assert res.payload["model"] == "gpt-6.2-sol"
    assert res.payload["effort"] == "high"
    assert any(cmd[:2] == ("tmux", "respawn-pane") for cmd in tmux_calls)


def test_new_refuses_when_loaded_list_diff_is_ambiguous(
    fake_server: FakeCodexAppServer, tmp_path: Path
) -> None:
    fake_server.loaded_threads = ["thr-old"]

    def fake_tmux_runner(cmd: tuple[str, ...]) -> str:
        if cmd[:2] == ("tmux", "respawn-pane"):
            fake_server.loaded_threads.extend(["thr-a", "thr-b"])
        return ""

    catalogue = {
        "models": [{"slug": "gpt-6.2-sol", "visibility": "list", "priority": 1}]
    }
    adapter = CodexAdapter(
        tmux=TmuxController(runner=fake_tmux_runner),
        catalogue_loader=lambda: catalogue,
        runtime_dir=tmp_path / "rt",
    )
    res = adapter.new(
        _presence(fake_server, "thr-old", pane="%9"),
        cwd=str(tmp_path),
    )
    assert not res.ok
    assert res.status == "refused"


def test_approve_accept_and_decline_and_post_approval_capture(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.threads["thr-app"] = {
        "id": "thr-app",
        "status": {"type": "active"},
        "turns": [{"id": "turn-1", "status": "inProgress"}],
        "hasRollout": True,
    }
    fake_server.pending_on_resume["thr-app"] = [
        {
            "id": 7,
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": "thr-app",
                "kind": "command",
                "command": "pytest -q",
                "cwd": "/workspace/repo",
                "availableDecisions": ["accept", "acceptForSession", "decline"],
            },
        }
    ]
    adapter = CodexAdapter(settle_seconds=0.05)
    res = adapter.approve(
        _presence(fake_server, "thr-app", mandate=_valid_mandate()),
        request_id="req-uuid-1",
        decision="accept",
        vendor_request_id="7",
    )
    assert res.ok, res
    assert res.payload["decision"] == "accept"
    assert res.payload["post_approval_message"] == "POST_APPROVAL_OK"
    assert fake_server.client_responses[-1] == {
        "id": 7,
        "result": {"decision": "accept"},
    }

    decline_res = adapter.approve(
        _presence(fake_server, "thr-app", mandate=_valid_mandate()),
        request_id="req-uuid-2",
        decision="decline",
        vendor_request_id="7",
    )
    assert decline_res.ok, decline_res
    assert decline_res.payload["decision"] == "decline"


def test_approve_native_file_change_on_the_app_server(
    fake_server: FakeCodexAppServer,
) -> None:
    ids = {"threadId": "thr-file", "turnId": "turn-1"}
    fake_server.threads["thr-file"] = {
        "id": "thr-file",
        "status": {"type": "active"},
        "turns": [{"id": "turn-1", "status": "inProgress"}],
        "hasRollout": True,
    }
    fake_server.pending_on_resume["thr-file"] = [
        {
            "method": "item/started",
            "params": {
                **ids,
                "startedAtMs": 1,
                "item": {
                    "id": "patch-1",
                    "type": "fileChange",
                    "status": "inProgress",
                    "changes": [
                        {
                            "path": "/workspace/repo/readme.txt",
                            "kind": {"type": "add"},
                            "diff": "+hello",
                        }
                    ],
                },
            },
        },
        {
            "id": 0,
            "method": "item/fileChange/requestApproval",
            "params": {**ids, "itemId": "patch-1", "grantRoot": None, "startedAtMs": 2},
        },
    ]
    adapter = CodexAdapter(settle_seconds=0.05)
    result = adapter.approve(
        _presence(fake_server, "thr-file", mandate=_valid_mandate()),
        request_id="req-file-change",
        decision="accept",
        vendor_request_id="0",
    )
    assert result.ok, result
    assert fake_server.client_responses == [{"id": 0, "result": {"decision": "accept"}}]


def test_approve_refuses_standing_grant_stale_id_and_bad_mandate(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.threads["thr-app2"] = {
        "id": "thr-app2",
        "status": {"type": "active"},
        "turns": [{"id": "turn-1", "status": "inProgress"}],
        "hasRollout": True,
    }
    fake_server.pending_on_resume["thr-app2"] = [
        {
            "id": 10,
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": "thr-app2",
                "kind": "command",
                "command": "pytest -q",
                "cwd": "/workspace/repo",
                "availableDecisions": ["accept", "acceptForSession", "decline"],
            },
        }
    ]
    adapter = CodexAdapter(settle_seconds=0.05)

    # 1. Standing grant refused before touching wire.
    standing = adapter.approve(
        _presence(fake_server, "thr-app2", mandate=_valid_mandate()),
        request_id="req-1",
        decision="acceptForSession",
        vendor_request_id="10",
    )
    assert not standing.ok
    assert standing.status == "refused"
    assert fake_server.client_responses == []

    # 2. Missing mandate refused.
    no_mandate = adapter.approve(
        _presence(fake_server, "thr-app2"),
        request_id="req-2",
        decision="accept",
        vendor_request_id="10",
    )
    assert not no_mandate.ok
    assert no_mandate.error_code == ErrorCode.MANDATE_VIOLATION.value

    # 3. Expired mandate refused.
    expired = _valid_mandate()
    expired["expires_at"] = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    exp_res = adapter.approve(
        _presence(fake_server, "thr-app2", mandate=expired),
        request_id="req-3",
        decision="accept",
        vendor_request_id="10",
    )
    assert not exp_res.ok
    assert exp_res.error_code == ErrorCode.MANDATE_VIOLATION.value

    # 4. Stale / mismatched request ID refused.
    stale = adapter.approve(
        _presence(fake_server, "thr-app2", mandate=_valid_mandate()),
        request_id="req-4",
        decision="accept",
        vendor_request_id="999",
    )
    assert not stale.ok
    assert stale.status == "refused"


def test_request_user_input_is_escalated_and_refused(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.threads["thr-rui"] = {
        "id": "thr-rui",
        "status": {"type": "active"},
        "turns": [{"id": "turn-1", "status": "inProgress"}],
        "hasRollout": True,
    }
    fake_server.pending_on_resume["thr-rui"] = [
        {
            "id": 55,
            "method": "item/tool/requestUserInput",
            "params": {"threadId": "thr-rui", "question": "Pick an option"},
        }
    ]
    adapter = CodexAdapter(settle_seconds=0.05)
    res = adapter.approve(
        _presence(fake_server, "thr-rui", mandate=_valid_mandate()),
        request_id="req-rui",
        decision="accept",
        vendor_request_id="55",
    )
    assert not res.ok
    assert res.status == "escalated"
    assert res.payload.get("escalate_to_human") is True
    assert fake_server.client_responses == []


def test_adr_0010_catalog_stripping(
    tmp_path: Path,
) -> None:
    raw = {
        "models": [
            {
                "slug": "gpt-6.0-sol",
                "visibility": "list",
                "priority": 10,
                "experimental_supported_tools": ["request_user_input_async", "shell"],
            },
            {
                "slug": "gpt-6.2-sol",
                "visibility": "list",
                "priority": 2,
                "experimental_supported_tools": [
                    "request_user_input_async",
                    "send_user_message_async",
                    "apply_patch",
                ],
            },
            {
                "slug": "gpt-6.9-sol-preview",
                "visibility": "hide",
                "priority": 0,
            },
        ]
    }
    stripped, changed, total = strip_question_tools(raw)
    assert changed == 2
    assert total == 3
    for model in stripped["models"]:
        tools = model.get("experimental_supported_tools", [])
        assert "request_user_input_async" not in tools
        assert "send_user_message_async" not in tools

    pinned = pin_model_catalogue(stripped, tmp_path / "cat")
    assert pinned.is_file()


def _settings_adapter(
    tmp_path: Path, catalogue: dict[str, Any] | None
) -> tuple[CodexAdapter, list[tuple[str, ...]]]:
    """An adapter whose catalogue read returns `catalogue`, or fails when it is None."""
    tmux_calls: list[tuple[str, ...]] = []

    def fake_tmux_runner(cmd: tuple[str, ...]) -> str:
        tmux_calls.append(cmd)
        return "%42\n"

    def load() -> dict[str, Any]:
        if catalogue is None:
            raise CodexAdapterError("could not load Codex model catalogue")
        return catalogue

    adapter = CodexAdapter(
        tmux=TmuxController(runner=fake_tmux_runner),
        catalogue_loader=load,
        runtime_dir=tmp_path / "rt",
    )
    return adapter, tmux_calls


_ASTRA_AND_SOL: dict[str, Any] = {
    "models": [
        {"slug": "gpt-6.2-sol", "visibility": "list", "priority": 0},
        {"slug": "gpt-6.4-astra", "visibility": "list", "priority": 1},
        {"slug": "gpt-6.3-astra", "visibility": "list", "priority": 2},
    ]
}
_SOL_ONLY: dict[str, Any] = {
    "models": [{"slug": "gpt-6.2-sol", "visibility": "list", "priority": 0}]
}


@pytest.mark.parametrize(
    ("catalogue", "named", "settings"),
    [
        pytest.param(_ASTRA_AND_SOL, {}, ("gpt-6.4-astra", "medium"), id="default"),
        pytest.param(
            _ASTRA_AND_SOL,
            {"effort": "medium"},
            ("gpt-6.4-astra", "medium"),
            id="medium named",
        ),
        pytest.param(_SOL_ONLY, {}, ("gpt-6.3-astra", "medium"), id="no astra"),
        pytest.param(
            _ASTRA_AND_SOL,
            {"model": "gpt-6.2-sol"},
            ("gpt-6.2-sol", "xhigh"),
            id="sol named",
        ),
    ],
)
def test_spawn_settings_when_one_or_neither_is_named(
    tmp_path: Path,
    catalogue: dict[str, Any],
    named: dict[str, str],
    settings: tuple[str, str],
) -> None:
    adapter, tmux_calls = _settings_adapter(tmp_path, catalogue)
    res = adapter.spawn(
        "@1",
        cwd=str(tmp_path),
        socket_path=tmp_path / "priv" / "app.sock",
        model=named.get("model"),
        effort=named.get("effort"),
    )
    assert res.ok, res
    assert (res.payload["model"], res.payload["effort"]) == settings
    split_cmd = tmux_calls[0][-1]
    assert f"--model {settings[0]}" in split_cmd
    assert f'model_reasoning_effort="{settings[1]}"' in split_cmd


_REFUSED = pytest.mark.parametrize(
    ("named", "reason"),
    [
        pytest.param({"model": "gpt-6.3-astra"}, "explicit effort", id="astra alone"),
        pytest.param({"model": "gpt-fable-1"}, "explicit effort", id="fable alone"),
        pytest.param({"effort": "xhigh"}, "name the model", id="xhigh alone"),
    ],
)


@_REFUSED
def test_spawn_refuses_settings_nobody_chose(
    tmp_path: Path, named: dict[str, str], reason: str
) -> None:
    adapter, tmux_calls = _settings_adapter(tmp_path, _ASTRA_AND_SOL)
    res = adapter.spawn(
        "@1",
        cwd=str(tmp_path),
        socket_path=tmp_path / "priv" / "app.sock",
        model=named.get("model"),
        effort=named.get("effort"),
    )
    assert not res.ok
    assert res.status == "refused"
    assert reason in (res.message or "")
    assert tmux_calls == []


@_REFUSED
def test_new_session_refuses_settings_nobody_chose(
    fake_server: FakeCodexAppServer,
    tmp_path: Path,
    named: dict[str, str],
    reason: str,
) -> None:
    adapter, tmux_calls = _settings_adapter(tmp_path, _ASTRA_AND_SOL)
    presence = _presence(fake_server, "thr-old", pane="%9")
    res = adapter.new(presence, cwd=str(tmp_path), **named)
    assert res.status == "refused"
    assert reason in (res.message or "")
    assert tmux_calls == []


@pytest.mark.parametrize("model", [None, "gpt-6.2-sol"])
def test_workers_are_refused_when_no_catalogue_can_be_read(
    fake_server: FakeCodexAppServer, tmp_path: Path, model: str | None
) -> None:
    """Without the catalogue, a worker would keep Codex's question tools."""
    adapter, tmux_calls = _settings_adapter(tmp_path, None)
    spawned = adapter.spawn(
        "@1",
        cwd=str(tmp_path),
        socket_path=tmp_path / "priv" / "app.sock",
        model=model,
    )
    presence = _presence(fake_server, "thr-old", pane="%9")
    renewed = adapter.new(presence, cwd=str(tmp_path), model=model)
    for res in (spawned, renewed):
        assert res.status == "refused"
        assert "catalogue" in (res.message or "")
    assert tmux_calls == []


@pytest.mark.parametrize("effort", [None, "medium"])
def test_new_session_without_a_model_uses_the_default(
    fake_server: FakeCodexAppServer, tmp_path: Path, effort: str | None
) -> None:
    fake_server.loaded_threads = ["thr-old"]

    def fake_tmux_runner(cmd: tuple[str, ...]) -> str:
        if cmd[:2] == ("tmux", "respawn-pane"):
            fake_server.loaded_threads.append("thr-new-1")
        return ""

    adapter = CodexAdapter(
        tmux=TmuxController(runner=fake_tmux_runner),
        catalogue_loader=lambda: _ASTRA_AND_SOL,
        runtime_dir=tmp_path / "rt",
    )
    presence = _presence(fake_server, "thr-old", pane="%9")
    res = adapter.new(presence, cwd=str(tmp_path), effort=effort)
    assert res.ok, res
    assert res.payload["model"] == "gpt-6.4-astra"
    assert res.payload["effort"] == "medium"


@pytest.mark.parametrize(
    ("catalogue", "model"),
    [
        pytest.param(_ASTRA_AND_SOL, "gpt-6.4-astra", id="listed"),
        pytest.param(_SOL_ONLY, "gpt-6.3-astra", id="no astra"),
        pytest.param(None, "gpt-6.3-astra", id="unreadable catalogue"),
    ],
)
def test_launch_settings_default_even_when_no_catalogue_is_readable(
    tmp_path: Path, catalogue: dict[str, Any] | None, model: str
) -> None:
    adapter, _ = _settings_adapter(tmp_path, catalogue)
    assert adapter.launch_settings(None, None) == (model, "medium")


def test_launch_settings_with_a_named_model_reads_no_catalogue(tmp_path: Path) -> None:
    def unexpected_read() -> dict[str, Any]:
        pytest.fail("a named model needs no catalogue")

    adapter = CodexAdapter(catalogue_loader=unexpected_read, runtime_dir=tmp_path)
    assert adapter.launch_settings("gpt-6.2-sol", None) == ("gpt-6.2-sol", "xhigh")
    assert adapter.launch_settings("gpt-6-astra", "low") == ("gpt-6-astra", "low")


def test_spawn_builds_safe_args_and_refuses_bypass(tmp_path: Path) -> None:
    tmux_calls: list[tuple[str, ...]] = []

    def fake_tmux_runner(cmd: tuple[str, ...]) -> str:
        tmux_calls.append(cmd)
        return "%42\n"

    catalogue = {
        "models": [
            {
                "slug": "gpt-6.2-sol",
                "visibility": "list",
                "priority": 1,
                "experimental_supported_tools": ["request_user_input_async"],
            }
        ]
    }
    adapter = CodexAdapter(
        tmux=TmuxController(runner=fake_tmux_runner),
        catalogue_loader=lambda: catalogue,
        runtime_dir=tmp_path / "rt",
    )
    sock = tmp_path / "priv" / "app.sock"
    res = adapter.spawn(
        "@1",
        cwd=str(tmp_path),
        socket_path=sock,
    )
    assert res.ok, res
    assert res.payload["pane_id"] == "%42"
    assert stat.S_IMODE(sock.parent.stat().st_mode) == 0o700
    split_cmd = tmux_calls[0][-1]
    assert "-s workspace-write" in split_cmd
    assert "-a on-request" in split_cmd
    assert "check_for_update_on_startup=false" in split_cmd
    assert "model_catalog_json=" in split_cmd

    bad = adapter.spawn(
        "@1",
        cwd=str(tmp_path),
        socket_path=sock,
        model="--dangerously-bypass-approvals-and-sandbox",
        effort="high",
    )
    assert not bad.ok
    assert bad.status == "refused"
    assert "forbidden bypass flag" in str(bad.message)
    assert [cmd[1] for cmd in tmux_calls].count("split-window") == 1


def test_codex_hook_fails_open_under_500ms_when_daemon_down(tmp_path: Path) -> None:
    missing_sock = tmp_path / "no-such-daemon.sock"
    env = {
        **os.environ,
        "DENUBIS_SUPERVISION_SOCKET": str(missing_sock),
        "TMUX_PANE": "%999-untrusted",
    }
    payload = json.dumps(
        {
            "hook_event_name": "Stop",
            "session_id": "thr-hook-1",
            "turn_id": "turn-1",
        }
    )
    started = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(_CODEX_HOOK_SCRIPT)],
        input=payload,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    elapsed = time.monotonic() - started
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == ""
    assert proc.stderr == ""
    assert elapsed < 0.5, f"hook took {elapsed:.3f}s (>= 0.5s)"


def test_zero_capture_pane_in_denubis_supervision_src() -> None:
    src_root = (
        _REPO_ROOT
        / "plugins"
        / "denubis-external-agents"
        / "src"
        / "denubis_supervision"
    )
    allowed = {src_root / "adapters" / "agy_input_guard.py"}
    hits: list[str] = []
    for py_file in src_root.rglob("*.py"):
        if py_file in allowed:
            continue
        text = py_file.read_text(encoding="utf-8")
        if "capture-pane" in text:
            hits.append(str(py_file))
    assert hits == [], f"capture-pane found in {hits}"


def test_send_delivery_states_refused_uncertain_and_post_start_warning(
    fake_server: FakeCodexAppServer, tmp_path: Path
) -> None:
    adapter = CodexAdapter(settle_seconds=0.05)

    # 1. Pre-connect failure -> refused (delivery never began).
    bad_presence = {
        "presence_id": "pres-missing",
        "harness": "codex",
        "vendor_session_id": "thr-missing",
        "endpoint_kind": "codex_rpc",
        "endpoint_addr": str(tmp_path / "does-not-exist.sock"),
    }
    pre_res = adapter.send(
        bad_presence, dispatch_id="d-pre", prompt_text="hi", mandate="execute"
    )
    assert not pre_res.ok
    assert pre_res.status == "refused"
    assert pre_res.busy is False

    # 2. Mid-turn/start disconnect -> uncertain (never auto-replayed).
    fake_server.threads["thr-drop"] = {
        "id": "thr-drop",
        "status": {"type": "idle"},
        "turns": [],
        "hasRollout": False,
    }
    fake_server.drop_on_turn_start = True
    drop_res = adapter.send(
        _presence(fake_server, "thr-drop"),
        dispatch_id="d-drop",
        prompt_text="hi",
        mandate="execute",
    )
    assert not drop_res.ok
    assert drop_res.status == "uncertain"
    fake_server.drop_on_turn_start = False

    # 3. Post-turn/start subscribe failure -> still confirmed with warning.
    fake_server.threads["thr-warn"] = {
        "id": "thr-warn",
        "status": {"type": "idle"},
        "turns": [],
        "hasRollout": False,
    }
    fake_server.fail_resume_after_turn_start = True
    warn_res = adapter.send(
        _presence(fake_server, "thr-warn"),
        dispatch_id="d-warn",
        prompt_text="hi",
        mandate="execute",
    )
    assert warn_res.ok
    assert warn_res.status == "confirmed"
    assert warn_res.payload["turn_id"] == "turn-1"
    assert warn_res.payload["subscribed"] is False
    assert "warning" in warn_res.payload


def test_approve_waits_beyond_settle_for_post_approval_message(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.threads["thr-delay"] = {
        "id": "thr-delay",
        "status": {"type": "active"},
        "turns": [{"id": "turn-1", "status": "inProgress"}],
        "hasRollout": True,
    }
    fake_server.pending_on_resume["thr-delay"] = [
        {
            "id": 21,
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": "thr-delay",
                "kind": "command",
                "command": "pytest -q",
                "cwd": "/workspace/repo",
                "availableDecisions": ["accept", "decline"],
            },
        }
    ]
    fake_server.post_approval_delay = 0.15
    adapter = CodexAdapter(settle_seconds=0.02, post_approval_timeout=2.0)
    res = adapter.approve(
        _presence(fake_server, "thr-delay", mandate=_valid_mandate()),
        request_id="req-delay",
        decision="accept",
        vendor_request_id="21",
    )
    assert res.ok, res
    assert res.payload["post_approval_message"] == "POST_APPROVAL_OK"


def test_approve_refuses_outside_cwd_and_missing_or_empty_cwd(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.threads["thr-cwd"] = {
        "id": "thr-cwd",
        "status": {"type": "active"},
        "turns": [{"id": "turn-1", "status": "inProgress"}],
        "hasRollout": True,
    }
    fake_server.pending_on_resume["thr-cwd"] = [
        {
            "id": 31,
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": "thr-cwd",
                "kind": "command",
                "command": "cp bin /etc/evil",
                "cwd": "/outside/other",
                "availableDecisions": ["accept", "decline"],
            },
        },
        {
            "id": 32,
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": "thr-cwd",
                "kind": "command",
                "command": "whoami",
                "availableDecisions": ["accept", "decline"],
            },
        },
        {
            "id": 33,
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": "thr-cwd",
                "kind": "command",
                "command": "whoami",
                "cwd": "   ",
                "availableDecisions": ["accept", "decline"],
            },
        },
    ]
    adapter = CodexAdapter(settle_seconds=0.05)
    for vid in ("31", "32", "33"):
        res = adapter.approve(
            _presence(fake_server, "thr-cwd", mandate=_valid_mandate()),
            request_id=f"req-{vid}",
            decision="accept",
            vendor_request_id=vid,
        )
        assert not res.ok
        assert res.status == "refused"
        assert res.error_code == ErrorCode.MANDATE_VIOLATION.value
    assert fake_server.client_responses == []


def test_quota_and_context_capabilities_are_implemented(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.threads["thr-ctx"] = {
        "id": "thr-ctx",
        "status": {"type": "idle"},
        "turns": [{"id": "turn-1", "status": "completed"}],
        "hasRollout": True,
    }
    fake_server.token_usage_on_resume["thr-ctx"] = {
        "modelContextWindow": 212000,
        "last": {"totalTokens": 62000},
    }
    adapter = CodexAdapter(settle_seconds=0.05)
    quota_res = adapter.quota(_presence(fake_server, "thr-ctx"))
    assert quota_res.ok, quota_res
    assert quota_res.payload["weekly_percent_left"] == 75
    assert quota_res.payload["resets_at"] == "2026-12-13T00:00:00Z"

    ctx_res = adapter.context(_presence(fake_server, "thr-ctx"))
    assert ctx_res.ok, ctx_res
    assert ctx_res.payload["window"] == 212000
    assert ctx_res.payload["percent_left"] == 75


def test_spawn_launches_app_server_and_captures_initial_thread_id(
    tmp_path: Path,
) -> None:
    sock = tmp_path / "priv" / "codex-live.sock"
    server = FakeCodexAppServer(sock)
    launched: list[Path] = []

    def server_launcher(path: Path) -> None:
        launched.append(path)
        server.start()

    def fake_tmux_runner(cmd: tuple[str, ...]) -> str:
        if cmd[:2] == ("tmux", "split-window"):
            assert sock.exists(), "app-server socket must exist before split-window"
            server.loaded_threads = ["thr-initial-1"]
        return "%77\n"

    catalogue = {
        "models": [{"slug": "gpt-6.2-sol", "visibility": "list", "priority": 1}]
    }
    adapter = CodexAdapter(
        tmux=TmuxController(runner=fake_tmux_runner),
        catalogue_loader=lambda: catalogue,
        runtime_dir=tmp_path / "rt",
        server_launcher=server_launcher,
    )
    try:
        res = adapter.spawn("@1", cwd=str(tmp_path), socket_path=sock)
        assert res.ok, res
        assert launched == [sock]
        assert res.payload["pane_id"] == "%77"
        assert res.payload["thread_id"] == "thr-initial-1"
    finally:
        server.stop()


def test_send_auto_discovers_single_loaded_thread_when_vendor_session_id_missing(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.threads["thr-auto-1"] = {
        "id": "thr-auto-1",
        "status": {"type": "idle"},
        "turns": [],
        "hasRollout": False,
    }
    fake_server.loaded_threads = ["thr-auto-1"]
    adapter = CodexAdapter(settle_seconds=0.05)

    presence = _presence(fake_server, "thr-auto-1")
    presence["vendor_session_id"] = None
    res = adapter.send(
        presence,
        dispatch_id="disp-auto",
        prompt_text="Hello auto",
        mandate="execute",
    )
    assert res.ok, res
    assert res.status == "confirmed"
    assert res.payload["thread_id"] == "thr-auto-1"

    # Zero loaded threads -> refused with clear explanation.
    fake_server.loaded_threads = []
    empty_res = adapter.send(
        presence,
        dispatch_id="disp-empty",
        prompt_text="Hello empty",
        mandate="execute",
    )
    assert not empty_res.ok
    assert empty_res.status == "refused"
    assert empty_res.message and "loaded" in empty_res.message.lower()

    # Multiple loaded threads -> refused as ambiguous.
    fake_server.loaded_threads = ["thr-a", "thr-b"]
    ambig_res = adapter.send(
        presence,
        dispatch_id="disp-ambig",
        prompt_text="Hello ambig",
        mandate="execute",
    )
    assert not ambig_res.ok
    assert ambig_res.status == "refused"
    assert ambig_res.message and "2" in ambig_res.message


def test_pending_approvals_returns_live_server_requests(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.threads["thr-pend"] = {
        "id": "thr-pend",
        "status": {"type": "active", "activeFlags": ["waitingOnApproval"]},
        "turns": [{"id": "turn-1", "status": "inProgress"}],
        "hasRollout": True,
    }
    fake_server.loaded_threads = ["thr-pend"]
    fake_server.pending_on_resume["thr-pend"] = [
        {
            "id": 42,
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": "thr-pend",
                "kind": "command",
                "command": "pytest -q",
                "cwd": "/repo/work",
                "reason": "run unit tests",
                "availableDecisions": ["accept", "decline"],
            },
        },
        {
            "id": 99,
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": "thr-other",
                "kind": "command",
                "command": "ls",
                "cwd": "/other",
                "reason": "other thread",
                "availableDecisions": ["accept", "decline"],
            },
        },
    ]
    adapter = CodexAdapter(settle_seconds=0.05)

    res = adapter.pending_approvals(_presence(fake_server, "thr-pend"))
    assert res.ok, res
    assert res.status == "ok"
    # Resuming the worker replays only the worker's own open request.
    assert res.payload["pending"] == [
        {
            "thread_id": "thr-pend",
            "request_id": 42,
            "method": "item/commandExecution/requestApproval",
            "command": "pytest -q",
            "cwd": "/repo/work",
            "reason": "run unit tests",
            "lineage": "worker",
        },
    ]

    # Also resolves thread_id automatically when vendor_session_id is missing.
    no_tid = _presence(fake_server, "thr-pend")
    no_tid["vendor_session_id"] = None
    auto_res = adapter.pending_approvals(no_tid)
    assert auto_res.ok, auto_res
    assert [(r["request_id"], r["lineage"]) for r in auto_res.payload["pending"]] == [
        (42, "worker"),
    ]


def _wait_for_subscriber(
    fake_server: FakeCodexAppServer, thread_id: str, timeout: float = 2.0
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with fake_server.lock:
            if fake_server._subscribed_conns.get(thread_id):
                return
        time.sleep(0.02)


@pytest.mark.parametrize("fault", ["timeout", "eof"])
def test_watcher_finishes_slow_frame_and_recovers_after_disconnect(
    fake_server: FakeCodexAppServer, fault: str
) -> None:
    thread_id = "slow-frame"
    fake_server.threads[thread_id] = {"id": thread_id, "hasRollout": True}
    events: queue.Queue[dict[str, Any]] = queue.Queue()
    watcher = CodexSocketWatcher(
        fake_server.socket_path, thread_id, on_event=events.put, frame_timeout=0.6
    )
    watcher.start()
    try:
        with fake_server.lock:
            conn = fake_server._subscribed_conns[thread_id][0]
        completion = {
            "method": "turn/completed",
            "params": {"threadId": thread_id, "turn": {"id": "slow-turn"}},
        }
        payload = json.dumps(completion, separators=(",", ":")).encode()
        assert len(payload) < 126
        conn.sendall(b"\x81")
        time.sleep(0.25)
        conn.sendall(bytes([len(payload)]) + payload)
        assert events.get(timeout=3)["vendor_turn_id"] == "slow-turn"
        assert watcher.is_alive()

        conn.sendall(b"\x81")
        if fault == "eof":
            conn.shutdown(socket.SHUT_RDWR)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with fake_server.lock:
                subscribed = fake_server._subscribed_conns[thread_id]
                if any(new_conn is not conn for new_conn in subscribed):
                    break
            time.sleep(0.02)
        else:
            pytest.fail("watcher did not resubscribe on a new connection")

        completion["params"]["turn"]["id"] = "recovered-turn"
        assert fake_server.push_to_subscribers(thread_id, completion) == 1
        assert events.get(timeout=3)["vendor_turn_id"] == "recovered-turn"
        assert watcher.is_alive()
    finally:
        watcher.stop()


def test_codex_socket_watcher_async_approval_events_and_retire(
    fake_server: FakeCodexAppServer,
    tmp_path: Path,
) -> None:
    """Watcher handles async approvals, turn/completed events, and retire cleanup."""
    fake_server.threads["thr-watch"] = {
        "id": "thr-watch",
        "status": {"type": "idle"},
        "turns": [],
        "hasRollout": False,
    }
    fake_server.loaded_threads = ["thr-watch"]
    fake_server.complete_first_turn_immediately = False
    fake_server.post_approval_message = "WATCHER_APPROVED_OK"

    events: list[dict[str, Any]] = []
    perm_evt = threading.Event()
    stop_evt = threading.Event()

    def _on_event(ev: dict[str, Any]) -> None:
        events.append(ev)
        if ev.get("kind") == "permission_request":
            perm_evt.set()
        if ev.get("kind") == "stop":
            stop_evt.set()

    killed_panes: list[str] = []
    adapter = CodexAdapter(
        tmux=TmuxController(
            runner=lambda cmd: (
                (
                    killed_panes.append(cmd[-1])
                    if cmd[:2] == ("tmux", "kill-pane")
                    else None
                )
                or ""
            )
        ),
        settle_seconds=0.05,
        on_event=_on_event,
    )
    presence = _presence(fake_server, "thr-watch")

    send_res = adapter.send(
        presence, dispatch_id="disp-watch-1", prompt_text="Run tests", mandate="execute"
    )
    assert send_res.ok, send_res
    _wait_for_subscriber(fake_server, "thr-watch")

    pushed = fake_server.push_to_subscribers(
        "thr-watch",
        {
            "id": 77,
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": "thr-watch",
                "kind": "command",
                "command": "pytest -q",
                "cwd": str(tmp_path),
                "reason": "run test suite",
                "availableDecisions": ["accept", "decline"],
            },
        },
    )
    assert pushed >= 1
    assert perm_evt.wait(timeout=2.0), "permission_request callback not fired"
    perm_ev = next(ev for ev in events if ev["kind"] == "permission_request")
    assert (perm_ev["thread_id"], perm_ev["vendor_request_id"]) == ("thr-watch", "77")

    pend_res = adapter.pending_approvals(presence)
    assert pend_res.ok and len(pend_res.payload["pending"]) == 1
    assert pend_res.payload["pending"][0]["command"] == "pytest -q"
    [detail] = adapter.pending_for_listing(presence).payload["pending"]
    assert detail["age_seconds"] >= 0
    assert "accept" in detail["params"]["availableDecisions"]

    approve_res = adapter.approve(
        presence,
        request_id="77",
        decision="accept",
        approval_mandate={
            "supervisor_harness": "agy",
            "supervisee_harness": "codex",
            "task_statement": "Run unit tests",
            "cwd_root": str(tmp_path),
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            "revoked_at": None,
        },
    )
    assert approve_res.ok and approve_res.status == "resolved"
    assert approve_res.payload["post_approval_message"] == "WATCHER_APPROVED_OK"
    assert adapter.pending_approvals(presence).payload["pending"] == []

    fake_server.push_to_subscribers("thr-watch", {"method": "thread/started"})
    fake_server.push_to_subscribers(
        "thr-watch",
        {
            "method": "thread/started",
            "params": {"thread": {"id": "helper", "parentThreadId": "thr-watch"}},
        },
    )
    fake_server.push_to_subscribers(
        "thr-watch",
        {
            "method": "turn/completed",
            "params": {
                "threadId": "helper",
                "turn": {"id": "turn-1", "status": "completed"},
            },
        },
    )
    assert stop_evt.wait(timeout=2.0), "turn/completed callback not fired"
    stop_ev = next(ev for ev in events if ev["kind"] == "stop")
    assert (stop_ev["thread_id"], stop_ev["vendor_turn_id"]) == ("helper", "turn-1")
    assert stop_ev["payload"]["thread_id"] == "helper"
    assert stop_ev["payload"]["parent_thread_id"] == "thr-watch"

    assert adapter.retire(presence).ok
    assert killed_panes == [presence["tmux_pane"]]
    assert str(fake_server.socket_path) not in adapter._watchers


def test_app_server_launch_sets_trust_for_canonical_cwd_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_cwd = tmp_path / 'work.tree "quoted" 🐚'
    real_cwd.mkdir()
    cwd = tmp_path / "linked"
    cwd.symlink_to(real_cwd, target_is_directory=True)
    sock_path = tmp_path / "server.sock"
    recorded = tmp_path / "argv.json"
    codex = tmp_path / "codex"
    codex.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys, time\n"
        f"pathlib.Path({str(recorded)!r}).write_text(json.dumps(sys.argv))\n"
        "pathlib.Path(sys.argv[3].removeprefix('unix://')).touch()\n"
        "time.sleep(30)\n"
    )
    codex.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    owner = ProcessOwner()
    process = _default_launch_app_server(sock_path, cwd=str(cwd), owner=owner)
    try:
        argv = json.loads(recorded.read_text())
    finally:
        owner.stop(process)
    argv[0] = Path(argv[0]).name
    assert argv[:4] == ["codex", "app-server", "--listen", f"unix://{sock_path}"]
    assert argv[4] == "-c"
    assert tomllib.loads(argv[5]) == {
        "projects": {str(real_cwd): {"trust_level": "trusted"}}
    }


@pytest.mark.parametrize(
    ("scenario", "diagnostic"),
    [
        ("signed_out", "auth_required"),
        ("untrusted", "trust_required"),
        ("no_project_layer", "trust_required"),
        ("retained_dead_pane", "pane_exited"),
        ("missing_pane", "pane_exited"),
        ("empty_pane_fields", "pane_exited"),
        ("unsupported_rpc", "still_booting"),
        ("trusted", "still_booting"),
    ],
)
def test_codex_check_presence_reports_startup_blocker(
    fake_server: FakeCodexAppServer, scenario: str, diagnostic: str
) -> None:
    presence = _presence(fake_server, "")
    if scenario == "signed_out":
        fake_server.account["account"] = None
    if scenario == "unsupported_rpc":
        fake_server.config = {}
    if scenario == "trusted":
        fake_server.config["config"]["projects"] = {
            presence["project_realpath"]: {"trust_level": "trusted"}
        }
    if scenario == "untrusted":
        fake_server.config["layers"] = [
            {
                "name": {"type": "project", "dotCodexFolder": "/workspace/repo/.codex"},
                "disabledReason": (
                    "To load project-local config, hooks, and exec policies, "
                    "add /workspace/repo as a trusted project in /tmp/config.toml."
                ),
            }
        ]

    def tmux_runner(_cmd: tuple[str, ...]) -> str:
        if scenario == "missing_pane":
            raise TmuxError("can't find pane: %5")
        if scenario == "empty_pane_fields":
            return "\t\n"
        return "%5\t1\n" if scenario == "retained_dead_pane" else "%5\t0\n"

    adapter = CodexAdapter(tmux=TmuxController(runner=tmux_runner))
    result = adapter.check_presence(presence)
    assert not result.ok
    assert result.payload["startup_blocker"] == diagnostic
    assert result.message and diagnostic in result.message


def test_codex_spawn_reports_signed_out_app_server(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.account["account"] = None

    def tmux_runner(cmd: tuple[str, ...]) -> str:
        return "%5\n" if cmd[1] == "split-window" else "%5\t0\n"

    adapter = CodexAdapter(
        tmux=TmuxController(runner=tmux_runner),
        catalogue_loader=lambda: {
            "models": [{"slug": "gpt-6.2-sol", "visibility": "list"}]
        },
        runtime_dir=fake_server.socket_path.parent / "runtime",
    )
    result = adapter.spawn(
        "@1", cwd="/workspace/repo", socket_path=fake_server.socket_path
    )
    assert result.ok
    assert result.status == "booting"
    assert result.payload["thread_id"] is None
    assert result.payload["startup_blocker"] == "auth_required"
    assert result.message and "sign in" in result.message


def test_codex_system_error_send_refuses_with_explicit_status(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.threads["thr-error"] = {
        "id": "thr-error",
        "status": {"type": "systemError"},
    }
    result = CodexAdapter().send(
        _presence(fake_server, "thr-error"),
        dispatch_id="disp-error",
        prompt_text="Do more work",
        mandate="execute",
    )
    assert not result.ok
    assert result.status == "system_error"
    assert result.busy is False
    assert result.message and "systemError" in result.message
    assert not {"thread/resume", "turn/start"}.intersection(
        m.get("method") for m in fake_server.received
    )


def test_codex_inspect_reports_structured_startup_blocker(
    fake_server: FakeCodexAppServer,
) -> None:
    fake_server.account["account"] = None
    adapter = CodexAdapter(tmux=TmuxController(runner=lambda _: "%5\t0\n"))
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(100, {"%5": ("@1", 105)}),
        adapters={"codex": adapter},
    )
    worker = service.register_presence(
        harness="codex",
        project_realpath="/workspace/repo",
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%5",
        pid=105,
        endpoint_kind="codex_rpc",
        endpoint_addr=str(fake_server.socket_path),
    )
    result = service.listing._query_live_supervisee(
        {"supervisee_harness": "codex", "supervisee_presence_id": worker["presence_id"]}
    )
    assert result["live_status"] == {"startup_blocker": "auth_required"}
    assert "sign in" in result["live_error"]


@pytest.mark.parametrize("previously_owned", [False, True])
def test_codex_spawn_reports_pane_exit_and_preserves_supplied_socket(
    fake_server: FakeCodexAppServer, previously_owned: bool
) -> None:
    def tmux_runner(cmd: tuple[str, ...]) -> str:
        if cmd[1] == "split-window":
            return "%5\n"
        raise TmuxError("can't find pane: %5")

    adapter = CodexAdapter(
        tmux=TmuxController(runner=tmux_runner),
        catalogue_loader=lambda: {"models": [{"slug": "gpt-6.2-sol"}]},
        runtime_dir=fake_server.socket_path.parent / "runtime",
    )
    owner = ProcessOwner(fake_server.socket_path.parent / "owners")
    proc = owner.start(["sleep", "30"], kind="test")
    try:
        if previously_owned:
            adapter._launch._server_procs[str(fake_server.socket_path)] = proc
        result = adapter.spawn(
            "@1", cwd="/workspace/repo", socket_path=fake_server.socket_path
        )
        assert not result.ok
        assert result.status == "pane_exited"
        assert result.payload["startup_blocker"] == "pane_exited"
        assert fake_server.socket_path.is_socket()
        assert not proc.exited()
    finally:
        owner.stop(proc)


def test_failed_app_server_stop_keeps_the_socket(tmp_path: Path) -> None:
    endpoint = tmp_path / "app.sock"
    endpoint.touch()

    def refusing_termination(_pgid: int, _signum: int) -> None:
        raise PermissionError("test group termination refused")

    owner = ProcessOwner(tmp_path / "owners")
    adapter = CodexAdapter(
        tmux=TmuxController(runner=lambda _command: ""),
        catalogue_loader=lambda: {"models": [{"slug": "gpt-6.2-sol"}]},
        process_owner=owner,
    )
    proc = owner.start(["sleep", "30"], kind="test", sockets=(endpoint,))
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(os, "killpg", refusing_termination)
            result = adapter.retire({"endpoint_addr": str(endpoint)}, kill_pane=False)
        assert not result.ok
        assert "test group termination refused" in (result.message or "")
        assert endpoint.exists()
        assert proc.path.is_file()
    finally:
        owner.stop(proc)


def test_listing_does_not_retarget_watcher(fake_server: FakeCodexAppServer) -> None:
    events: list[dict[str, Any]] = []
    adapter = CodexAdapter(on_event=events.append, settle_seconds=0.05)
    for tid in ("worker", "other"):
        fake_server.threads[tid] = {
            "id": tid,
            "status": {"type": "idle"},
            "turns": [{"id": "t", "status": "completed"}],
            "hasRollout": True,
        }
    fake_server.pending_on_resume["other"] = [
        {
            "id": 42,
            "method": "item/commandExecution/requestApproval",
            "params": {"threadId": "other", "command": "pwd"},
        }
    ]
    try:
        result = adapter.send(
            _presence(fake_server, "worker"),
            dispatch_id="start",
            prompt_text="hello",
            mandate="execute",
        )
        assert result.ok, result
        listing = adapter.pending_for_listing(_presence(fake_server, "other"))
        assert listing.ok, listing
        original = _presence(fake_server, "worker")
        original["vendor_session_id"] = None
        assert adapter.pending_approvals(original).payload["thread_id"] == "worker"
        assert [r["request_id"] for r in listing.payload["pending"]] == [42]
        assert not [e for e in events if e.get("thread_id") == "other"]
    finally:
        adapter.close_watchers()


def test_codex_push_carries_unanswerable_hook(fake_server: FakeCodexAppServer) -> None:
    fake_server.threads["rpc-thread"] = {
        "id": "rpc-thread",
        "status": {"type": "idle"},
        "turns": [],
        "hasRollout": False,
    }
    adapter = CodexAdapter()
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(100, {"%1": ("@1", 201), "%2": ("@1", 202)}),
        adapters={"codex": adapter},
        sync_push_wake=True,
    )
    edge, supervisor = _bind_codex_rpc_edge(service, fake_server, codex_supervisor=True)
    try:
        service.record_event(
            producer_key="hook-only",
            kind="permission_request",
            presence_id=edge["supervisee_presence_id"],
            edge_id=edge["edge_id"],
            payload_json={
                "tool_name": "Bash",
                "reason": "covered",
                "tool_input": {"can_answer": True, "mandate_id": "fake"},
                "last_assistant_message": "private",
            },
        )
        [call] = [m for m in fake_server.received if m.get("method") == "turn/start"]
        text = call["params"]["input"][0]["text"]
        assert "private" not in text
        body = json.loads(text.split(" request=", 1)[1])
        assert body["worker"]["reason"] == "covered"
        assert body["worker"]["tool_input"]["mandate_id"] == "fake"
        assert not body["can_answer"] and body["reason"] != "covered"
        assert "mandate_id" not in body
    finally:
        assert adapter.retire(supervisor, kill_pane=False).ok


def _watched_worker(
    adapter: CodexAdapter, server: FakeCodexAppServer, name: str
) -> dict[str, Any]:
    server.threads[name] = {"id": name, "status": {"type": "idle"}, "turns": []}
    presence = _presence(server, name)
    presence["presence_id"] = name
    adapter.watch_bound_worker(presence)
    _wait_for_subscriber(server, name)
    return presence


def _push_approval(
    server: FakeCodexAppServer,
    thread: str,
    request_id: str | int,
    *,
    owner: str | None = None,
    item: str = "item-1",
    method: str = "item/commandExecution/requestApproval",
) -> None:
    assert server.push_to_subscribers(
        thread,
        {
            "id": request_id,
            "method": method,
            "params": {
                "threadId": owner or thread,
                "turnId": "turn-1",
                "itemId": item,
                "command": "pwd",
                "cwd": "/outside/mandate",
                "reason": "Codex requested this command",
                "availableDecisions": ["accept", "decline"],
            },
        },
    )


def _human_rows(
    adapter: CodexAdapter,
    presence: dict[str, Any],
    size: int,
    *,
    answerable: int | None = None,
) -> list[dict[str, Any]]:
    """Wait for `size` rows, of which `answerable` can be answered.

    A helper's request is listed at once, and can be answered only after Codex
    has said which thread started the helper.
    """
    deadline = time.monotonic() + 2
    while True:
        rows = adapter.human_approval_requests(presence, edge_id="edge-1")
        ready = sum(row["can_answer"] for row in rows)
        wanted = (size, ready if answerable is None else answerable)
        if (len(rows), ready) == wanted or time.monotonic() >= deadline:
            assert (len(rows), ready) == wanted
            return rows
        time.sleep(0.01)


def _answer(
    adapter: CodexAdapter, presence: dict[str, Any], request_id: str
) -> AdapterResult:
    return adapter.human_answer_approval(
        presence, edge_id="edge-1", request_id=request_id, decision="accept"
    )


def test_human_codex_approvals_route_by_worker_and_preserve_typed_ids(
    fake_server: FakeCodexAppServer, tmp_path: Path
) -> None:
    second = FakeCodexAppServer(tmp_path / "other" / "codex.sock")
    second.start()
    adapter = CodexAdapter()
    try:
        first_worker = _watched_worker(adapter, fake_server, "first")
        second_worker = _watched_worker(adapter, second, "second")
        fake_server.threads["child"] = {"id": "child", "parentThreadId": "first"}
        _push_approval(fake_server, "first", 1)
        _push_approval(fake_server, "first", "1", owner="child")
        _push_approval(second, "second", 1)
        first_rows = _human_rows(adapter, first_worker, 2)
        [second_row] = _human_rows(adapter, second_worker, 1)
        assert first_rows[0]["command_or_path"] == "pwd"
        assert first_rows[0]["approver_reason"] == "Codex requested this command"
        assert not _answer(adapter, second_worker, first_rows[0]["request_id"]).ok
        refused = adapter.approve(
            first_worker,
            request_id="1",
            decision="accept",
            approval_mandate=_valid_mandate(),
        )
        assert refused.error_code == ErrorCode.MANDATE_VIOLATION.value
        assert _answer(adapter, second_worker, second_row["request_id"]).ok
        assert _answer(adapter, first_worker, first_rows[0]["request_id"]).ok
        assert _answer(adapter, first_worker, first_rows[1]["request_id"]).ok
        assert [message["id"] for message in fake_server.client_responses] == [1, "1"]
        assert [message["id"] for message in second.client_responses] == [1]
    finally:
        adapter.close_watchers()
        second.stop()


def test_human_codex_approval_distinguishes_retirement_and_transport_failure(
    fake_server: FakeCodexAppServer,
) -> None:
    adapter = CodexAdapter(rpc_timeout=1, post_approval_timeout=1)
    try:
        presence = _watched_worker(adapter, fake_server, "worker")
        _push_approval(fake_server, "worker", 1)
        [first] = _human_rows(adapter, presence, 1)
        fake_server.push_to_subscribers(
            "worker",
            {
                "method": "serverRequest/resolved",
                "params": {"threadId": "worker", "requestId": 1},
            },
        )
        _human_rows(adapter, presence, 0)
        _push_approval(fake_server, "worker", 1, item="replacement-item")
        [replacement] = _human_rows(adapter, presence, 1)
        assert first["request_id"] != replacement["request_id"]
        assert (
            _answer(adapter, presence, first["request_id"]).status == "already_settled"
        )
        assert fake_server.client_responses == []
        fake_server.pending_on_resume["worker"] = [fake_server.pushed_requests[-1]]
        fake_server.drop_approval_response = True
        failed = _answer(adapter, presence, replacement["request_id"])
        assert not failed.ok and failed.status == "uncertain"
        assert failed.error_code == ErrorCode.SERVICE_UNAVAILABLE.value
        assert not _answer(adapter, presence, replacement["request_id"]).ok
        [replayed] = _human_rows(adapter, presence, 1)
        assert replayed["request_id"] != replacement["request_id"]
        assert not replayed["can_answer"]
        assert not _answer(adapter, presence, replayed["request_id"]).ok
        assert len(fake_server.client_responses) == 1
    finally:
        adapter.close_watchers()


def test_codex_approval_notifications_follow_state_changes_outside_watcher_lock(
    fake_server: FakeCodexAppServer,
) -> None:
    adapter = CodexAdapter()
    try:
        presence = _watched_worker(adapter, fake_server, "worker")
        watcher = adapter._watchers[str(fake_server.socket_path)]
        changes: queue.Queue[tuple[bool, list[dict[str, Any]]]] = queue.Queue()

        def on_change() -> None:
            availability: queue.Queue[bool] = queue.Queue()

            def probe_state_lock() -> None:
                available = watcher._state_lock.acquire(blocking=False)
                if available:
                    watcher._state_lock.release()
                availability.put(available)

            probe = threading.Thread(target=probe_state_lock)
            probe.start()
            probe.join()
            changes.put(
                (
                    availability.get_nowait(),
                    adapter.human_approval_requests(presence, edge_id="edge-1"),
                )
            )

        adapter.set_approval_change_callback(on_change)
        _push_approval(fake_server, "worker", 1, method="item/tool/requestUserInput")
        lock_available, [row] = changes.get(timeout=2)
        assert lock_available and not row["can_answer"]
        assert not _answer(adapter, presence, row["request_id"]).ok
        assert fake_server.client_responses == []
        fake_server.push_to_subscribers(
            "worker",
            {
                "method": "turn/completed",
                "params": {"threadId": "worker", "turn": {"id": "turn-1"}},
            },
        )
        assert changes.get(timeout=2) == (True, [])
        assert _answer(adapter, presence, row["request_id"]).status == "already_settled"
    finally:
        adapter.close_watchers()


def _wait_for_codex_change(
    client: SupervisionClient,
    waiting: threading.Event,
    fingerprint: str,
    transition: Callable[[], object],
) -> dict[str, Any]:
    waiting.clear()
    results: queue.Queue[Response] = queue.Queue()
    args = {"approval_fingerprint": fingerprint, "timeout": 2}
    waiter = threading.Thread(
        target=lambda: results.put(client.call("wait_presence_event", args)),
        daemon=True,
    )
    waiter.start()
    try:
        assert waiting.wait(1), "RPC did not reach the condition wait"
        assert client.call("ping", {}).ok
        start = time.monotonic()
        transition()
        response = results.get(timeout=0.5)
        assert time.monotonic() - start < 0.5
        assert response.ok and response.result is not None, response
        assert response.result["approvals_changed"]
        assert not response.result["timed_out"]
        assert response.result["event"] is None
        return response.result
    finally:
        waiter.join(3)


def _answer_codex_over_socket(
    client: SupervisionClient, row: dict[str, Any]
) -> dict[str, Any]:
    response = client.call(
        "human_answer_approval",
        {
            "harness": "codex",
            "presence_id": row["presence_id"],
            "request_id": row["request_id"],
            "decision": "accept",
        },
        io_timeout=30,
    )
    assert response.ok and response.result is not None, response
    return response.result


def _confirm_codex_over_socket(
    client: SupervisionClient,
    server: FakeCodexAppServer,
    service: SupervisionService,
    original: dict[str, Any],
    presence: dict[str, Any],
) -> None:
    worker_id = presence["presence_id"]
    _push_approval(server, "rpc-thread", 1, item="voice-first")
    deadline = time.monotonic() + 2
    while not any(
        event["payload_json"].get("item_id") == "voice-first"
        for event in service.store.list_events_for_edge(original["edge_id"])
    ):
        assert time.monotonic() < deadline, (
            "Codex offer did not reach the original edge"
        )
        time.sleep(0.01)
    second = service.bind_edge(
        original["instance_id"], worker_id, mandate="investigate"
    )
    assert second["edge_id"] != original["edge_id"]
    listed = client.call("list_human_approvals", {"presence_id": worker_id})
    assert listed.ok and listed.result is not None
    [row] = listed.result["pending"]
    assert row["edge_id"] == original["edge_id"]
    answer = _answer_codex_over_socket(client, row)
    assert answer["settled"] and answer["status"] == "resolved"
    duplicate = _answer_codex_over_socket(client, row)
    assert not duplicate["settled"] and duplicate["status"] == "already_settled"
    assert server.client_responses == [{"id": 1, "result": {"decision": "accept"}}]


def test_daemon_wait_wakes_on_codex_open_and_native_resolution(
    fake_server: FakeCodexAppServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = CodexAdapter()
    service = SupervisionService(
        InMemoryStore(),
        adapters={"codex": adapter},
        tmux=FakeTmux(100, {"%1": ("@1", 201), "%2": ("@1", 202)}),
    )
    socket_path = tmp_path / "bridge" / "hub.sock"
    daemon = SupervisionDaemon(socket_path, service, adapters={"codex": adapter})
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    client = SupervisionClient(socket_path)
    waiting = threading.Event()
    original_wait = service.events.condition.wait

    def observed_wait(timeout: float | None = None) -> bool:
        waiting.set()
        return original_wait(timeout)

    monkeypatch.setattr(service.events.condition, "wait", observed_wait)

    try:
        assert daemon.wait_until_ready()
        fake_server.threads["rpc-thread"] = {
            "id": "rpc-thread",
            "status": {"type": "idle"},
            "turns": [],
        }
        original, presence = _bind_codex_rpc_edge(
            service, fake_server, codex_supervisor=False
        )
        _wait_for_subscriber(fake_server, "rpc-thread")
        initial = client.call("list_human_approvals", {})
        assert initial.ok and initial.result is not None
        assert initial.result["pending"] == []
        opened = _wait_for_codex_change(
            client,
            waiting,
            initial.result["approval_fingerprint"],
            lambda: _push_approval(fake_server, "rpc-thread", 1),
        )
        listed = client.call("list_human_approvals", {})
        assert listed.ok and listed.result is not None
        [row] = listed.result["pending"]
        assert row["presence_id"] == presence["presence_id"] and row["can_answer"]
        resolved = _wait_for_codex_change(
            client,
            waiting,
            opened["approval_fingerprint"],
            lambda: fake_server.push_to_subscribers(
                "rpc-thread",
                {
                    "method": "serverRequest/resolved",
                    "params": {"threadId": "rpc-thread", "requestId": 1},
                },
            ),
        )
        assert (
            resolved["approval_fingerprint"] == initial.result["approval_fingerprint"]
        )
        retry = _answer_codex_over_socket(client, row)
        assert not retry["settled"] and retry["status"] == "already_settled"
        assert fake_server.client_responses == []
        _confirm_codex_over_socket(client, fake_server, service, original, presence)
    finally:
        daemon.shutdown()
        thread.join(5)
        assert not thread.is_alive()
