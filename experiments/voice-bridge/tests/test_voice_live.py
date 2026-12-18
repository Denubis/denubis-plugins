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
    def __init__(self, client, notify, output):
        self.started = asyncio.Event()
        self.finish = asyncio.Event()
        self.calls = []
        self.selection = "project-a"

    def snapshot(self):
        return {"selected_id": self.selection, "in_flight": self.started.is_set()}

    async def dispatch(self, name, args):
        self.calls.append(name)
        if name == "send_to_session":
            self.started.set()
            await self.finish.wait()
        return {"result": name}

    def close(self):
        self.finish.set()


@asynccontextmanager
async def running(monkeypatch, tmp_path, *sockets, hub=None, language="en-AU"):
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
    relay = bridge.Relay(
        "fixture-key",
        "Kore",
        SupervisionClient(tmp_path / "hub"),
        phone,
        language=language,
    )
    watcher = asyncio.create_task(relay.tools.pump()) if hub else None
    task = asyncio.create_task(relay.run())
    try:
        async with asyncio.timeout(6):
            await relay._ready.wait()
            yield relay, task, phone
    finally:
        if watcher:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
        relay.tools.close()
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
    assert generation["speechConfig"]["language_code"] == "en-AU"
    assert setup["inputAudioTranscription"] == {}
    assert setup["outputAudioTranscription"] == {}
    assert "Australian English" in json.dumps(setup["systemInstruction"])
    voice = generation["speechConfig"]["voice_config"]
    assert voice["prebuilt_voice_config"]["voice_name"] == "Kore"
    declarations = setup["tools"][0]["functionDeclarations"]
    assert {d["name"] for d in declarations} == {
        "send_to_session",
        "check_session_status",
    }
    assert len(declarations) == 2
    assert all(d["behavior"] == "NON_BLOCKING" for d in declarations)


def assert_selection(message):
    context = message["client_content"]
    assert context["turnComplete"] is False
    assert "project-a" in json.dumps(context)


def test_undeclared_tools_and_browser_approvals_never_reach_live(monkeypatch, tmp_path):
    async def exercise():
        ws = Socket()
        async with running(monkeypatch, tmp_path, ws) as (relay, _, _phone):
            await ws.sent.get()
            assert_selection(await ws.sent.get())
            await relay.notify({"type": "approval_request", "command_or_path": "pwd"})
            for name in (
                "answer_approval",
                "list_pending_approvals",
                "select_session",
                "list_sessions",
            ):
                ws.call(name)
            ws.call("check_session_status")
            assert_response(await ws.sent.get(), "check_session_status")
            assert relay.tools.calls == ["check_session_status"]
            assert ws.sent.empty()

    asyncio.run(exercise())


def test_pane_switch_while_waiting_silences_old_result(monkeypatch, tmp_path):
    async def exercise():
        ws = Socket()
        async with running(monkeypatch, tmp_path, ws) as (relay, _, _phone):
            await ws.sent.get()
            assert_selection(await ws.sent.get())
            ws.call("send_to_session")
            await relay.tools.started.wait()
            relay.tools.selection = "project-b"
            await relay.selection_changed()
            assert "project-b" in json.dumps(await ws.sent.get())
            relay.tools.finish.set()
            response = (await ws.sent.get())["tool_response"]["functionResponses"][0]
            assert response["scheduling"] == "SILENT"
            assert response["response"] == {"status": "selection_changed"}

    asyncio.run(exercise())


def test_language_opt_out(monkeypatch, tmp_path):
    async def exercise():
        ws = Socket()
        async with running(monkeypatch, tmp_path, ws, language=""):
            setup = (await ws.sent.get())["setup"]
            assert "language_code" not in setup["generationConfig"]["speechConfig"]

    asyncio.run(exercise())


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
            assert_selection(await ws.sent.get())
            ws.call("send_to_session")
            await relay.tools.started.wait()
            ws.inbox.put_nowait(
                {
                    "serverContent": {
                        "inputTranscription": {"text": "hello"},
                        "outputTranscription": {"text": "hi"},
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
                relay.selection_changed(),
            )
            sent = {k: v for _ in range(2) for k, v in (await ws.sent.get()).items()}
            audio = sent["realtime_input"]["audio"]
            assert audio == {"data": "AQI=", "mime_type": "audio/pcm;rate=16000"}
            notice = sent["client_content"]
            assert notice["turnComplete"] is False
            assert notice["turns"][0]["role"] == "user"
            assert "project-a" in notice["turns"][0]["parts"][0]["text"]
            for name in bridge.FUNCTIONS:
                if name != "send_to_session":
                    ws.call(name)
                    assert_response(await ws.sent.get(), name)
            phone.assert_any_await(b"\x01\x02")
            phone.assert_any_await({"type": "barge_in"})
            phone.assert_any_await({"type": "caption", "role": "user", "text": "hello"})
            phone.assert_any_await(
                {"type": "caption", "role": "assistant", "text": "hi"}
            )
            relay.tools.finish.set()
            assert_response(await ws.sent.get(), "send_to_session")
            assert ws.sent.empty()

    asyncio.run(exercise())


@pytest.mark.parametrize("resume", [True, False])
def test_reconnect_while_waiting(monkeypatch, tmp_path, resume):
    async def exercise():
        first, second = Socket(), Socket()
        async with running(monkeypatch, tmp_path, first, second) as (relay, _, _phone):
            await first.sent.get()
            assert_selection(await first.sent.get())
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
                assert_selection(await second.sent.get())
                second.call("send_to_session")
                assert_response(await second.sent.get(), "send_to_session")
            else:
                snapshot = (await second.sent.get())["client_content"]
                assert "project-a" in json.dumps(snapshot)
                result = (await second.sent.get())["client_content"]
                assert "interrupted_tool" in json.dumps(result)
                assert "id-send_to_session" not in json.dumps(result)
            second.call("check_session_status")
            assert_response(await second.sent.get(), "check_session_status")
            assert relay.tools.calls == ["send_to_session", "check_session_status"]
            assert first.sent.empty() and second.sent.empty()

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
                    "messages": [
                        {"step_index": 2, "content": "ready", "role": "assistant"}
                    ],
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
                if params["timeout"] == 5.0:
                    self.changed.wait(1)
                    return {"event": None}
                self.waiting.set()
                self.stop.wait(5)
                return {"event": {"kind": "stop"}}
            case "human_answer_approval":
                self.answers.append(params)
                self.pending = []
                return {"settled": True}
            case _:
                pytest.fail(method)


def test_mid_turn_approval_reaches_phone_but_not_live(monkeypatch, tmp_path):
    async def exercise(hub):
        ws = Socket()
        async with running(monkeypatch, tmp_path, ws, hub=hub) as (relay, _, phone):
            await ws.sent.get()
            await ws.sent.get()
            await relay.tools.select_session("a")
            await relay.selection_changed()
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
            while not any(
                isinstance(item, dict)
                and item["type"] == "approvals"
                and item["pending"]
                for (item,), _ in phone.await_args_list
            ):
                await asyncio.sleep(0.01)
            assert ws.sent.empty()
            ws.call("answer_approval", approval_ref="#1", decision="decline")
            ws.call("list_pending_approvals")
            ws.call("select_session", session_ref="project")
            await relay.selection_changed()
            context = (await ws.sent.get())["client_content"]
            assert "project" in json.dumps(context)
            assert "pwd" not in json.dumps(context)
            assert "pending_approvals" not in json.dumps(context)
            assert not hub.stop.is_set()
            hub.stop.set()
            final = (await ws.sent.get())["tool_response"]["functionResponses"][0]
            assert final["id"] == "id-send_to_session"
            assert final["response"]["replies"][0]["content"] == "ready"
            assert hub.answers == []
            assert ws.sent.empty()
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


def test_upgrade_outage_preserves_pending_result(monkeypatch, tmp_path, caplog):
    async def exercise():
        first, resumed = Socket(), Socket()
        outage = InvalidStatus(
            UpgradeResponse(503, "Unavailable fixture-key", Headers())
        )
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
            assert_selection(await resumed.sent.get())
            assert_response(await resumed.sent.get(), "send_to_session")
            assert "InvalidStatus" in caplog.text and "503" in caplog.text
            assert "APIError" in caplog.text and "1006" in caplog.text
            assert "fixture-key" not in caplog.text
            assert relay.tools.calls == ["send_to_session"]

    asyncio.run(exercise())
