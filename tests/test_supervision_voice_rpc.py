"""Voice messages, replies, approvals, and event waits over the daemon socket."""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision import client as supervision_client
from denubis_supervision.adapters.agy import AgyAdapter, AgyCommandError
from denubis_supervision.adapters.agy_input_guard import InputGuardError
from denubis_supervision.build import build_service
from denubis_supervision.client import SupervisionClient
from denubis_supervision.daemon import EphemeralSecretStore, SupervisionDaemon
from denubis_supervision.protocol import ErrorCode, Response
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux
from test_supervision_codex_adapter import (
    FakeCodexAppServer,
    _human_rows,
    _push_approval,
    _wait_for_subscriber,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from denubis_supervision.protocol import Request


class AgyVoiceHarness:
    presence_id: str

    def __init__(self, tmp_path: Path) -> None:
        self.brain_root = tmp_path / "brain"
        socket_path = tmp_path / "run" / "hub.sock"
        self.dialog = threading.Event()
        self.observed = threading.Event()
        self.input_sent = threading.Event()
        self.sent: list[tuple[str, str]] = []
        self.unexpected_commands: list[tuple[str, ...]] = []
        self.clear_on_input = True
        self.guard_error: str | None = None
        secrets = EphemeralSecretStore()
        tmux = FakeTmux(100, {f"%{pane}": ("@1", 200 + pane) for pane in (1, 2, 3)})
        self.adapter = AgyAdapter(
            secret_store=secrets,
            tmux=tmux,
            tmux_runner=self.capture,
            agy_runner=self.unexpected_delivery,
            guarded_decision_sender=self.send,
            settlement_timeout=0.4,
        )
        self.service = SupervisionService(
            InMemoryStore(),
            tmux=tmux,
            adapters={"agy": self.adapter},
            brain_root=self.brain_root,
        )
        self.client = SupervisionClient(socket_path)
        self.daemon = SupervisionDaemon(socket_path, self.service, secret_store=secrets)

    def unexpected_delivery(
        self, command: tuple[str, ...], _env: Mapping[str, str]
    ) -> str:
        self.unexpected_commands.append(command)
        raise AgyCommandError("test received unexpected Antigravity delivery")

    def capture(self, command: tuple[str, ...]) -> str:
        assert command == ("tmux", "capture-pane", "-p", "-t", "%1")
        screen = "1. Yes\n2. No" if self.dialog.is_set() else "No prompt"
        self.observed.set()
        return screen

    def send(self, pane: str, decision: str) -> None:
        if self.guard_error:
            raise InputGuardError(self.guard_error)
        if not self.dialog.is_set():
            raise InputGuardError("agy permission dialog is no longer open")
        self.sent.append((pane, decision))
        if self.clear_on_input:
            self.dialog.clear()
        self.input_sent.set()

    def rpc(self, method: str, **params: Any) -> dict[str, Any]:
        response = self.client.call(method, params)
        assert response.ok and response.result is not None, response.error
        return response.result

    def register(self, harness: str, pane: int, **params: Any) -> str:
        registration = {
            "harness": harness,
            "project_realpath": "/repo",
            "tmux_server_pid": 100,
            "tmux_window": "@1",
            "tmux_pane": f"%{pane}",
            "pid": 200 + pane,
            "vendor_session_id": {1: "conversation", 2: "other-conversation"}.get(pane)
            if harness == "agy"
            else None,
        }
        return self.rpc(
            "register_presence",
            **(registration | params),
        )["presence_id"]

    def register_sender(self, pane: int = 1, /, **params: Any) -> str:
        endpoint = {
            "endpoint_kind": "agy_agentapi",
            "endpoint_addr": f"127.0.0.1:{40100 + pane}",
            "antigravity_csrf_token": f"target-csrf-{pane}",
        }
        return self.register("agy", pane, **(endpoint | params))

    def transcript_path(self, filename: str = "transcript_full.jsonl") -> Path:
        return (
            self.brain_root / "conversation" / ".system_generated" / "logs" / filename
        )

    def report(self, tool_call_id: str = "tool", **params: Any) -> dict[str, Any]:
        base = {
            "presence_id": self.presence_id,
            "tool_call_id": tool_call_id,
            "conversation_id": "conversation",
            "tool_name": "run_command",
            "tool_args": {"CommandLine": "git status"},
            "effective_decision": "ask",
            "approver_output": {"decision": "force_ask", "reason": "Inspect status"},
        }
        return self.rpc("report_agy_pre_tool_use", **(base | params))

    def pending(self, *, include_unbound: bool = True) -> list[dict[str, Any]]:
        return self.rpc("list_pending_agy_approvals", include_unbound=include_unbound)[
            "pending"
        ]

    def answer(self, key: str, *, decision: str = "accept") -> Response:
        return self.client.call(
            "human_answer_approval",
            {
                "harness": "agy",
                "presence_id": self.presence_id,
                "request_id": key,
                "decision": decision,
            },
        )

    def bind(self, mandate: str = "execute") -> str:
        supervisor = self.register("claude", 2)
        instance = self.rpc(
            "start_supervisor", supervisor_presence_id=supervisor, granted_by="human"
        )
        return self.rpc(
            "bind_edge",
            instance_id=instance["instance_id"],
            supervisee_presence_id=self.presence_id,
            mandate=mandate,
        )["edge_id"]


@pytest.fixture
def agy_voice(tmp_path: Path) -> Iterator[AgyVoiceHarness]:
    harness = AgyVoiceHarness(tmp_path)
    server = threading.Thread(target=harness.daemon.serve_forever, daemon=True)
    server.start()
    try:
        harness.daemon.wait_until_ready(timeout=2)
        harness.presence_id = harness.register("agy", 1)
        yield harness
    finally:
        harness.adapter.approval_coordinator.clear_call()
        poller = harness.service.agy_dialogs._agy_poller
        if poller is not None:
            poller.join(timeout=2)
            assert not poller.is_alive()
        harness.daemon.shutdown()
        server.join(timeout=2)
        assert not server.is_alive()
        assert harness.unexpected_commands == []


def _agy_reply(step_index: int, content: str) -> dict[str, Any]:
    return {
        "step_index": step_index,
        "source": "MODEL",
        "type": "PLANNER_RESPONSE",
        "created_at": "2026-12-18T12:00:00+11:00",
        "content": content,
    }


def _write_transcript(path: Path, *steps: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(f"{json.dumps(step)}\n" for step in steps), encoding="utf-8"
    )


def _agy_delivery_receipt(command: tuple[str, ...]) -> str:
    return json.dumps(
        {
            "response": {
                "sendMessage": {"recipientId": command[-2], "content": command[-1]}
            }
        }
    )


def test_send_presence_message_before_transcript_or_event_exists(
    agy_voice: AgyVoiceHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = agy_voice.register_sender()
    observed = []

    def runner(command: tuple[str, ...], env: Mapping[str, str]) -> str:
        observed.append(
            (command, env["ANTIGRAVITY_LS_ADDRESS"], env["ANTIGRAVITY_CSRF_TOKEN"])
        )
        return _agy_delivery_receipt(command)

    monkeypatch.setattr(agy_voice.adapter, "_agy_runner", runner)
    result = agy_voice.rpc("send_presence_message", presence_id=target, content="Hello")
    assert result == {
        "ok": True,
        "presence_id": target,
        "conversation_id": "conversation",
        "baseline_step_index": -1,
        "baseline_event_id": None,
        "delivery_mode": "title_human_voice",
    }
    assert observed == [
        (
            (
                "agy",
                "agentapi",
                "send-message",
                "--title",
                "human:voice",
                "conversation",
                "Hello",
            ),
            "127.0.0.1:40101",
            "target-csrf-1",
        )
    ]


def test_send_uses_cursors_before_stop_during_delivery(
    agy_voice: AgyVoiceHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = agy_voice.register_sender()
    transcript = agy_voice.transcript_path()
    earlier = _agy_reply(8, "Earlier reply")
    _write_transcript(transcript, earlier, {"step_index": 9, "source": "SYSTEM"})
    previous = agy_voice.rpc(
        "record_event",
        presence_id=target,
        kind="stop",
        producer_key="agy:stop:before-send",
    )
    agy_voice.rpc(
        "record_event",
        presence_id=target,
        kind="stop",
        producer_key="agy:stop:silent-stop",
        payload_json={"continuationActive": True},
    )

    def runner(command: tuple[str, ...], _env: Mapping[str, str]) -> str:
        _write_transcript(transcript, earlier, _agy_reply(10, "Response to voice"))
        agy_voice.rpc(
            "record_event",
            presence_id=target,
            kind="stop",
            producer_key="agy:stop:during-send",
        )
        return _agy_delivery_receipt(command)

    monkeypatch.setattr(agy_voice.adapter, "_agy_runner", runner)
    result = agy_voice.rpc("send_presence_message", presence_id=target, content="Hello")
    assert result["baseline_step_index"] == 9
    assert result["baseline_event_id"] == previous["event_id"]
    waited = agy_voice.rpc(
        "wait_presence_event",
        presence_id=target,
        after_event_id=result["baseline_event_id"],
        timeout=0,
    )
    assert waited["event"]["producer_key"] == "agy:stop:during-send"
    assert waited["timed_out"] is False


def test_send_serialises_one_target_and_allows_another_to_progress(
    agy_voice: AgyVoiceHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = agy_voice.register_sender()
    other = agy_voice.register_sender(2)
    first_running, second_dispatched, release = (threading.Event() for _ in range(3))
    dispatch = agy_voice.service.handle_request_with_context

    def observe_dispatch(request: Request) -> tuple[Response, str | None]:
        if request.params.get("content") == "Second":
            second_dispatched.set()
        return dispatch(request)

    def runner(command: tuple[str, ...], _env: Mapping[str, str]) -> str:
        if command[-1] == "First":
            first_running.set()
            assert release.wait(timeout=2)
            _write_transcript(agy_voice.transcript_path(), _agy_reply(4, "First reply"))
        return _agy_delivery_receipt(command)

    monkeypatch.setattr(
        agy_voice.service, "handle_request_with_context", observe_dispatch
    )
    monkeypatch.setattr(agy_voice.adapter, "_agy_runner", runner)
    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(
            agy_voice.rpc, "send_presence_message", presence_id=target, content="First"
        )
        try:
            assert first_running.wait(timeout=1)
            second = pool.submit(
                agy_voice.rpc,
                "send_presence_message",
                presence_id=target,
                content="Second",
            )
            assert second_dispatched.wait(timeout=1)
            separate = pool.submit(
                agy_voice.rpc,
                "send_presence_message",
                presence_id=other,
                content="Other",
            )
            assert separate.result(timeout=1)["conversation_id"] == "other-conversation"
            with pytest.raises(TimeoutError):
                second.result(timeout=0.1)
        finally:
            release.set()
        assert first.result(timeout=1)["baseline_step_index"] == -1
        assert second.result(timeout=1)["baseline_step_index"] == 4


@pytest.mark.parametrize(
    "paging",
    [
        {"limit": -1},
        {"limit": True},
        {"limit": False},
        {"limit": 1.5},
        {"after_step_index": True},
        {"after_step_index": 1.5},
        {"after_step_index": "bad"},
    ],
)
def test_read_rejects_invalid_paging(
    agy_voice: AgyVoiceHarness, paging: dict[str, Any]
) -> None:
    _write_transcript(agy_voice.transcript_path())
    reply = agy_voice.client.call(
        "read_presence_replies", {"presence_id": agy_voice.presence_id, **paging}
    )
    assert reply.error and reply.error.code == ErrorCode.INVALID_REQUEST


@pytest.mark.parametrize("presence_id", ["", "  \t", 42, False])
@pytest.mark.parametrize("method", ["wait_presence_event", "list_human_approvals"])
def test_invalid_presence_filter(
    agy_voice: AgyVoiceHarness, method: str, presence_id: Any
) -> None:
    agy_voice.report()
    snapshot = agy_voice.rpc("list_human_approvals")
    assert snapshot["pending"]
    params = {"presence_id": presence_id}
    if method == "wait_presence_event":
        params.update(approval_fingerprint=snapshot["approval_fingerprint"], timeout=0)
    reply = agy_voice.client.call(method, params)
    assert reply.error and reply.error.code == ErrorCode.INVALID_REQUEST


def test_read_presence_replies_before_transcript_exists(
    agy_voice: AgyVoiceHarness,
) -> None:
    assert agy_voice.rpc(
        "read_presence_replies", presence_id=agy_voice.presence_id
    ) == {
        "presence_id": agy_voice.presence_id,
        "conversation_id": "conversation",
        "latest_step_index": -1,
        "latest_event_id": None,
        "truncated": False,
        "replies": [],
        "messages": [],
        "pending_questions": [],
    }


def test_read_keeps_full_reply_over_one_mib_and_pages_in_step_order(
    agy_voice: AgyVoiceHarness,
) -> None:
    large_content = "x" * (supervision_client.MAX_RESPONSE_BYTES + 1)
    _write_transcript(
        agy_voice.transcript_path("transcript.jsonl"), _agy_reply(4, "shortened")
    )
    _write_transcript(
        agy_voice.transcript_path(),
        _agy_reply(1, "Opening reply"),
        _agy_reply(3, "Leading reply"),
        _agy_reply(4, large_content),
        _agy_reply(5, " \n"),
        {
            "step_index": 6,
            "source": "MODEL",
            "type": "GENERIC",
            "content": "Tool output",
        },
        {
            "step_index": 7,
            "source": "MODEL",
            "type": "PLANNER_RESPONSE",
            "tool_calls": [{"name": "run_command"}],
        },
        _agy_reply(8, "Last reply"),
        {
            "step_index": 9,
            "source": "USER",
            "type": "USER_INPUT",
            "content": "Follow-up",
        },
    )
    target = {"presence_id": agy_voice.presence_id}
    forward = agy_voice.rpc(
        "read_presence_replies", **target, after_step_index=1, limit=2
    )
    assert forward["presence_id"] == agy_voice.presence_id
    assert forward["conversation_id"] == "conversation"
    assert forward["latest_step_index"] == 9 and forward["truncated"] is False
    assert forward["replies"] == [
        {
            "step_index": 3,
            "created_at": "2026-12-18T12:00:00+11:00",
            "content": "Leading reply",
        },
        {
            "step_index": 4,
            "created_at": "2026-12-18T12:00:00+11:00",
            "content": large_content,
        },
    ]
    tail = agy_voice.rpc("read_presence_replies", **target, limit=2)
    assert [reply["step_index"] for reply in tail["replies"]] == [4, 8]
    assert forward["messages"] == [
        dict(row, role="assistant") for row in forward["replies"]
    ]
    assert tail["messages"] == [
        dict(tail["replies"][-1], role="assistant"),
        {"step_index": 9, "created_at": None, "role": "user", "content": "Follow-up"},
    ]


@pytest.mark.parametrize("fallback", [False, True])
def test_read_reports_pending_questions_outside_reply_page(
    agy_voice: AgyVoiceHarness, fallback: bool
) -> None:
    transcript = agy_voice.transcript_path(
        "transcript.jsonl" if fallback else "transcript_full.jsonl"
    )
    questions = [
        {
            "question": "Park voice probe test choice?",
            "options": ["Alpha", "Beta"],
            "is_multi_select": False,
        }
    ]
    waiting_steps = (
        _agy_reply(5, "Previous reply"),
        {
            "step_index": 7,
            "source": "MODEL",
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "tool_calls": [
                {"name": "run_command", "args": {}},
                {
                    "name": "ask_question",
                    "args": {
                        "questions": json.dumps(questions) if fallback else questions
                    },
                },
            ],
        },
        {
            "step_index": 8,
            "source": "MODEL",
            "type": "GENERIC",
            "status": "DONE",
            "content": "Sibling tool result",
        },
    )
    _write_transcript(transcript, *waiting_steps)
    params = {"presence_id": agy_voice.presence_id, "after_step_index": 8, "limit": 1}
    waiting = agy_voice.rpc("read_presence_replies", **params)
    assert waiting["truncated"] is fallback
    assert waiting["latest_step_index"] == 8
    assert waiting["replies"] == []
    assert waiting["pending_questions"] == [{"step_index": 7, "questions": questions}]

    answered = {
        "step_index": 9,
        "source": "MODEL",
        "type": "GENERIC",
        "status": "DONE",
        "content": "Created At: ...\nA1: Alpha",
    }
    _write_transcript(transcript, *waiting_steps, answered)
    settled = agy_voice.rpc("read_presence_replies", **params)
    assert settled["latest_step_index"] == 9
    assert settled["replies"] == [] and settled["pending_questions"] == []


def test_read_defers_partial_append_and_refuses_corrupt_full_transcript(
    agy_voice: AgyVoiceHarness,
) -> None:
    full = agy_voice.transcript_path()
    _write_transcript(full, _agy_reply(2, "Complete reply"))
    _write_transcript(
        agy_voice.transcript_path("transcript.jsonl"), _agy_reply(9, "Fallback reply")
    )
    target = {"presence_id": agy_voice.presence_id}
    with full.open("a", encoding="utf-8") as transcript:
        transcript.write('{"step_index": 3, "content": "unfi')
    partial = agy_voice.rpc("read_presence_replies", **target)
    assert partial["latest_step_index"] == 2 and partial["truncated"] is False

    with full.open("a", encoding="utf-8") as transcript:
        transcript.write(f"\n{json.dumps(_agy_reply(4, 'Later reply'))}\n")
    corrupt = agy_voice.client.call("read_presence_replies", target)
    assert corrupt.error is not None and corrupt.error.code == ErrorCode.INTERNAL_ERROR
    assert "transcript_full.jsonl" in corrupt.error.message


def test_read_does_not_fall_back_on_full_transcript_access_error(
    agy_voice: AgyVoiceHarness,
) -> None:
    agy_voice.transcript_path().mkdir(parents=True)
    _write_transcript(
        agy_voice.transcript_path("transcript.jsonl"), _agy_reply(4, "Fallback reply")
    )
    response = agy_voice.client.call(
        "read_presence_replies", {"presence_id": agy_voice.presence_id}
    )
    assert (
        response.error is not None and response.error.code == ErrorCode.INTERNAL_ERROR
    )
    assert "transcript_full.jsonl" in response.error.message


def test_read_rejects_transcript_path_escape(agy_voice: AgyVoiceHarness) -> None:
    target = agy_voice.register("agy", 2, vendor_session_id="../outside")
    escaped = agy_voice.client.call("read_presence_replies", {"presence_id": target})
    assert escaped.error is not None and escaped.error.code == ErrorCode.INVALID_REQUEST

    full = agy_voice.transcript_path()
    outside = agy_voice.brain_root.parent / "outside.jsonl"
    _write_transcript(outside, _agy_reply(7, "Private outside reply"))
    full.parent.mkdir(parents=True)
    full.symlink_to(outside)
    escaped = agy_voice.client.call(
        "read_presence_replies", {"presence_id": agy_voice.presence_id}
    )
    assert escaped.error is not None and escaped.error.code == ErrorCode.INVALID_REQUEST


@pytest.mark.parametrize("content", ["", None, 9, "invalid\x00argument"])
def test_send_rejects_invalid_content(agy_voice: AgyVoiceHarness, content: Any) -> None:
    target = agy_voice.register_sender()
    response = agy_voice.client.call(
        "send_presence_message", {"presence_id": target, "content": content}
    )
    assert (
        response.error is not None and response.error.code == ErrorCode.INVALID_REQUEST
    )


@pytest.mark.parametrize("missing", ["endpoint_addr", "antigravity_csrf_token"])
def test_send_requires_language_server_metadata(
    agy_voice: AgyVoiceHarness, missing: str
) -> None:
    target = agy_voice.register_sender(**{missing: None})
    response = agy_voice.client.call(
        "send_presence_message", {"presence_id": target, "content": "Hello"}
    )
    assert response.error is not None
    assert response.error.code == ErrorCode.SERVICE_UNAVAILABLE


@pytest.mark.parametrize(
    ("method", "params"),
    [("send_presence_message", {"content": "Hello"}), ("read_presence_replies", {})],
)
def test_voice_rpc_rejects_non_agy_and_missing_targets(
    agy_voice: AgyVoiceHarness, method: str, params: dict[str, Any]
) -> None:
    claude = agy_voice.register("claude", 2)
    wrong_harness = agy_voice.client.call(method, {"presence_id": claude, **params})
    assert (
        wrong_harness.error is not None
        and wrong_harness.error.code == ErrorCode.REFUSED
    )
    missing = agy_voice.client.call(method, {"presence_id": "missing", **params})
    assert missing.error is not None and missing.error.code == ErrorCode.NOT_FOUND


@pytest.mark.parametrize("failure", ["command", "unexpected", "json"])
def test_send_never_exposes_runner_secrets(
    agy_voice: AgyVoiceHarness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: str,
) -> None:
    project_secret = "target-project-1"
    target = agy_voice.register_sender(antigravity_project_id=project_secret)
    diagnostics = []

    def runner(_command: tuple[str, ...], env: Mapping[str, str]) -> str:
        diagnostic = (
            f"agentapi diagnostic {env['ANTIGRAVITY_CSRF_TOKEN']} "
            f"{env['ANTIGRAVITY_PROJECT_ID']}"
        )
        diagnostics.append(diagnostic)
        if failure == "command":
            raise AgyCommandError(diagnostic)
        if failure == "unexpected":
            raise OSError(diagnostic)
        return json.dumps({"response": {}, "error": diagnostic})

    monkeypatch.setattr(agy_voice.adapter, "_agy_runner", runner)
    response = agy_voice.client.call(
        "send_presence_message", {"presence_id": target, "content": "Hello"}
    )
    assert diagnostics == [f"agentapi diagnostic target-csrf-1 {project_secret}"]
    assert response.error is not None
    assert response.error.code == ErrorCode.SERVICE_UNAVAILABLE
    for output in (repr(response), caplog.text):
        assert "target-csrf-1" not in output
        assert project_secret not in output


@pytest.mark.parametrize(
    ("method", "params"),
    [("send_presence_message", {"content": "Hello"}), ("read_presence_replies", {})],
)
@pytest.mark.parametrize("identified", [False, True])
def test_voice_rpc_cannot_bind_caller_secret_to_the_target(
    agy_voice: AgyVoiceHarness,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    params: dict[str, Any],
    identified: bool,
) -> None:
    target = agy_voice.register_sender()
    caller = agy_voice.register_sender(2) if identified else None
    active_before = agy_voice.service.store.list_active_presences()
    secret_store = agy_voice.daemon.secret_store
    delivered_with = []

    def runner(command: tuple[str, ...], env: Mapping[str, str]) -> str:
        delivered_with.append(env["ANTIGRAVITY_CSRF_TOKEN"])
        return _agy_delivery_receipt(command)

    monkeypatch.setattr(agy_voice.adapter, "_agy_runner", runner)
    result = agy_voice.client.call(
        method,
        {
            "presence_id": target,
            "caller_harness": "agy",
            "caller_tmux_pane": "%2",
            "caller_vendor_session_id": "other-conversation",
            "caller_endpoint_addr": "127.0.0.1:40102",
            "antigravity_csrf_token": "caller-supplied-csrf",
            **params,
        },
        caller_presence_id=caller,
    )
    assert result.ok and result.result and result.result["presence_id"] == target
    assert agy_voice.service.store.list_active_presences() == active_before
    assert secret_store.get(target, "antigravity_csrf_token") == "target-csrf-1"
    if caller is not None:
        assert (
            secret_store.get(caller, "antigravity_csrf_token") == "caller-supplied-csrf"
        )
    agy_voice.rpc("send_presence_message", presence_id=target, content="Still works")
    assert delivered_with == ["target-csrf-1"] * (
        1 + int(method == "send_presence_message")
    )


def test_doctor_keeps_the_callers_stored_token(agy_voice: AgyVoiceHarness) -> None:
    caller = agy_voice.register_sender()
    stored = agy_voice.daemon.secret_store
    request = {
        "caller_tmux_pane": "%1",
        "caller_vendor_session_id": "conversation",
        "antigravity_csrf_token": "newer-csrf",
    }
    agy_voice.rpc("doctor", **request)
    assert stored.get(caller, "antigravity_csrf_token") == "target-csrf-1"
    # The same details in another request do reach this caller's token.
    agy_voice.rpc("list_workers", **request)
    assert stored.get(caller, "antigravity_csrf_token") == "newer-csrf"


@pytest.mark.parametrize(
    ("method", "params"),
    [("send_presence_message", {"content": "Hello"}), ("read_presence_replies", {})],
)
def test_voice_rpc_refuses_identified_review_callers(
    agy_voice: AgyVoiceHarness, method: str, params: dict[str, Any]
) -> None:
    target = agy_voice.register_sender()
    supervisor = agy_voice.register("claude", 2)
    reviewer = agy_voice.register("claude", 3)
    instance = agy_voice.rpc(
        "start_supervisor", supervisor_presence_id=supervisor, granted_by="human"
    )
    agy_voice.rpc(
        "bind_edge",
        instance_id=instance["instance_id"],
        supervisee_presence_id=reviewer,
        mandate="review",
    )
    response = agy_voice.client.call(
        method,
        {"presence_id": target, "caller_tmux_pane": "%3", **params},
    )
    assert response.error is not None
    assert response.error.code == ErrorCode.MANDATE_VIOLATION


def test_voice_client_applies_large_response_cap_to_read_only(
    agy_voice: AgyVoiceHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = "x" * supervision_client.MAX_RESPONSE_BYTES

    def respond(request: Request) -> tuple[Response, None]:
        return Response.success(request.request_id, {"content": content}), None

    # Keep the real daemon socket and wire framing while controlling response size.
    monkeypatch.setattr(agy_voice.service, "handle_request_with_context", respond)
    assert agy_voice.rpc("read_presence_replies") == {"content": content}
    sending = agy_voice.client.call("send_presence_message")
    assert sending.error is not None and sending.error.code == ErrorCode.INVALID_REQUEST

    monkeypatch.setattr(
        supervision_client,
        "MAX_LARGE_RESPONSE_BYTES",
        supervision_client.MAX_RESPONSE_BYTES,
    )
    oversized = agy_voice.client.call("read_presence_replies")
    assert oversized.error is not None
    assert oversized.error.code == ErrorCode.INVALID_REQUEST


def test_agy_forced_unbound_is_opt_in_for_legacy_queue(
    agy_voice: AgyVoiceHarness,
) -> None:
    agy_voice.dialog.set()
    agy_voice.report()
    assert agy_voice.rpc("list_pending_agy_approvals")["pending"] == []
    [call] = agy_voice.pending()
    assert call["tool_call_id"] == "tool"
    assert call["edge_id"] is None
    assert call["escalated_to_human"]
    reply = agy_voice.rpc(
        "human_answer_agy_approval",
        tool_call_id="tool",
        decision="decline",
        presence_id=agy_voice.presence_id,
        edge_id=None,
    )
    assert reply["ok"] and reply["status"] == "confirmed"
    assert agy_voice.sent == [("%1", "decline")]
    assert agy_voice.pending() == []


def test_agy_native_unbound_waits_for_observed_dialog(
    agy_voice: AgyVoiceHarness,
) -> None:
    agy_voice.report(approver_output={"decision": "allow"})
    assert agy_voice.observed.wait(timeout=1)
    assert agy_voice.pending() == []
    refused = agy_voice.client.call(
        "human_answer_agy_approval", {"tool_call_id": "tool", "decision": "accept"}
    )
    assert not refused.ok and refused.error is not None
    assert refused.error.code == ErrorCode.REFUSED.value
    assert not agy_voice.sent
    agy_voice.dialog.set()
    poller = agy_voice.service.agy_dialogs._agy_poller
    assert poller is not None
    poller.join(timeout=1)
    assert not poller.is_alive()
    [call] = agy_voice.pending()
    assert call["tool_call_id"] == "tool"


@pytest.mark.parametrize("clear", ["post", "stop", "allow", "deny"])
def test_agy_forced_unbound_clears_on_worker_progress(
    agy_voice: AgyVoiceHarness, clear: str
) -> None:
    agy_voice.report()
    assert len(agy_voice.pending()) == 1
    if clear == "post":
        result = agy_voice.rpc(
            "report_agy_post_tool_use",
            tool_call_id="tool",
            presence_id=agy_voice.presence_id,
        )
        assert result["cleared"] == ["tool"]
    elif clear == "stop":
        agy_voice.rpc(
            "record_event",
            producer_key="agy:stop:voice",
            kind="stop",
            presence_id=agy_voice.presence_id,
        )
    else:
        result = agy_voice.report("successor", effective_decision=clear)
        assert result == {"bound": False, "action": "noop"}
    assert agy_voice.pending() == []


def test_agy_guard_refusal_preserves_reason_and_zero_input(
    agy_voice: AgyVoiceHarness,
) -> None:
    agy_voice.report()
    agy_voice.guard_error = "synchronize-panes enabled"
    reply = agy_voice.rpc(
        "human_answer_agy_approval", tool_call_id="tool", decision="accept"
    )
    assert not reply["ok"]
    assert reply["message"] == "synchronize-panes enabled"
    assert agy_voice.sent == []


def test_agy_voice_first_legacy_race_sends_only_once(
    agy_voice: AgyVoiceHarness,
) -> None:
    agy_voice.dialog.set()
    agy_voice.clear_on_input = False
    agy_voice.report()
    [call] = agy_voice.rpc("list_human_approvals")["pending"]
    replies: list[Response] = []
    answerer = threading.Thread(
        target=lambda: replies.append(agy_voice.answer(call["request_id"])), daemon=True
    )
    answerer.start()
    try:
        assert agy_voice.input_sent.wait(timeout=1)
        duplicate = agy_voice.rpc(
            "human_answer_agy_approval", tool_call_id="tool", decision="accept"
        )
        assert not duplicate["ok"]
        assert agy_voice.rpc(
            "report_agy_post_tool_use",
            tool_call_id="tool",
            presence_id=agy_voice.presence_id,
        )["cleared"] == ["tool"]
    finally:
        answerer.join(timeout=2)
    assert not answerer.is_alive()
    [first] = replies
    assert first.ok and first.result is not None and first.result["settled"]
    assert agy_voice.sent == [("%1", "accept")]
    later = agy_voice.answer(call["request_id"])
    assert later.ok and later.result is not None
    assert later.result["status"] == "already_settled"


def test_agy_pane_first_and_reused_id_cannot_receive_stale_answer(
    agy_voice: AgyVoiceHarness,
) -> None:
    edge_id = agy_voice.bind()
    agy_voice.report(rewritten_args={"CommandLine": "git status --short"})
    [call] = agy_voice.rpc("list_human_approvals")["pending"]
    assert call["edge_id"] == edge_id and call["can_answer"]
    assert call["command_or_path"] == "git status --short"
    assert call["approver_reason"] == "Inspect status"
    agy_voice.rpc(
        "report_agy_post_tool_use",
        tool_call_id="tool",
        presence_id=agy_voice.presence_id,
    )
    agy_voice.report(tool_args={"CommandLine": "git diff"})
    agy_voice.dialog.set()
    [replacement] = agy_voice.rpc("list_human_approvals")["pending"]
    assert replacement["request_id"] != call["request_id"]
    stale = agy_voice.answer(call["request_id"])
    assert stale.ok and stale.result is not None
    assert stale.result["status"] == "already_settled" and not stale.result["settled"]
    assert agy_voice.sent == []
    refused = agy_voice.answer(replacement["request_id"], decision="allow_always")
    assert not refused.ok and refused.error is not None
    assert refused.error.code == ErrorCode.REFUSED.value
    answered = agy_voice.answer(replacement["request_id"], decision="decline")
    assert answered.ok and answered.result is not None and answered.result["settled"]
    assert agy_voice.sent == [("%1", "decline")]


@pytest.mark.parametrize("bound", [False, True])
@pytest.mark.parametrize(
    "transition", ["open", "post", "stop", "silent_stop", "successor"]
)
def test_agy_approval_changes_wake_blocked_socket_wait(
    agy_voice: AgyVoiceHarness,
    monkeypatch: pytest.MonkeyPatch,
    bound: bool,
    transition: str,
) -> None:
    if bound:
        agy_voice.bind()
    if transition != "open":
        agy_voice.report()
    params = {"presence_id": agy_voice.presence_id}
    before = agy_voice.rpc("list_human_approvals", **params)
    assert len(before["pending"]) == int(transition != "open")
    blocked = threading.Event()
    wait = agy_voice.service.events.condition.wait

    def signal_blocked(timeout: float | None = None) -> bool:
        blocked.set()
        return wait(timeout)

    monkeypatch.setattr(agy_voice.service.events.condition, "wait", signal_blocked)
    with ThreadPoolExecutor(max_workers=1) as executor:
        waiting = executor.submit(
            agy_voice.client.call,
            "wait_presence_event",
            {
                **params,
                "approval_fingerprint": before["approval_fingerprint"],
                "timeout": 1.5,
            },
            io_timeout=6.5,
        )
        assert blocked.wait(timeout=1), waiting.result(timeout=2)
        assert agy_voice.rpc("ping")["status"] == "ok"
        started = time.monotonic()
        if transition == "open":
            agy_voice.report()
        elif transition == "post":
            agy_voice.rpc("report_agy_post_tool_use", tool_call_id="tool", **params)
        elif transition in {"stop", "silent_stop"}:
            agy_voice.rpc(
                "record_event",
                producer_key="agy:stop:voice",
                kind="stop",
                payload_json={"continuationActive": transition == "silent_stop"},
                **params,
            )
        else:
            agy_voice.report("successor", effective_decision="deny")
        response = waiting.result(timeout=0.5)
        assert time.monotonic() - started < 0.5
    assert response.ok and response.result is not None, response.error
    assert not response.result["timed_out"] and response.result["approvals_changed"]
    if transition == "stop":
        # Approval clearance and the Stop event are separately observable changes.
        event = agy_voice.rpc("wait_presence_event", timeout=0, **params)["event"]
        assert event["kind"] == "stop"
    else:
        assert response.result["event"] is None


def test_agy_uncertain_input_leaves_occurrence_unanswerable(
    agy_voice: AgyVoiceHarness,
) -> None:
    agy_voice.dialog.set()
    agy_voice.clear_on_input = False
    agy_voice.report()
    [call] = agy_voice.rpc("list_human_approvals")["pending"]
    unknown = agy_voice.answer(call["request_id"], decision="decline")
    assert not unknown.ok and unknown.error is not None
    assert unknown.error.code == ErrorCode.SERVICE_UNAVAILABLE.value
    [pending] = agy_voice.rpc("list_human_approvals")["pending"]
    assert not pending["can_answer"]
    duplicate = agy_voice.answer(call["request_id"], decision="decline")
    assert not duplicate.ok and duplicate.error is not None
    assert duplicate.error.code == ErrorCode.REFUSED.value
    assert agy_voice.sent == [("%1", "decline")]


def test_agy_occurrence_rejects_another_presence(agy_voice: AgyVoiceHarness) -> None:
    agy_voice.dialog.set()
    agy_voice.report()
    [call] = agy_voice.rpc("list_human_approvals")["pending"]
    other = agy_voice.register("agy", 2)
    answer = agy_voice.client.call(
        "human_answer_approval",
        {
            "harness": "agy",
            "presence_id": other,
            "request_id": call["request_id"],
            "decision": "accept",
        },
    )
    assert not answer.ok and answer.error is not None
    assert answer.error.code == ErrorCode.REFUSED.value
    assert agy_voice.sent == []


@pytest.fixture
def voice_hub(tmp_path, monkeypatch):
    path = tmp_path / "run" / "hub.sock"
    service = build_service(
        path,
        InMemoryStore(),
        tmux=FakeTmux(100, {f"%{n}": ("@1", 200 + n) for n in range(1, 7)}),
    )
    blocked = threading.Event()
    original = service.events.condition.wait

    def signal_wait(timeout=None):
        blocked.set()
        return original(timeout)

    monkeypatch.setattr(service.events.condition, "wait", signal_wait)
    daemon = SupervisionDaemon(path, service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    try:
        daemon.wait_until_ready(timeout=2)
        supervisor, worker, reviewer, other = [
            service.register_presence(
                harness="claude",
                project_realpath="/tmp",
                tmux_server_pid=100,
                tmux_window="@1",
                tmux_pane=f"%{n}",
                pid=200 + n,
            )["presence_id"]
            for n in range(1, 5)
        ]
        instance = service.start_supervisor_instance(supervisor, granted_by="human")[
            "instance_id"
        ]
        edge = service.bind_edge(instance, worker, mandate="execute")["edge_id"]
        service.bind_edge(instance, reviewer, mandate="review")
        yield (
            SupervisionClient(path),
            service.permission_coordinator,
            worker,
            edge,
            reviewer,
            other,
            blocked,
            service,
        )
    finally:
        daemon.shutdown()
        thread.join(timeout=2)
        assert not thread.is_alive()


def _voice_result(client, method, **params) -> dict[str, Any]:
    reply = client.call(method, params)
    assert reply.ok and reply.result is not None, reply.error
    return reply.result


def _wait_for_change(client, blocked, action):
    digest = _voice_result(client, "list_human_approvals")["approval_fingerprint"]
    blocked.clear()
    with ThreadPoolExecutor() as pool:
        future = pool.submit(
            client.call,
            "wait_presence_event",
            {"approval_fingerprint": digest, "timeout": 2},
            io_timeout=7,
        )
        assert blocked.wait(1)
        assert client.call("ping").ok
        start = time.monotonic()
        action()
        reply = future.result(timeout=0.5)
        assert time.monotonic() - start < 0.5
        assert (
            reply.result
            and reply.result["approvals_changed"]
            and not reply.result["timed_out"]
        )
        assert reply.result["event"] is None
        assert reply.result["approval_fingerprint"] != digest


@pytest.mark.parametrize("ending", ["accept", "decline", "running", "idle", "expire"])
def test_voice_claude_lifecycle(voice_hub, ending):
    client, holds, worker, edge, _, other, blocked, _ = voice_hub

    def register():
        holds.register_pending(
            "req",
            presence_id=worker,
            edge_id=edge,
            tool_name="Bash",
            tool_args={"command": "ls"},
        )

    _wait_for_change(client, blocked, register)
    snapshot = _voice_result(client, "list_human_approvals", presence_id=worker)
    (row,) = snapshot["pending"]
    assert row["command_or_path"] == "ls" and row["can_answer"]
    assert (
        snapshot["approval_fingerprint"]
        == _voice_result(client, "list_human_approvals")["approval_fingerprint"]
    )
    assert not _voice_result(client, "list_human_approvals", presence_id=other)[
        "pending"
    ]
    params = {
        "harness": "claude",
        "presence_id": worker,
        "request_id": "req",
        "decision": "accept",
    }
    wrong = client.call("human_answer_approval", params | {"presence_id": other})
    assert wrong.error and wrong.error.code == ErrorCode.REFUSED
    assert (
        holds.resolve("req", decision="allow", presence_id=worker, edge_id="wrong")
        is None
    )
    assert (
        holds.resolve("req", decision="allow", presence_id=other, edge_id=edge) is None
    )

    def finish():
        if ending in ("accept", "decline"):
            result = _voice_result(
                client,
                "human_answer_approval",
                **(params | {"decision": ending, "reason": "checked"}),
            )
            assert result["settled"]
            entry = holds.get("req")
            assert entry.reason == "checked" and entry.decision == (
                "allow" if ending == "accept" else "deny"
            )
            assert not holds.retire_on_native_answer("running", presence_id=worker)
        elif ending == "expire":
            assert holds.expire("req")
        else:
            assert _voice_result(
                client,
                "retire_held_permission",
                request_id="req",
                presence_id=worker,
                claude_state=ending,
            )["retired"] == ["req"]

    _wait_for_change(client, blocked, finish)
    again = _voice_result(client, "human_answer_approval", **params)
    assert not again["settled"] and again["status"] == "already_settled"


def test_voice_permissions(voice_hub):
    client, _, worker, edge, reviewer, _, _, _ = voice_hub
    for method in (
        "list_human_approvals",
        "human_answer_approval",
        "wait_presence_event",
    ):
        reply = client.call(
            method, {"presence_id": worker}, caller_presence_id=reviewer
        )
        assert reply.error and reply.error.code == ErrorCode.MANDATE_VIOLATION
    for key in ("override", "human_override"):
        reply = client.call("record_approval", {"edge_id": edge, key: True})
        assert (
            reply.error
            and reply.error.code == ErrorCode.INVALID_REQUEST
            and key in reply.error.message
        )
    for decision in ("allow_always", "accept_for_session"):
        reply = client.call(
            "human_answer_approval",
            {
                "presence_id": worker,
                "harness": "claude",
                "request_id": "req",
                "decision": decision,
            },
        )
        assert reply.error and reply.error.code == ErrorCode.REFUSED


def test_voice_event_cursor_and_timeout(voice_hub):
    client, _, worker, _, _, other, _, service = voice_hub
    assert client.io_timeout == 5
    assert not client.call("wait_presence_event", {"timeout": 0}).ok
    baseline = service.record_event(producer_key="one", presence_id=worker, kind="stop")
    params = {
        "presence_id": worker,
        "after_event_id": baseline["event_id"],
        "timeout": 0.02,
    }
    for bad in ({"presence_id": other}, {"after_event_id": "missing"}):
        reply = client.call("wait_presence_event", params | bad)
        assert reply.error and reply.error.code == ErrorCode.NOT_FOUND
    short = SupervisionClient(client.socket_path, io_timeout=0.001)
    reply = short.call("wait_presence_event", params, io_timeout=5.02)
    assert reply.result and reply.result["timed_out"] and reply.result["event"] is None
    service.record_event(producer_key="two", presence_id=worker, kind="error")
    service.record_event(producer_key="three", presence_id=worker, kind="stop")
    assert (
        _voice_result(client, "wait_presence_event", **params)["event"]["producer_key"]
        == "two"
    )


def test_wait_rechecks_snapshot_after_concurrent_change(voice_hub, monkeypatch):
    client, holds, worker, edge, _, _, slept, _ = voice_hub
    digest = _voice_result(client, "list_human_approvals")["approval_fingerprint"]
    original = holds.list_pending
    seen = []

    def list_pending(*, presence_id):
        rows = original(presence_id=presence_id)
        if presence_id == worker:
            seen.append([row["request_id"] for row in rows])
            if len(seen) == 1:
                holds.register_pending(
                    "during", presence_id=worker, edge_id=edge, tool_name="Read"
                )
        return rows

    monkeypatch.setattr(holds, "list_pending", list_pending)
    waited = _voice_result(
        client, "wait_presence_event", approval_fingerprint=digest, timeout=2
    )
    assert waited["approvals_changed"] and seen == [[], ["during"]]
    assert not slept.is_set()


def test_edge_wait_does_not_hold_condition_over_store_reads(voice_hub, monkeypatch):
    client, _, _, edge, _, _, _, service = voice_hub
    reading = threading.Event()
    release = threading.Event()
    original = service.store.list_events_for_edge

    def read(*args, **kwargs):
        reading.set()
        assert release.wait(2)
        return original(*args, **kwargs)

    monkeypatch.setattr(service.store, "list_events_for_edge", read)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(client.call, "wait_event", {"edge_id": edge, "timeout": 0})
        try:
            assert reading.wait(1)
            pool.submit(service.events.notify_change).result(timeout=0.5)
        finally:
            release.set()
        assert future.result().ok


@pytest.mark.parametrize("ending", ["expire", "finish", "answer"])
def test_voice_hook_completion_without_reminder(voice_hub, monkeypatch, ending):
    client, _, worker, _, _, _, blocked, service = voice_hub
    monkeypatch.setattr(service.events, "reminder_edge_active", lambda edge_id: False)
    held = threading.Event()
    wait = service.permission_holds._await_held_permission

    def wait_when_held(entry, **kwargs):
        held.set()
        wait(entry, **kwargs)

    monkeypatch.setattr(
        service.permission_holds, "_await_held_permission", wait_when_held
    )
    with ThreadPoolExecutor() as pool:
        hook = pool.submit(
            client.call,
            "hold_permission_request",
            {
                "producer_key": "hook",
                "tool_name": "Read",
                "presence_id": worker,
                "tool_input": {"file_path": "/tmp/example"},
                "payload_json": {"call": "digest"},
                "hold_timeout": 0.35 if ending == "expire" else 2,
            },
        )
        assert held.wait(1)
        (row,) = _voice_result(client, "list_human_approvals")["pending"]

        def finish():
            if ending == "answer":
                assert _voice_result(
                    client,
                    "human_answer_approval",
                    harness="claude",
                    presence_id=worker,
                    request_id=row["request_id"],
                    decision="decline",
                    reason="no",
                )["settled"]
            elif ending == "finish":
                assert client.call(
                    "record_event",
                    {
                        "producer_key": "claude:finish",
                        "kind": "completion",
                        "presence_id": worker,
                        "payload_json": {"call": "digest"},
                    },
                ).ok

        _wait_for_change(client, blocked, finish)
        result = hook.result(timeout=0.5).result
        assert result and result["held"]
        if ending == "answer":
            assert result["decision"] == "deny" and result["reason"] == "no"
        else:
            assert result["decision"] is None
            assert result["state"] == ("expired" if ending == "expire" else "retired")


def test_voice_review_caller_pane_is_distinct_from_target(voice_hub):
    client, _, worker, _, reviewer, _, _, _ = voice_hub
    reply = client.call(
        "list_human_approvals", {"presence_id": worker, "caller_tmux_pane": "%3"}
    )
    assert reply.error and reply.error.code == ErrorCode.MANDATE_VIOLATION
    reply = client.call(
        "list_human_approvals",
        {"presence_id": worker, "caller_harness": "claude", "caller_tmux_pane": "%1"},
        caller_presence_id=reviewer,
    )
    assert reply.error and reply.error.code == ErrorCode.MANDATE_VIOLATION
    assert client.call("list_human_approvals", {"presence_id": reviewer}).ok


def test_unbound_stop_wait_ignores_silent_and_spurious_wakes(agy_voice, monkeypatch):
    waiting = threading.Event()
    original = agy_voice.service.events.condition.wait

    def reached_wait(timeout=None):
        waiting.set()
        return original(timeout)

    monkeypatch.setattr(agy_voice.service.events.condition, "wait", reached_wait)
    target = {"presence_id": agy_voice.presence_id}
    with ThreadPoolExecutor() as pool:
        future = pool.submit(
            agy_voice.client.call,
            "wait_presence_event",
            {**target, "timeout": 2},
            io_timeout=7,
        )
        assert waiting.wait(1)
        agy_voice.rpc(
            "record_event",
            **target,
            kind="stop",
            producer_key="agy:stop:intermediate",
            payload_json={"continuationActive": True},
        )
        with agy_voice.service.events.condition:
            waiting.clear()
            agy_voice.service.events.condition.notify_all()
        assert waiting.wait(1) and not future.done()
        start = time.monotonic()
        event = agy_voice.rpc(
            "record_event", **target, kind="stop", producer_key="agy:stop:final"
        )
        reply = future.result(timeout=0.5)
        assert time.monotonic() - start < 0.5
        assert reply.result and reply.result["event"]["event_id"] == event["event_id"]
        assert not reply.result["approvals_changed"] and not reply.result["timed_out"]


def test_empty_baseline_returns_earliest_eligible_event(voice_hub):
    client, _, worker, _, _, _, _, service = voice_hub
    service.record_event(producer_key="first", presence_id=worker, kind="error")
    service.record_event(producer_key="second", presence_id=worker, kind="stop")
    reply = _voice_result(client, "wait_presence_event", presence_id=worker, timeout=0)
    assert reply["event"]["producer_key"] == "first"


def test_claude_owner_survives_another_active_binding(voice_hub):
    client, holds, worker, edge, _, _, _, service = voice_hub
    holds.register_pending("owned", presence_id=worker, edge_id=edge, tool_name="Read")
    service.bind_edge(
        service.store.get_edge(edge)["instance_id"], worker, mandate="investigate"
    )
    (row,) = _voice_result(client, "list_human_approvals")["pending"]
    assert row["edge_id"] == edge
    result = _voice_result(
        client,
        "human_answer_approval",
        harness="claude",
        presence_id=worker,
        request_id="owned",
        decision="accept",
    )
    assert result["settled"]


def test_agy_owner_survives_another_active_binding(agy_voice):
    edge = agy_voice.bind()
    agy_voice.dialog.set()
    agy_voice.report()
    service = agy_voice.service
    service.bind_edge(
        service.store.get_edge(edge)["instance_id"],
        agy_voice.presence_id,
        mandate="investigate",
    )
    (row,) = agy_voice.rpc("list_human_approvals")["pending"]
    assert row["edge_id"] == edge
    result = agy_voice.answer(row["request_id"], decision="decline")
    assert result.result and result.result["settled"]
    assert agy_voice.sent == [("%1", "decline")]


def test_retirement_waits_for_an_inflight_human_answer(voice_hub, monkeypatch):
    client, holds, worker, edge, _, _, _, service = voice_hub
    holds.register_pending("owned", presence_id=worker, edge_id=edge, tool_name="Read")
    entered, release, retiring = threading.Event(), threading.Event(), threading.Event()
    resolve = holds.resolve
    confirm = service.workers._confirm_retiring_pane

    def paused(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        return resolve(*args, **kwargs)

    def observed(*args, **kwargs):
        result = confirm(*args, **kwargs)
        retiring.set()
        return result

    monkeypatch.setattr(holds, "resolve", paused)
    monkeypatch.setattr(service.workers, "_confirm_retiring_pane", observed)
    with ThreadPoolExecutor() as pool:
        answer = pool.submit(
            client.call,
            "human_answer_approval",
            {
                "harness": "claude",
                "presence_id": worker,
                "request_id": "owned",
                "decision": "accept",
            },
        )
        try:
            assert entered.wait(1)
            retire = pool.submit(service.retire_edge, edge, kill_pane=False)
            assert retiring.wait(1)
            with pytest.raises(TimeoutError):
                retire.result(timeout=0.1)
            assert service.store.get_edge(edge)["retired_at"] is None
        finally:
            release.set()
        assert answer.result().ok
        assert retire.result()["retired"]


def test_codex_voice_handles_cannot_cross_workers_with_same_vendor_id(
    voice_hub, tmp_path
):
    client, _, _, edge, _, _, blocked, service = voice_hub
    instance = service.store.get_edge(edge)["instance_id"]
    workers = {}
    with ExitStack() as cleanup:
        for pane in (5, 6):
            thread = f"worker-{pane}"
            server = FakeCodexAppServer(tmp_path / thread / "codex.sock")
            server.threads[thread] = {
                "id": thread,
                "status": {"type": "idle"},
                "turns": [],
            }
            server.start()
            cleanup.callback(server.stop)
            pid = service.register_presence(
                harness="codex",
                project_realpath="/repo",
                tmux_server_pid=100,
                tmux_pane=f"%{pane}",
                vendor_session_id=thread,
                endpoint_kind="codex_rpc",
                endpoint_addr=str(server.socket_path),
            )["presence_id"]
            service.bind_edge(instance, pid, mandate="execute")
            _wait_for_subscriber(server, thread)
            _wait_for_change(
                client,
                blocked,
                lambda server=server, thread=thread: _push_approval(server, thread, 1),
            )
            workers[pid] = server
        cleanup.callback(service.adapters["codex"].close_watchers)
        first, second = workers
        rows = {
            r["presence_id"]: r
            for r in _voice_result(client, "list_human_approvals")["pending"]
        }
        assert set(rows) == set(workers)
        params = {
            "harness": "codex",
            "presence_id": first,
            "request_id": rows[second]["request_id"],
            "decision": "accept",
        }
        wrong = client.call("human_answer_approval", params, io_timeout=30)
        assert wrong.error and wrong.error.code == ErrorCode.REFUSED
        assert not any(server.client_responses for server in workers.values())
        for pid, decision in ((second, "accept"), (first, "decline")):
            reply = client.call(
                "human_answer_approval",
                params
                | {
                    "presence_id": pid,
                    "request_id": rows[pid]["request_id"],
                    "decision": decision,
                },
                io_timeout=30,
            )
            assert reply.result and reply.result["settled"]
            assert workers[pid].client_responses == [
                {"id": 1, "result": {"decision": decision}}
            ]


def test_presence_messages_report_stop_cursor_and_typed_text_only(agy_voice):
    target = {"presence_id": agy_voice.presence_id}
    stop = agy_voice.rpc(
        "record_event", **target, kind="stop", producer_key="agy:stop:old"
    )
    _write_transcript(
        agy_voice.transcript_path(),
        {
            "step_index": 0,
            "source": "USER_EXPLICIT",
            "type": "USER_INPUT",
            "content": "<USER_REQUEST>\nHello\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n"
            "The current local time is: 2026-12-18T12:22:43+11:00.\n"
            "</ADDITIONAL_METADATA>",
        },
        # agy records a human:voice delivery as a system message, untitled.
        {
            "step_index": 1,
            "source": "SYSTEM",
            "type": "SYSTEM_MESSAGE",
            "content": "The following is a <SYSTEM_MESSAGE> not actually sent by "
            "the user. It is provided by the system as important information to "
            "pay attention to.\n\n<SYSTEM_MESSAGE>\n[Message] "
            "timestamp=2026-12-18T01:23:33Z sender=system "
            "priority=MESSAGE_PRIORITY_HIGH content=Hello again\n</SYSTEM_MESSAGE>",
        },
    )
    page = agy_voice.rpc("read_presence_replies", **target)
    assert page["latest_event_id"] == stop["event_id"]
    assert page["latest_step_index"] == 1
    assert page["messages"] == [
        {"step_index": 0, "role": "user", "created_at": None, "content": "Hello"}
    ]
    assert page["replies"] == []


def _voice_mandate(root):
    return {
        "task_statement": "Review this project",
        "cwd_root": root,
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        "granted_by": "human",
    }


def test_claude_coverage_wakes_waiter_on_grant_and_replacement(voice_hub):
    client, holds, _, _, _, worker, blocked, service = voice_hub
    supervisor = service.register_presence(
        harness="agy", project_realpath="/repo", tmux_server_pid=100, tmux_pane="%5"
    )["presence_id"]
    instance = service.start_supervisor_instance(supervisor, granted_by="human")[
        "instance_id"
    ]
    edge = service.bind_edge(instance, worker, mandate="execute")["edge_id"]
    for key, fields in [
        ("inside", {"target_path": "/repo/a"}),
        ("outside", {"tool_args": {"file_path": "/other/a"}}),
    ]:
        holds.register_pending(
            key, presence_id=worker, edge_id=edge, tool_name="Read", **fields
        )

    def pending():
        return [
            row["request_id"]
            for row in _voice_result(client, "list_human_approvals")["pending"]
        ]

    assert pending() == ["inside", "outside"]
    _wait_for_change(
        client,
        blocked,
        lambda: _voice_result(
            client, "grant_approval_mandate", edge_id=edge, **_voice_mandate("/repo")
        ),
    )
    assert pending() == ["outside"]
    _wait_for_change(
        client,
        blocked,
        lambda: _voice_result(
            client,
            "bind_edge",
            instance_id=instance,
            supervisee_presence_id=worker,
            mandate="execute",
            approval_mandate=_voice_mandate("/other"),
        ),
    )
    assert pending() == ["inside"]
    assert _voice_result(
        client,
        "human_answer_approval",
        harness="claude",
        presence_id=worker,
        request_id="inside",
        decision="decline",
    )["settled"]


@pytest.fixture
def voice_codex(voice_hub, tmp_path):
    client, _, _, edge, _, _, _, service = voice_hub
    instance = service.store.get_edge(edge)["instance_id"]
    server = FakeCodexAppServer(tmp_path / "worker" / "codex.sock")
    server.threads["worker"] = {"id": "worker", "status": {"type": "idle"}, "turns": []}
    server.threads["child"] = {"id": "child", "parentThreadId": "worker"}
    server.threads["stranger"] = {"id": "stranger"}
    server.start()
    try:
        presence = service.register_presence(
            harness="codex",
            project_realpath="/repo",
            tmux_server_pid=100,
            tmux_pane="%5",
            vendor_session_id="worker",
            endpoint_kind="codex_rpc",
            endpoint_addr=str(server.socket_path),
        )
        owner = service.bind_edge(instance, presence["presence_id"], mandate="execute")[
            "edge_id"
        ]
        _wait_for_subscriber(server, "worker")
        yield client, service, server, presence, owner
    finally:
        service.adapters["codex"].close_watchers()
        server.stop()


def test_codex_supervisor_covers_worker_and_helper_until_expiry(voice_codex):
    client, service, server, presence, owner = voice_codex
    lineage = server.held_reads["child"] = threading.Event()
    _push_approval(server, "worker", 1)
    _push_approval(server, "worker", 2, owner="child")
    _human_rows(service.adapters["codex"], presence, 2, answerable=1)
    lineage.set()
    _human_rows(service.adapters["codex"], presence, 2, answerable=2)

    def pending():
        return _voice_result(client, "list_human_approvals")["pending"]

    assert len(pending()) == 2
    grant = _voice_result(
        client,
        "grant_approval_mandate",
        edge_id=owner,
        **_voice_mandate("/outside/mandate"),
    )
    assert pending() == []
    service.store.mandates[grant["mandate_id"]]["expires_at"] = "2000-01-01T00:00:00Z"
    assert len(pending()) == 2


@pytest.mark.parametrize(
    ("kind", "params", "shown", "answerable"),
    [
        ("commandExecution/requestApproval", {"cwd": "/outside"}, True, True),
        (
            "commandExecution/requestApproval",
            {"networkApprovalContext": {"host": "remote"}},
            True,
            True,
        ),
        ("commandExecution/requestApproval", {"threadId": "stranger"}, True, False),
        ("fileChange/requestApproval", {"path": "/repo/file"}, False, True),
        ("fileChange/requestApproval", {"path": "/outside/file"}, True, True),
        ("tool/requestUserInput", {}, True, False),
    ],
)
def test_codex_only_uncovered_requests_reach_human(
    voice_codex, kind, params, shown, answerable
):
    client, service, server, presence, owner = voice_codex
    _voice_result(
        client, "grant_approval_mandate", edge_id=owner, **_voice_mandate("/repo")
    )
    assert server.push_to_subscribers(
        "worker",
        {
            "id": 1,
            "method": f"item/{kind}",
            "params": {
                "threadId": "worker",
                "turnId": "turn",
                "itemId": "item",
                "cwd": "/repo",
                "command": "pwd",
                "availableDecisions": ["accept", "decline"],
                **params,
            },
        },
    )
    [recorded] = _human_rows(service.adapters["codex"], presence, 1)
    assert recorded["can_answer"] == answerable
    pending = _voice_result(client, "list_human_approvals")["pending"]
    assert bool(pending) == shown
    if shown and answerable:
        assert _voice_result(
            client,
            "human_answer_approval",
            harness="codex",
            presence_id=presence["presence_id"],
            request_id=pending[0]["request_id"],
            decision="decline",
        )["settled"]


@pytest.mark.parametrize(
    ("method", "params"),
    [("send_presence_message", {"content": "Hello"}), ("read_presence_replies", {})],
)
def test_voice_requires_registered_conversation(agy_voice, method, params):
    target = agy_voice.register("agy", 3)
    response = agy_voice.client.call(method, {"presence_id": target, **params})
    assert response.error is not None
    assert response.error.code == ErrorCode.REFUSED
    assert response.error.message == "no registered agy conversation"
    assert not agy_voice.sent
