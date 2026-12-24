"""What the supervision record stores, checked through the real Claude hook."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest
from denubis_supervision.adapters.claude import (
    HeldPermissionCoordinator,
    HeldPermissionRequest,
)
from denubis_supervision.build import build_service
from denubis_supervision.client import SupervisionClient
from denubis_supervision.daemon import SupervisionDaemon, _UnixNDJSONServer
from denubis_supervision.protocol import Request, encode_message
from supervision_fake_tmux import FakeTmux
from test_mail_addresses import address_row
from test_supervision_store_contract import store

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator

    from denubis_supervision.protocol import Response
    from denubis_supervision.service import SupervisionService, SupervisionStore

__all__ = ["store"]

HOOK = (
    Path(__file__).resolve().parents[1]
    / "plugins/denubis-external-agents/hooks/supervision-claude.py"
)
TOOL_CALLS = [("PostToolUse", "completion"), ("PostToolUseFailure", "error")]
SESSION = "claude-session"


class Held(NamedTuple):
    entry: HeldPermissionRequest
    proc: subprocess.Popen[str]

    @property
    def waiting(self) -> bool:
        return self.entry.state == "pending"

    def output(self) -> str:
        """What the hook tells Claude once its request is no longer held."""
        out, err = self.proc.communicate(timeout=10)
        assert (self.proc.returncode, err) == (0, "")
        return out


def _call(command: str, agent: str | None = None) -> dict[str, Any]:
    call = {"tool_name": "Bash", "tool_input": {"command": command}}
    return call | ({"agent_id": agent} if agent else {})


class Hub(NamedTuple):
    service: SupervisionService
    client: SupervisionClient
    holds: HeldPermissionCoordinator
    worker: str
    supervisor: str
    claude_states: list[str]

    def bind(self) -> str:
        instance = self.service.start_supervisor_instance(
            self.supervisor, granted_by="human"
        )
        edge = self.service.bind_edge(
            instance["instance_id"], self.worker, mandate="execute"
        )
        return edge["edge_id"]

    def rows(self) -> list[dict[str, Any]]:
        return self.service.store.list_events_for_presence(
            self.worker, wake_only=False, limit=1000
        )

    def start_hook(self, event: str, **payload: Any) -> subprocess.Popen[str]:
        proc = subprocess.Popen(
            [sys.executable, str(HOOK)],
            text=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={
                **os.environ,
                "DENUBIS_SUPERVISION_SOCKET": str(self.client.socket_path),
            },
        )
        assert proc.stdin is not None
        with proc.stdin as stdin:
            json.dump(
                {"hook_event_name": event, "session_id": SESSION, **payload}, stdin
            )
        proc.stdin = None
        return proc

    def hook(self, event: str, **payload: Any) -> None:
        proc = self.start_hook(event, **payload)
        assert proc.communicate(timeout=10) == ("", "")
        assert proc.returncode == 0

    @contextmanager
    def held(self, call: dict[str, Any]) -> Generator[Held]:
        """Hold a call through the real hook, as Claude does while it asks."""
        before = {row["request_id"] for row in self.holds.list_pending()}
        proc = self.start_hook("PermissionRequest", **call)
        try:
            assert _until(lambda: len(self.holds.list_pending()) > len(before))
            [new] = [
                row["request_id"]
                for row in self.holds.list_pending()
                if row["request_id"] not in before
            ]
            entry = self.holds.get(new)
            assert entry is not None
            yield Held(entry, proc)
        finally:
            proc.kill()
            proc.communicate(timeout=10)


@pytest.fixture
def hub(store: SupervisionStore, tmp_path: Path) -> Iterator[Hub]:
    claude_states: list[str] = []
    inbox = tmp_path / "worker.inbox"
    inbox.touch()
    service = build_service(
        tmp_path / "hub.sock",
        store,
        tmux=FakeTmux(100, {"%1": ("@1", 201), "%2": ("@1", 202)}),
        claude_state_checker=lambda _: claude_states[0] if claude_states else None,
    )
    assert isinstance(service.permission_coordinator, HeldPermissionCoordinator)
    supervisor, worker = (
        service.register_presence(
            harness=harness,
            project_realpath=str(tmp_path),
            tmux_server_pid=100,
            tmux_window="@1",
            tmux_pane=f"%{number}",
            pid=200 + number,
            vendor_session_id=session,
            endpoint_addr=endpoint,
        )["presence_id"]
        for number, harness, session, endpoint in (
            (1, "codex", "lead", None),
            (2, "claude", SESSION, str(inbox)),
        )
    )
    daemon = SupervisionDaemon(tmp_path / "hub.sock", service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    daemon.wait_until_ready(timeout=5)
    try:
        yield Hub(
            service,
            SupervisionClient(daemon.socket_path),
            service.permission_coordinator,
            worker,
            supervisor,
            claude_states,
        )
    finally:
        daemon.shutdown()
        thread.join(timeout=5)


@pytest.mark.parametrize("supervised", [True, False])
def test_a_hundred_large_tool_calls_add_no_row(
    hub: Hub, monkeypatch: pytest.MonkeyPatch, supervised: bool
) -> None:
    if supervised:
        hub.bind()
    handle = hub.service.handle_request_with_context
    accepted: list[str] = []

    def count(request: Request) -> tuple[Response, str | None]:
        response, caller = handle(request)
        if response.ok:
            accepted.append(request.method)
        return response, caller

    monkeypatch.setattr(hub.service, "handle_request_with_context", count)

    def call(number: int) -> None:
        event, _ = TOOL_CALLS[number % 2]
        hub.hook(
            event,
            tool_name="Read",
            tool_input={"file_path": f"/tmp/{number}"},
            tool_response="x" * 100_000,
        )

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(call, range(100)))
    # The hook reports no failure, and may leave before the service has answered.
    deadline = time.monotonic() + 5
    while len(accepted) < 100 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert accepted == ["record_event"] * 100
    assert hub.rows() == []


@pytest.mark.parametrize("supervised", [True, False])
@pytest.mark.parametrize(("event", "kind"), TOOL_CALLS)
def test_the_installed_hooks_payload_is_discarded(
    hub: Hub, supervised: bool, event: str, kind: str
) -> None:
    """Sessions keep the hook they started with, which still sends tool output."""
    if supervised:
        hub.bind()
    reply = hub.client.call(
        "record_event",
        {
            "producer_key": f"claude:{SESSION}:{event}:call-1",
            "vendor_session_id": SESSION,
            "kind": kind,
            "vendor_turn_id": None,
            "payload_json": {
                "session_id": SESSION,
                "hook_event": event,
                "tool_name": "Read",
                "tool_response": "x" * 100_000,
            },
        },
    )
    assert reply.ok, reply.error
    assert hub.rows() == []


@pytest.mark.parametrize("event", [event for event, _ in TOOL_CALLS])
def test_another_calls_end_leaves_a_held_request_answerable(
    hub: Hub, event: str
) -> None:
    hub.bind()
    with (
        hub.held(_call("deploy")) as main,
        hub.held(_call("deploy", "helper")) as helper,
    ):
        for other in (
            _call("ls", "helper"),
            _call("ls", "another"),
            _call("deploy", "another"),
            _call("ls"),
        ):
            hub.hook(event, **other, tool_use_id="toolu_other")
        assert main.waiting and helper.waiting
        assert hub.holds.resolve(helper.entry.request_id, decision="allow")
        assert '"behavior": "allow"' in helper.output()
        assert main.waiting
        # Larger than the daemon reads in one request, so it must stay in the session.
        hub.hook(event, **_call("deploy"), tool_response="x" * 2_000_000)
        assert main.output() == ""
        assert main.entry.state == "retired"


def test_a_finish_ends_only_the_oldest_of_identical_calls(hub: Hub) -> None:
    hub.bind()
    with hub.held(_call("deploy")) as first, hub.held(_call("deploy")) as second:
        hub.hook("PostToolUse", **_call("deploy"))
        assert first.output() == ""
        assert first.entry.state == "retired"
        assert second.waiting
        hub.hook("PostToolUse", **_call("deploy"))
        assert second.output() == ""
        assert second.entry.state == "retired"


def test_a_finished_call_is_no_longer_put_to_the_supervisor(hub: Hub) -> None:
    """After a Yes in the pane the request stays listed only until the call ends."""
    edge = hub.bind()

    def listed() -> tuple[int, int]:
        [worker] = hub.service.list_workers(hub.supervisor)["workers"]
        inspected = hub.client.call("inspect_edge", {"edge_id": edge}).result or {}
        return len(worker["requests"]), len(inspected["pending_approvals"])

    with hub.held(_call("deploy")) as held:
        assert listed() == (1, 1)
        hub.hook("PostToolUse", **_call("deploy"))
        assert held.output() == ""
    assert listed() == (0, 0)
    [row] = hub.rows()
    assert row["kind"] == "permission_request"
    wake = hub.service.events.event_wake(row)
    assert json.loads(wake.split(" request=", 1)[1])["can_answer"] is False


@pytest.mark.parametrize("asks_as", ["helper", None])
def test_an_idle_parent_leaves_its_helpers_request_answerable(
    hub: Hub, asks_as: str | None
) -> None:
    """Whether or not Claude says in the request which agent asks."""
    hub.bind()
    hub.claude_states[:] = ["blocked"]
    with hub.held(_call("deploy", asks_as)) as helper:
        time.sleep(0.15)
        hub.claude_states[:] = ["idle"]
        hub.hook("PostToolUse", **_call("ls", "another"))
        hub.hook("Stop")
        time.sleep(0.15)
        assert helper.waiting
        assert hub.holds.resolve(helper.entry.request_id, decision="allow")
        assert '"behavior": "allow"' in helper.output()
    [asked] = [row for row in hub.rows() if row["kind"] == "permission_request"]
    assert asked["payload_json"].get("agent_id") == asks_as


def test_a_no_in_the_pane_ends_only_the_request_whose_hook_it_stops(hub: Hub) -> None:
    """Claude cancels the hook of a refused call and lets an accepted call's run on."""
    hub.bind()
    with hub.held(_call("one")) as refused, hub.held(_call("two")) as other:
        refused.proc.kill()
        assert _until(lambda: refused.entry.state == "retired")
        assert other.waiting


@pytest.mark.parametrize(("event", "kind"), TOOL_CALLS)
def test_a_report_that_names_no_call_ends_no_request(
    hub: Hub, event: str, kind: str
) -> None:
    """Sessions keep the hook they started with, which does not name the call."""
    edge = hub.bind()
    unnamed = hub.holds.register_pending(
        "unnamed", presence_id=hub.worker, edge_id=edge, tool_name="Bash"
    )
    with hub.held(_call("deploy")) as named:
        _tell(hub, kind, f"claude:{SESSION}:{event}:1", tool_name="Bash")
        assert unnamed.state == "pending"
        assert named.waiting


@pytest.mark.parametrize(("event", "kind"), TOOL_CALLS)
def test_the_hook_sends_no_text_of_a_tool_call(
    hub: Hub, monkeypatch: pytest.MonkeyPatch, event: str, kind: str
) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        hub.service, "record_event", lambda **params: sent.append(params) or {}
    )
    hub.hook(
        event,
        cwd="/tmp",
        tool_name="Read",
        tool_input={"file_path": "/tmp/a"},
        tool_response="text",
        error="text",
    )
    [params] = sent
    key = params.pop("producer_key")
    assert key.startswith(f"claude:{SESSION}:{event}:")
    payload = params.pop("payload_json")
    assert list(payload) == ["call"]
    assert re.fullmatch("[0-9a-f]{64}", payload["call"])
    assert params == {"vendor_session_id": SESSION, "kind": kind}


def test_the_record_has_no_field_that_nothing_reads(hub: Hub) -> None:
    store = hub.service.store
    edge = hub.bind()
    dispatch = hub.service.create_dispatch(
        edge, mandate="execute", subject="s", prompt_text="p", deliver=False
    )
    hub.hook("Stop")
    worker = store.get_presence(hub.worker)
    assert worker is not None
    kept = {
        "participants": address_row(store, worker["address"]),
        "participant_presence": worker,
        "dispatches": store.get_dispatch(dispatch["dispatch_id"]),
        "events": hub.rows()[0],
    }
    unread = {
        "participants": {"created_at"},
        "participant_presence": {"proc_start"},
        "dispatches": {"prompt_sha256", "created_at"},
        "events": {"observed_at"},
    }
    assert {name: unread[name] & set(row or ()) for name, row in kept.items()} == {
        name: set() for name in unread
    }


def _tell(hub: Hub, kind: str, key: str, **payload: Any) -> dict[str, Any]:
    reply = hub.client.call(
        "record_event",
        {
            "producer_key": key,
            "presence_id": hub.worker,
            "kind": kind,
            "payload_json": payload,
        },
    )
    assert reply.ok and reply.result is not None, reply.error
    return reply.result


def _wait(hub: Hub, **params: Any) -> dict[str, Any]:
    reply = hub.client.call(
        "wait_presence_event",
        {"presence_id": hub.worker, "timeout": 0, **params},
        io_timeout=10,
    )
    assert reply.ok and reply.result is not None, reply.error
    return reply.result


@pytest.mark.parametrize("supervised", [True, False])
def test_only_a_supervised_stop_keeps_its_text(hub: Hub, supervised: bool) -> None:
    if supervised:
        hub.bind()
    hub.hook("Stop", last_assistant_message="the last words")
    [row] = hub.rows()
    assert row["kind"] == "stop"
    assert ("the last words" in json.dumps(row)) is supervised
    assert bool(row["payload_json"]) is supervised


@pytest.mark.parametrize(
    ("kind", "key", "payload"),
    [
        ("permission_request", "claude:request", {"tool_input": {"command": "ls"}}),
        ("completion", "codex:turn", {}),
        ("session_start", "codex:start", {}),
        ("stop", "agy:stop:continuing", {"continuationActive": True}),
    ],
)
def test_an_unsupervised_event_no_wait_returns_adds_no_row(
    hub: Hub, kind: str, key: str, payload: dict[str, Any]
) -> None:
    reply = _tell(hub, kind, key, **payload)
    assert reply["stored"] is False
    assert hub.rows() == []


def test_an_unstored_event_still_wakes_a_waiting_caller(
    hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    changed = hub.service.events.condition
    sleeps = threading.Semaphore(0)
    sleep = changed.wait

    def counted(timeout: float | None = None) -> bool:
        sleeps.release()
        return sleep(timeout)

    monkeypatch.setattr(changed, "wait", counted)
    with ThreadPoolExecutor(1) as pool:
        waiter = pool.submit(_wait, hub, timeout=5)
        assert sleeps.acquire(timeout=2)
        _tell(hub, "permission_request", "claude:request")
        assert sleeps.acquire(timeout=2), "the waiter did not look again"
        assert hub.rows() == []
        stop = _tell(hub, "stop", "claude:stop")
        assert waiter.result(timeout=2)["event"]["event_id"] == stop["event_id"]


def test_a_cursor_from_an_unsupervised_stop_finds_the_next_one(hub: Hub) -> None:
    first = _tell(hub, "stop", "claude:first")
    assert _wait(hub)["event"]["event_id"] == first["event_id"]
    _tell(hub, "permission_request", "claude:between")
    assert _wait(hub, after_event_id=first["event_id"])["event"] is None
    second = _tell(hub, "error", "codex:second")
    found = _wait(hub, after_event_id=first["event_id"])["event"]
    assert (found["event_id"], found["kind"]) == (second["event_id"], "error")


def _until(done: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + 5
    while not done() and time.monotonic() < deadline:
        time.sleep(0.01)
    return done()


@pytest.fixture
def busy(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> Iterator[threading.Event]:
    """Keep the service from accepting connections until the event is set."""
    release, held = threading.Event(), threading.Event()
    accept = _UnixNDJSONServer.process_request

    def wait_then_accept(server: _UnixNDJSONServer, *connection: Any) -> None:
        held.set()
        release.wait(10)
        accept(server, *connection)

    monkeypatch.setattr(_UnixNDJSONServer, "process_request", wait_then_accept)
    with socket.socket(socket.AF_UNIX) as first:
        first.connect(str(hub.client.socket_path))
        assert held.wait(5)
        yield release
        release.set()


def test_a_stop_sent_in_a_burst_is_not_lost(hub: Hub, busy: threading.Event) -> None:
    hub.bind()
    burst = [socket.socket(socket.AF_UNIX) for _ in range(64)]
    try:
        for connection in burst:
            connection.settimeout(0.35)
            connection.connect_ex(str(hub.client.socket_path))
        hub.hook("Stop")
    finally:
        for connection in burst:
            connection.close()
    busy.set()
    assert _until(lambda: [row["kind"] for row in hub.rows()] == ["stop"])


@pytest.mark.parametrize("leaves", ["in the queue", "while its wakes are prepared"])
def test_a_stop_whose_hook_has_gone_leaves_the_wake_for_the_next(
    hub: Hub, busy: threading.Event, monkeypatch: pytest.MonkeyPatch, leaves: str
) -> None:
    edge = hub.bind()
    worker_stop = hub.service.record_event(
        producer_key="claude:worker-stop", kind="stop", presence_id=hub.worker
    )
    supervisor_stop = {"kind": "stop", "vendor_session_id": "lead"}
    late = Request("record_event", supervisor_stop | {"producer_key": "codex:late"})
    handle, handled = hub.service.handle_request_with_context, threading.Event()
    prepare = hub.service.store.pending_wakes

    def handle_late(request: Request) -> tuple[Response, str | None]:
        try:
            return handle(request)
        finally:
            handled.set()

    def leave_then_prepare(owner: str) -> list[dict[str, Any]]:
        gone.close()
        return prepare(owner)

    with socket.socket(socket.AF_UNIX) as gone, monkeypatch.context() as patch:
        patch.setattr(hub.service, "handle_request_with_context", handle_late)
        patch.setattr(hub.service.store, "pending_wakes", leave_then_prepare)
        gone.connect(str(hub.client.socket_path))
        gone.sendall(encode_message(late).encode())
        if leaves == "in the queue":
            gone.close()
        busy.set()
        assert handled.wait(5)
    reply = hub.client.call(
        "record_event", supervisor_stop | {"producer_key": "codex:next"}
    )
    assert reply.ok and reply.result, reply
    wake = reply.result["pending_wake"]
    assert edge in wake and worker_stop["event_id"] in wake
