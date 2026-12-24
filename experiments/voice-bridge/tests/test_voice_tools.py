"""Exercise bridge routing and approval lifetimes without a Gemini connection."""

from __future__ import annotations

import asyncio
import hashlib
import json
import queue
import threading
from contextlib import asynccontextmanager, suppress
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision.adapters.agy import AgyAdapter
from denubis_supervision.client import SupervisionClient
from denubis_supervision.daemon import EphemeralSecretStore, SupervisionDaemon
from denubis_supervision.protocol import ErrorCode, Response
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.tmux import PaneMembership, TmuxController
from voice_bridge.tools import Tools

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Mapping
    from pathlib import Path

type Payload = dict[str, Any]
type Call = tuple[str, Payload, float | None]


def presence(pid: str, **details: Any) -> Payload:
    return {
        "presence_id": pid,
        "harness": "agy",
        "ended_at": None,
        "project_realpath": f"/projects/project-{pid}",
        "vendor_session_id": f"conversation-{pid}",
        "endpoint_addr": "127.0.0.1:49500",
        **details,
    }


def approval(pid: str = "a", request_id: str = "occurrence-1", **row: Any) -> Payload:
    return {
        "harness": "agy",
        "presence_id": pid,
        "request_id": request_id,
        "tool_name": "run_command",
        "project": f"project-{pid}",
        "command_or_path": "git status",
        "approver_reason": "Review status",
        "can_answer": True,
        "age_seconds": 1,
        **row,
    }


def _event(kind: str | None = None) -> Payload:
    return {"event": {"kind": kind} if kind else None, "timed_out": kind is None}


class FakeHub(SupervisionClient):
    def __init__(self) -> None:
        super().__init__("unused-fake.sock")
        self.presences = [presence("a"), presence("b")]
        self.approvals: list[Payload] = []
        self.epoch = 7
        self.online = True
        self.answer_error: str | None = None
        self.calls: list[Call] = []
        self.called: queue.Queue[Call] = queue.Queue()
        self.digests: queue.Queue[None] = queue.Queue()
        self.stops: queue.Queue[Payload] = queue.Queue()
        self.events: queue.Queue[Payload] = queue.Queue()
        self.replies: dict[str, list[Payload]] = {}
        self.questions: list[Payload] = []
        self.baseline_step = 4
        self.baseline_event = "previous-stop"
        self.advance_clock: Callable[[], None] | None = None

    def call(
        self,
        method: str,
        params: Payload | None = None,
        *,
        caller_presence_id: str | None = None,
        io_timeout: float | None = None,
    ) -> Response:
        assert caller_presence_id is None
        assert threading.current_thread() is not threading.main_thread()
        params = params or {}
        call = (method, params, io_timeout)
        self.calls.append(call)
        self.called.put(call)
        if not self.online:
            return Response.failure("fake", ErrorCode.SERVICE_UNAVAILABLE, "offline")
        if method == "human_answer_approval" and self.answer_error:
            return Response.failure("fake", self.answer_error, "uncertain")
        return Response.success("fake", self._response(method, params))

    def _response(self, method: str, params: Payload) -> Payload:
        match method:
            case "status" | "ping":
                health: Payload = {"daemon_epoch": self.epoch}
                if method == "status":
                    health["presences"] = list(self.presences)
                return health
            case "read_presence_replies":
                return self._reply_page(params)
            case "send_presence_message":
                return {
                    "ok": True,
                    "conversation_id": f"conversation-{params['presence_id']}",
                    "baseline_step_index": self.baseline_step,
                    "baseline_event_id": self.baseline_event,
                }
            case "wait_presence_event":
                return self._wait(params)
            case "list_human_approvals":
                items = list(self.approvals)
                fingerprint = hashlib.sha256(
                    json.dumps(items, sort_keys=True).encode()
                ).hexdigest()
                return {"pending": items, "approval_fingerprint": fingerprint}
            case "human_answer_approval":
                self.approvals = [
                    row
                    for row in self.approvals
                    if row["request_id"] != params["request_id"]
                ]
                return {"settled": True, "status": "confirmed"}
            case _:
                raise AssertionError(method)

    def _reply_page(self, params: Payload) -> Payload:
        pid = params["presence_id"]
        replies = self.replies.get(pid, [])
        cursor, limit = params["after_step_index"], params["limit"]
        page = (
            replies[-limit:]
            if cursor is None
            else [item for item in replies if item["step_index"] > cursor][:limit]
        )
        return {
            "conversation_id": f"conversation-{pid}",
            "latest_step_index": replies[-1]["step_index"] if replies else -1,
            "replies": page,
            "messages": page,
            "latest_event_id": "cursor",
            "truncated": False,
            "pending_questions": list(self.questions),
        }

    def _wait(self, params: Payload) -> Payload:
        if "approval_fingerprint" in params:
            self.digests.get(timeout=3)
            return _event()
        if params["timeout"] == 5.0:
            return self.stops.get(timeout=3)
        if self.advance_clock is not None:
            self.advance_clock()
        return self.events.get(timeout=3)


class Observer:
    def __init__(self) -> None:
        self.notices: asyncio.Queue[Payload] = asyncio.Queue()
        self.frames: asyncio.Queue[Payload] = asyncio.Queue()

    async def notify(
        self, data: Payload, *, valid: Callable[[], bool] | None = None
    ) -> None:
        if valid is None or valid():
            await self.notices.put(data)

    async def output(self, data: Payload) -> None:
        await self.frames.put(data)

    async def frame(self, kind: str, **expected: Any) -> Payload:
        async with asyncio.timeout(2):
            while True:
                frame = await self.frames.get()
                if frame["type"] == kind and all(
                    frame[k] == v for k, v in expected.items()
                ):
                    return frame

    def tools(self, hub: SupervisionClient, **options: Any) -> Tools:
        return Tools(hub, self.notify, self.output, **options)


async def _call(tools: Tools, name: str, **args: Any) -> Payload:
    return await tools.dispatch(name, args)


@asynccontextmanager
async def _pump(tools: Tools, hub: FakeHub) -> AsyncGenerator[None]:
    task = asyncio.create_task(tools.pump())
    try:
        yield
    finally:
        task.cancel()
        hub.stops.put(_event())
        hub.digests.put(None)
        with suppress(asyncio.CancelledError):
            await task


async def _rpc_reached(hub: FakeHub, method: str, **params: Any) -> Call:
    while True:
        call = await asyncio.to_thread(hub.called.get, True, 2)
        if call[0] == method and all(
            call[1].get(key) == value for key, value in params.items()
        ):
            return call


async def _select(tools: Tools, ref: str = "a") -> Payload:
    result = await tools.select_session(ref)
    assert "session" in result, result
    return result


async def _answer(tools: Tools, ref: str, decision: str = "accept") -> Payload:
    return await tools.answer_approval(ref, decision)


def test_sessions_filter_with_one_rpc_and_stable_ambiguous_labels() -> None:
    async def scenario() -> None:
        hub = FakeHub()
        hub.presences = [
            presence("a", project_realpath="/one/repo"),
            presence("b", project_realpath="/two/repo"),
            presence("ended", ended_at="previously"),
            presence("no-endpoint", endpoint_addr=None),
            presence("no-conversation", vendor_session_id=""),
            presence("claude", harness="claude"),
        ]
        tools = Observer().tools(hub)
        try:
            first = await tools.refresh()
            assert hub.calls.count(("status", {}, None)) == 1
            assert [
                (item["session_ref"], item["project"]) for item in first["sessions"]
            ] == [("#1", "repo"), ("#2", "repo")]
            ambiguous = await tools.select_session("repo")
            assert ambiguous["status"] == "refused"
            assert tools.snapshot()["selected_session"] is None

            hub.presences.reverse()
            second = await tools.refresh()
            assert second["sessions"] == list(reversed(first["sessions"]))
            selected = await _select(tools, "a")
            assert selected["session"]["presence_id"] == "a"
            reads = [call for call in hub.calls if call[0] == "read_presence_replies"]
            assert reads == [
                (
                    "read_presence_replies",
                    {"presence_id": "a", "after_step_index": None, "limit": 8},
                    None,
                )
            ]
        finally:
            tools.close()

    asyncio.run(scenario())


def test_turn_captures_selection_refuses_overlap_pages_and_announces_once() -> None:
    async def scenario() -> None:
        hub, observer = FakeHub(), Observer()
        tools = observer.tools(hub)
        try:
            await _select(tools)
            captured = tools.dispatch("send_to_session", {"message": "Start"})
            await _select(tools, "b")
            turn = asyncio.ensure_future(captured)
            wait = await _rpc_reached(
                hub, "wait_presence_event", presence_id="a", timeout=25
            )
            assert wait[1:] == (
                {
                    "presence_id": "a",
                    "after_event_id": "previous-stop",
                    "timeout": 25.0,
                },
                30.0,
            )
            await _select(tools)
            hub.approvals = [approval(), approval(pid="b", request_id="occurrence-2")]
            status = await _call(tools, "check_session_status")
            assert status["in_flight"] and "pending_approval_count" not in status

            hub.questions = [
                {"step_index": 2, "questions": [{"question": "Old?"}]},
                {
                    "step_index": 6,
                    "questions": [{"question": "Which?", "options": ["A"]}],
                },
            ]
            hub.events.put(_event())
            notice = await asyncio.wait_for(observer.notices.get(), 2)
            assert notice == {
                "type": "pending_questions",
                "session": status["session"],
                "questions": [{"question": "Which?", "options": ["A"]}],
            }
            duplicate = await _call(tools, "send_to_session", message="Overlap")
            assert duplicate["status"] == "refused"
            assert "in progress" in duplicate["message"]

            await _rpc_reached(hub, "wait_presence_event", presence_id="a", timeout=25)
            hub.events.put(_event())
            await _rpc_reached(hub, "wait_presence_event", presence_id="a", timeout=25)
            assert observer.notices.empty()
            hub.replies["a"] = [
                {"step_index": index, "content": f"reply-{index}"}
                for index in range(1, 29)
            ]
            hub.events.put(_event("stop"))
            result = await asyncio.wait_for(turn, 2)
            assert result["status"] == "replies_observed"
            assert "attribution uncertain" in result["message"]
            assert [item["step_index"] for item in result["replies"]] == list(
                range(5, 29)
            )
            assert [
                params["after_step_index"]
                for method, params, _ in hub.calls
                if method == "read_presence_replies"
                and params["after_step_index"] is not None
            ] == [4, 4, 4, 14, 24]
            assert [
                params
                for method, params, _ in hub.calls
                if method == "send_presence_message"
            ] == [{"presence_id": "a", "content": "Start"}]
            assert not tools.snapshot()["in_flight"]
        finally:
            hub.events.put(_event("stop"))
            tools.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("kind", "expected"), [("error", "turn_error"), ("stop", "no_reply")]
)
def test_turn_reports_error_or_missing_reply(kind: str, expected: str) -> None:
    async def scenario() -> None:
        hub = FakeHub()
        tools = Observer().tools(hub)
        try:
            await _select(tools)
            hub.events.put(_event(kind))
            result = await _call(tools, "send_to_session", message="Go")
            assert result["status"] == expected
        finally:
            tools.close()

    asyncio.run(scenario())


def test_turn_deadline_keeps_one_send_and_releases_slot() -> None:
    async def scenario() -> None:
        hub = FakeHub()
        now = 0.0

        def advance() -> None:
            nonlocal now
            now += 25

        hub.advance_clock = advance
        tools = Observer().tools(hub, clock=lambda: now)
        try:
            await _select(tools)
            for _ in range(24):
                hub.events.put(_event())
            assert (await _call(tools, "send_to_session", message="Go"))[
                "status"
            ] == "deadline"
            assert now == 600
            assert (
                len([call for call in hub.calls if call[0] == "wait_presence_event"])
                == 24
            )
            assert (
                len([call for call in hub.calls if call[0] == "send_presence_message"])
                == 1
            )
            assert not tools.snapshot()["in_flight"]
        finally:
            tools.close()

    asyncio.run(scenario())


def test_mid_turn_approvals_only_reach_browser() -> None:
    async def scenario() -> None:
        hub, observer = FakeHub(), Observer()
        tools = observer.tools(hub)
        try:
            async with _pump(tools, hub):
                await observer.frame("state", hub_online=True)
                await observer.frame("approvals", pending=[])
                await _select(tools)
                turn = asyncio.create_task(
                    _call(tools, "send_to_session", message="Go")
                )
                await _rpc_reached(
                    hub, "wait_presence_event", presence_id="a", timeout=25
                )
                hub.approvals = [approval()]
                hub.digests.put(None)
                notice = await observer.frame("approvals")
                assert notice["pending"][0]["approval_ref"] == "#1"
                assert "pending_approvals" not in tools.snapshot()
                assert observer.notices.empty()
                for name in (
                    "list_sessions",
                    "select_session",
                    "answer_approval",
                    "list_pending_approvals",
                ):
                    assert (await _call(tools, name))["status"] == "refused"
                assert not turn.done()
                assert (await _answer(tools, "#1"))["status"] == "confirmed"
                hub.events.put(_event("stop"))
                assert (await asyncio.wait_for(turn, 2))["status"] == "no_reply"
                assert (await _answer(tools, "#1"))["status"] == "already_settled"
                assert [
                    call[1:] for call in hub.calls if call[0] == "human_answer_approval"
                ] == [
                    (
                        {
                            "harness": "agy",
                            "presence_id": "a",
                            "request_id": "occurrence-1",
                            "decision": "accept",
                        },
                        30.0,
                    )
                ]
        finally:
            hub.events.put(_event("stop"))
            tools.close()

    asyncio.run(scenario())


def test_unknown_invalid_nonanswerable_reused_and_pane_settled_handles() -> None:
    async def scenario() -> None:
        hub = FakeHub()
        tools = Observer().tools(hub)
        try:
            assert (await _answer(tools, "#9"))["status"] == "refused"
            hub.approvals = [
                approval(),
                approval(request_id="widget", can_answer=False),
            ]
            listed = await tools.refresh()
            assert [item["approval_ref"] for item in listed["pending"]] == ["#1", "#2"]
            assert (await _answer(tools, "#1", "allow_always"))["status"] == "refused"
            assert (await _answer(tools, "#2"))["status"] == "refused"

            hub.approvals = []
            assert (await _answer(tools, "#1"))["status"] == "already_settled"
            assert (await _answer(tools, "#1"))["status"] == "already_settled"

            # A reappearing identity is a new bridge handle even with identical text.
            hub.approvals = [approval()]
            pending = (await tools.refresh())["pending"]
            assert pending[0]["approval_ref"] == "#3"
            assert (await _answer(tools, "#1"))["status"] == "refused"
            assert (await _answer(tools, "#3", "decline"))["status"] == "confirmed"
            assert [
                params["decision"]
                for method, params, _ in hub.calls
                if method == "human_answer_approval"
            ] == ["decline"]
        finally:
            tools.close()

    asyncio.run(scenario())


def test_readback_changes_retire_handle_and_uncertain_answer_is_never_repeated() -> (
    None
):
    async def scenario() -> None:
        hub = FakeHub()
        observer = Observer()
        tools = observer.tools(hub)
        try:
            hub.approvals = [approval()]
            await tools.refresh()
            hub.approvals = [approval(command_or_path="git diff")]
            assert (await _answer(tools, "#1"))["status"] == "refused"
            await observer.frame("approvals")
            updated = await observer.frame("approvals")
            assert updated["pending"][0]["command_or_path"] == "git diff"
            assert updated["pending"][0]["approval_ref"] == "#2"

            listed = await tools.refresh()
            assert listed["pending"][0]["approval_ref"] == "#2"
            hub.answer_error = ErrorCode.INTERNAL_ERROR
            assert (await _answer(tools, "#2"))["status"] == "unconfirmed"
            hub.answer_error = None
            repeated = await _answer(tools, "#2")
            assert repeated["status"] == "refused"
            assert (
                len([call for call in hub.calls if call[0] == "human_answer_approval"])
                == 1
            )
        finally:
            tools.close()

    asyncio.run(scenario())


def test_selected_stop_refreshes_recent_messages_without_voice() -> None:
    async def scenario() -> None:
        hub, observer = FakeHub(), Observer()
        tools = observer.tools(hub)
        try:
            async with _pump(tools, hub):
                await observer.frame("state", hub_online=True)
                await _select(tools)
                await observer.frame("messages", presence_id="a", messages=[])
                await _rpc_reached(
                    hub, "wait_presence_event", presence_id="a", after_event_id="cursor"
                )
                hub.replies["a"] = [
                    {"step_index": i, "content": str(i)} for i in range(12)
                ]
                hub.questions = [{"questions": [{"question": "Why?"}]}]
                hub.stops.put(_event("stop"))
                page = await observer.frame("messages", presence_id="a")
                assert page["messages"] == hub.replies["a"][-8:]
                assert page["pending_questions"] == hub.questions
                await _select(tools, "b")
                await observer.frame("messages", presence_id="b", messages=[])
        finally:
            tools.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("available", [True, False])
def test_window_metadata_only(monkeypatch, available):
    from voice_bridge import tools

    def windows(command, **kwargs):
        assert command == [
            "tmux",
            "list-windows",
            "-a",
            "-F",
            "#{window_id}\t#{window_index}\t#{window_name}",
        ]
        if not available:
            raise FileNotFoundError
        return "@7\t1\tAg:charsheet\n"

    monkeypatch.setattr(tools.subprocess, "check_output", windows)

    async def scenario():
        hub = FakeHub()
        hub.presences = [presence("a", tmux_window="@7", tmux_pane="%7")]
        hub.approvals = [approval(pane_id="%7")]
        bridge = Observer().tools(hub)
        try:
            data = await bridge.refresh()
            for item in (data["sessions"][0], data["pending"][0]):
                assert item["window_index"] == ("1" if available else None)
                assert item["window_name"] == ("Ag:charsheet" if available else None)
        finally:
            bridge.close()

    asyncio.run(scenario())


def test_selected_stop_watcher_resumes_after_hub_recovery() -> None:
    async def scenario() -> None:
        hub, observer = FakeHub(), Observer()
        tools = observer.tools(hub)
        try:
            async with _pump(tools, hub):
                await observer.frame("state", hub_online=True)
                await _select(tools)
                await _rpc_reached(hub, "wait_presence_event", timeout=5)
                hub.online = False
                hub.stops.put(_event("stop"))
                await observer.frame("state", hub_online=False)
                hub.online = True
                hub.digests.put(None)
                await observer.frame("state", hub_online=True)
                await observer.frame("messages", presence_id="a")
                await _rpc_reached(hub, "wait_presence_event", timeout=5)
                hub.replies["a"] = [{"content": "Recovered", "step_index": 42}]
                hub.stops.put(_event("stop"))
                await observer.frame(
                    "messages", presence_id="a", messages=hub.replies["a"]
                )
        finally:
            tools.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("interruption", ["epoch", "offline"])
def test_hub_loss_invalidates_handles_and_turns_then_revalidates_selection(
    interruption: str,
) -> None:
    async def scenario() -> None:
        hub, observer = FakeHub(), Observer()
        tools = observer.tools(hub)
        try:
            hub.approvals = [approval()]
            async with _pump(tools, hub):
                await observer.frame("state", hub_online=True)
                assert (await observer.frame("approvals"))["pending"][0][
                    "approval_ref"
                ] == "#1"
                await _select(tools)
                turn = asyncio.create_task(
                    _call(tools, "send_to_session", message="Go")
                )
                await _rpc_reached(
                    hub, "wait_presence_event", presence_id="a", timeout=25
                )
                if interruption == "epoch":
                    hub.epoch += 1
                else:
                    hub.online = False
                hub.events.put(_event("stop"))
                assert (await asyncio.wait_for(turn, 2))["status"] == "interrupted"
                await observer.frame("state", hub_online=False)
                assert (await _answer(tools, "#1"))["status"] == "hub_offline"

                hub.online = True
                hub.digests.put(None)
                await observer.frame("state", hub_online=True)
                assert tools.snapshot()["selected_session"]["presence_id"] == "a"
                assert (await observer.frame("approvals"))["pending"][0][
                    "approval_ref"
                ] == "#2"
                assert (await _answer(tools, "#1"))["status"] == "refused"
                hub.events.put(_event("stop"))
                assert (await _call(tools, "send_to_session", message="Again"))[
                    "status"
                ] == "no_reply"
                assert [
                    params["content"]
                    for method, params, _ in hub.calls
                    if method == "send_presence_message"
                ] == ["Go", "Again"]
        finally:
            hub.events.put(_event("stop"))
            tools.close()

    asyncio.run(scenario())


class _IsolatedPane(TmuxController):
    def __init__(self) -> None:
        super().__init__(self._unexpected_tmux)

    def _unexpected_tmux(self, command: tuple[str, ...]) -> str:
        raise AssertionError(command)

    def query_pane(self, pane_id: str) -> PaneMembership:
        assert pane_id == "%1"
        return PaneMembership(100, "$1", "@1", pane_id, 201)

    def pane_exited(self, pane_id: str) -> bool:
        assert pane_id == "%1"
        return False


async def _exercise_isolated_daemon(
    client: SupervisionClient, pid: str, dialog: threading.Event
) -> None:
    tools = Observer().tools(client)
    try:
        assert (await _select(tools, pid))["session"]["presence_id"] == pid
        result = await _call(tools, "send_to_session", message="Hello")
        assert result["status"] == "replies_observed"
        [reply] = result["replies"]
        assert reply["content"] == "Isolated reply"

        dialog.set()
        response = await asyncio.to_thread(
            client.call,
            "report_agy_pre_tool_use",
            {
                "presence_id": pid,
                "conversation_id": "conversation",
                "tool_call_id": "isolated-call",
                "tool_name": "run_command",
                "tool_args": {"CommandLine": "git status"},
                "effective_decision": "ask",
                "approver_output": {"decision": "force_ask", "reason": "Test"},
            },
        )
        assert response.ok, response.error
        [item] = (await tools.refresh())["pending"]
        assert item["command_or_path"] == "git status"
        assert item["tool_name"] == "run_command"
        assert item["approver_reason"] == "Test"
        assert item["can_answer"] is True
        assert (await _answer(tools, item["approval_ref"], "decline"))["settled"]
        assert (await _answer(tools, item["approval_ref"]))[
            "status"
        ] == "already_settled"
    finally:
        tools.close()


def test_voice_turn_and_approval_against_isolated_daemon(tmp_path: Path) -> None:
    socket_path = tmp_path / "run" / "hub.sock"
    brain = tmp_path / "brain"
    transcript = brain / "conversation/.system_generated/logs/transcript_full.jsonl"
    transcript.parent.mkdir(parents=True)
    secrets = EphemeralSecretStore()
    tmux = _IsolatedPane()
    delivered: list[str] = []
    decisions: list[tuple[str, str]] = []
    client = SupervisionClient(socket_path)
    dialog = threading.Event()

    def rpc(method: str, **params: Any) -> Payload:
        result = client.call(method, params)
        assert result.ok and result.result is not None, result.error
        return result.result

    def runner(argv: tuple[str, ...], env: Mapping[str, str]) -> str:
        assert env["ANTIGRAVITY_CSRF_TOKEN"] == "isolated-token"
        delivered.append(argv[-1])
        reply = {
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "source": "MODEL",
            "content": "Isolated reply",
        }
        transcript.write_text(f"{json.dumps(reply)}\n", encoding="utf8")
        rpc("record_event", presence_id=pid, kind="stop", producer_key="test-stop")
        return json.dumps(
            {
                "response": {
                    "sendMessage": {"recipientId": argv[-2], "content": argv[-1]}
                }
            }
        )

    def capture(argv: tuple[str, ...]) -> str:
        assert argv == ("tmux", "capture-pane", "-p", "-t", "%1")
        return "1. Yes\n2. No" if dialog.is_set() else "No prompt"

    def decide(pane: str, decision: str) -> None:
        assert dialog.is_set()
        decisions.append((pane, decision))
        dialog.clear()

    adapter = AgyAdapter(
        secret_store=secrets,
        tmux=tmux,
        tmux_runner=capture,
        agy_runner=runner,
        guarded_decision_sender=decide,
    )
    service = SupervisionService(
        InMemoryStore(), tmux=tmux, adapters={"agy": adapter}, brain_root=brain
    )
    daemon = SupervisionDaemon(socket_path, service, secret_store=secrets)
    server = threading.Thread(target=daemon.serve_forever, daemon=True)
    server.start()
    try:
        assert daemon.wait_until_ready(timeout=2)
        pid = rpc(
            "register_presence",
            harness="agy",
            project_realpath="/derived/project",
            tmux_pane="%1",
            vendor_session_id="conversation",
            endpoint_kind="agy_agentapi",
            endpoint_addr="127.0.0.1:40001",
            antigravity_csrf_token="isolated-token",
        )["presence_id"]

        asyncio.run(_exercise_isolated_daemon(client, pid, dialog))
        assert delivered == ["Hello"]
        assert decisions == [("%1", "decline")]
    finally:
        adapter.approval_coordinator.clear_call()
        daemon.shutdown()
        server.join(timeout=2)
        assert not server.is_alive()
