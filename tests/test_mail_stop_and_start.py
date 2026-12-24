"""What a session is told of its mail when it stops, and when it starts again."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from denubis_supervision import daemon
from denubis_supervision.callers import Callers
from denubis_supervision.client import SupervisionClient
from denubis_supervision.events import Events
from denubis_supervision.mail_store import MailStore
from denubis_supervision.protocol import Request, Response, encode_message
from denubis_supervision.wake import MAX_STOP_BLOCK_BYTES
from test_mail_calling_session import _serving
from test_mail_delivery import (
    CLAUDE,
    CODEX,
    codex,
    inbox,
    look,
    ping,
    server,
    start,
    texts,
)
from test_mail_hooks import SILENT, Program, session_in
from test_mail_requests import (
    FIRST,
    SECOND,
    THIRD,
    Session,
    needs_proc,
    open_session,
    record,
    tmux,
)

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator
    from pathlib import Path

    from denubis_supervision.service import SupervisionService
    from supervision_fake_tmux import FakeTmux
    from test_mail_delivery import ClaudeInbox, CodexServer, Start
    from test_mail_requests import Open
    from test_mail_store import Record

__all__ = ["inbox", "open_session", "record", "server", "start", "tmux"]
pytestmark = [pytest.mark.live, needs_proc]

WAITING = "[mail] {}. Read with mail_read when it suits you."


@pytest.fixture
def service(start: Start) -> SupervisionService:
    return start()


@pytest.fixture
def asker(service: SupervisionService, open_session: Open) -> Session:
    """It writes the mail. Nothing can be pushed to it."""
    session = open_session(service, "claude")
    session.register("the asker's")
    return session


class Hub:
    """The service's socket, on which a test speaks as a hook of a session."""

    def __init__(self, path: str, monkeypatch: pytest.MonkeyPatch) -> None:
        self.path = path
        self.speaker: Session | None = None
        self.finished = threading.Semaphore(0)
        finish = daemon._RequestHandler.finish

        def finished(handler: daemon._RequestHandler) -> None:
            finish(handler)
            self.finished.release()

        monkeypatch.setattr(daemon._RequestHandler, "finish", finished)
        real = daemon._process_of
        monkeypatch.setattr(
            daemon,
            "_process_of",
            lambda connection: (
                real(connection) if self.speaker is None else self.speaker.command
            ),
        )

    def ask(self, speaker: Session, request: dict[str, Any]) -> dict[str, Any]:
        response = self.answer(speaker, request)
        assert response.ok, response.error
        return response.result or {}

    def answer(self, speaker: Session, request: dict[str, Any]) -> Response:
        """Ask, and wait until the service has also done what follows its answer."""
        self.speaker = speaker
        response = SupervisionClient(self.path).call(**request)
        assert self.finished.acquire(timeout=10)
        self.speaker = None
        return response

    def stop(self, session: Session, conversation: str, **event: Any) -> str | None:
        """Report a stop as its hook does, and return what the hook would print."""
        return self.ask(session, stopped(session, conversation, **event)).get(
            "pending_wake"
        )

    def begin(
        self,
        session: Session,
        conversation: str,
        source: str,
        endpoint: str | None = None,
    ) -> str | None:
        said = named(session, conversation) | {"source": source}
        if endpoint is not None:
            said["endpoint_addr"] = endpoint
        registered = self.ask(session, {"method": "register_presence", "params": said})
        session.presence = registered["presence_id"]
        session.address = registered["address"]
        return registered.get("mail_waiting")

    def leave(self, speaker: Session, request: dict[str, Any]) -> socket.socket:
        """Send a request without waiting for its answer."""
        self.speaker = speaker
        connection = socket.socket(socket.AF_UNIX)
        connection.connect(self.path)
        connection.sendall(encode_message(Request(**request)).encode())
        return connection


def named(session: Session, conversation: str) -> dict[str, Any]:
    """What the hooks of a session say of it, at a start and at a stop."""
    presence = session.service.store.get_presence(session.presence)
    kinds = {"claude": "claude_inbox", "codex": "codex_rpc", "agy": "agy_agentapi"}
    return {
        "harness": session.harness,
        "vendor_session_id": conversation,
        "project_realpath": f"/work/{session.harness}",
        "tmux_pane": session.pane,
        "endpoint_kind": kinds[session.harness],
        "endpoint_addr": presence["endpoint_addr"] if presence else None,
        "capabilities": [],
    }


def stopped(session: Session, conversation: str, **event: Any) -> dict[str, Any]:
    params = {
        "producer_key": f"{session.harness}:{conversation}:Stop:{uuid4()}",
        "vendor_session_id": conversation,
        "kind": "stop",
        "payload_json": {},
        "registration": named(session, conversation),
    }
    return {"method": "record_event", "params": params | event}


@pytest.fixture
def hub(
    service: SupervisionService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Hub]:
    with _serving(service, tmp_path) as path:
        yield Hub(path, monkeypatch)


@pytest.fixture
def reader(service: SupervisionService, open_session: Open) -> Session:
    """A Codex without a socket, which no push reaches."""
    session = open_session(service, "codex")
    session.register(CODEX)
    return session


def announced(record: Record, message_id: str, session: Session) -> bool:
    return record.delivery(message_id, session.address)["announced_at"] is not None


def away(*_args: object, **_options: object) -> None:
    raise OSError("the record is away")


@contextmanager
def held(record: Record) -> Generator[None]:
    """Let nobody write a mark on a delivery. They can be read."""
    with record.connect() as holder:
        holder.execute(f"SELECT FROM {record.schema}.mail_deliveries FOR UPDATE")
        yield


# ---- the installed hooks ----


@contextmanager
def _program(folder: Path, name: str, tmux: FakeTmux, pane: str) -> Generator[Program]:
    with Program(folder, name, subprocess.Popen) as running:
        tmux.panes[pane] = ("@1", running.process.pid)
        yield running


def told(printed: tuple[int, str]) -> Any:
    status, output = printed
    assert status == 0, output
    return json.loads(output)


@pytest.mark.parametrize("name", ["claude", "codex"])
def test_the_hooks_tell_a_session_without_a_socket(
    *,
    service: SupervisionService,
    hub: Hub,
    asker: Session,
    tmux: FakeTmux,
    tmp_path: Path,
    record: Record,
    name: str,
) -> None:
    with _program(tmp_path / "one", name, tmux, "%0") as program:
        assert program.hook("SessionStart", "theirs", source="startup") == SILENT
        address = session_in(service)["address"]
        sent = asker.send(to=address, wants_answer=True)
        assert sent["recipients"] == {address: "later"}

        block = {"decision": "block", "reason": ping(FIRST, asker, wanted=True)}
        assert told(program.hook("Stop", "theirs")) == block
        assert program.hook("Stop", "theirs") == SILENT
        # Compaction may have taken the text away.
        assert told(program.hook("SessionStart", "theirs", source="compact")) == {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": WAITING.format("1 unread"),
            }
        }
        assert program.hook("Stop", "theirs") == SILENT
        assert program.hook("SessionStart", "a new one", source="clear") == SILENT
        assert program.hook("Stop", "a new one") == SILENT


@pytest.mark.parametrize("name", ["claude", "codex"])
def test_a_conversation_resumed_in_a_new_pane_is_told_at_its_start(
    *,
    service: SupervisionService,
    hub: Hub,
    asker: Session,
    tmux: FakeTmux,
    tmp_path: Path,
    name: str,
) -> None:
    with _program(tmp_path / "one", name, tmux, "%0") as program:
        assert program.hook("SessionStart", "theirs", source="startup") == SILENT
        address = session_in(service)["address"]
    del tmux.panes["%0"]
    asker.send(to=address)
    with _program(tmp_path / "two", name, tmux, "%9") as program:
        began = program.hook("SessionStart", "theirs", pane="%9", source="resume")
        context = told(began)["hookSpecificOutput"]["additionalContext"]
        assert context == WAITING.format("1 unread")
        assert program.hook("Stop", "theirs", pane="%9") == SILENT


# ---- a stop ----


def test_a_reply_that_nobody_asked_for_is_told_once_at_the_next_stop(
    hub: Hub, asker: Session, reader: Session, record: Record
) -> None:
    reader.send(to=asker.address)
    thanks = asker.send(SECOND, reply_to=FIRST)
    assert thanks["recipients"] == {reader.address: "later"}
    assert hub.stop(reader, CODEX) == ping(SECOND, asker)
    assert hub.stop(reader, CODEX) is None
    assert announced(record, SECOND, reader)


def test_a_stop_counts_all_unread_mail_and_names_what_is_new(
    hub: Hub, asker: Session, reader: Session
) -> None:
    asker.send(to=reader.address, wake=False)
    hub.stop(reader, CODEX)
    asker.send(SECOND, to=reader.address)
    text = hub.stop(reader, CODEX)
    assert text is not None
    assert text.startswith(f"[mail] 2 unread, first {SECOND} from {asker.address} ")


def test_an_asker_is_told_at_its_stop_that_no_answer_will_come(
    hub: Hub, asker: Session, reader: Session
) -> None:
    asker.send(to=reader.address, wants_answer=True)
    reader.clear()
    ended = f"[mail] No answer will come to {FIRST}: that conversation has ended."
    assert hub.stop(asker, "the asker's") == ended
    assert hub.stop(asker, "the asker's") is None


@pytest.fixture
def supervising(
    service: SupervisionService, asker: Session, reader: Session
) -> Session:
    """The reader supervises the asker, of which it has an event to hear."""
    instance = service.start_supervisor_instance(reader.presence, granted_by="human")
    service.bind_edge(instance["instance_id"], asker.presence, mandate="execute")
    service.record_event(producer_key="k", kind="error", presence_id=asker.presence)
    return reader


def test_mail_stands_below_what_supervision_tells(
    hub: Hub, asker: Session, supervising: Session
) -> None:
    asker.send(to=supervising.address)
    text = hub.stop(supervising, CODEX)
    assert text is not None and text.startswith("[supervision] ")
    assert text.endswith("\n" + ping(FIRST, asker))
    assert hub.stop(supervising, CODEX) is None


def test_mail_that_does_not_fit_below_waits_for_the_next_stop(
    service: SupervisionService,
    hub: Hub,
    asker: Session,
    supervising: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asker.send(to=supervising.address)
    long = "w" * (MAX_STOP_BLOCK_BYTES - 100)
    monkeypatch.setattr(Events, "event_wake", lambda *_args, **_options: long)
    assert hub.stop(supervising, CODEX) == long
    assert hub.stop(supervising, CODEX) == ping(FIRST, asker)


@pytest.mark.parametrize("fails", ["untold", "mark_told"])
def test_a_fault_in_mail_costs_supervision_nothing(
    *,
    service: SupervisionService,
    hub: Hub,
    asker: Session,
    supervising: Session,
    monkeypatch: pytest.MonkeyPatch,
    fails: str,
) -> None:
    asker.send(to=supervising.address)
    with monkeypatch.context() as patch:
        patch.setattr(MailStore, fails, away)
        text = hub.stop(supervising, CODEX)
        assert text is not None and text.startswith("[supervision] ")
        service.record_event(producer_key="l", kind="error", presence_id=asker.presence)
        text = hub.stop(supervising, CODEX)
        assert text is not None and text.startswith("[supervision] ")
        assert "[mail]" not in text
    left = hub.stop(supervising, CODEX)
    assert left == (ping(FIRST, asker) if fails == "untold" else None)


def test_mail_that_cannot_be_read_in_time_costs_supervision_nothing(
    hub: Hub, asker: Session, supervising: Session, record: Record
) -> None:
    asker.send(to=supervising.address)
    with record.connect() as holder:
        # The look for mail waits for this until its time is up.
        holder.execute(f"LOCK TABLE {record.schema}.mail_deliveries")
        text = hub.stop(supervising, CODEX)
        assert text is not None and text.startswith("[supervision] ")
        assert "[mail]" not in text
    assert hub.stop(supervising, CODEX) == ping(FIRST, asker)


def test_an_old_receipt_that_cannot_be_written_in_time_costs_supervision_nothing(
    *,
    service: SupervisionService,
    hub: Hub,
    asker: Session,
    supervising: Session,
    record: Record,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asker.send(to=supervising.address)
    with monkeypatch.context() as patch:
        patch.setattr(MailStore, "mark_told", away)
        text = hub.stop(supervising, CODEX)
        assert text is not None and text.endswith("\n" + ping(FIRST, asker))
        service.record_event(producer_key="l", kind="error", presence_id=asker.presence)
    with held(record):
        text = hub.stop(supervising, CODEX)
        assert text is not None and text.startswith("[supervision] ")
        assert "[mail]" not in text
    assert not announced(record, FIRST, supervising)
    assert hub.stop(supervising, CODEX) is None
    assert announced(record, FIRST, supervising)


def test_a_sub_agent_is_not_told_its_sessions_mail(
    hub: Hub, asker: Session, reader: Session
) -> None:
    reader.send(to=asker.address)
    helper = {"payload_json": {"agent_id": "a helper"}}
    assert hub.stop(asker, "the asker's", **helper) is None
    assert hub.stop(asker, "the asker's") == ping(FIRST, reader)


# ---- who asks ----


def test_a_hook_outside_the_pane_it_names_is_told_nothing(
    *,
    service: SupervisionService,
    hub: Hub,
    asker: Session,
    reader: Session,
    open_session: Open,
    record: Record,
) -> None:
    asker.send(to=reader.address)
    elsewhere = open_session(service, "codex")
    stop = hub.ask(elsewhere, stopped(reader, CODEX))
    assert stop["presence_id"] == reader.presence
    assert "pending_wake" not in stop
    resumed = named(reader, CODEX) | {"source": "resume"}
    began = hub.ask(elsewhere, {"method": "register_presence", "params": resumed})
    assert began["presence_id"] == reader.presence
    assert "mail_waiting" not in began
    assert not announced(record, FIRST, reader)
    assert hub.stop(reader, CODEX) == ping(FIRST, asker)


def test_a_start_reported_from_elsewhere_has_the_mail_told_at_the_next_stop(
    hub: Hub, asker: Session, reader: Session, open_session: Open
) -> None:
    """The conversation was resumed, whoever says so."""
    asker.send(to=reader.address)
    assert hub.stop(reader, CODEX) == ping(FIRST, asker)
    resumed = named(reader, CODEX) | {"source": "resume"}
    began = hub.ask(
        open_session(reader.service, "codex"),
        {"method": "register_presence", "params": resumed},
    )
    assert "mail_waiting" not in began
    assert hub.stop(reader, CODEX) == ping(FIRST, asker)


def test_a_stop_that_names_no_session_tells_no_mail(
    hub: Hub, asker: Session, reader: Session
) -> None:
    """Such is the stop of a `codex exec` or of a transcript that cannot be read."""
    asker.send(to=reader.address)
    assert hub.stop(reader, CODEX, registration=None) is None
    assert hub.stop(reader, CODEX) == ping(FIRST, asker)


def test_the_mail_of_a_cleared_conversation_is_not_told_to_the_new_one(
    hub: Hub, asker: Session, reader: Session, record: Record
) -> None:
    asker.send(to=reader.address)
    assert hub.stop(reader, "after a clear that was missed") is None
    assert record.delivery(FIRST, reader.address)["close_reason"] == "ended"


@pytest.fixture
def again(hub: Hub, asker: Session, reader: Session, open_session: Open) -> Session:
    """A pane where the reader's conversation, told of a question, runs again unseen."""
    asker.send(to=reader.address, wants_answer=True)
    hub.stop(reader, CODEX)
    reader.unread()
    reader.get("confirm_mail", message_ids=[FIRST])
    session = open_session(reader.service, "codex")
    session.register("another conversation")
    return session


def test_a_resumed_conversation_whose_start_was_missed_is_told_at_its_stop(
    hub: Hub, again: Session
) -> None:
    text = hub.stop(again, CODEX)
    assert text == WAITING.format("1 question unanswered")
    assert hub.stop(again, CODEX) is None


def test_a_stop_that_shows_a_missed_start_does_not_wait_for_mail(
    hub: Hub, again: Session, record: Record
) -> None:
    with held(record):
        stop = hub.ask(again, stopped(again, CODEX))
        assert stop["kind"] == "stop" and "pending_wake" not in stop
    text = hub.stop(again, CODEX)
    assert text == WAITING.format("1 question unanswered")


# ---- nothing is lost with the answer, and nothing told twice ----


@pytest.mark.parametrize("event", ["a stop", "a start"])
@pytest.mark.parametrize("moment", ["before the look", "before the answer"])
def test_a_hook_that_has_gone_marks_nothing(
    *,
    hub: Hub,
    asker: Session,
    reader: Session,
    record: Record,
    monkeypatch: pytest.MonkeyPatch,
    event: str,
    moment: str,
) -> None:
    asker.send(to=reader.address)
    resumed = named(reader, CODEX) | {"source": "resume"}
    request = (
        stopped(reader, CODEX)
        if event == "a stop"
        else {"method": "register_presence", "params": resumed}
    )
    asked, gone = threading.Event(), threading.Event()
    place, name = (
        (MailStore, "untold")
        if moment == "before the look"
        else (daemon, "encode_message")
    )
    real = getattr(place, name)

    def after_the_hook_has_gone(*args: Any, **options: Any) -> Any:
        asked.set()
        assert gone.wait(10)
        return real(*args, **options)

    with monkeypatch.context() as patch:
        patch.setattr(place, name, after_the_hook_has_gone)
        connection = hub.leave(reader, request)
        assert asked.wait(10)
        connection.close()
        gone.set()
        assert hub.finished.acquire(timeout=10)
    assert not announced(record, FIRST, reader)
    assert hub.stop(reader, CODEX) == ping(FIRST, asker)


@pytest.mark.parametrize("raises", ["the service", "the daemon"])
def test_a_request_that_fails_after_the_look_marks_nothing(
    *,
    hub: Hub,
    asker: Session,
    reader: Session,
    record: Record,
    monkeypatch: pytest.MonkeyPatch,
    raises: str,
) -> None:
    def fail(*_args: object, **_options: object) -> None:
        raise RuntimeError("after the look")

    asker.send(to=reader.address)
    with monkeypatch.context() as patch:
        if raises == "the service":
            patch.setattr(Events, "release_pushes", fail)
        else:
            patch.setattr(daemon, "encode_message", fail)
            patch.setattr(daemon._UnixNDJSONServer, "handle_error", lambda *_: None)
        assert not hub.answer(reader, stopped(reader, CODEX)).ok
    assert not announced(record, FIRST, reader)
    assert hub.stop(reader, CODEX) == ping(FIRST, asker)


@pytest.fixture
def pushed(
    start: Start, open_session: Open, server: CodexServer
) -> tuple[Session, Session]:
    """A writer and a Codex with a socket, and pushes on threads of their own."""
    service = start(sync_push_wake=False)
    writer = open_session(service, "claude")
    writer.register("the writer's")
    return writer, codex(service, open_session, server)


def test_a_stop_during_a_push_says_nothing(
    pushed: tuple[Session, Session],
    server: CodexServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writer, reader = pushed
    with _serving(reader.service, tmp_path) as path:
        hub = Hub(path, monkeypatch)
        server.answer.clear()
        writer.send(to=reader.address)
        assert server.pings.get(timeout=10) == ping(FIRST, writer)
        writer.send(SECOND, to=reader.address, wake=False)
        assert hub.stop(reader, CODEX) is None
        server.answer.set()
        assert look(reader) is None
        assert texts(server) == []
        # The push began a turn, whose stop tells what the push did not say.
        text = hub.stop(reader, CODEX)
        assert text is not None
        assert text.startswith(f"[mail] 2 unread, first {SECOND} from ")
        assert hub.stop(reader, CODEX) is None


def test_what_a_push_told_while_the_conversation_began_again_counts_as_lost(
    pushed: tuple[Session, Session],
    server: CodexServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writer, reader = pushed
    with _serving(reader.service, tmp_path) as path:
        hub = Hub(path, monkeypatch)
        server.answer.clear()
        writer.send(to=reader.address)
        assert server.pings.get(timeout=10) == ping(FIRST, writer)
        # The push outlasts the hook.
        assert hub.begin(reader, CODEX, "compact") is None
        server.answer.set()
        assert look(reader) is None
        assert texts(server) == [ping(FIRST, writer)]


def test_a_ping_whose_reply_was_lost_is_not_repeated_at_a_stop(
    service: SupervisionService,
    hub: Hub,
    asker: Session,
    open_session: Open,
    server: CodexServer,
) -> None:
    reader = codex(service, open_session, server)
    server.drop_on_turn_start = True
    asker.send(to=reader.address)
    [pushed] = texts(server)
    server.drop_on_turn_start = False
    assert hub.stop(reader, CODEX) is None
    item = {"id": "i", "type": "userMessage", "text": pushed}
    server.items[CODEX] = [{"item": item}]
    look(reader)
    assert hub.stop(reader, CODEX) is None
    assert texts(server) == []


@pytest.mark.parametrize("event", ["a stop", "a start"])
def test_what_an_answer_holds_is_not_pushed_as_well(
    pushed: tuple[Session, Session],
    server: CodexServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    event: str,
) -> None:
    writer, reader = pushed
    writer.send(to=reader.address, wake=False)
    real = encode_message

    def meanwhile(answer: Any) -> str:
        monkeypatch.setattr(daemon, "encode_message", real)
        writer.send(SECOND, to=reader.address)
        assert look(reader) is None
        assert texts(server) == []
        return real(answer)

    with _serving(reader.service, tmp_path) as path:
        hub = Hub(path, monkeypatch)
        monkeypatch.setattr(daemon, "encode_message", meanwhile)
        if event == "a stop":
            assert hub.stop(reader, CODEX) == ping(FIRST, writer)
        else:
            text = hub.begin(reader, CODEX, "compact")
            assert text == WAITING.format("1 unread")
        second = server.pings.get(timeout=10)
        assert second.startswith(f"[mail] 2 unread, first {SECOND} from ")
        assert look(reader) is None
        assert texts(server) == []


# ---- a start ----


def test_a_start_counts_what_is_open_whatever_was_announced(
    hub: Hub, asker: Session, reader: Session
) -> None:
    asker.send(to=reader.address, wants_answer=True)
    reader.get("confirm_mail", message_ids=[FIRST])
    asker.send(SECOND, to=reader.address)
    assert hub.stop(reader, CODEX) is not None
    asker.send(THIRD, to=reader.address, wake=False)
    counted = WAITING.format("2 unread, 1 question unanswered")
    for source in ("resume", "compact"):
        assert hub.begin(reader, CODEX, source) == counted
    assert hub.stop(reader, CODEX) is None


def test_a_start_that_can_be_pinged_again_is_told_once(
    *,
    start: Start,
    open_session: Open,
    asker: Session,
    inbox: ClaudeInbox,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A program that starts again has a new socket, on which a push could go too."""
    service = start(sync_push_wake=False)
    reader = open_session(service, "claude")
    reader.register(CLAUDE)
    asker.send(to=reader.address)
    with _serving(service, tmp_path) as path:
        hub = Hub(path, monkeypatch)
        text = hub.begin(reader, CLAUDE, "resume", str(inbox.server_address))
        assert text == WAITING.format("1 unread")
        assert hub.stop(reader, CLAUDE) is None
    service.events.delivery.close()
    assert inbox.pings.empty()


@pytest.mark.parametrize("fault", [(Callers, "calling_session"), (MailStore, "untold")])
def test_a_start_that_cannot_tell_leaves_it_to_the_next_stop(
    *,
    hub: Hub,
    asker: Session,
    reader: Session,
    monkeypatch: pytest.MonkeyPatch,
    fault: tuple[type, str],
) -> None:
    """The conversation may have lost what it was told, and heard nothing now."""
    asker.send(to=reader.address)
    assert hub.stop(reader, CODEX) == ping(FIRST, asker)
    with monkeypatch.context() as patch:
        patch.setattr(*fault, away)
        assert hub.begin(reader, CODEX, "resume") is None
    assert hub.stop(reader, CODEX) == ping(FIRST, asker)


def test_a_start_does_not_wait_for_mail(
    hub: Hub, asker: Session, reader: Session, record: Record
) -> None:
    asker.send(to=reader.address)
    assert hub.stop(reader, CODEX) == ping(FIRST, asker)
    with held(record):
        assert hub.begin(reader, CODEX, "resume") is None
    assert hub.stop(reader, CODEX) == ping(FIRST, asker)


def test_a_receipt_from_before_a_start_is_not_written_after_it(
    hub: Hub, asker: Session, reader: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    asker.send(to=reader.address)
    with monkeypatch.context() as patch:
        patch.setattr(MailStore, "mark_told", away)
        assert hub.stop(reader, CODEX) == ping(FIRST, asker)
    with monkeypatch.context() as patch:
        patch.setattr(MailStore, "untold", away)
        assert hub.begin(reader, CODEX, "resume") is None
    assert hub.stop(reader, CODEX) == ping(FIRST, asker)


# ---- Antigravity ----


ANTIGRAVITY = "the antigravity conversation"


@pytest.fixture
def third(
    service: SupervisionService, hub: Hub, asker: Session, open_session: Open
) -> Session:
    """An Antigravity session that has read a question and has not read a message."""
    session = open_session(service, "agy")
    session.register(ANTIGRAVITY)
    asker.send(to=session.address, wants_answer=True)
    session.get("confirm_mail", message_ids=[FIRST])
    asker.send(SECOND, to=session.address)
    assert hub.stop(session, ANTIGRAVITY) is not None
    assert hub.stop(session, ANTIGRAVITY) is None
    return session


AGAIN = WAITING.format("1 unread, 1 question unanswered").replace(
    "mail_read", "supervision-ctl mail read"
)


def begins(session: Session, conversation: str) -> dict[str, Any]:
    return {"method": "register_presence", "params": named(session, conversation)}


def test_an_antigravity_that_starts_again_is_told_at_its_next_stop(
    hub: Hub, third: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        # No question to tmux is needed.
        patch.setattr(Callers, "calling_session", away)
        assert "mail_waiting" not in hub.ask(third, begins(third, ANTIGRAVITY))
    assert hub.stop(third, ANTIGRAVITY) == AGAIN
    assert hub.stop(third, ANTIGRAVITY) is None


def test_an_antigravity_start_does_not_wait_for_mail(
    hub: Hub, third: Session, record: Record
) -> None:
    with held(record):
        hub.ask(third, begins(third, ANTIGRAVITY))
    assert hub.stop(third, ANTIGRAVITY) == AGAIN


def test_an_antigravity_sub_agent_that_starts_repeats_nothing(
    hub: Hub, third: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(third.service.callers, "parent_of", lambda _one: ANTIGRAVITY)
    registered = hub.ask(third, begins(third, "a helper's"))
    assert registered["presence_id"] == third.presence
    assert hub.stop(third, ANTIGRAVITY) is None


def test_an_antigravity_start_drops_the_receipt_of_what_was_told_before(
    hub: Hub, asker: Session, third: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Or the stop would count all open mail, told or not.
    asker.get("withdraw_mail", message_id=FIRST, reason="r")
    asker.send(THIRD, to=third.address)
    with monkeypatch.context() as patch:
        patch.setattr(MailStore, "mark_told", away)
        assert hub.stop(third, ANTIGRAVITY) is not None
    hub.ask(third, begins(third, ANTIGRAVITY))
    text = hub.stop(third, ANTIGRAVITY)
    assert text is not None and text.startswith(f"[mail] 2 unread, first {SECOND} ")


def test_an_answer_on_its_way_when_an_antigravity_starts_counts_as_lost(
    hub: Hub, asker: Session, third: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    asker.get("withdraw_mail", message_id=FIRST, reason="r")
    asker.send(THIRD, to=third.address)

    def meanwhile(answer: Any) -> str:
        third.service.register_presence(**named(third, ANTIGRAVITY))
        return encode_message(answer)

    with monkeypatch.context() as patch:
        patch.setattr(daemon, "encode_message", meanwhile)
        assert hub.stop(third, ANTIGRAVITY) is not None
    text = hub.stop(third, ANTIGRAVITY)
    assert text is not None and text.startswith(f"[mail] 2 unread, first {SECOND} ")


def test_an_antigravity_that_the_service_compacted_is_told_at_its_next_stop(
    service: SupervisionService,
    hub: Hub,
    third: Session,
    reader: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = service.adapters["agy"]
    monkeypatch.setattr(
        adapter, "compact", lambda _presence: {"status": "compacted"}, raising=False
    )
    instance = service.start_supervisor_instance(reader.presence, granted_by="human")
    edge = service.bind_edge(instance["instance_id"], third.presence, mandate="execute")
    service.workers.handle_compact_edge({"edge_id": edge["edge_id"]})
    assert hub.stop(third, ANTIGRAVITY) == AGAIN


# ---- a restart of the service ----


def test_a_restart_loses_nothing_and_repeats_nothing(
    *,
    start: Start,
    open_session: Open,
    asker: Session,
    server: CodexServer,
    record: Record,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = start()
    reader = codex(before, open_session, server)
    asker.send(to=reader.address, wants_answer=True)
    reader.get("confirm_mail", message_ids=[FIRST])
    asker.send(SECOND, to=reader.address)
    before.events.delivery.close()
    # The service goes between the storing of this one and its ping.
    before.events.delivery.sources.pop()
    asker.service = before
    monkeypatch.setattr(before.events.delivery, "synchronous", False)
    asker.send(THIRD, to=reader.address)
    texts(server)

    after = start()
    reader.service = asker.service = after
    after.start_daemon_epoch()
    [again] = texts(server)
    assert again.startswith(f"[mail] 2 unread, first {THIRD} from {asker.address} ")
    with _serving(after, tmp_path) as path:
        hub = Hub(path, monkeypatch)
        assert hub.stop(reader, CODEX) is None
        assert texts(server) == []
        assert reader.get("mail_sessions")["address"] == reader.address
        inbox = reader.get("read_mail")
        assert [each["message_id"] for each in inbox["messages"]] == [SECOND, THIRD]
        assert inbox["to_answer"] == [FIRST]


def test_a_supervisor_hears_of_the_restart_and_of_its_mail(
    start: Start,
    open_session: Open,
    asker: Session,
    server: CodexServer,
) -> None:
    before = start()
    reader = codex(before, open_session, server)
    instance = before.start_supervisor_instance(reader.presence, granted_by="human")
    before.bind_edge(instance["instance_id"], asker.presence, mandate="execute")
    server.load(CODEX, state="active")
    asker.send(to=reader.address)
    before.events.delivery.close()
    texts(server)

    server.load(CODEX)
    start().start_daemon_epoch()
    restarted, mail = texts(server)
    assert restarted.startswith("[supervision] ")
    assert mail == ping(FIRST, asker)
