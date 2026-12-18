"""Exercise the actual Google SDK down to its WebSocket, using no network."""

import asyncio
import json
import threading
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from denubis_supervision.client import SupervisionClient
from denubis_supervision.protocol import Response
from google.genai import live
from voice_bridge import live as bridge
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosedError, InvalidStatus
from websockets.frames import Close
from websockets.http11 import Response as UpgradeResponse


class Socket:
    def __init__(self):
        self.inbox = asyncio.Queue()
        self.inbox.put_nowait({"setupComplete": {"sessionId": "test"}})
        self.sent = asyncio.Queue()
        self.writing = False

    async def send(self, text):
        assert not self.writing, "overlapping Gemini writes"
        self.writing = True
        await asyncio.sleep(0)
        self.sent.put_nowait(json.loads(text))
        self.writing = False

    async def recv(self, **_kwargs):
        event = await self.inbox.get()
        if isinstance(event, int):
            raise ConnectionClosedError(Close(event, "test"), None)
        return json.dumps(event).encode()

    async def close(self):
        self.inbox.put_nowait(1000)

    def call(self, name, **args):
        call = {"name": name, "id": f"id-{name}", "args": args}
        self.inbox.put_nowait({"toolCall": {"functionCalls": [call]}})


class Pending:
    def __init__(self, client, notify, status):
        self.notify = notify
        self.status = status
        self.started = asyncio.Event()
        self.finish = asyncio.Event()
        self.calls = []

    async def pump(self):
        await asyncio.Event().wait()

    def snapshot(self):
        return {"selected_session": "project-a", "in_flight": ["a"]}

    async def dispatch(self, name, args):
        self.calls.append(name)
        if name == "send_to_session":
            self.started.set()
            await self.finish.wait()
        return {"result": name}

    def close(self):
        self.finish.set()


@asynccontextmanager
async def running(monkeypatch, tmp_path, *sockets, hub=None):
    connections = iter(sockets)

    @asynccontextmanager
    async def connect(uri, **_kwargs):
        assert ".v1beta." in uri
        connection = next(connections)
        if isinstance(connection, Exception):
            raise connection
        yield connection

    for variable in ("GOOGLE_API_KEY", "GEMINI_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(live, "ws_connect", connect)
    if hub is None:
        monkeypatch.setattr(bridge, "Tools", Pending)
    else:
        monkeypatch.setattr(SupervisionClient, "call", hub.call)
    phone = AsyncMock()
    relay = bridge.Relay("fake", "Kore", SupervisionClient(tmp_path / "hub"), phone)
    task = asyncio.create_task(relay.run())
    try:
        async with asyncio.timeout(6):
            await relay._ready.wait()
            yield relay, task, phone
    finally:
        if not task.done():
            task.cancel()
        result = await asyncio.gather(task, return_exceptions=True)
        if not task.cancelled() and not isinstance(
            result[0], bridge.LiveConfigurationError
        ):
            task.result()


def assert_setup(setup):
    assert setup["model"] == "models/gemini-live-1"
    generation = setup["generationConfig"]
    assert generation["responseModalities"] == ["AUDIO"]
    assert generation["thinkingConfig"] == {"thinking_level": "MINIMAL"}
    assert "thinking_budget" not in json.dumps(setup)
    voice = generation["speechConfig"]["voice_config"]
    assert voice["prebuilt_voice_config"]["voice_name"] == "Kore"
    declarations = setup["tools"][0]["functionDeclarations"]
    assert {d["name"] for d in declarations} == {
        "list_sessions",
        "select_session",
        "send_to_session",
        "check_session_status",
        "list_pending_approvals",
        "answer_approval",
    }
    assert all(d["behavior"] == "NON_BLOCKING" for d in declarations)


def assert_response(message, name):
    (response,) = message["tool_response"]["functionResponses"]
    assert response["id"] == f"id-{name}"
    assert response["name"] == name
    assert response["scheduling"] == "WHEN_IDLE"
    assert response["response"] == {"result": name}


def test_sdk_wire_and_nonblocking_audio(monkeypatch, tmp_path):
    async def exercise():
        ws = Socket()
        async with running(monkeypatch, tmp_path, ws) as (relay, _, phone):
            assert_setup((await ws.sent.get())["setup"])
            ws.call("send_to_session")
            await relay.tools.started.wait()
            ws.inbox.put_nowait(
                {
                    "serverContent": {
                        "modelTurn": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "data": "AQI=",
                                        "mimeType": "audio/pcm;rate=24000",
                                    }
                                }
                            ]
                        },
                        "turnComplete": True,
                    }
                }
            )
            ws.inbox.put_nowait({"serverContent": {"interrupted": True}})
            await relay.audio(b"stale", lambda: False)
            await relay.audio(b"", lambda: True)
            assert ws.sent.empty()
            await asyncio.gather(
                relay.audio(b"\x01\x02", lambda: True),
                relay.notify({"type": "approval_request", "tool": "untrusted"}),
            )
            sent = {k: v for _ in range(2) for k, v in (await ws.sent.get()).items()}
            audio = sent["realtime_input"]["audio"]
            assert audio == {"data": "AQI=", "mime_type": "audio/pcm;rate=16000"}
            notice = sent["client_content"]
            assert notice["turnComplete"]
            assert notice["turns"][0]["role"] == "user"
            assert "approval_request" in notice["turns"][0]["parts"][0]["text"]
            for name in bridge.FUNCTIONS:
                if name != "send_to_session":
                    ws.call(name)
                    assert_response(await ws.sent.get(), name)
            phone.assert_any_await(b"\x01\x02")
            phone.assert_any_await({"type": "barge_in"})
            relay.tools.finish.set()
            assert_response(await ws.sent.get(), "send_to_session")
            assert ws.sent.empty()

    asyncio.run(exercise())


@pytest.mark.parametrize("resume", [True, False])
def test_reconnect_while_waiting(monkeypatch, tmp_path, resume):
    async def exercise():
        first, second = Socket(), Socket()
        async with running(monkeypatch, tmp_path, first, second) as (relay, _, phone):
            await first.sent.get()
            first.call("send_to_session")
            await relay.tools.started.wait()
            if resume:
                first.inbox.put_nowait(
                    {
                        "sessionResumptionUpdate": {
                            "resumable": True,
                            "newHandle": "resume-me",
                        }
                    }
                )
                first.inbox.put_nowait({"goAway": {"timeLeft": "1s"}})
            else:
                first.inbox.put_nowait(1006)
            setup = (await second.sent.get())["setup"]
            relay.tools.finish.set()
            if resume:
                assert setup["sessionResumption"]["handle"] == "resume-me"
                second.call("send_to_session")
                assert_response(await second.sent.get(), "send_to_session")
            else:
                snapshot = (await second.sent.get())["client_content"]
                assert "project-a" in json.dumps(snapshot)
                result = (await second.sent.get())["client_content"]
                assert "interrupted_tool" in json.dumps(result)
                assert "id-send_to_session" not in json.dumps(result)
            second.call("list_sessions")
            assert_response(await second.sent.get(), "list_sessions")
            assert relay.tools.calls == ["send_to_session", "list_sessions"]
            assert first.sent.empty() and second.sent.empty()
            await relay.tools.status("hub_offline")
            phone.assert_awaited_with({"type": "status", "state": "hub_offline"})
            await relay.tools.status("connected")
            phone.assert_awaited_with({"type": "status", "state": "connected"})

    asyncio.run(exercise())


def test_1007_stops_reconnect(monkeypatch, tmp_path):
    async def exercise():
        ws = Socket()
        async with running(monkeypatch, tmp_path, ws) as (_, task, _phone):
            ws.inbox.put_nowait(1007)
            with pytest.raises(bridge.LiveConfigurationError, match="1007"):
                await task

    asyncio.run(exercise())


class Hub:
    """A real relay and pump with barriers at the two blocking socket calls."""

    def __init__(self):
        self.waiting = threading.Event()
        self.changed = threading.Event()
        self.stop = threading.Event()
        self.answers = []
        self.messages = []
        self.pending = []

    def call(self, method, params=None, *, io_timeout=None):
        return Response.success("rpc", self.reply(method, params or {}))

    def reply(self, method, params):
        match method:
            case "status":
                return {
                    "daemon_epoch": 1,
                    "presences": [
                        {
                            "harness": "agy",
                            "presence_id": "a",
                            "vendor_session_id": "c",
                            "endpoint_addr": "local",
                            "project_realpath": "/work/project",
                        }
                    ],
                }
            case "ping":
                return {"daemon_epoch": 1}
            case "list_human_approvals":
                return {
                    "pending": self.pending,
                    "approval_fingerprint": str(len(self.pending)),
                }
            case "read_presence_replies":
                return {
                    "conversation_id": "c",
                    "latest_step_index": 2,
                    "replies": [{"step_index": 2, "content": "ready"}],
                    "truncated": False,
                    "pending_questions": [],
                }
            case _:
                return self.turn(method, params)

    def turn(self, method, params):
        match method:
            case "send_presence_message":
                self.messages.append(params)
                return {
                    "conversation_id": "c",
                    "baseline_step_index": 1,
                    "baseline_event_id": "base",
                }
            case "wait_presence_event":
                if "approval_fingerprint" in params:
                    self.changed.wait(5)
                    self.changed.clear()
                    return {"event": None, "approvals_changed": True}
                self.waiting.set()
                self.stop.wait(5)
                return {"event": {"kind": "stop"}}
            case "human_answer_approval":
                self.answers.append(params)
                self.pending = []
                return {"settled": True}
            case _:
                pytest.fail(method)


def test_mid_turn_approval_through_pump_and_sdk(monkeypatch, tmp_path):
    async def exercise(hub):
        ws = Socket()
        async with running(monkeypatch, tmp_path, ws, hub=hub):
            await ws.sent.get()
            ws.call("select_session", session_ref="project")
            assert "project" in json.dumps(await ws.sent.get())
            ws.call("send_to_session", message="check")
            assert await asyncio.to_thread(hub.waiting.wait, 2)
            hub.pending = [
                {
                    "presence_id": "a",
                    "harness": "agy",
                    "request_id": "r",
                    "tool_name": "shell",
                    "command_or_path": "pwd",
                    "can_answer": True,
                    "approver_reason": "Confirm directory",
                }
            ]
            hub.changed.set()
            notice = (await ws.sent.get())["client_content"]
            text = notice["turns"][0]["parts"][0]["text"]
            assert "approval_request" in text and "pwd" in text and "#1" in text
            ws.call("answer_approval", approval_ref="#1", decision="decline")
            answer = (await ws.sent.get())["tool_response"]["functionResponses"][0]
            assert answer["response"]["settled"]
            assert hub.answers == [
                {
                    "harness": "agy",
                    "presence_id": "a",
                    "request_id": "r",
                    "decision": "decline",
                }
            ]
            assert not hub.stop.is_set()
            hub.stop.set()
            final = (await ws.sent.get())["tool_response"]["functionResponses"][0]
            assert final["id"] == "id-send_to_session"
            assert final["response"]["replies"][0]["content"] == "ready"
            assert hub.messages == [{"presence_id": "a", "content": "check"}]

    async def run():
        hub = Hub()
        try:
            await exercise(hub)
        finally:
            hub.stop.set()
            hub.changed.set()

    asyncio.run(run())


def test_rejected_handle_rebuilds_without_replaying_call(monkeypatch, tmp_path):
    async def exercise():
        first, rejected, fresh = Socket(), Socket(), Socket()
        rejected.inbox.get_nowait()
        rejected.inbox.put_nowait(1008)
        async with running(monkeypatch, tmp_path, first, rejected, fresh) as (
            relay,
            _,
            _phone,
        ):
            first.call("send_to_session")
            await relay.tools.started.wait()
            first.inbox.put_nowait(
                {"sessionResumptionUpdate": {"resumable": True, "newHandle": "expired"}}
            )
            first.inbox.put_nowait(1006)
            setup = (await rejected.sent.get())["setup"]
            assert setup["sessionResumption"] == {"handle": "expired"}
            relay.tools.finish.set()
            assert (await fresh.sent.get())["setup"]["sessionResumption"] == {}
            assert "Context lost" in json.dumps(
                (await fresh.sent.get())["client_content"]
            )
            result = (await fresh.sent.get())["client_content"]
            assert "interrupted_tool" in json.dumps(result)
            assert "id-send_to_session" not in json.dumps(result)
            assert relay.tools.calls == ["send_to_session"]

    asyncio.run(exercise())


def test_audio_write_1007_ends_relay(monkeypatch, tmp_path):
    async def exercise():
        ws = Socket()
        async with running(monkeypatch, tmp_path, ws) as (relay, task, _phone):

            async def reject(_text):
                raise ConnectionClosedError(Close(1007, "test"), None)

            monkeypatch.setattr(ws, "send", reject)
            await relay.audio(b"pcm", lambda: True)
            with pytest.raises(bridge.LiveConfigurationError, match="1007"):
                await task

    asyncio.run(exercise())


def test_upgrade_outage_preserves_pending_result(monkeypatch, tmp_path):
    async def exercise():
        first, resumed = Socket(), Socket()
        outage = InvalidStatus(UpgradeResponse(503, "Unavailable", Headers()))
        async with running(monkeypatch, tmp_path, first, outage, resumed) as (
            relay,
            _,
            _phone,
        ):
            first.call("send_to_session")
            await relay.tools.started.wait()
            first.inbox.put_nowait(
                {"sessionResumptionUpdate": {"resumable": True, "newHandle": "latest"}}
            )
            first.inbox.put_nowait(1006)
            while relay.state == "connected":
                await asyncio.sleep(0)
            relay.tools.finish.set()
            setup = (await resumed.sent.get())["setup"]
            assert setup["sessionResumption"] == {"handle": "latest"}
            assert_response(await resumed.sent.get(), "send_to_session")
            assert relay.tools.calls == ["send_to_session"]

    asyncio.run(exercise())
