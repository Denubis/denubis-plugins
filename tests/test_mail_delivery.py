"""When mail starts a turn in an idle session, and what the session is then told."""

from __future__ import annotations

import errno
import json
import socketserver
import threading
from datetime import UTC, datetime
from queue import Queue
from time import monotonic
from typing import TYPE_CHECKING, Any

import psycopg
import pytest
from denubis_supervision import processes
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.adapters.claude import ClaudeAdapter
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.mail import MailSource
from denubis_supervision.mail_caller import calling_process
from denubis_supervision.mail_store import MailStore
from denubis_supervision.postgres_addresses import PostgresAddresses
from denubis_supervision.retention import RecordCleaner
from denubis_supervision.service import SupervisionService
from test_mail_requests import (
    FIRST,
    SECOND,
    THIRD,
    Session,
    needs_proc,
    new,
    open_session,
    record,
    review,
    tmux,
)
from test_mail_retention import seen_days_ago
from test_supervision_codex_adapter import FakeCodexAppServer

if TYPE_CHECKING:
    import socket
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from denubis_supervision.delivery import Telling
    from denubis_supervision.processes import Process
    from supervision_fake_tmux import FakeTmux
    from test_mail_requests import Open
    from test_mail_store import Record

__all__ = ["open_session", "record", "tmux"]
pytestmark = [pytest.mark.live, needs_proc]

CODEX, CLAUDE = "the codex conversation", "the claude conversation"
READ = "Read with mail_read when it suits you."


class CodexServer(FakeCodexAppServer):
    """An app server that shows the texts it started turns with, and can hold one."""

    def __init__(self, socket_path: Path) -> None:
        super().__init__(socket_path)
        self.pings: Queue[str] = Queue()
        self.answer = threading.Event()
        self.answer.set()

    def load(self, *conversations: str, state: str = "idle") -> None:
        self.loaded_threads = list(conversations)
        for conversation in conversations:
            self.threads[conversation] = {
                "id": conversation,
                "status": {"type": state},
                "turns": [],
                "hasRollout": True,
                "threadSource": "user",
            }

    def _rpc_turn_start(
        self, conn: socket.socket, req_id: Any, params: dict[str, Any]
    ) -> None:
        self.pings.put(params["input"][0]["text"])
        assert self.answer.wait(10)
        super()._rpc_turn_start(conn, req_id, params)


class ClaudeInbox(socketserver.ThreadingUnixStreamServer):
    """Claude's messaging socket: it takes a line and answers nothing."""

    daemon_threads = True

    def __init__(self, path: Path) -> None:
        inbox = self
        self.pings: Queue[dict[str, Any]] = Queue()

        class Line(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                if line := self.rfile.readline():
                    inbox.pings.put(json.loads(line))

        super().__init__(str(path), Line)


class Antigravity:
    """It can be woken, and keeps what it was told."""

    def __init__(self) -> None:
        self.pings: list[str] = []

    def wake(self, _presence: dict[str, Any], *, pointer: str) -> AdapterResult:
        self.pings.append(pointer)
        return AdapterResult(ok=True, status="confirmed")


@pytest.fixture
def server(tmp_path: Path) -> Iterator[CodexServer]:
    server = CodexServer(tmp_path / "server" / "codex.sock")
    server.load(CODEX)
    server.start()
    yield server
    server.answer.set()
    server.stop()


@pytest.fixture
def inbox(tmp_path: Path) -> Iterator[ClaudeInbox]:
    inbox = ClaudeInbox(tmp_path / "claude.sock")
    thread = threading.Thread(target=inbox.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield inbox
    inbox.shutdown()
    thread.join()
    inbox.server_close()


type Start = Callable[..., SupervisionService]


@pytest.fixture
def start(record: Record, tmux: FakeTmux, tmp_path: Path) -> Iterator[Start]:
    """Start the service. Unless it is told otherwise, it pushes before it answers."""
    started: list[SupervisionService] = []

    def start(*, sync_push_wake: bool = True) -> SupervisionService:
        service = SupervisionService(
            record.store(),
            tmux=tmux,
            adapters={
                "claude": ClaudeAdapter(),
                "codex": CodexAdapter(runtime_dir=tmp_path),
                "agy": Antigravity(),
            },
            sync_push_wake=sync_push_wake,
        )
        started.append(service)
        return service

    yield start
    for service in started:
        service.events.delivery.close()


@pytest.fixture
def service(start: Start) -> SupervisionService:
    return start()


def claude(
    service: SupervisionService, open_session: Open, inbox: ClaudeInbox
) -> Session:
    session = open_session(service, "claude")
    session.register(CLAUDE, str(inbox.server_address))
    return session


def codex(
    service: SupervisionService, open_session: Open, server: CodexServer
) -> Session:
    session = open_session(service, "codex")
    session.register(CODEX, str(server.socket_path))
    return session


@pytest.fixture
def asker(
    service: SupervisionService, open_session: Open, inbox: ClaudeInbox
) -> Session:
    return claude(service, open_session, inbox)


@pytest.fixture
def other(
    service: SupervisionService, open_session: Open, server: CodexServer
) -> Session:
    return codex(service, open_session, server)


@pytest.fixture
def pair(
    start: Start, open_session: Open, inbox: ClaudeInbox, server: CodexServer
) -> tuple[Session, Session]:
    """The same two, with a service that pushes on threads of its own."""
    service = start(sync_push_wake=False)
    return claude(service, open_session, inbox), codex(service, open_session, server)


@pytest.fixture
def failing_look(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Have every look for mail fail, until the returned function is called."""

    def running_at(*_args: object) -> None:
        raise psycopg.OperationalError("the record is away")

    real = MailStore.running_at
    monkeypatch.setattr(MailStore, "running_at", running_at)
    return lambda: monkeypatch.setattr(MailStore, "running_at", real)


def look(session: Session) -> float | None:
    """Have the service look now for what waits, and say when it would try again."""
    return session.service.events.delivery.drain(session.presence)


def texts(server: CodexServer) -> list[str]:
    return [server.pings.get_nowait() for _ in range(server.pings.qsize())]


def ping(message_id: str, sender: Session, *, wanted: bool = False) -> str:
    """The design's line for one new message, whose subject is `s`."""
    wants = " Answer wanted." if wanted else ""
    name = f"{sender.address} ({sender.harness}, {sender.harness})"
    return f'[mail] {message_id} from {name}: "s"{wants} {READ}'


# ---- one message, one ping ----


def test_an_idle_codex_is_told_once(
    asker: Session, other: Session, server: CodexServer
) -> None:
    sent = asker.send(
        to=other.address, subject="Which branch has the fix?", wants_answer=True
    )
    assert sent["recipients"] == {other.address: "waking"}
    assert texts(server) == [
        f"[mail] {FIRST} from {asker.address} (claude, claude): "
        '"Which branch has the fix?" Answer wanted. '
        "Read with mail_read when it suits you."
    ]
    assert look(other) is None
    assert texts(server) == []


def test_an_idle_claude_gets_the_line_and_nothing_else(
    asker: Session, other: Session, inbox: ClaudeInbox
) -> None:
    other.send(to=asker.address)
    assert inbox.pings.get(timeout=10) == {
        "type": "user",
        "message": {"role": "user", "content": ping(FIRST, other)},
        "priority": "later",
    }


def test_antigravity_is_told_its_own_command(
    service: SupervisionService, asker: Session, open_session: Open
) -> None:
    third = open_session(service, "agy")
    third.register("the third", "127.0.0.1:1")
    asker.send(to=third.address)
    assert service.adapters["agy"].pings == [
        ping(FIRST, asker).replace("mail_read", "supervision-ctl mail read")
    ]


def test_an_answer_wakes_its_asker_and_the_thanks_for_it_wake_nobody(
    asker: Session, other: Session, server: CodexServer, inbox: ClaudeInbox
) -> None:
    asker.send(to=other.address, wants_answer=True)
    other.send(SECOND, reply_to=FIRST)
    assert inbox.pings.get(timeout=10)["message"]["content"] == ping(SECOND, other)
    texts(server)
    thanks = asker.send(THIRD, reply_to=SECOND)
    assert thanks["recipients"] == {other.address: "later"}
    assert look(other) is None
    assert texts(server) == []


def test_the_human_is_named_in_a_ping_and_gets_none(
    start: Start, service: SupervisionService, other: Session, server: CodexServer
) -> None:
    """They have no pane, so an answer that wakes is no failed push either."""
    for message_id in (FIRST, THIRD):
        asked = new(message_id, to=other.address, wants_answer=True)
        service.mail.send(asked, caller_presence_id="human")
    first, _second = texts(server)
    assert first == f'[mail] {FIRST} from human: "s" Answer wanted. {READ}'
    answered = other.send(SECOND, reply_to=FIRST, wake=True)
    assert answered["recipients"] == {"human": "later"}
    # One question stays, and now nobody will answer it.
    other.clear()
    again = start()
    again.start_daemon_epoch()
    for each in (service, again):
        assert not each.doctor()["wake_failures"]
    assert texts(server) == []


def test_quiet_mail_is_told_with_the_message_that_wakes(
    asker: Session, other: Session, server: CodexServer, record: Record
) -> None:
    asker.send(to=other.address, wake=False)
    assert look(other) is None
    assert texts(server) == []
    asker.send(SECOND, to=other.address)
    [told] = texts(server)
    assert told.startswith(f"[mail] 2 unread, first {FIRST} from {asker.address} ")
    for message in (FIRST, SECOND):
        assert record.delivery(message, other.address)["announced_at"] is not None


def test_a_message_that_comes_during_a_push_gets_its_own_ping(
    pair: tuple[Session, Session], server: CodexServer
) -> None:
    asker, other = pair
    server.answer.clear()
    asker.send(to=other.address)
    assert server.pings.get(timeout=10) == ping(FIRST, asker)
    asker.send(SECOND, to=other.address)
    server.answer.set()
    assert server.pings.get(timeout=10).startswith(
        f"[mail] 2 unread, first {SECOND} from "
    )


# ---- nothing is lost, and nothing is told twice ----


def test_a_ping_that_the_service_could_not_record_is_repeated_after_its_restart(
    start: Start,
    asker: Session,
    other: Session,
    server: CodexServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stopped(*_args: object, **_options: object) -> None:
        raise OSError("the service stops here")

    with monkeypatch.context() as patch:
        patch.setattr(MailStore, "mark_told", stopped)
        asker.send(to=other.address)
    assert texts(server) == [ping(FIRST, asker)]
    start().start_daemon_epoch()
    assert texts(server) == [ping(FIRST, asker)]
    start().start_daemon_epoch()
    assert texts(server) == []


def test_a_busy_codex_is_told_when_its_turn_ends(
    asker: Session, other: Session, server: CodexServer
) -> None:
    server.load(CODEX, state="active")
    asker.send(to=other.address)
    assert [look(other) for _ in range(3)] == [1, 2, 4]
    assert texts(server) == []
    server.load(CODEX)
    assert look(other) is None
    assert texts(server) == [ping(FIRST, asker)]


def test_a_lost_reply_is_looked_up_by_the_text_that_was_pushed(
    asker: Session, other: Session, server: CodexServer, record: Record
) -> None:
    server.drop_on_turn_start = True
    asker.send(to=other.address)
    [pushed] = texts(server)
    server.drop_on_turn_start = False
    # A message that comes now changes the line for the first one.
    asker.send(SECOND, to=other.address)
    assert texts(server) == []
    item = {"id": "i", "type": "userMessage", "text": pushed}
    server.items[CODEX] = [{"item": item}]
    look(other)
    assert record.delivery(FIRST, other.address)["announced_at"] is not None
    assert record.delivery(SECOND, other.address)["announced_at"] is None
    look(other)
    [told] = texts(server)
    assert told.startswith(f"[mail] 2 unread, first {SECOND} from ")


def test_a_message_that_comes_while_a_lost_reply_is_checked_is_told(
    pair: tuple[Session, Session], server: CodexServer
) -> None:
    asker, other = pair
    server.drop_on_turn_start = True
    asker.send(to=other.address)
    item = {"type": "userMessage", "text": server.pings.get(timeout=10)}
    server.items[CODEX] = [{"item": {"id": "i"} | item}]
    delivery, until = other.service.events.delivery, monotonic() + 10
    while not delivery.failures():
        assert monotonic() < until
    server.drop_on_turn_start = False
    # The check comes two seconds after the push, and nothing else looks after this.
    asker.send(SECOND, to=other.address)
    assert server.pings.get(timeout=10).startswith(
        f"[mail] 2 unread, first {SECOND} from "
    )


def test_a_ping_never_received_is_sent_again(
    asker: Session, other: Session, server: CodexServer
) -> None:
    server.drop_on_turn_start = True
    asker.send(to=other.address)
    server.drop_on_turn_start = False
    texts(server)
    assert [look(other) for _ in range(3)] == [2, 4, None]
    assert texts(server) == [ping(FIRST, asker)]


@pytest.mark.parametrize("unreadable", ["the record", "a process"])
def test_a_message_is_stored_when_nobody_can_be_looked_up(
    pair: tuple[Session, Session],
    server: CodexServer,
    monkeypatch: pytest.MonkeyPatch,
    unreadable: str,
) -> None:
    asker, other = pair
    _fail_once(monkeypatch, other, unreadable)
    assert asker.send(to=other.address)["recipients"] == {other.address: "later"}
    assert server.pings.get(timeout=10) == ping(FIRST, asker)


def test_a_look_for_mail_that_fails_holds_back_no_supervision(
    asker: Session,
    supervising: Session,
    server: CodexServer,
    failing_look: Callable[[], None],
) -> None:
    service = supervising.service
    service.record_event(producer_key="k", kind="error", presence_id=asker.presence)
    [told] = texts(server)
    assert told.startswith("[supervision] ")
    [failure] = service.doctor()["wake_failures"]
    assert (failure["presence_id"], failure["event_id"]) == (supervising.presence, None)
    assert "the record is away" in failure["reason"]
    failing_look()
    look(supervising)
    assert texts(server) == [ping(FIRST, asker, wanted=True)]
    assert not service.doctor()["wake_failures"]


def test_a_look_for_mail_that_fails_stops_neither_a_start_nor_a_registration(
    start: Start,
    asker: Session,
    waiting: Session,
    server: CodexServer,
    failing_look: Callable[[], None],
) -> None:
    server.load(CODEX)
    start().start_daemon_epoch()
    waiting.register(CODEX, "/elsewhere.sock")
    failing_look()
    waiting.register(CODEX, str(server.socket_path))
    assert texts(server) == [ping(FIRST, asker, wanted=True)]


def test_no_push_begins_once_the_service_is_stopping(
    asker: Session,
    waiting: Session,
    server: CodexServer,
    record: Record,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepare = MailSource.prepare

    def stopped_meanwhile(source: MailSource, owner: str, item: Any) -> Telling | str:
        waiting.service.events.delivery.close()
        return prepare(source, owner, item)

    monkeypatch.setattr(MailSource, "prepare", stopped_meanwhile)
    server.load(CODEX)
    assert look(waiting) is None
    assert texts(server) == []
    assert record.delivery(FIRST, waiting.address)["announced_at"] is None


# ---- the moment of the push decides ----


@pytest.fixture
def waiting(asker: Session, other: Session, server: CodexServer) -> Session:
    """A session that is working while a question for it waits."""
    server.load(CODEX, state="active")
    asker.send(to=other.address, wants_answer=True)
    return other


@pytest.fixture
def supervising(asker: Session, waiting: Session, server: CodexServer) -> Session:
    """It supervises the asker, and is idle now. Nothing has looked since."""
    service = waiting.service
    instance = service.start_supervisor_instance(waiting.presence, granted_by="human")
    service.bind_edge(instance["instance_id"], asker.presence, mandate="execute")
    server.load(CODEX)
    return waiting


@pytest.mark.parametrize(
    "happens", ["withdrawn", "read", "put on a review", "quit", "ended"]
)
def test_what_happens_before_the_push_counts(
    asker: Session, waiting: Session, server: CodexServer, happens: str
) -> None:
    match happens:
        case "withdrawn":
            asker.get("withdraw_mail", message_id=FIRST, reason="r")
        case "read":
            waiting.get("confirm_mail", message_ids=[FIRST])
        case "put on a review":
            review(waiting.service, waiting, asker)
        case "quit":
            waiting.quit()
        case "ended":
            waiting.service.store.addresses.end(waiting.address)
    server.load(CODEX)
    assert look(waiting) is None
    assert texts(server) == []


def test_a_question_that_was_read_is_not_counted_as_unread(
    asker: Session, waiting: Session, server: CodexServer
) -> None:
    waiting.get("confirm_mail", message_ids=[FIRST])
    server.load(CODEX)
    asker.send(SECOND, to=waiting.address)
    assert texts(server) == [ping(SECOND, asker)]


def test_the_sender_is_named_when_it_has_closed_since(
    asker: Session, waiting: Session, server: CodexServer, tmux: FakeTmux
) -> None:
    del tmux.panes[asker.pane]
    assert asker.service.sessions.live_presence(asker.presence) is None
    server.load(CODEX)
    look(waiting)
    assert texts(server) == [ping(FIRST, asker, wanted=True)]


def test_a_sender_that_has_begun_another_conversation_is_named_without_a_project(
    asker: Session, other: Session, server: CodexServer
) -> None:
    """Its registration shows the new address, so none shows the sender's."""
    server.load(CODEX, state="active")
    asker.send(to=other.address)
    asker.clear()
    server.load(CODEX)
    look(other)
    assert texts(server) == [
        f'[mail] {FIRST} from {asker.address} (claude): "s" {READ}'
    ]


def test_a_second_conversation_in_the_server_holds_the_ping(
    asker: Session,
    other: Session,
    server: CodexServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    server.load(CODEX, "begun by a clear")
    asker.send(to=other.address, subject="secret")
    assert [look(other) for _ in range(5)] == [2, 4, 8, 16, 30]
    assert texts(server) == []
    [failure] = other.service.doctor()["wake_failures"]
    assert (failure["presence_id"], failure["event_id"]) == (other.presence, FIRST)
    assert "secret" not in str(failure) + caplog.text
    server.load(CODEX)
    look(other)
    assert len(texts(server)) == 1
    assert not other.service.doctor()["wake_failures"]


def test_a_second_conversation_holds_back_no_supervision(
    asker: Session, supervising: Session, server: CodexServer
) -> None:
    server.load(CODEX, "begun by a clear")
    supervising.service.record_event(
        producer_key="k", kind="error", presence_id=asker.presence
    )
    [told] = texts(server)
    assert told.startswith("[supervision] ")


# ---- one conversation in two panes ----


def test_one_of_two_panes_with_a_conversation_is_told(
    pair: tuple[Session, Session], open_session: Open, server: CodexServer
) -> None:
    asker, other = pair
    again = codex(other.service, open_session, server)
    assert again.address == other.address
    server.answer.clear()
    asker.send(to=other.address)
    assert server.pings.get(timeout=10) == ping(FIRST, asker)
    # The first push is not recorded yet, so only the choice of a pane holds this one.
    assert look(other) is None
    assert texts(server) == []


def test_the_other_pane_is_told_when_the_first_one_quits(
    asker: Session, waiting: Session, open_session: Open, server: CodexServer
) -> None:
    again = codex(waiting.service, open_session, server)
    waiting.quit()
    server.load(CODEX)
    look(waiting)
    assert texts(server) == [ping(FIRST, asker, wanted=True)]
    look(again)
    assert texts(server) == []


def test_the_other_pane_is_told_when_the_first_one_is_closed(
    asker: Session,
    waiting: Session,
    open_session: Open,
    server: CodexServer,
    tmux: FakeTmux,
) -> None:
    again = codex(waiting.service, open_session, server)
    server.load(CODEX)
    del tmux.panes[again.pane]
    look(again)
    assert texts(server) == [ping(FIRST, asker, wanted=True)]


def test_a_session_that_moves_to_another_window_is_told_there(
    asker: Session, waiting: Session, server: CodexServer, tmux: FakeTmux
) -> None:
    before = waiting.presence
    server.load(CODEX)
    tmux.panes[waiting.pane] = ("@2", waiting.process.pid)
    waiting.register(CODEX, str(server.socket_path))
    assert waiting.presence != before
    assert texts(server) == [ping(FIRST, asker, wanted=True)]


# ---- no answer will come ----


def _clear(session: Session, how: str) -> None:
    """End the conversation of a pane, by each way that the service learns of it."""
    now: dict[str, Any] = {
        "harness": session.harness,
        "project_realpath": "/work/codex",
        "tmux_pane": session.pane,
        "vendor_session_id": "after the clear",
    }
    service = session.service
    with calling_process.set(session.command):
        match how:
            case "a start hook":
                service.register_presence(**now, source="clear")
            case "a stop hook":
                service.record_event(producer_key="k", kind="stop", registration=now)
            case "a command":
                service.callers.take_missed_clear(now)
            case "a supervisor's new":
                session.clear()


def _fail_once(monkeypatch: pytest.MonkeyPatch, told: Session, unreadable: str) -> None:
    """Have the next look for the pane of this session fail."""
    real, read = MailStore.running_at, processes.read_process

    def running_at(store: MailStore, addresses: list[str]) -> dict[str, Any]:
        if told.address not in addresses:
            return real(store, addresses)
        monkeypatch.setattr(MailStore, "running_at", real)
        raise psycopg.OperationalError("the record is away")

    def read_process(pid: int, *, with_command: bool = False) -> Process | None:
        if (pid, with_command) != (told.process.pid, True):
            return read(pid, with_command=with_command)
        monkeypatch.setattr(processes, "read_process", read)
        raise OSError(errno.EMFILE, "Too many open files")

    if unreadable == "the record":
        monkeypatch.setattr(MailStore, "running_at", running_at)
    else:
        monkeypatch.setattr(processes, "read_process", read_process)


@pytest.mark.parametrize(
    ("how", "unreadable"),
    [
        ("a start hook", None),
        ("a stop hook", None),
        ("a command", None),
        ("a supervisor's new", None),
        ("a start hook", "the record"),
        ("a start hook", "a process"),
    ],
)
def test_an_asker_is_told_that_no_answer_will_come(
    pair: tuple[Session, Session],
    inbox: ClaudeInbox,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    unreadable: str | None,
) -> None:
    asker, other = pair
    asker.send(to=other.address, wants_answer=True)
    asker.send(SECOND, to=other.address, wants_answer=True)
    if unreadable:
        _fail_once(monkeypatch, asker, unreadable)
    _clear(other, how)
    assert inbox.pings.get(timeout=10)["message"]["content"] == (
        f"[mail] No answer will come to {FIRST}: that conversation has ended.\n"
        f"[mail] No answer will come to {SECOND}: that conversation has ended."
    )


@pytest.mark.parametrize("fails", [False, True], ids=["all end", "the last fails"])
def test_an_asker_is_told_when_a_conversation_has_not_run_for_a_month(
    service: SupervisionService,
    asker: Session,
    other: Session,
    open_session: Open,
    inbox: ClaudeInbox,
    *,
    record: Record,
    monkeypatch: pytest.MonkeyPatch,
    fails: bool,
) -> None:
    third = open_session(service, "agy")
    third.register("the third")
    asked = {FIRST: other, SECOND: third}
    for message_id, session in asked.items():
        asker.send(message_id, to=session.address, wants_answer=True)
        session.quit()
        seen_days_ago(record, session, 31)
    ended: list[str] = []
    end = PostgresAddresses.end

    def end_or_fail(addresses: PostgresAddresses, address: str) -> list[str]:
        if fails and ended:
            raise psycopg.OperationalError("the record is away")
        ended.append(address)
        return end(addresses, address)

    monkeypatch.setattr(PostgresAddresses, "end", end_or_fail)
    RecordCleaner(service.store, service.sessions).clean(datetime.now(UTC))
    assert inbox.pings.get(timeout=10)["message"]["content"] == "\n".join(
        f"[mail] No answer will come to {message_id}: that conversation has ended."
        for message_id, session in asked.items()
        if session.address in ended
    )
    assert len(ended) == (1 if fails else 2)


def test_an_asker_is_told_once(
    asker: Session, other: Session, inbox: ClaudeInbox
) -> None:
    asker.send(to=other.address, wants_answer=True)
    other.clear()
    inbox.pings.get(timeout=10)
    assert look(asker) is None
    other.send(SECOND, to=asker.address)
    assert inbox.pings.get(timeout=10)["message"]["content"].startswith(
        f"[mail] {SECOND} from "
    )
