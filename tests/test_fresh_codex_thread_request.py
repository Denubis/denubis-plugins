"""A bound Codex thread can start its first turn from its own pane."""

import time
from threading import Event

import pytest
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux
from test_supervision_codex_adapter import (
    FakeCodexAppServer,
    _bind_codex_rpc_edge,
    _ws_server_send_json,
)


def _capture_reader(server, case, monkeypatch):
    reader = []
    resume = server._rpc_thread_resume
    attempted = Event()

    def capture(conn, req_id, params):
        if not reader:
            reader.append(conn)
            if case == "other_error":
                _ws_server_send_json(
                    conn,
                    {
                        "id": req_id,
                        "error": {"code": -32000, "message": "temporarily unavailable"},
                    },
                )
                attempted.set()
                return
        resume(conn, req_id, params)
        attempted.set()

    monkeypatch.setattr(server, "_rpc_thread_resume", capture)

    def status(thread):
        _ws_server_send_json(
            reader[0],
            {
                "method": "thread/status/changed",
                "params": {"threadId": thread, "status": {"type": "active"}},
            },
        )

    return attempted, status


def _connected_reader(adapter, server, worker, attempted):
    assert attempted.wait(2)
    watcher = adapter._watchers[str(server.socket_path)]
    deadline = time.monotonic() + 2
    while not watcher.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert watcher.is_alive() and not adapter.has_live_subscription(worker)
    return watcher


@pytest.mark.parametrize("case", ["missed", "status", "other_error", "retire", "send"])
def test_first_turn_request_on_a_fresh_bound_thread_reaches_the_daemon(
    tmp_path, case, monkeypatch
):
    server = FakeCodexAppServer(tmp_path / "app-server" / "codex.sock")
    attempted, status = _capture_reader(server, case, monkeypatch)
    server.start()
    server.threads["rpc-thread"] = {
        "id": "rpc-thread",
        "status": {"type": "idle"},
        "turns": [],
        "hasRollout": False,
    }
    adapter = CodexAdapter(settle_seconds=0.02)
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(100, {"%1": ("@1", 201), "%2": ("@1", 202)}),
        adapters={"codex": adapter},
        sync_push_wake=True,
    )
    edge, worker = _bind_codex_rpc_edge(service, server, codex_supervisor=False)

    def rows():
        return service.store.list_events_for_edge(edge["edge_id"])

    try:
        watcher = _connected_reader(adapter, server, worker, attempted)
        assert not rows()
        if case == "retire":
            assert service.retire_edge(edge["edge_id"], kill_pane=False)["ok"]
            assert not watcher.is_alive()
            assert not adapter.has_live_subscription(worker)
            assert not rows()
            return
        request = {
            "id": 7,
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": "rpc-thread",
                "turnId": "turn-1",
                "itemId": "item-1",
                "command": "printf %s marker-0.txt > marker-0.txt",
                "cwd": "/workspace/repo",
                "availableDecisions": ["accept", "decline"],
            },
        }
        server.pending_on_resume["rpc-thread"] = [request]
        started = time.monotonic()
        if case == "send":
            start = server._rpc_turn_start

            def start_and_notify(*args):
                start(*args)
                status("rpc-thread")

            monkeypatch.setattr(server, "_rpc_turn_start", start_and_notify)
            reply = adapter.send(
                worker, dispatch_id="test", prompt_text="begin", mandate="execute"
            )
            assert reply.ok
        else:
            server.threads["rpc-thread"].update(
                hasRollout=True,
                status={"type": "active"},
                turns=[{"id": "turn-1", "status": "inProgress"}],
            )
            assert server.push_to_subscribers("rpc-thread", request) == 0
            if case == "status":
                status("other")
                with service.events.condition:
                    assert not service.events.condition.wait_for(rows, timeout=0.15)
                status("rpc-thread")
        with service.events.condition:
            assert service.events.condition.wait_for(
                rows, timeout=0.6 if case == "status" else 1.6
            ), server.received
        assert adapter.has_live_subscription(worker)
        [offer] = rows()
        assert offer["kind"] == "permission_request"
        assert offer["payload_json"]["request_id"] == 7
        assert offer["producer_key"].startswith("offer:")
        if case in {"missed", "other_error"}:
            assert time.monotonic() - started >= 0.75
        resumes = [m for m in server.received if m.get("method") == "thread/resume"]
        assert len(resumes) == 2
    finally:
        assert adapter.retire(worker, kill_pane=False).ok
        server.stop()


def test_short_lived_send_connection_is_not_the_subscription(tmp_path, monkeypatch):
    server = FakeCodexAppServer(tmp_path / "app-server" / "codex.sock")
    server.threads["rpc-thread"] = {
        "id": "rpc-thread",
        "status": {"type": "idle"},
        "hasRollout": True,
    }
    server.start()
    adapter = CodexAdapter()
    resume = server._rpc_thread_resume

    def once(*args):
        resume(*args)
        server.fail_resume_after_turn_start = True

    monkeypatch.setattr(server, "_rpc_thread_resume", once)
    try:
        worker = {
            "endpoint_addr": str(server.socket_path),
            "vendor_session_id": "rpc-thread",
        }
        result = adapter.send(
            worker, dispatch_id="test", prompt_text="begin", mandate="execute"
        )
        assert result.ok and not adapter.has_live_subscription(worker)
        assert result.payload["subscribed"] is False
    finally:
        adapter.close_watchers()
        server.stop()
