"""Frame boundaries, interleaved notifications and malformed RPC replies."""

import json
import socket
import struct
import time
from contextlib import contextmanager

import pytest
from denubis_supervision.adapters import codex_connection as rpc


@contextmanager
def connection():
    local, remote = socket.socketpair()
    with local, remote:
        remote.settimeout(2)
        yield rpc.CodexRpcWire(local, time.monotonic() + 3), remote


def frame(obj):
    data = json.dumps(obj).encode()
    assert len(data) < 126
    return bytes([129, len(data)]) + data


@pytest.mark.parametrize(
    ("packet", "reason"),
    [
        (b"\x81\x80", "masked"),
        (b"\x81\x7f" + struct.pack(">Q", 2**32), "incoming frame"),
        (b"\x88\x00", "server closed"),
        (frame([]), "not object"),
        (b"\x81\x01!", "invalid WebSocket"),
    ],
)
def test_invalid_server_frames(packet, reason):
    with connection() as (wire, peer):
        peer.sendall(packet)
        with pytest.raises(rpc.CodexRpcError, match=reason):
            wire.recv_json()


@pytest.mark.parametrize("budget", [None, 1])
def test_ping_in_fragmented_message(budget):
    with connection() as (wire, peer):
        peer.sendall(b"\x01\x01{\x89\x00\x8a\x00\x80\x01}")
        assert wire.recv_json(frame_timeout=budget) == {}
        assert peer.recv(6)[:2] == b"\x8a\x80"
        wire.close()


def test_frame_and_combined_limits(monkeypatch):
    with connection() as (wire, peer):
        wire.send_frame(bytes(65536))
        assert peer.recv(10) == b"\x81\xff" + struct.pack(">Q", 65536)
        monkeypatch.setattr(rpc, "_MAX_FRAME", 1)
        monkeypatch.setattr(rpc, "_MAX_MESSAGE", 1)
        with pytest.raises(rpc.CodexRpcError, match="outgoing"):
            wire.send_frame(b"{}")
        peer.sendall(b"\x01\x01{\x80\x01}")
        with pytest.raises(rpc.CodexRpcError, match="message exceeds"):
            wire.recv_json()


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"x" * 16384, "oversized"),
        (b"HTTP/1.1 400", "requires 101"),
        (b"HTTP/1.1 101\r\nbad", "malformed"),
        (b"HTTP/1.1 101", "invalid Sec"),
    ],
)
def test_upgrade_rejections(data, reason):
    with connection() as (wire, peer):
        peer.sendall(data + b"\r\n\r\n")
        with pytest.raises(rpc.CodexRpcError, match=reason):
            wire.handshake()


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ({"id": False}, "invalid RPC id"),
        ({"id": 1}, "mismatched"),
        ({"id": "sup-1", "result": 1}, "result not object"),
        ({"id": "sup-1", "result": {"data": 1}}, "not a list"),
    ],
)
def test_bad_loaded_reply(reply, reason):
    with connection() as (wire, peer):
        peer.sendall(frame(reply))
        with pytest.raises(rpc.CodexRpcError, match=reason):
            rpc.CodexRpcClient(wire).loaded_threads()


@pytest.mark.parametrize(("pages", "reason"), [(1, "page limit"), (2, "repeated")])
def test_unending_loaded_list(monkeypatch, pages, reason):
    monkeypatch.setattr(rpc, "_MAX_PAGES", pages)
    with connection() as (wire, peer):
        for i in range(pages):
            peer.sendall(
                frame({"id": f"sup-{i + 1}", "result": {"nextCursor": "again"}})
            )
        with pytest.raises(rpc.CodexRpcError, match=reason):
            rpc.CodexRpcClient(wire).loaded_threads()


def test_only_a_persons_conversations_are_the_users():
    """A server also holds its sub-agents, and what other plugins start in it."""
    threads = {
        "old": {},
        "user": {"threadSource": "user", "parentThreadId": None},
        "helper": {"threadSource": "carry_on_review"},
        "agent": {"threadSource": "subagent", "parentThreadId": "user"},
        "child": {"threadSource": "user", "parentThreadId": "x"},
        "closed": None,
        "last": {"threadSource": None},
    }
    with connection() as (wire, peer):
        answers = [{"result": {"data": list(threads)}}] + [
            {"error": {"message": "thread not loaded"}}
            if thread is None
            else {"result": {"thread": thread | {"id": name}}}
            for name, thread in threads.items()
        ]
        for number, answer in enumerate(answers, start=1):
            peer.sendall(frame({"id": f"sup-{number}"} | answer))
        assert rpc.CodexRpcClient(wire).user_conversations() == [
            "old",
            "user",
            "last",
        ]


def test_requests_survive_unrelated_resolution_while_waiting():
    with connection() as (wire, peer):
        client = rpc.CodexRpcClient(wire)
        with pytest.raises(rpc.CodexRpcError, match="unsolicited"):
            client.ingest({})
        for message in [
            {"id": 1, "method": "ask", "params": {"threadId": "a"}},
            {"method": "serverRequest/resolved", "params": {"requestId": None}},
            {"id": "sup-1", "result": {"data": ["a"], "nextCursor": "more"}},
            {"id": "sup-2", "result": {"data": ["b"]}},
        ]:
            peer.sendall(frame(message))
        assert client.loaded_threads() == ["a", "b"]
        assert list(client.pending) == [("int", 1)]
        client.drain(0)
        peer.shutdown(socket.SHUT_WR)
        with pytest.raises(rpc.CodexRpcError, match="EOF"):
            client.drain(1)


def test_incomplete_presence_is_unavailable():
    from denubis_supervision.adapters.codex import CodexAdapter

    result = CodexAdapter().tail({"endpoint_addr": "unused"})
    assert result.status == "unavailable"
    assert result.message == "presence missing Codex vendor_session_id"


def test_thread_rollout_and_message_parts():
    from denubis_supervision.adapters.codex_connection import (
        extract_item_text,
        is_empty_thread,
    )

    assert is_empty_thread({"hasRollout": False})
    assert extract_item_text({}) == ""
    assert (
        extract_item_text({"content": [{"text": "one"}, None, {"text": "two"}]})
        == "one\ntwo"
    )


def test_followup_budget_does_not_swallow_disconnect():
    from denubis_supervision.adapters.codex_connection import recv_until_deadline

    with connection() as (wire, peer):
        client = rpc.CodexRpcClient(wire)
        peer.shutdown(socket.SHUT_WR)
        assert recv_until_deadline(client, 0) is None
        with pytest.raises(rpc.CodexRpcError, match="EOF"):
            recv_until_deadline(client, wire.deadline)
    with connection() as (wire, _peer):
        assert (
            recv_until_deadline(rpc.CodexRpcClient(wire), time.monotonic() + 0.02)
            is None
        )


def test_notification_params_must_be_an_object():
    with (
        connection() as (wire, _peer),
        pytest.raises(rpc.CodexRpcError, match="notification params"),
    ):
        rpc.CodexRpcClient(wire).ingest({"method": "notice", "params": []})
