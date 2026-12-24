"""Restart notices and same-pane recovery across both stores."""

import json
import socket
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from denubis_supervision import cli
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.daemon import EphemeralSecretStore, SupervisionDaemon
from denubis_supervision.protocol import ErrorCode, ProtocolError, Request
from denubis_supervision.review_pass import BoundReviewer
from denubis_supervision.service import SupervisionService
from denubis_supervision.tmux import TmuxController
from supervision_fake_codex import codex_reviewer_adapter
from supervision_fake_tmux import FakeTmux
from test_supervision_codex_adapter import FakeCodexAppServer
from test_supervision_store_contract import store

__all__ = ["store"]


class Inbox:
    def __init__(self, accept=True):
        self.calls = []
        self.accept = accept

    def wake(self, presence, *, pointer):
        self.calls.append((presence["presence_id"], pointer))
        if self.accept:
            return AdapterResult(ok=True, status="woken")
        return AdapterResult(ok=False, status="refused", message="busy")


def register(svc, root, pane, harness, **options):
    return svc.register_presence(
        harness=harness,
        project_realpath=str(root),
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane=f"%{pane}",
        pid=200 + pane,
        **options,
    )["presence_id"]


def bind(svc, owner, worker):
    instance = svc.start_supervisor_instance(owner, granted_by="human")
    return svc.bind_edge(instance["instance_id"], worker, mandate="execute")["edge_id"]


def stop(svc, owner, sequence):
    return svc.record_event(
        producer_key=f"stop:{owner}:{sequence}", kind="stop", presence_id=owner
    ).get("pending_wake")


@pytest.fixture
def panes():
    return FakeTmux(100, {f"%{i}": ("@1", 200 + i) for i in range(1, 7)})


def fresh(store, panes, inbox):
    return SupervisionService(
        store,
        tmux=panes,
        adapters=dict.fromkeys(("codex", "claude", "agy"), inbox),
        sync_push_wake=True,
    )


@pytest.mark.parametrize("dead", [False, True])
def test_restart_groups_three_edges_and_failed_review(
    store, panes, tmp_path, monkeypatch, dead
):
    root = tmp_path / "source"
    root.mkdir()
    (root / "fixture").write_text("private worker text")
    output = tmp_path / "denubis-review-output-fixture"
    output.mkdir()
    old = SupervisionService(
        store,
        tmux=panes,
        adapters={"codex": codex_reviewer_adapter()},
        bound_reviewer_spawner=lambda *a, **kw: BoundReviewer("%3", output),
        review_staging_root=tmp_path,
    )
    # Persist the real running review, stopping before the background thread starts.
    monkeypatch.setattr(
        old.review_runs,
        "_launch_bound_review",
        lambda start, reviewer, *, timeout: start["payload_json"]["review"],
    )
    owner = register(
        old, root, 1, "claude", endpoint_kind="claude_inbox", endpoint_addr="inbox"
    )
    worker = register(
        old,
        root,
        2,
        "codex",
        endpoint_kind="codex_rpc",
        endpoint_addr=str(tmp_path / "gone.sock"),
        vendor_session_id="private worker text",
    )
    first = bind(old, owner, worker)
    review = old.review_runs.review_pass(
        {"target_harness": "codex", "prompt": "private worker text"},
        caller_presence_id=owner,
    )
    second = review["edge_id"]
    other = register(
        old, root, 4, "claude", endpoint_kind="claude_inbox", endpoint_addr="other"
    )
    third = bind(old, other, register(old, root, 5, "agy"))
    assert len(store.list_active_edges()) == 3
    if dead:
        panes.kill_pane("%4")
    inbox = Inbox()
    svc = fresh(store, panes, inbox)
    svc.start_daemon_epoch()
    assert not store.list_active_edges()
    assert not store.list_active_supervisor_instances()
    assert (
        svc.get_review_result(dispatch_id=review["dispatch_id"])["failure"] == "restart"
    )
    assert "%3" not in panes.panes
    assert len(inbox.calls) == (1 if dead else 2)
    messages = dict(inbox.calls)
    text = messages[owner]
    for item in (
        first,
        second,
        "%2",
        "%3",
        "codex",
        "daemon restarted",
        "review failed",
        review["dispatch_id"],
        "server is gone",
        "new",
    ):
        assert item in text.lower()
    assert third not in text and "private worker text" not in text
    if dead:
        assert other not in messages
        assert store.get_presence(other)["ended_at"] is not None
        assert not store.list_events_for_edge(third, limit=10)
    else:
        assert third in messages[other] and "bind" in messages[other]
        assert "%5" in messages[other] and "agy" in messages[other]
        assert first not in messages[other] and second not in messages[other]
    assert stop(svc, owner, 1) is None
    with pytest.raises(ProtocolError) as error:
        svc.workers.handle_new_session({"edge_id": first, "cwd": str(root)})
    assert error.value.code == ErrorCode.EDGE_EXPIRED
    previous = list(inbox.calls)
    again = fresh(store, panes, inbox)
    again.start_daemon_epoch()
    assert inbox.calls == previous
    assert stop(again, owner, 2) is None


@pytest.mark.parametrize(
    "harness,endpoint",
    [
        ("codex", "codex_rpc"),
        ("claude", "claude_inbox"),
        ("agy", "agy_agentapi"),
    ],
)
@pytest.mark.parametrize("accept", [True, False])
def test_restart_push_or_next_stop(
    store, panes, tmp_path, caplog, *, harness, endpoint, accept
):
    old = SupervisionService(store, tmux=panes)
    owner = register(
        old, tmp_path, 1, harness, endpoint_kind=endpoint, endpoint_addr="fake"
    )
    edge = bind(old, owner, register(old, tmp_path, 2, "claude"))
    inbox = Inbox(accept)
    svc = fresh(store, panes, inbox)
    svc.start_daemon_epoch()
    [(recipient, pointer)] = inbox.calls
    assert recipient == owner and edge in pointer
    if not accept:
        assert any("wake" in r.message.lower() for r in caplog.records)
    assert stop(svc, owner, 1) == (None if accept else pointer)
    assert stop(svc, owner, 2) is None


def test_pending_restart_survives_second_start(store, panes, tmp_path):
    old = SupervisionService(store, tmux=panes)
    owner = register(old, tmp_path, 1, "agy")
    worker = register(old, tmp_path, 2, "claude")
    first = bind(old, owner, worker)
    second = old.bind_edge(
        store.get_edge(first)["instance_id"],
        register(old, tmp_path, 3, "agy"),
        mandate="execute",
    )["edge_id"]
    stale = old.record_event(
        producer_key="old-error",
        presence_id=worker,
        edge_id=first,
        kind="error",
        schedule_wake=False,
    )
    inbox = Inbox()
    panes.kill_pane("%3")
    fresh(store, panes, inbox).start_daemon_epoch()
    svc = fresh(store, panes, inbox)
    svc.start_daemon_epoch()
    assert not inbox.calls
    text = stop(svc, owner, 1)
    assert text and first in text and second in text and stale["event_id"] not in text
    assert "pane is gone" in text and "spawn" in text
    assert stop(svc, owner, 2) is None


@pytest.mark.parametrize("reused", [False, True])
def test_restart_ended_registration_open_pane(store, panes, tmp_path, reused):
    old = SupervisionService(store, tmux=panes)
    owner = register(old, tmp_path, 1, "agy")
    worker = register(old, tmp_path, 2, "claude")
    edge = bind(old, owner, worker)
    # Reproduce migration 2 leaving the edge active after ending the presence.
    store.end_review_presence(worker, "2026-12-17T00:00:00Z")
    if reused:
        panes.panes["%2"] = ("@1", 999)
    svc = fresh(store, panes, Inbox())
    svc.start_daemon_epoch()
    notice = stop(svc, owner, 1)
    assert notice and edge in notice and "%2" in notice
    assert "open" in notice and "pane is gone" not in notice
    assert "registration" in notice and "register" in notice and "bind" in notice
    if reused:
        assert "verify" in notice
    assert store.get_presence(worker)["ended_at"] is not None
    assert not store.list_active_edges()
    assert not store.list_active_supervisor_instances()


@pytest.mark.parametrize(
    "payload",
    [
        {"compact_in_progress": True},
        {"compacting": True},
        {"stop_reason": "AutoCompact"},
    ],
)
def test_compaction_stop_preserves_restart_notice(store, panes, tmp_path, payload):
    old = SupervisionService(store, tmux=panes)
    owner = register(old, tmp_path, 1, "claude")
    edge = bind(old, owner, register(old, tmp_path, 2, "agy"))
    svc = fresh(store, panes, Inbox())
    svc.start_daemon_epoch()
    result = svc.record_event(
        producer_key="claude:session:Stop:compact",
        kind="stop",
        presence_id=owner,
        payload_json=payload,
    )
    assert "pending_wake" not in result
    assert edge in stop(svc, owner, 1)
    assert stop(svc, owner, 2) is None


def test_restart_inflight_push_excludes_stop(store, panes, tmp_path):
    old = SupervisionService(store, tmux=panes)
    owner = register(
        old, tmp_path, 1, "codex", endpoint_kind="codex_rpc", endpoint_addr="fake"
    )
    edge = bind(old, owner, register(old, tmp_path, 2, "claude"))
    entered, release = Event(), Event()

    class Slow(Inbox):
        def wake(self, presence, *, pointer):
            entered.set()
            assert release.wait(10)
            return super().wake(presence, pointer=pointer)

    inbox = Slow(False)
    svc = fresh(store, panes, inbox)
    with ThreadPoolExecutor(max_workers=1) as pool:
        started = pool.submit(svc.start_daemon_epoch)
        try:
            assert entered.wait(5)
            assert stop(svc, owner, 1) is None
        finally:
            release.set()
        started.result(timeout=5)
    assert edge in inbox.calls[0][1]
    assert stop(svc, owner, 2) == inbox.calls[0][1]
    assert stop(svc, owner, 3) is None


@pytest.mark.parametrize("alive", [True, False])
@pytest.mark.parametrize("action", ["send", "retire", "stale", "noop"])
def test_new_then_send_or_retire(store, panes, tmp_path, alive, action, *, monkeypatch):
    sock = tmp_path / "private" / "worker.sock"
    sock.parent.mkdir(mode=0o700)
    server = FakeCodexAppServer(sock)
    calls = []

    def launch(path):
        calls.append(("launch", path))
        server.start()

    def run(argv):
        if argv[:2] == ("tmux", "respawn-pane"):
            assert sock.exists() and "%2" in argv
            calls.append(("respawn", "%2"))
            server.threads["fresh"] = {
                "id": "fresh",
                "status": {"type": "idle"},
                "turns": [],
                "hasRollout": True,
            }
            server.loaded_threads.append("fresh")
            panes.panes["%2"] = ("@1", 902)
        if argv[:2] == ("tmux", "kill-pane") and action != "noop":
            panes.kill_pane(argv[-1])
        assert argv[:2] != ("tmux", "split-window")
        return ""

    svc = SupervisionService(store, tmux=panes)
    owner = register(svc, tmp_path, 1, "claude")
    worker = register(
        svc,
        tmp_path,
        2,
        "codex",
        endpoint_kind="codex_rpc",
        endpoint_addr=str(sock),
        vendor_session_id="old",
    )
    adapter = CodexAdapter(
        tmux=TmuxController(runner=run),
        server_launcher=launch,
        runtime_dir=tmp_path / "rt",
        catalogue_loader=lambda: {
            "models": [{"slug": "gpt-6.2-sol", "visibility": "list", "priority": 1}]
        },
    )
    svc.adapters["codex"] = adapter
    monkeypatch.setattr(
        adapter._launch.process_owner,
        "stop_socket",
        lambda path: calls.append(("stop", path)),
    )
    edge = bind(svc, owner, worker)
    try:
        if alive:
            server.start()
        else:
            assert not sock.exists()
        result = svc.workers.handle_new_session(
            {
                "edge_id": edge,
                "cwd": str(tmp_path),
                "model": "gpt-6.2-sol",
                "effort": "high",
            }
        )
        assert result["ok"], result
        assert calls == ([] if alive else [("launch", sock)]) + [("respawn", "%2")]
        if action != "send":
            _check_retire(svc, edge, panes, owner, action)
            assert ("stop", sock) in calls
            return
        sent = svc.create_dispatch(
            edge, mandate="execute", subject="next", prompt_text="continue"
        )
        assert sent["delivery_state"] == "confirmed" and sent["thread_id"] == "fresh", (
            sent
        )
        updated = store.get_presence(worker)
        assert updated["vendor_session_id"] == "fresh"
        assert updated["tmux_pane"] == "%2" and updated["endpoint_addr"] == str(sock)
        assert adapter.has_live_subscription(updated)
        assert svc.binding.require_active_edge(edge)["edge_id"] == edge
        assert store.get_edge(edge)["retired_at"] is None
    finally:
        adapter.close_watchers()
        server.stop()


def test_agy_without_ram_token_uses_stop(store, panes, tmp_path):
    old = SupervisionService(store, tmux=panes)
    owner = register(
        old,
        tmp_path,
        1,
        "agy",
        endpoint_kind="agy_agentapi",
        endpoint_addr="fake",
        vendor_session_id="conversation",
    )
    edge = bind(old, owner, register(old, tmp_path, 2, "claude"))

    class ColdInbox(Inbox):
        def __init__(self):
            super().__init__()
            self.secret_store = EphemeralSecretStore()

    inbox = ColdInbox()
    svc = fresh(store, panes, inbox)
    svc.start_daemon_epoch()
    assert not inbox.calls
    pointer = stop(svc, owner, 1)
    assert pointer and edge in pointer and "daemon restarted" in pointer.lower()
    assert stop(svc, owner, 2) is None


@pytest.mark.parametrize("reason", ["daemon_restart", "human_retired"])
def test_wait_once_explains_retirement(
    store, panes, tmp_path, monkeypatch, capsys, *, reason
):
    svc = SupervisionService(store, tmux=panes)
    owner = register(svc, tmp_path, 1, "claude")
    edge = bind(svc, owner, register(svc, tmp_path, 2, "agy"))
    if reason == "daemon_restart":
        svc.start_daemon_epoch()
    else:
        svc.retire_edge(edge, kill_pane=False, reason=reason)

    def call(self, method, params, **kwargs):
        return svc.handle_request(
            Request(method=method, params=params, caller_presence_id=owner)
        )

    monkeypatch.setattr(cli.SupervisionClient, "call", call)
    assert cli.main(["--no-auto-caller", "wait", "--once", "--edge-id", edge]) == 1
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == ErrorCode.EDGE_EXPIRED
    assert edge in error["message"] and reason in error["message"]
    assert ("bind" in error["message"]) == (reason == "daemon_restart")


def test_restart_push_can_reach_listener(store, panes, tmp_path):
    old = SupervisionService(store, tmux=panes)
    owner = register(
        old, tmp_path, 1, "claude", endpoint_kind="claude_inbox", endpoint_addr="fake"
    )
    bind(old, owner, register(old, tmp_path, 2, "agy"))
    path = tmp_path / "run" / "hub.sock"

    class Probe(Inbox):
        def wake(self, presence, *, pointer):
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(1)
                client.connect(str(path))
            return super().wake(presence, pointer=pointer)

    inbox = Probe()
    daemon = SupervisionDaemon(path, fresh(store, panes, inbox))
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(daemon.serve_forever)
        try:
            assert daemon.wait_until_ready(5)
        finally:
            daemon.shutdown()
        task.result(timeout=5)
    assert len(inbox.calls) == 1


def test_unlinked_panes(store, panes, tmp_path, monkeypatch, capsys):
    from denubis_supervision.mcp_server import SupervisionMCPServer

    svc = SupervisionService(store, tmux=panes)
    owner, worker, other, peer = [
        register(svc, tmp_path, n, "claude") for n in range(1, 5)
    ]
    edge = bind(svc, owner, worker)
    bind(svc, other, peer)
    svc.restart_daemon()

    def call(self, method, params, *, caller_presence_id, io_timeout):
        assert method == "list_workers"
        return svc.handle_request(
            Request(method=method, params=params, caller_presence_id=caller_presence_id)
        )

    monkeypatch.setattr(cli.SupervisionClient, "call", call)
    mcp = SupervisionMCPServer(caller_presence_id=owner)

    def inventory():
        assert (
            cli.main(["--no-auto-caller", "--caller-presence-id", owner, "workers"])
            == 0
        )
        listed = json.loads(capsys.readouterr().out)["result"]["unlinked_panes"]
        reply = mcp.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "supervision_workers", "arguments": {}},
            }
        )
        assert (
            reply
            and listed
            == json.loads(reply["result"]["content"][0]["text"])["unlinked_panes"]
        )
        return listed

    assert inventory() == [
        {
            "pane_id": "%2",
            "harness": "claude",
            "reason": store.get_edge(edge)["retire_reason"],
        }
    ]
    rebound = bind(svc, owner, worker)
    assert inventory() == []
    svc.retire_edge(rebound, kill_pane=False)
    assert inventory() == [
        {"pane_id": "%2", "harness": "claude", "reason": "human_retired"}
    ]
    panes.kill_pane("%2")
    assert inventory() == []


def _check_retire(svc, edge, panes, owner, action):
    if action == "stale":
        panes.panes["%2"] = ("@1", 999)
    result = svc.retire_edge(edge)
    assert result["retired"]
    leftovers = svc.list_workers(owner)["unlinked_panes"]
    assert [p["pane_id"] for p in leftovers] == ([] if action == "retire" else ["%2"])
    if action == "retire":
        assert "%2" not in panes.panes, result
        assert result["ok"]
    else:
        assert "%2" in panes.panes and not result["ok"], result
        assert "%2" in result["cleanup_errors"][0]
