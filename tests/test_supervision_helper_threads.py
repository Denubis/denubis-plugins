"""Permission requests raised by a Codex worker's helper threads.

Brian, 2026-12-16, asked whether a supervisor's grant over a Codex worker should
also cover prompts raised by helper agents the worker started: "yes!". A helper's
request is answerable only when Codex's own thread records show that it descends
from the supervised worker; any other thread's request goes to the human.
"""

from __future__ import annotations

import json
import shlex
import socket
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision import cli
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.protocol import ErrorCode, Request
from test_supervision_codex_adapter import fake_server
from test_supervision_store_contract import (
    _eventually,
    _grant_for_listing,
    _Offers,
    _settled,
    _wake_service,
    edge,
    service,
    store,
)

if TYPE_CHECKING:
    from pathlib import Path

    from test_supervision_codex_adapter import FakeCodexAppServer

__all__ = ["edge", "fake_server", "service", "store"]

WORKER = "worker"


def _mandate(cwd_root: str) -> dict[str, Any]:
    return {
        "supervisor_harness": "claude",
        "supervisee_harness": "codex",
        "task_statement": "Run the task's own checks",
        "cwd_root": cwd_root,
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        "revoked_at": None,
    }


def _worker(server: FakeCodexAppServer, thread: str = WORKER) -> dict[str, Any]:
    server.threads[thread] = {
        "id": thread,
        "status": {"type": "active"},
        "hasRollout": True,
    }
    return {
        "presence_id": "pres-helper-worker",
        "harness": "codex",
        "vendor_session_id": thread,
        "endpoint_kind": "codex_rpc",
        "endpoint_addr": str(server.socket_path),
        "tmux_pane": "%5",
        "project_realpath": "/tmp",
    }


def _command(rid: int, thread: str, cwd: str) -> dict[str, Any]:
    return {
        "id": rid,
        "method": "item/commandExecution/requestApproval",
        "params": {
            "threadId": thread,
            "turnId": f"turn-{thread}",
            "itemId": f"item-{rid}",
            "command": "pwd",
            "cwd": cwd,
            "availableDecisions": ["accept", "decline"],
        },
    }


def _spawned(parent: str, depth: int = 1) -> dict[str, Any]:
    return {"subAgent": {"thread_spawn": {"parent_thread_id": parent, "depth": depth}}}


# Each case: the thread raising the request, the thread records Codex holds,
# the threads announced by thread/started on the subscription, and whether
# Codex's records show the thread descends from the worker.
LINEAGE = {
    "child": (
        "child",
        {
            "child": {
                "id": "child",
                "parentThreadId": WORKER,
                "source": _spawned(WORKER),
            }
        },
        ["child"],
        True,
    ),
    "grandchild": (
        "grandchild",
        {
            "child": {"id": "child", "parentThreadId": WORKER},
            "grandchild": {
                "id": "grandchild",
                "parentThreadId": "child",
                "source": _spawned("child", 2),
            },
        },
        ["grandchild"],
        True,
    ),
    "started_before_watch": (
        "child",
        {"child": {"id": "child", "parentThreadId": WORKER}},
        [],
        True,
    ),
    "source_only": (
        "child",
        {"child": {"id": "child", "source": _spawned(WORKER)}},
        [],
        True,
    ),
    "unrelated": (
        "stranger",
        {"stranger": {"id": "stranger", "source": "cli"}},
        [],
        False,
    ),
    "conflicting": (
        "child",
        {
            "child": {
                "id": "child",
                "parentThreadId": WORKER,
                "source": _spawned("other"),
            }
        },
        [],
        False,
    ),
    "unreadable": ("ghost", {}, [], False),
}


def _watch(adapter: CodexAdapter, presence: dict[str, Any]) -> None:
    watcher = adapter._ensure_watcher(presence["endpoint_addr"], WORKER)
    assert watcher is not None and watcher.is_subscribed(WORKER)


def _snapshot(adapter: CodexAdapter, presence: dict[str, Any]) -> list[dict[str, Any]]:
    with adapter.pending_snapshot(presence) as pending:
        return list(pending)


@pytest.mark.parametrize("case", list(LINEAGE))
def test_helper_request_follows_codex_lineage(
    fake_server: FakeCodexAppServer, tmp_path: Path, case: str
) -> None:
    thread, records, announced, descends = LINEAGE[case]
    presence = _worker(fake_server)
    fake_server.threads.update(records)
    adapter = CodexAdapter(settle_seconds=0.05)
    try:
        _watch(adapter, presence)
        for tid in announced:
            fake_server.push_to_subscribers(
                WORKER, {"method": "thread/started", "params": {"thread": records[tid]}}
            )
        fake_server.push_to_subscribers(WORKER, _command(5, thread, str(tmp_path)))
        _eventually(lambda: _snapshot(adapter, presence))
        [offer] = _snapshot(adapter, presence)
        assert offer["request_id"] == 5 and offer["thread_id"] == thread
        assert offer["lineage"] == ("helper" if descends else "unverified")
        assert bool(offer.get("escalate_to_human")) is not descends
        [listed] = adapter.pending_approvals(presence).payload["pending"]
        assert (listed["thread_id"], listed["lineage"]) == (thread, offer["lineage"])

        result = adapter.approve(
            presence,
            request_id="5",
            decision="accept",
            approval_mandate=_mandate(str(tmp_path)),
        )
        if descends:
            assert result.ok, result
            assert result.payload["thread_id"] == thread
            assert result.payload["post_approval_message"] == "POST_APPROVAL_OK"
            assert fake_server.client_responses == [
                {"id": 5, "result": {"decision": "accept"}}
            ]
        else:
            assert not result.ok and result.status == "escalated", result
            assert result.payload["escalate_to_human"] is True
            assert fake_server.client_responses == []
    finally:
        adapter.close_watchers()


def test_worker_request_is_unchanged(
    fake_server: FakeCodexAppServer, tmp_path: Path
) -> None:
    presence = _worker(fake_server)
    adapter = CodexAdapter(settle_seconds=0.05)
    try:
        _watch(adapter, presence)
        fake_server.push_to_subscribers(WORKER, _command(3, WORKER, str(tmp_path)))
        _eventually(lambda: _snapshot(adapter, presence))
        [offer] = _snapshot(adapter, presence)
        assert (offer["thread_id"], offer["lineage"]) == (WORKER, "worker")
        assert "escalate_to_human" not in offer
        result = adapter.approve(
            presence, request_id="3", decision="decline", approval_mandate=_mandate("/")
        )
        assert result.ok and result.payload["thread_id"] == WORKER, result
        assert fake_server.client_responses == [
            {"id": 3, "result": {"decision": "decline"}}
        ]
    finally:
        adapter.close_watchers()


def test_a_fresh_connection_cannot_see_an_open_helper_request(
    fake_server: FakeCodexAppServer, tmp_path: Path
) -> None:
    """Without a reader, resuming the worker shows only the worker's own requests."""
    presence = _worker(fake_server)
    fake_server.threads["child"] = {"id": "child", "parentThreadId": WORKER}
    fake_server.pending_on_resume[WORKER] = [_command(8, "child", str(tmp_path))]
    adapter = CodexAdapter(settle_seconds=0.05, rpc_timeout=2.0)
    assert adapter.pending_approvals(presence).payload["pending"] == []
    refused = adapter.approve(
        presence, request_id="8", decision="decline", approval_mandate=_mandate("/")
    )
    assert not refused.ok, refused
    assert fake_server.client_responses == []


def _file_change(
    rid: int, thread: str, path: str, move: str | None
) -> list[dict[str, Any]]:
    ids = {"threadId": thread, "turnId": f"turn-{thread}"}
    kind: dict[str, Any] = (
        {"type": "update", "move_path": move} if move else {"type": "add"}
    )
    return [
        {
            "method": "item/started",
            "params": {
                **ids,
                "item": {
                    "id": f"patch-{rid}",
                    "type": "fileChange",
                    "status": "inProgress",
                    "changes": [{"path": path, "kind": kind, "diff": "+x"}],
                },
            },
        },
        {
            "id": rid,
            "method": "item/fileChange/requestApproval",
            "params": {**ids, "itemId": f"patch-{rid}", "grantRoot": None},
        },
    ]


@pytest.mark.parametrize("target", ["inside", "moved_outside", "unseen"])
def test_helper_file_change_shows_and_checks_its_paths(
    fake_server: FakeCodexAppServer, tmp_path: Path, target: str
) -> None:
    root = tmp_path / "root"
    inside, outside = str(root / "a.txt"), "/elsewhere/b.txt"
    presence = _worker(fake_server)
    fake_server.threads["child"] = {"id": "child", "parentThreadId": WORKER}
    adapter = CodexAdapter(settle_seconds=0.05)
    messages = _file_change(
        4, "child", inside, outside if target == "moved_outside" else None
    )
    if target == "unseen":
        messages = messages[1:]
    try:
        _watch(adapter, presence)
        for message in messages:
            fake_server.push_to_subscribers(WORKER, message)
        _eventually(lambda: _snapshot(adapter, presence))
        [offer] = _snapshot(adapter, presence)
        expected = {
            "inside": [inside],
            "moved_outside": [inside, outside],
            "unseen": "unavailable",
        }[target]
        assert offer["target_paths"] == expected
        result = adapter.approve(
            presence,
            request_id="4",
            decision="accept",
            approval_mandate=_mandate(str(root)),
        )
        if target == "inside":
            assert result.ok, result
            assert fake_server.client_responses == [
                {"id": 4, "result": {"decision": "accept"}}
            ]
        else:
            assert result.error_code == ErrorCode.MANDATE_VIOLATION.value, result
            assert fake_server.client_responses == []
    finally:
        adapter.close_watchers()


# Service level: the offer, its listing and the decision, on both stores.


def _helper_case(store, edge, fake_server) -> _Offers:
    case = _Offers(store, edge, fake_server, "R")
    fake_server.threads["child"] = {"id": "child", "parentThreadId": "first"}
    fake_server.threads["stranger"] = {"id": "stranger", "source": "cli"}
    watcher = case.adapter._ensure_watcher(case.endpoint, "first")
    assert watcher and watcher.is_subscribed("first")
    return case


def _decide(case: _Offers, binding: dict, mandate_id: str, rid: int, decision: str):
    return case.svc.handle_request(
        Request(
            method="record_approval",
            caller_presence_id=case.sup,
            params={
                "edge_id": binding["edge_id"],
                "mandate_id": mandate_id,
                "request_id": str(rid),
                "vendor_request_id": str(rid),
                "decision": decision,
                "tool_name": "shell",
                "request_summary": "pwd",
                "one_line_reason": "inside the task",
            },
        )
    )


def _grant(store, binding: dict, state: str = "covered") -> str:
    _grant_for_listing(store, binding, state)
    [grant] = store.list_active_approval_mandates_for_edge(
        binding["edge_id"], include_revoked=True
    )
    return grant["mandate_id"]


@pytest.mark.parametrize("decision", ["accept", "decline", "expired", "two_edges"])
def test_helper_request_is_offered_once_and_answered_under_the_worker_grant(
    store, edge, fake_server, decision, *, request
) -> None:
    case = _helper_case(store, edge, fake_server)
    request.addfinalizer(case.adapter.close_watchers)
    fake_server.push_to_subscribers("first", _command(5, "child", "/tmp"))
    _eventually(lambda: case.sent)
    case.check(edge, 1)
    [offer] = [
        e
        for e in store.list_events_for_edge(edge["edge_id"])
        if e["kind"] == "permission_request"
    ]
    assert offer["payload_json"]["thread_id"] == "child"
    [shown] = case.rpc("inspect_edge", edge_id=edge["edge_id"])["pending_approvals"]
    assert (shown["thread_id"], shown["lineage"]) == ("child", "helper")
    [row] = case.rpc("list_workers")["workers"]
    [described] = row["requests"]
    assert described["thread_id"] == "child"

    owner = edge
    if decision == "two_edges":
        other = case.svc.bind_edge(edge["instance_id"], case.pid, mandate="investigate")
        refused = _decide(case, other, _grant(store, other), 5, "accept")
        assert not refused.ok and "another edge" in refused.error.message, refused
        case.check(other, 0)
    reply = _decide(
        case,
        owner,
        _grant(store, owner, "expired" if decision == "expired" else "covered"),
        5,
        "decline" if decision == "decline" else "accept",
    )
    if decision == "expired":
        assert not reply.ok and "expired" in reply.error.message, reply
        assert fake_server.client_responses == []
    else:
        assert reply.ok, reply
        assert fake_server.client_responses == [
            {"id": 5, "result": {"decision": reply.result["decision"]}}
        ]
    assert len(case.sent) == 1


def test_unrelated_thread_is_told_once_and_left_to_the_human(
    store, edge, fake_server, *, request
) -> None:
    case = _helper_case(store, edge, fake_server)
    request.addfinalizer(case.adapter.close_watchers)
    fake_server.push_to_subscribers("first", _command(6, "stranger", "/tmp"))
    _eventually(lambda: case.sent)
    case.check(edge, 1)
    [shown] = case.rpc("inspect_edge", edge_id=edge["edge_id"])["pending_approvals"]
    assert shown["escalate_to_human"] is True and shown["thread_id"] == "stranger"
    [row] = case.rpc("list_workers")["workers"]
    [described] = row["requests"]
    assert not described["can_answer"] and described["reason"] == "pass to human"
    mandate_id = _grant(store, edge)
    for decision in ("accept", "decline"):
        reply = _decide(case, edge, mandate_id, 6, decision)
        assert not reply.ok, reply
    assert fake_server.client_responses == []
    fake_server.push_to_subscribers("first", _command(6, "stranger", "/tmp"))
    time.sleep(0.2)
    assert len(case.sent) == 1


def test_offer_identity_includes_the_thread_that_raised_it(
    store, edge, fake_server, *, request
) -> None:
    """The same request and item ids on two threads are two requests."""
    case = _helper_case(store, edge, fake_server)
    request.addfinalizer(case.adapter.close_watchers)
    worker_request = _command(5, "first", "/tmp")
    helper_request = _command(5, "child", "/tmp")
    helper_request["params"]["itemId"] = worker_request["params"]["itemId"]
    fake_server.push_to_subscribers("first", worker_request)
    _eventually(case.sent.copy)
    fake_server.push_to_subscribers(
        "first", {"method": "serverRequest/resolved", "params": {"requestId": 5}}
    )
    _eventually(lambda: not case.pending())
    fake_server.push_to_subscribers("first", helper_request)
    _eventually(lambda: len(case.sent) == 2)
    case.check(edge, 2)


def _turn_completed(thread: str, turn: str) -> dict[str, Any]:
    return {
        "method": "turn/completed",
        "params": {"threadId": thread, "turn": {"id": turn, "status": "completed"}},
    }


def _stop_turns(store, edge: dict) -> list[str]:
    return sorted(
        e["vendor_turn_id"]
        for e in store.list_events_for_edge(edge["edge_id"])
        if e["kind"] == "stop"
    )


@pytest.mark.parametrize("dispatched", [True, False], ids=["dispatched", "by_hand"])
def test_helper_turn_ending_is_history_not_the_worker_stopping(
    store, edge, fake_server, dispatched, *, request
) -> None:
    """Shape seen natively: the helper's turn ends first, on the worker's socket."""
    case = _helper_case(store, edge, fake_server)
    request.addfinalizer(case.adapter.close_watchers)
    if dispatched:
        _settled(case.svc, edge, "turn-w")
    fake_server.push_to_subscribers(
        "first",
        {
            "method": "thread/started",
            "params": {"thread": fake_server.threads["child"]},
        },
    )
    fake_server.push_to_subscribers("first", _turn_completed("child", "turn-c"))
    _eventually(lambda: _stop_turns(store, edge) == ["turn-c"])
    time.sleep(0.2)
    assert case.sent == []
    [row] = case.rpc("list_workers")["workers"]
    assert row["last_stop"] is None
    fake_server.push_to_subscribers("first", _turn_completed("first", "turn-w"))
    _eventually(lambda: case.sent)
    time.sleep(0.2)
    [pointer] = case.sent
    assert "kind=stop" in pointer and "turn=turn-w" in pointer
    assert _stop_turns(store, edge) == ["turn-c", "turn-w"]
    [row] = case.rpc("list_workers")["workers"]
    assert row["last_stop"]["thread_id"] == "first"


def _sessionless_worker(store, edge, fake_server):
    """The worker as registered: an app-server endpoint and no session id yet."""
    svc, sent = _wake_service(store, edge)
    endpoint = str(fake_server.socket_path)
    store.update_presence(
        edge["supervisee_presence_id"],
        endpoint_kind="codex_rpc",
        endpoint_addr=endpoint,
    )
    adapter = svc.adapters["codex"] = CodexAdapter(on_event=svc.events.on_adapter_event)
    fake_server.threads["first"] = {"id": "first", "hasRollout": True}
    assert adapter._ensure_watcher(endpoint, "first")
    return svc, sent, adapter


@pytest.mark.parametrize(
    "unplaced", ["no_thread_id", "no_session_id", "unproven_thread"]
)
def test_stop_the_lineage_cannot_place_is_kept_and_wakes(
    store, edge, fake_server, unplaced, *, request
) -> None:
    """Only a proven helper's finish is held back; any other finish still wakes."""
    if unplaced == "no_session_id":
        svc, sent, adapter = _sessionless_worker(store, edge, fake_server)
    else:
        case = _helper_case(store, edge, fake_server)
        svc, sent, adapter = case.svc, case.sent, case.adapter
    request.addfinalizer(adapter.close_watchers)
    if unplaced == "no_thread_id":
        # An adapter event that names no thread is placed by its socket alone.
        svc.events.on_adapter_event(
            {
                "socket_path": str(fake_server.socket_path),
                "kind": "stop",
                "vendor_turn_id": "turn-x",
                "payload": {"status": "completed", "turn_id": "turn-x"},
            }
        )
    else:
        thread = "stranger" if unplaced == "unproven_thread" else "first"
        fake_server.push_to_subscribers("first", _turn_completed(thread, "turn-x"))
    _eventually(lambda: sent)
    time.sleep(0.2)
    [pointer] = sent
    assert "kind=stop" in pointer and "turn=turn-x" in pointer
    assert _stop_turns(store, edge) == ["turn-x"]


def _reconnect(watcher) -> None:
    """Drop the reader's connection and wait until it resubscribes on a new one."""
    old = watcher._client
    watcher._sock.shutdown(socket.SHUT_RDWR)
    _eventually(
        lambda: (
            watcher._client not in (None, old)
            and watcher.is_subscribed(watcher.thread_id)
        )
    )


@pytest.mark.parametrize("cleared_by", ["resolved", "replayed", "worker_turn_ends"])
def test_helper_request_hidden_by_a_reconnect_is_left_to_the_pane(
    store, edge, fake_server, cleared_by, *, request
) -> None:
    """Codex keeps a helper's prompt open but does not replay it to the worker."""
    case = _helper_case(store, edge, fake_server)
    request.addfinalizer(case.adapter.close_watchers)
    mandate_id = _grant(store, edge)
    message = _command(5, "child", "/tmp")
    fake_server.pending_on_resume["first"] = [message]
    fake_server.push_to_subscribers("first", message)
    _eventually(lambda: case.sent)
    _reconnect(case.adapter._get_live_watcher(case.endpoint))
    [shown] = case.rpc("inspect_edge", edge_id=edge["edge_id"])["pending_approvals"]
    assert shown["thread_id"] == "child" and "pane" in shown["not_visible"], shown
    [row] = case.rpc("list_workers")["workers"]
    [described] = row["requests"]
    assert not described["can_answer"]
    assert described["reason"] == shown["not_visible"], described
    reply = _decide(case, edge, mandate_id, 5, "accept")
    assert not reply.ok and shown["not_visible"] in str(reply.error), reply
    assert fake_server.client_responses == []
    if cleared_by == "resolved":
        fake_server.push_to_subscribers(
            "first",
            {
                "method": "serverRequest/resolved",
                "params": {"threadId": "child", "requestId": 5},
            },
        )
        _eventually(lambda: not case.pending())
    elif cleared_by == "replayed":
        fake_server.push_to_subscribers("first", message)
        _eventually(lambda: [r.get("not_visible") for r in case.pending()] == [None])
    else:
        fake_server.push_to_subscribers("first", _turn_completed("first", "turn-w"))
        _eventually(lambda: not case.pending())
    time.sleep(0.2)
    case.check(edge, 1)


def test_helper_approved_from_push_alone(
    store, edge, fake_server, *, request, monkeypatch
):
    case = _helper_case(store, edge, fake_server)
    request.addfinalizer(case.adapter.close_watchers)
    _grant(store, edge)
    msg = _command(5, "child", "/tmp")
    msg["id"] = "5"
    msg["params"]["reason"] = "check the directory"
    fake_server.push_to_subscribers("first", msg)
    _eventually(lambda: case.sent)
    [wake] = case.sent
    header, payload = wake.split(" request=", 1)
    body = json.loads(payload)
    assert body["lineage"] == "helper" and body["thread_id"] == "child"
    assert body["worker"]["reason"] == "check the directory"
    assert body["can_answer"] and body["reason"] == "covered"

    def unavailable(_edge):
        raise OSError("route read failed")

    monkeypatch.setattr(case.svc.events, "supervisor_wake_delivery", unavailable)
    result = case.rpc(
        "record_approval",
        edge_id=header.split(" edge=")[1].split()[0],
        mandate_id=body["mandate_id"],
        request_id=body["request_id"],
        vendor_request_id=body["vendor_request_id"],
        decision="accept",
        tool_name=body["worker"]["tool_name"],
        request_summary=body["worker"]["command"],
        one_line_reason="checks the task directory",
    )
    assert (
        result["what_next"]
        == "The decision stands. Report that the wake route could not be checked."
    )
    assert fake_server.client_responses == [
        {"id": "5", "result": {"decision": "accept"}}
    ]


@pytest.mark.parametrize(
    ("thread", "move", "large"),
    [
        ("first", None, False),
        ("child", None, False),
        ("first", "/tmp/new", False),
        ("child", None, True),
    ],
)
def test_edit_evidence(store, edge, fake_server, thread, move, *, large, request):
    case = _helper_case(store, edge, fake_server)
    request.addfinalizer(case.adapter.close_watchers)
    started, offer = _file_change(7, thread, "/tmp/a", move)
    changes = started["params"]["item"]["changes"]
    targets = ["/tmp/a"]
    if move:
        targets.append(move)
    if large:
        changes[0]["diff"] = "+" + "x" * 50000
        changes.append({"path": "/tmp/b", "kind": {"type": "add"}, "diff": "+small"})
        targets.append("/tmp/b")
    for msg in (started, offer):
        fake_server.push_to_subscribers("first", msg)
    _eventually(lambda: case.sent)
    body = json.loads(case.sent[0].split(" request=", 1)[1])
    assert body["target_paths"] == targets
    assert body["change_source"] == "watcher"
    shown = body["worker"]["changes"]
    if large:
        assert shown[1] == changes[1]
        assert shown[0]["path"] == changes[0]["path"]
        assert (
            body["cut_characters"]
            == len(changes[0]["diff"]) - len(shown[0]["diff"])
            > 0
        )
        assert body["action"] == "inspect"
    else:
        assert shown == changes
    [detail] = case.rpc("inspect_edge", edge_id=edge["edge_id"])["pending_approvals"]
    assert detail["changes"] == changes
    assert detail["change_source"] == "watcher"
    [row] = case.rpc("list_workers")["workers"]
    assert "changes" not in row["requests"][0]
    events = store.list_events_for_edge(edge["edge_id"], limit=None)
    [stored] = [
        e["payload_json"] for e in events if e["producer_key"].startswith("offer:")
    ]
    assert "changes" not in stored and "diff" not in json.dumps(stored)


@pytest.mark.parametrize("hooks", [0, 1, 2])
def test_late_edit_evidence(store, edge, fake_server, hooks, *, request):
    case = _helper_case(store, edge, fake_server)
    request.addfinalizer(case.adapter.close_watchers)
    started, offer = _file_change(8, "first", "/tmp/a", None)
    patch = "*** Begin Patch\n*** Add File: /tmp/a\n+x\n*** End Patch"
    for n in range(hooks):
        case.svc.record_event(
            producer_key=f"codex:first:permission_request:{n}",
            presence_id=case.pid,
            edge_id=edge["edge_id"],
            kind="permission_request",
            vendor_turn_id="turn-first",
            payload_json={
                "session_id": "first",
                "tool_name": "apply_patch",
                "tool_input": {"command": patch},
            },
        )
    fake_server.push_to_subscribers("first", offer)
    _eventually(lambda: case.sent)
    body = json.loads(case.sent[0].split(" request=", 1)[1])

    def inspect():
        return case.rpc("inspect_edge", edge_id=edge["edge_id"])["pending_approvals"][0]

    if hooks == 1:
        assert body["change_source"] == "apply_patch"
        assert body["worker"]["patch"] == inspect()["patch"] == patch
    else:
        assert body["change_source"] == "unavailable"
        assert body["action"] == "inspect"
        assert "patch" not in body["worker"]
    fake_server.push_to_subscribers("first", started)
    _eventually(
        lambda: inspect().get("changes") == started["params"]["item"]["changes"]
    )
    assert inspect()["change_source"] == "watcher"
    assert "patch" not in inspect()
    assert len(case.sent) == 1


@pytest.mark.parametrize(
    ("decision", "flags"), [("accept", []), ("decline", ["--json"])]
)
def test_wake_command_uses_only_daemon_ids(
    store, edge, fake_server, decision, flags, *, request, monkeypatch, capsys
):
    case = _helper_case(store, edge, fake_server)
    request.addfinalizer(case.adapter.close_watchers)
    mandate = _grant(store, edge)
    msg = _command(5, "child", "/tmp")
    msg["id"] = "5"
    fake_server.push_to_subscribers("first", msg)
    _eventually(lambda: case.sent)
    header, payload = case.sent[0].split(" request=", 1)
    event = header.split("event=")[1].split()[0]
    command = json.loads(payload)["approve_command"]
    assert command == (
        f"supervision-ctl approve --edge-id {edge['edge_id']} --mandate-id {mandate} "
        f"--event-id {event} --decision '' --reason ''"
    )

    def call(_client, method, params, *, caller_presence_id, io_timeout):
        assert method == "record_approval"
        return case.svc.handle_request(
            Request(method=method, params=params, caller_presence_id=caller_presence_id)
        )

    monkeypatch.setattr(cli.SupervisionClient, "call", call)
    args = [
        "--no-auto-caller",
        "--caller-presence-id",
        case.sup,
        *shlex.split(command)[1:-4],
        "--decision",
        decision,
        "--reason",
        "check",
        *flags,
    ]
    assert cli.main(args) == 0
    reply = json.loads(capsys.readouterr().out)["result"]
    assert reply["remaining_requests"] == []
    assert fake_server.client_responses == [
        {"id": "5", "result": {"decision": decision}}
    ]
    assert list(reply)[-1] == "what_next"
    assert reply["what_next"] == (
        "Nothing else is waiting. End your turn. The worker's Stop will wake you. "
        "No need to look up the worker."
    )
