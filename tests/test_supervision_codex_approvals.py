"""Approval targets, refusal details and messages received during an approval."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.adapters.codex_approvals import (
    _scan_post_approval_events,
    _validate_approval_mandate,
    _watched_approval_error,
    check_affirmable,
    command_outside_paths,
    format_pending_approval,
    parse_vendor_request_id,
)
from denubis_supervision.adapters.codex_connection import CodexRpcClient, CodexRpcWire

COMMAND = "item/commandExecution/requestApproval"
FILE = "item/fileChange/requestApproval"


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"paths": [{}]}, "file approval has no verified target paths"),
        (
            {"files": ["x", {"filePath": "y"}, None]},
            "file approval has a relative target without a verified cwd",
        ),
        ({"changes": [{}]}, "file approval has an unresolved target path"),
        (
            {"changes": [{"path": "x", "kind": {"move_path": " "}}]},
            "file approval has an unresolved target path",
        ),
        (
            {"cwd": "/other", "path": "x"},
            "approval cwd '/other' is outside mandate cwd_root '/repo'",
        ),
        ({"cwd": "/repo", "paths": ["x", {"filePath": "y"}]}, None),
    ],
)
def test_file_targets(fields, reason):
    assert (
        check_affirmable(
            {"method": FILE, "params": {"availableDecisions": ["accept"], **fields}},
            "/repo",
        )
        == reason
    )


@pytest.mark.parametrize(
    ("method", "fields", "reason"),
    [
        ("other", {}, "request is not a plain command or file approval"),
        (COMMAND, {"kind": "other"}, "non-command approval requires human handling"),
        (COMMAND, {}, "command approval has no command text"),
    ],
)
def test_unanswerable(method, fields, reason):
    assert check_affirmable({"method": method, "params": fields}, "/repo") == reason


def test_command_wrappers_and_unreadable_commands():
    assert command_outside_paths({}, "/repo") is None
    assert command_outside_paths({"method": COMMAND, "params": {}}, "/repo") is None
    req = {
        "method": COMMAND,
        "params": {
            "cwd": "/repo",
            "command": "true ; sh -x ; sh -x -c 'cat /other/a'; "
            "echo 'read /dev/null /other/b';",
        },
    }
    assert (
        command_outside_paths(req, "/repo")
        == "Outside the folder and temporary directories: /other/a, /other/b"
    )


def test_naive_grant_expiry_and_odd_requests():
    grant = {
        "supervisor_harness": "agy",
        "supervisee_harness": "codex",
        "task_statement": "test",
        "cwd_root": "/repo",
        "expires_at": "2000-01-01T00:00:00",
    }
    assert _validate_approval_mandate(grant) == (False, "approval_mandate has expired")
    assert parse_vendor_request_id(2) == 2
    assert parse_vendor_request_id("false") == "false"
    assert format_pending_approval({"params": None})["thread_id"] is None
    assert (
        _watched_approval_error(OSError("lost"), human_override=False).status
        == "refused"
    )


def test_followup_skips_other_threads_and_empty_items():
    events = [
        {"method": "item/completed", "params": {"threadId": tid, "item": item}}
        for tid, item in [
            ("other", {"type": "agentMessage", "text": "wrong"}),
            ("worker", {}),
            ("worker", {"type": "agentMessage"}),
        ]
    ]
    assert _scan_post_approval_events(events, "worker") == ("continue", None)
    events.append({"method": "turn/completed", "params": {"threadId": "worker"}})
    assert _scan_post_approval_events(events, "worker") == ("done", None)


def test_human_projection_requires_known_edge_and_thread(monkeypatch):
    adapter = CodexAdapter()
    assert adapter.human_approval_requests({}, edge_id="e") == []
    row = {"occurrence": "one"}
    watcher = SimpleNamespace(
        list_pending=lambda *args, **kwargs: [row], is_alive=lambda: True
    )
    monkeypatch.setitem(adapter._watchers, "sock", watcher)
    presence = {
        "presence_id": "p",
        "endpoint_addr": "sock",
        "vendor_session_id": "worker",
    }
    assert adapter.human_approval_requests(presence, edge_id=lambda _: None) == []
    result = adapter.human_answer_approval(
        presence,
        edge_id="e",
        request_id=json.dumps(["p", "e", 1, "one"]),
        decision="accept",
        resolve_edge=lambda _: "other",
    )
    assert result.message == "approval belongs to another binding"


def test_unsupported_human_request_and_missing_watcher():
    adapter = CodexAdapter()
    result = adapter._approvals._validate_pending_approval(
        {"method": "unknown"},
        belongs=True,
        request_id="1",
        decision="accept",
        cwd_root="",
        human_override=True,
    )
    assert result is not None
    assert result.message == "request is not a supported command or file approval"
    assert (
        adapter.approve(
            {"endpoint_addr": "s", "vendor_session_id": "t"},
            request_id="1",
            decision="accept",
            human_override=True,
        ).message
        == "approval watcher is unavailable"
    )


def test_direct_approval_barrier_and_followup():
    adapter = CodexAdapter()
    wire = Mock(spec=CodexRpcWire)
    wire.recv_json.return_value = {"id": "sup-1", "result": {}}
    client = CodexRpcClient(wire)
    assert (
        adapter._approvals._send_approval_and_capture(
            client,
            thread_id="t",
            request_id="1",
            pending={},
            key=("int", 1),
            decision="accept",
        ).message
        == "approval request was already resolved before response"
    )
    events = iter(
        [
            {"method": "other"},
            {
                "method": "serverRequest/resolved",
                "params": {"threadId": "t", "requestId": 1},
            },
            {
                "method": "item/completed",
                "params": {
                    "threadId": "t",
                    "item": {"type": "agentMessage", "text": "done"},
                },
            },
        ]
    )
    wire.deadline = float("inf")
    wire.recv_json.side_effect = events
    idx = adapter._approvals._wait_request_resolved(client, "t", ("int", 1), 0)
    assert idx == 2
    assert adapter._approvals._capture_post_approval_message(client, "t", idx) == "done"


def test_unsubscribed_reader_falls_back_to_direct_empty_thread(monkeypatch):
    from denubis_supervision.adapters.codex_watcher import CodexSocketWatcher

    adapter = CodexAdapter()
    watcher = CodexSocketWatcher("sock", "t")
    monkeypatch.setattr(watcher, "is_alive", lambda: True)
    monkeypatch.setitem(adapter._watchers, "sock", watcher)
    client = Mock(spec=CodexRpcClient, wire=Mock(), pending={}, events=[])
    client.call.return_value = {"thread": {"turns": []}}
    connection = Mock(return_value=(Mock(), client))
    monkeypatch.setattr(
        "denubis_supervision.adapters.codex_approvals.connect", connection
    )
    presence = {"endpoint_addr": "sock", "vendor_session_id": "t"}
    result = adapter.pending_approvals(presence)
    assert result.payload == {"thread_id": "t", "pending": []}
    client.call.assert_called_once_with("thread/read", {"threadId": "t"})
    grant = {
        "supervisor_harness": "claude",
        "supervisee_harness": "codex",
        "task_statement": "check",
        "cwd_root": "/repo",
        "expires_at": "2999-01-01",
    }
    reply = adapter.approve(
        presence, request_id="1", decision="decline", approval_mandate=grant
    )
    assert reply.message == "approval request_id is stale or belongs to another thread"
    assert connection.call_count == 2


def test_expired_followup_returns_no_message():
    adapter = CodexAdapter()
    client = Mock(spec=CodexRpcClient, wire=Mock(deadline=0), events=[])
    assert adapter._approvals._capture_post_approval_message(client, "t", 0) is None


def test_lost_approval_does_not_fall_back_to_new_connection():
    adapter = CodexAdapter()
    watcher = Mock()
    watcher.get_pending.return_value = None
    watcher.unavailable_approval.return_value = "lost"
    adapter._watchers["s"] = watcher
    result = adapter.approve(
        {"endpoint_addr": "s", "vendor_session_id": "t"},
        request_id="1",
        decision="decline",
        approval_mandate={
            "task_statement": "check",
            "cwd_root": "/repo",
            "supervisor_harness": "agy",
            "supervisee_harness": "codex",
            "expires_at": "2099-01-01T00:00:00Z",
        },
    )
    assert result.status == "refused"
    assert result.message == "lost"


def test_rejected_turn_is_not_uncertain(monkeypatch):
    from denubis_supervision.adapters.codex_connection import CodexRpcError

    client = Mock()
    client.call.side_effect = [
        {"thread": {"status": {"type": "idle"}, "turns": []}},
        CodexRpcError("refused", "bad input"),
    ]
    monkeypatch.setattr(
        "denubis_supervision.adapters.codex.connect", lambda *_: (Mock(), client)
    )
    result = CodexAdapter().send(
        {"endpoint_addr": "s", "vendor_session_id": "t"},
        dispatch_id="d",
        prompt_text="check",
        mandate="execute",
    )
    assert client.call.call_args.args[0] == "turn/start"
    assert result.status == "refused"
    assert result.message == "bad input"
