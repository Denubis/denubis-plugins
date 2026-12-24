"""All mail on one screen: what is open, who sees it, and what is told only once."""

from __future__ import annotations

import itertools
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision import cli, mail, mail_view
from denubis_supervision.client import MAX_RESPONSE_BYTES, SupervisionClient
from denubis_supervision.mail_store import NewMessage
from denubis_supervision.protocol import Response
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.store_postgres import PostgresStore
from supervision_fake_tmux import FakeTmux
from test_mail_calling_session import _serving
from test_mail_human import (
    NOW,
    _where_the_human_lives,
    hub,
    screen,
    terminal,
)
from test_mail_requests import (
    FIRST,
    SECOND,
    THIRD,
    asker,
    new,
    open_session,
    other,
    programs,
    record,
    service,
    third,
    tmux,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

    from denubis_supervision.mail_store import MailStore
    from denubis_supervision.protocol import Request
    from test_mail_human import Terminal
    from test_mail_requests import Open, Program, Session
    from test_mail_store import Record

__all__ = [
    "_where_the_human_lives",
    "asker",
    "hub",
    "open_session",
    "other",
    "programs",
    "record",
    "service",
    "terminal",
    "third",
    "tmux",
]
live = pytest.mark.live
FOURTH, FIFTH = "m-aaaaaaa5", "m-aaaaaaa6"
HUMAN_ASKS = NewMessage(
    message_id=THIRD, sender="human", subject="s", body="b", wants_answer=True
)
NO_QUESTIONS = (
    "The human takes no questions by mail. Send this without wants_answer, and put the "
    "question in your question queue."
)


def by_id(session: Session, **asked: Any) -> dict[str, dict[str, Any]]:
    messages = session.get("list_mail", **asked)["messages"]
    return {message["message_id"]: message for message in messages}


def states(session: Session, **asked: Any) -> dict[str, str]:
    return {name: row["state"] for name, row in by_id(session, **asked).items()}


def the_humans(service: SupervisionService) -> dict[str, Any]:
    return service.mail.overview(caller_presence_id="human")


def write_to_group(
    service: SupervisionService, sender: Session, *to: Session, message_id: str = FIRST
) -> None:
    message = NewMessage(
        message_id=message_id,
        sender=sender.address,
        to=tuple(session.address for session in to),
        audience="project",
        audience_name="/work/thesis",
        subject="s",
        body="b",
    )
    service.mail.store.send(message)


# ---- what is open, and for whom ----


@live
def test_every_open_message_has_its_state_and_looking_marks_nothing(
    service: SupervisionService,
    record: Record,
    asker: Session,
    other: Session,
    third: Session,
) -> None:
    # A ping that is on its way would mark what it told.
    asker.send(FIRST, to=other.address, wake=False)
    asker.send(SECOND, to=other.address, wants_answer=True, wake=False)
    asker.send(THIRD, to=third.address, wants_answer=True)
    third.get("confirm_mail", message_ids=[THIRD])
    asker.send(FOURTH, to=other.address, wake=False)
    other.get("confirm_mail", message_ids=[FOURTH])
    before = every_row(record)

    open_mail = {
        FIRST: "unread",
        SECOND: "unread question",
        THIRD: "unanswered question",
    }
    assert states(asker) == open_mail
    assert states(asker, closed_too=True) == open_mail | {FOURTH: "read"}
    assert states(other) == {FIRST: "unread", SECOND: "unread question"}
    assert states(third) == {THIRD: "unanswered question"}
    listed = the_humans(service)["messages"]
    assert {row["message_id"]: row["state"] for row in listed} == open_mail
    service.mail.overview(closed_too=True, caller_presence_id="human")
    for name, state in (open_mail | {FOURTH: "read"}).items():
        shown = service.mail.show(message_id=name, caller_presence_id="human")
        assert shown["state"] == asker.get("show_mail", message_id=name)["state"]
        assert shown["state"] == state
    assert other.get("show_mail", message_id=SECOND)["state"] == "unread question"
    for session in (asker, other):
        [message] = session.get("read_mail", message_id=SECOND)["messages"]
        assert ("how_to_answer" in message) == (session is other)
        assert session.get("show_mail", message_id=SECOND)["message"] == message
    assert every_row(record) == before


def every_row(record: Record) -> list[Any]:
    return [
        record.rows("SELECT * FROM {s}.mail_messages ORDER BY message_id"),
        record.rows(
            "SELECT * FROM {s}.mail_deliveries ORDER BY message_id, recipient_address"
        ),
        record.rows("SELECT * FROM {s}.mail_list_members"),
        record.rows("SELECT * FROM {s}.participants ORDER BY address"),
    ]


@live
def test_how_a_message_closed(
    service: SupervisionService, asker: Session, other: Session, third: Session
) -> None:
    for name in (FIRST, SECOND, THIRD):
        asker.send(name, to=other.address, wants_answer=True)
    other.send(FIFTH, reply_to=FIRST)
    other.get("confirm_mail", message_ids=[SECOND])
    withdrawn = {
        name: asker.get("withdraw_mail", message_id=name, reason="r")["recipients"]
        for name in (SECOND, THIRD)
    }
    asker.send(FOURTH, to=third.address)
    service.store.addresses.end(third.address)

    assert states(asker) == {FIFTH: "unread"}
    closed = by_id(asker, closed_too=True)
    assert {name: row["state"] for name, row in closed.items()} == {
        FIRST: "answered",
        SECOND: "read",
        THIRD: "withdrawn",
        FOURTH: "ended",
        FIFTH: "unread",
    }
    assert "closed_at" not in closed[FIFTH] and closed[FIRST]["closed_at"]
    # A withdrawal and the list say the same of a question that was read.
    for name, recipients in withdrawn.items():
        assert recipients == {other.address: closed[name]["state"]}
        shown = asker.get("show_mail", message_id=name)
        assert (shown["state"], shown["to"][0]["close_reason"]) == (
            closed[name]["state"],
            closed[name]["state"],
        )
    assert asker.get("show_mail", message_id=FIRST)["answers"] == [FIFTH]
    assert "answers" not in asker.get("show_mail", message_id=FIFTH)


@live
def test_a_group_message_is_open_until_all_have_read_it(
    service: SupervisionService, asker: Session, other: Session, third: Session
) -> None:
    write_to_group(service, asker, other, third)
    other.get("confirm_mail", message_ids=[FIRST])

    whole = {
        "group": "project:/work/thesis",
        "recipients": 2,
        "unread": 1,
        "doing": {},
    }
    assert states(other) == {}
    assert states(other, closed_too=True) == {FIRST: "read"}
    assert states(third) == states(asker) == {FIRST: "unread"}
    assert by_id(third)[FIRST]["to"] == {"group": "project:/work/thesis"}
    assert by_id(asker)[FIRST]["to"] == whole
    [seen] = the_humans(service)["messages"]
    assert (seen["state"], seen["to"]) == ("unread", whole)

    shown = {
        session.address: asker_sees(session.get("show_mail", message_id=FIRST))
        for session in (asker, other, third)
    }
    both = {other.address: "read", third.address: None}
    assert shown == {
        asker.address: ("unread", both),
        other.address: ("read", {other.address: "read"}),
        third.address: ("unread", {third.address: None}),
    }
    human = service.mail.show(message_id=FIRST, caller_presence_id="human")
    assert asker_sees(human) == ("unread", both)
    assert human["group"] == "project:/work/thesis"

    third.get("confirm_mail", message_ids=[FIRST])
    assert states(asker) == {}


def asker_sees(shown: dict[str, Any]) -> tuple[str, dict[str, str | None]]:
    closed = {row["address"]: row["close_reason"] for row in shown["to"]}
    return shown["state"], closed


@live
def test_a_session_sees_no_mail_of_two_others(
    asker: Session, other: Session, third: Session
) -> None:
    asker.send(to=other.address, wants_answer=True)
    other.send(SECOND, reply_to=FIRST)
    unknown = f"You have no message {FIRST}. Closed mail is deleted after 7 days."
    assert states(third, closed_too=True) == {}
    assert third.refused("show_mail", message_id=FIRST) == unknown
    mine = asker.get("list_mail")
    assert "replies" not in mine and "no_answer" not in mine


@live
def test_the_answers_to_a_group_message_are_its_senders(
    service: SupervisionService, asker: Session, other: Session, third: Session
) -> None:
    write_to_group(service, asker, other, third)
    other.send(SECOND, reply_to=FIRST)
    answers = {
        session.address: session.get("show_mail", message_id=FIRST).get("answers")
        for session in (asker, other, third)
    }
    assert answers == {
        asker.address: [SECOND],
        other.address: [SECOND],
        third.address: None,
    }


# ---- who the sessions are, and what they do ----


@live
def test_who_wrote_to_whom_and_what_the_recipient_does(
    tmux: FakeTmux,
    programs: dict[str, Program],
    asker: Session,
    other: Session,
    third: Session,
) -> None:
    tmux.seen = {asker.pane: ("main:4", "t"), other.pane: ("main:2", "t")}
    programs["codex"].check = lambda: {"thread_status": "active"}
    asker.send(FIRST, to=other.address)
    asker.send(SECOND, to=third.address)
    third.quit()
    listed = by_id(asker)
    sender = {
        "address": asker.address,
        "program": "claude",
        "project": "/work/claude",
        "window": "main:4",
    }
    assert listed[FIRST]["from"] == sender
    assert listed[FIRST]["to"] == {
        "address": other.address,
        "program": "codex",
        "project": "/work/codex",
        "window": "main:2",
        "doing": "running",
    }
    gone = {"address": third.address, "program": "agy", "project": "/work/agy"}
    assert listed[SECOND]["to"] == gone | {"doing": "not_running"}
    shown = asker.get("show_mail", message_id=SECOND)
    assert shown["from"] == sender
    times = dict.fromkeys(("told_at", "read_at", "closed_at", "close_reason"))
    assert shown["to"] == [gone | {"doing": "not_running"} | times]

    # Closed mail does not say it, though open mail to the same session does.
    asker.send(THIRD, to=other.address)
    asker.get("withdraw_mail", message_id=FIRST, reason="r")
    listed = by_id(asker, closed_too=True)
    assert listed[THIRD]["to"]["doing"] == "running"
    assert "doing" not in listed[FIRST]["to"]


@live
def test_mail_of_a_session_that_no_registration_names_any_more(
    service: SupervisionService, record: Record, asker: Session, other: Session
) -> None:
    """A supervisor's `new` writes the next address into the same registration."""
    asker.send(FIRST, to=other.address)
    other.send(SECOND, to=asker.address)
    addresses = record.store().addresses
    addresses.of_conversation("codex", "the next one", "ag-dddddddddd")
    record.rows(
        "UPDATE {s}.participant_presence SET address = 'ag-dddddddddd' "
        "WHERE address = %(old)s",
        old=other.address,
    )
    nowhere = {"address": other.address, "program": "codex"}
    listed = by_id(asker)
    assert listed[FIRST]["to"] == nowhere | {"doing": "not_running"}
    assert listed[SECOND]["from"] == nowhere
    shown = asker.get("show_mail", message_id=SECOND)
    assert shown["from"] == nowhere
    lines = overview(list(listed.values())).split("\n")
    assert f"  to    {other.address}  codex   not running" in lines
    assert f"  from  {other.address}  codex" in lines


@live
def test_thirty_recipients_of_which_some_do_not_answer(
    monkeypatch: pytest.MonkeyPatch,
    service: SupervisionService,
    programs: dict[str, Program],
    asker: Session,
    open_session: Open,
) -> None:
    """Each is asked once, however much it is sent, and all of them side by side."""
    monkeypatch.setattr(mail, "ANSWER_SECONDS", 0.5)
    recipients = [open_session(service, "codex") for _ in range(30)]
    for number, session in enumerate(recipients):
        session.register(f"conversation {number}")
    write_to_group(service, asker, *recipients)
    for number, session in enumerate(recipients):
        asker.send(
            f"m-bbbbbb{chr(97 + number // 26)}{chr(97 + number % 26)}",
            to=session.address,
        )
    asked, let_go = [], threading.Event()

    def answer() -> dict[str, Any]:
        asked.append(None)
        if len(asked) % 3 == 0:
            assert let_go.wait(30)
        return {"state": "idle"}

    programs["codex"].check = answer
    started = time.monotonic()
    try:
        listed = by_id(asker)
    finally:
        let_go.set()
    assert time.monotonic() - started < 5
    assert len(asked) == 30
    assert listed[FIRST]["to"]["doing"] == {"idle": 20}
    assert len(listed) == 31


# ---- mail that changes while somebody looks ----


def all_mail(service: SupervisionService) -> tuple[Any, ...]:
    """What the first line of `mail` counts, and what its list holds."""
    found = the_humans(service)
    listed = {row["message_id"]: row["state"] for row in found["messages"]}
    return found["replies"], found["no_answer"], listed


def one_message(service: SupervisionService) -> tuple[Any, ...]:
    """Everything in `mail show` that says how the question stands."""
    shown = service.mail.show(message_id=THIRD, caller_presence_id="human")
    [recipient] = shown["to"]
    withdrawn = shown["message"].get("withdrawn")
    return shown["state"], recipient["close_reason"], withdrawn, shown.get("answers")


def answer(store: MailStore, address: str) -> None:
    store.send(
        NewMessage(
            message_id=SECOND, sender=address, reply_to=THIRD, subject="s", body="b"
        )
    )


def end(store: MailStore, address: str) -> None:
    store.end(address)


def withdraw(store: MailStore, _address: str) -> None:
    store.withdraw("human", THIRD, "r")


@live
@pytest.mark.parametrize(
    ("change", "after"),
    [(answer, (1, 0, {SECOND: "unread"})), (end, (0, 1, {}))],
    ids=["answers", "ends"],
)
def test_a_session_that_answers_or_ends_while_it_is_asked_what_it_does(
    service: SupervisionService,
    programs: dict[str, Program],
    other: Session,
    change: Callable[[MailStore, str], None],
    after: tuple[Any, ...],
) -> None:
    """The first line of `mail` says nothing that its own list denies."""
    store = service.mail.store
    store.send(replace_to(HUMAN_ASKS, other))
    changes = [change]

    def check() -> dict[str, Any]:
        while changes:
            changes.pop()(store, other.address)
        return {}

    programs["codex"].check = check
    assert all_mail(service) == (0, 0, {THIRD: "unread question"})
    assert not changes
    assert all_mail(service) == after


@live
@pytest.mark.parametrize("look", [all_mail, one_message])
@pytest.mark.parametrize("change", [answer, end, withdraw])
def test_a_look_shows_mail_as_it_was_at_one_moment(
    monkeypatch: pytest.MonkeyPatch,
    service: SupervisionService,
    record: Record,
    look: Callable[[SupervisionService], tuple[Any, ...]],
    change: Callable[[MailStore, str], None],
) -> None:
    """Mail changes before the first statement of a look, then before the next."""
    store = service.mail.store
    for statement in itertools.count(1):
        address = f"ag-aaaaaaaaa{'abcdefghijklmnop'[statement]}"
        record.add_address(address, f"conversation {statement}")
        store.send(replace(HUMAN_ASKS, to=(address,)))
        before = look(service)
        changes = [change]

        def meanwhile(address: str = address, changes: list[Any] = changes) -> None:
            changes.pop()(store, address)

        with monkeypatch.context() as patch:
            patch.setattr(
                service.mail, "store", interrupted(record, statement, meanwhile)
            )
            seen = look(service)
        if changes:
            break
        after = look(service)
        assert before != after
        assert seen in (before, after), f"changed before statement {statement}"
        record.rows("DELETE FROM {s}.mail_messages")
    assert statement > 2


def interrupted(
    record: Record, statement: int, meanwhile: Callable[[], None]
) -> MailStore:
    """Do something before the statement of this number, in another transaction."""
    numbers = itertools.count(1)

    class Interrupted(PostgresStore):
        @contextmanager
        def transaction(self, deadline: float | None = None) -> Generator[Any]:
            with super().transaction(deadline) as run:

                def counted(query: Any, **values: object) -> list[dict[str, Any]]:
                    if next(numbers) == statement:
                        meanwhile()
                    return run(query, **values)

                yield counted

    return record.mail(Interrupted)


@pytest.mark.parametrize("method", ["list_mail", "show_mail"])
def test_mail_of_two_thousand_sessions_reaches_the_reader(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, method: str
) -> None:
    recipient = {"address": "ag-aaaaaaaaaa", "program": "claude"} | NOT_YET
    reply = {"to": [recipient | {"project": "/work/" + "x" * 500}] * 2000}
    service = SupervisionService(InMemoryStore(), tmux=FakeTmux(os.getpid(), {}))

    def respond(request: Request) -> tuple[Response, None]:
        return Response.success(request.request_id, reply), None

    monkeypatch.setattr(service, "handle_request_with_context", respond)
    with _serving(service, tmp_path) as socket_path:
        found = SupervisionClient(socket_path).call(method, {"message_id": FIRST})
    assert len(str(reply)) > MAX_RESPONSE_BYTES
    assert found.result == reply, found.error


# ---- a question of the human's that nobody will answer ----


@live
def test_a_question_that_gets_no_answer_is_told_the_human_once(
    monkeypatch: pytest.MonkeyPatch, terminal: Terminal, asker: Session
) -> None:
    asked = terminal.write(asker.address, "--wants-answer")
    asker.clear()
    see = "1 question of yours will get no answer. See: supervision-ctl mail read"
    for _ in range(2):
        assert terminal.mail().screen == f"{see}\nNo open messages."
    told = terminal.mail("read")
    assert told.screen == (
        f"No answer will come to {asked}: that conversation has ended."
    )
    assert terminal.mail().screen == "No mail for you. No open messages."
    assert terminal.mail("read").screen == "No replies for you."


@live
def test_a_question_whose_telling_is_lost_is_told_again(
    service: SupervisionService, asker: Session
) -> None:
    service.mail.store.send(replace_to(HUMAN_ASKS, asker))
    asker.clear()
    read = service.mail.read(caller_presence_id="human")
    # A client that never got this confirms nothing.
    assert read["no_answer"] == [THIRD]
    again = service.mail.read(caller_presence_id="human")
    assert again["no_answer"] == [THIRD]
    service.mail.confirm(message_ids=[], no_answer=[THIRD], caller_presence_id="human")
    assert service.mail.read(caller_presence_id="human")["no_answer"] == []


@live
def test_only_the_sender_of_a_question_can_say_that_it_was_told(
    service: SupervisionService, record: Record, asker: Session, other: Session
) -> None:
    service.mail.store.send(replace_to(HUMAN_ASKS, asker))
    asker.clear()
    other.get("confirm_mail", message_ids=[], no_answer=[THIRD])
    assert the_humans(service)["no_answer"] == 1
    assert record.delivery(THIRD, asker.address)["sender_told_at"] is None


def replace_to(message: NewMessage, session: Session) -> NewMessage:
    return replace(message, to=(session.address,))


def test_the_client_confirms_what_will_get_no_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no message at all there is still something to confirm."""
    confirmed = []
    client = SupervisionClient("/nowhere")

    def answer(request: Any, _timeout: float) -> Any:
        if request.method == "confirm_mail":
            confirmed.append(request.params)
        result = {"messages": [], "no_answer": [THIRD]}
        response = Response.success(request.request_id, result)
        return SimpleNamespace(response=response)

    monkeypatch.setattr(client, "_try", answer)
    client.call("read_mail", {})
    assert confirmed == [{"message_ids": [], "no_answer": [THIRD]}]


@live
def test_the_human_is_asked_nothing_by_mail(terminal: Terminal, asker: Session) -> None:
    told = terminal.write(asker.address)
    asks = new(FIRST, reply_to=told, wants_answer=True)
    assert asker.refused("send_mail", **asks) == NO_QUESTIONS
    assert asker.refused("show_mail", message_id=FIRST)
    asker.send(FIRST, reply_to=told)


# ---- the commands ----


@live
def test_the_human_looks_at_all_mail(
    terminal: Terminal, record: Record, asker: Session, other: Session
) -> None:
    asker.send(to=other.address, subject="Which branch?", body="Of two.", wake=False)
    asker.send(SECOND, to=other.address, subject="Old", wake=False)
    asker.get("withdraw_mail", message_id=SECOND, reason="r")
    before = every_row(record)
    look = terminal.mail()
    assert (look.status, look.error) == (0, "")
    assert look.screen.split("\n")[:3] == ["No mail for you.", "1 open message:", ""]
    assert f"{FIRST}  unread, just now  Which branch?" in look.screen.split("\n")
    everything = terminal.mail("--all").screen.split("\n")
    assert everything[1] == "1 open message and 1 closed, oldest first:"
    assert f"{SECOND}  withdrawn, just now  Old" in everything
    shown = terminal.mail("show", FIRST).screen.split("\n")
    assert shown[:2] == [f"{FIRST}  unread, just now", "Subject  Which branch?"]
    assert shown[-1] == "| Of two."
    assert every_row(record) == before
    assert other.unread() == [FIRST]


@live
def test_a_mistyped_word_names_those_there_are(terminal: Terminal) -> None:
    ran = terminal.mail("raed")
    assert (ran.status, ran.screen) == (2, "")
    for word in ("sessions", "send", "read", "show", "withdraw"):
        assert word in ran.error.split("choose from")[1]


@pytest.mark.parametrize(
    ("words", "command", "asked"),
    [
        ([], "mail", {"closed_too": False}),
        (["--all"], "mail", {"closed_too": True}),
        (["show", FIRST], "mail show", {"message_id": FIRST}),
        (["read"], "mail read", {"message_id": None}),
        (["read", FIRST, "--json"], "mail read", {"message_id": FIRST}),
    ],
)
def test_mail_is_a_command_and_begins_others(
    words: list[str], command: str, asked: dict[str, Any]
) -> None:
    args = cli.build_parser().parse_args(["mail", *words])
    assert args.command == command
    assert cli.command_to_rpc(args)[1] == asked


@pytest.mark.parametrize(
    ("words", "as_json"),
    [
        ([], False),
        (["--json"], True),
        (["read"], False),
        (["read", "--json"], True),
        (["--json", "read"], True),
    ],
)
def test_json_may_stand_before_a_later_word(words: list[str], as_json: bool) -> None:
    assert cli.build_parser().parse_args(["mail", *words]).json is as_json


# ---- the words, without a service ----


def ago(**time_ago: float) -> str:
    return (NOW - timedelta(**time_ago)).isoformat()


def at(day: int, hour: int, minute: int) -> str:
    return datetime(2026, 12, day, hour, minute).astimezone().isoformat()


PLUGINS = {
    "address": "ag-7h2kd53mzx",
    "program": "codex",
    "project": "/work/plugins",
    "window": "main:4",
}
THESIS = {
    "address": "ag-q5m2xw7rta",
    "program": "claude",
    "project": "/work/thesis",
    "window": "main:2",
}
GONE = {
    "address": "ag-c4v6n2pjye",
    "program": "agy",
    "project": "/work/brian-ed3d-plugins",
}
YOU = {"address": "human", "program": "human"}
LONG = (
    "Which of the two branches has the fix for the login page that reloads for ever, "
    "and is it safe to merge it today?"
)


def entry(name: str, state: str, sent_at: str, subject: str, **more: Any) -> Any:
    fields = {"state": state, "sent_at": sent_at, "subject": subject}
    return {"message_id": name, **fields, **more}


OPEN = [
    entry(
        "m-k3v7q2ab",
        "unanswered question",
        ago(hours=2, minutes=8),
        LONG,
        **{"from": PLUGINS, "to": THESIS | {"doing": "waiting"}},
    ),
    entry(
        "m-x7d2m4qe",
        "unread",
        ago(minutes=41),
        "The staging host is back",
        **{"from": THESIS, "to": GONE | {"doing": "not_running"}},
    ),
    entry(
        "m-w2c6t4zd",
        "unread",
        ago(minutes=5),
        "Leave the test suite alone until nine",
        **{
            "from": YOU,
            "to": {
                "group": "project:/home/brian/people/Brian/brian-ed3d-plugins",
                "recipients": 3,
                "unread": 1,
                "doing": {"idle": 1},
            },
        },
    ),
    entry(
        "m-p5d3r7ka",
        "unread",
        ago(minutes=1),
        "It is on maple-3",
        **{"from": THESIS, "to": YOU},
    ),
]
CLOSED = [
    entry(
        "m-r6y3s5nf",
        "withdrawn",
        ago(days=1, hours=2),
        "Please run the export again",
        closed_at=ago(days=1),
        **{"from": YOU, "to": GONE},
    )
]


def overview(
    messages: list[Any],
    *,
    replies: int = 0,
    no_answer: int = 0,
    width: int = 80,
    height: int = 60,
    closed_too: bool = False,
) -> str:
    reply = {"messages": messages, "replies": replies, "no_answer": no_answer}
    asked = {"closed_too": closed_too}
    size = screen(width, height)
    return mail_view.shown("mail", asked, reply, size=size, now=NOW)


def test_all_mail_as_the_plan_shows_it() -> None:
    assert (
        overview(OPEN, replies=1)
        == """\
1 reply for you. Read it with: supervision-ctl mail read
4 open messages, oldest first:

m-k3v7q2ab  unanswered question, 2 h  Which of the two branches has the fix for\u2026
  from  ag-7h2kd53mzx  codex   plugins, main:4
  to    ag-q5m2xw7rta  claude  thesis, main:2, waiting for you
m-x7d2m4qe  unread, 41 min  The staging host is back
  from  ag-q5m2xw7rta  claude  thesis, main:2
  to    ag-c4v6n2pjye  agy     brian-ed3d-plugins, not running
m-w2c6t4zd  unread by 1 of 3, 5 min  Leave the test suite alone until nine
  from  you
  to    project brian-ed3d-plugins: 1 idle
m-p5d3r7ka  unread, 1 min  It is on maple-3
  from  ag-q5m2xw7rta  claude  thesis, main:2
  to    you

Read one:  supervision-ctl mail show MESSAGE_ID
Write:     supervision-ctl mail send --to ADDRESS --subject "..." --body "..."\
"""
    )


def test_all_mail_in_a_narrow_terminal() -> None:
    assert (
        overview(OPEN[:2], replies=1, no_answer=1, width=60)
        == """\
1 reply for you, and 1 question will get no answer:
  supervision-ctl mail read
2 open messages, oldest first:

m-k3v7q2ab  unanswered question, 2 h  Which of the two bran\u2026
  from  ag-7h2kd53mzx  codex   plugins, main:4
  to    ag-q5m2xw7rta  claude  thesis, main:2, waiting for
                               you
m-x7d2m4qe  unread, 41 min  The staging host is back
  from  ag-q5m2xw7rta  claude  thesis, main:2
  to    ag-c4v6n2pjye  agy     brian-ed3d-plugins, not
                               running

Read one:  supervision-ctl mail show MESSAGE_ID
Write:
  supervision-ctl mail send --to ADDRESS --subject "..." --body "..."\
"""
    )


def test_a_subject_has_a_line_of_its_own_where_no_room_is_left() -> None:
    lines = overview(OPEN[:1], width=40).split("\n")
    start = lines.index("m-k3v7q2ab  unanswered question, 2 h")
    assert lines[start + 1] == "  Which of the two branches has the fix\u2026"


@pytest.mark.parametrize(
    ("replies", "no_answer", "first"),
    [
        (0, 0, "No mail for you."),
        (1, 0, "1 reply for you. Read it with: supervision-ctl mail read"),
        (3, 0, "3 replies for you. Read them with: supervision-ctl mail read"),
        (
            0,
            1,
            "1 question of yours will get no answer. See: supervision-ctl mail read",
        ),
        (
            0,
            2,
            "2 questions of yours will get no answer. See: supervision-ctl mail read",
        ),
        (
            1,
            1,
            "1 reply for you, and 1 question will get no answer: "
            "supervision-ctl mail read",
        ),
        (
            2,
            2,
            "2 replies for you, and 2 questions will get no answer: "
            "supervision-ctl mail read",
        ),
    ],
)
def test_the_first_line_says_what_needs_the_human(
    replies: int, no_answer: int, first: str
) -> None:
    listed = overview(OPEN, replies=replies, no_answer=no_answer, width=90)
    assert listed.split("\n")[0] == first


@pytest.mark.parametrize(
    ("messages", "line"),
    [
        (OPEN[:1], "1 open message:"),
        (OPEN, "4 open messages, oldest first:"),
        (CLOSED + OPEN, "4 open messages and 1 closed, oldest first:"),
        (CLOSED + OPEN[:1], "1 open message and 1 closed, oldest first:"),
        (CLOSED, "No open messages and 1 closed:"),
        (CLOSED * 2, "No open messages and 2 closed, oldest first:"),
    ],
)
def test_the_second_line_counts(messages: list[Any], line: str) -> None:
    assert overview(messages, closed_too=True).split("\n")[1] == line


def test_no_mail_at_all_is_one_line() -> None:
    assert overview([]) == "No mail for you. No open messages."


def test_a_closed_message_says_nothing_of_what_its_recipient_does() -> None:
    lines = overview(CLOSED, closed_too=True).split("\n")
    assert lines[3:6] == [
        "m-r6y3s5nf  withdrawn, 1 d  Please run the export again",
        "  from  you",
        "  to    ag-c4v6n2pjye  agy     brian-ed3d-plugins",
    ]


@pytest.mark.parametrize(
    ("sent", "age"),
    [
        ({"seconds": 59}, "just now"),
        ({"seconds": -5}, "just now"),
        ({"minutes": 59, "seconds": 59}, "59 min"),
        ({"minutes": 60}, "1 h"),
        ({"hours": 23, "minutes": 59}, "23 h"),
        ({"hours": 24}, "1 d"),
        ({"days": 45}, "45 d"),
    ],
)
def test_the_age_of_a_message(sent: dict[str, float], age: str) -> None:
    message = OPEN[3] | {"sent_at": ago(**sent)}
    assert f"m-p5d3r7ka  unread, {age}  It is on maple-3" in overview([message])


def many(count: int, message: dict[str, Any]) -> list[dict[str, Any]]:
    return [message | {"message_id": f"m-{number:08}"} for number in range(count)]


def test_a_long_list_ends_with_its_first_line_again() -> None:
    """The first line is what a tired reader needs, and has scrolled away."""
    first = "1 reply for you. Read it with: supervision-ctl mail read"
    listed = overview(many(40, OPEN[3]), replies=1, height=50).split("\n")
    assert listed[0] == listed[-1] == first
    assert overview(OPEN, replies=1, height=50).count(first) == 1


def test_a_terminal_gets_the_messages_that_matter_and_how_to_see_the_rest() -> None:
    assert "not shown" not in overview(many(50, OPEN[3]))
    listed = overview(many(2000, OPEN[3]))
    assert listed.count("It is on maple-3") == 50
    assert "m-00000049" in listed and "m-00000050" not in listed
    assert "2000 open messages, oldest first:" in listed
    see = "1950 are not shown. See all with: supervision-ctl mail --json"
    assert see in listed.split("\n")

    # Of the closed ones, the latest, in the room that the open ones leave.
    listed = overview([*many(100, CLOSED[0]), *OPEN], closed_too=True)
    assert "m-00000053" not in listed and "m-00000054" in listed
    assert all(message["message_id"] in listed for message in OPEN)
    see = "54 are not shown. See all with: supervision-ctl mail --all --json"
    assert see in listed.split("\n")


def test_a_program_that_cannot_say_what_it_does() -> None:
    group = {"group": "list:reviewers", "recipients": 2, "unread": 2, "doing": {}}
    everyone = {
        "group": "all",
        "recipients": 9,
        "unread": 4,
        "doing": {"not_running": 1, "running": 2},
    }
    lines = overview(
        [OPEN[0] | {"to": THESIS}, OPEN[2] | {"to": group}, OPEN[2] | {"to": everyone}]
    ).split("\n")
    assert [line for line in lines if line.startswith("  to  ")] == [
        "  to    ag-q5m2xw7rta  claude  thesis, main:2",
        "  to    list reviewers",
        "  to    all sessions: 2 working, 1 not running",
    ]


def test_a_subject_and_a_folder_cannot_pose_as_the_service() -> None:
    folder = "/work/a\nFrom     you"
    message = OPEN[0] | {
        "subject": "x\u202e\u2028y",
        "from": PLUGINS | {"project": folder},
    }
    listed = overview([message], width=100)
    assert r"x\u202e\u2028y" in listed
    assert r"plugins" not in listed and r"a\u000aFrom     you, main:4" in listed


# ---- one message ----


def show(
    message: dict[str, Any],
    *to: dict[str, Any],
    body: str,
    beside: dict[str, Any] | None = None,
    width: int = 80,
    **more: Any,
) -> str:
    fields = {key: message[key] for key in ("message_id", "sent_at", "subject")}
    shown = {
        "message": fields | {"body": body} | (beside or {}),
        "state": message["state"],
        "from": message["from"],
        "to": [NOT_YET | row for row in to],
        **more,
    }
    return mail_view.shown("mail show", {}, shown, size=screen(width), now=NOW)


NOT_YET = dict.fromkeys(("told_at", "read_at", "closed_at", "close_reason"))
QUESTION = """\
heron-12 and otter-7 both touch the login page.
I need the name of one branch.
"""


def test_a_message_as_the_plan_shows_it() -> None:
    to = OPEN[0]["to"] | {"told_at": at(25, 12, 4), "read_at": at(25, 12, 6)}
    assert (
        show(OPEN[0], to, body=QUESTION)
        == """\
m-k3v7q2ab  unanswered question, 2 h
Subject  Which of the two branches has the fix for the login page that reloads
         for ever, and is it safe to merge it today?
From     ag-7h2kd53mzx  codex   plugins, main:4
To       ag-q5m2xw7rta  claude  thesis, main:2, waiting for you
         told 12:04, read 12:06

| heron-12 and otter-7 both touch the login page.
| I need the name of one branch.\
"""
    )
    assert (
        show(OPEN[0], to, body=QUESTION, width=60)
        == """\
m-k3v7q2ab  unanswered question, 2 h
Subject  Which of the two branches has the fix for the login
         page that reloads for ever, and is it safe to merge
         it today?
From     ag-7h2kd53mzx  codex   plugins, main:4
To       ag-q5m2xw7rta  claude  thesis, main:2, waiting for
                                you
         told 12:04, read 12:06

| heron-12 and otter-7 both touch the login page.
| I need the name of one branch.\
"""
    )


@pytest.mark.parametrize("width", [80, 60])
def test_a_withdrawn_message(width: int) -> None:
    to = GONE | {
        "told_at": at(24, 11, 20),
        "closed_at": at(24, 11, 31),
        "close_reason": "withdrawn",
    }
    beside = {"withdrawn": "The export was right after all."}
    body = "The file of this morning looks too short."
    assert (
        show(CLOSED[0], to, beside=beside, body=body, width=width)
        == """\
m-r6y3s5nf  withdrawn, 1 d
Subject  Please run the export again
From     you
To       ag-c4v6n2pjye  agy     brian-ed3d-plugins
         told 24 Dec 11:20, withdrawn 24 Dec 11:31
Reason   The export was right after all.

| The file of this morning looks too short.\
"""
    )


@pytest.mark.parametrize("width", [80, 60])
def test_a_message_to_a_group(width: int) -> None:
    read = {"close_reason": "read"}
    seven, six = at(25, 14, 7), at(25, 14, 6)
    antigravity = GONE | {"address": "ag-b6r4y2nd7k"}
    maple = {"address": "ag-m3z5t7wq2c", "program": "claude", "project": "/work/mail"}
    assert (
        show(
            OPEN[2],
            PLUGINS | {"doing": "idle"},
            antigravity
            | {"told_at": seven, "read_at": seven, "closed_at": seven}
            | read,
            maple | {"told_at": six, "read_at": six, "closed_at": six} | read,
            body="A long run is using the database.",
            group="project:/home/brian/people/Brian/brian-ed3d-plugins",
            width=width,
        )
        == """\
m-w2c6t4zd  unread by 1 of 3, 5 min
Subject  Leave the test suite alone until nine
From     you
To       project /home/brian/people/Brian/brian-ed3d-plugins
         ag-7h2kd53mzx  codex   plugins, main:4, idle
           not told yet
         ag-b6r4y2nd7k  agy     brian-ed3d-plugins
           told 14:07, read 14:07
         ag-m3z5t7wq2c  claude  mail
           told 14:06, read 14:06

| A long run is using the database.\
"""
    )


def test_a_message_and_its_answer_name_each_other() -> None:
    to = THESIS | {"told_at": at(25, 14, 1), "read_at": at(25, 14, 2)}
    closed = {"closed_at": at(25, 14, 9), "close_reason": "answered"}
    asked = OPEN[3] | {"state": "answered", "from": YOU}
    lines = show(asked, to | closed, body="b", answers=["m-p5d3r7ka"]).split("\n")
    assert lines[4:6] == [
        "         told 14:01, read 14:02, answered 14:09",
        "Answer   m-p5d3r7ka",
    ]
    answer = show(OPEN[3], YOU, body="b", beside={"reply_to": "m-w4b2k7sd"})
    assert (
        answer
        == """\
m-p5d3r7ka  unread, 1 min
Subject  It is on maple-3
From     ag-q5m2xw7rta  claude  thesis, main:2
To       you
Answers  m-w4b2k7sd

| b

Unread. Mark it as read with: supervision-ctl mail read m-p5d3r7ka\
"""
    )


@pytest.mark.parametrize(
    ("state", "row", "beside", "first", "times"),
    [
        (
            "read",
            {
                "told_at": at(25, 14, 1),
                "read_at": at(25, 14, 2),
                "closed_at": at(25, 14, 5),
                "close_reason": "read",
            },
            {"withdrawn": "r"},
            "read, then withdrawn, 1 min",
            "told 14:01, read 14:02, withdrawn 14:05",
        ),
        (
            "ended",
            {"closed_at": at(25, 14, 5), "close_reason": "ended"},
            {},
            "ended, 1 min",
            "never told, ended 14:05",
        ),
        ("unread question", {}, {}, "unread question, 1 min", "not told yet"),
    ],
)
def test_when_it_was_told_read_and_closed(
    state: str, row: dict[str, Any], beside: dict[str, Any], first: str, times: str
) -> None:
    message = OPEN[3] | {"state": state, "from": YOU}
    lines = show(message, THESIS | row, body="b", beside=beside).split("\n")
    assert lines[0] == f"m-p5d3r7ka  {first}"
    assert lines[4] == f"         {times}"


def test_what_the_human_has_read_says_only_when() -> None:
    noon = at(25, 12, 0)
    closed = {"told_at": noon, "read_at": noon, "closed_at": noon}
    row = YOU | closed | {"close_reason": "read"}
    lines = show(OPEN[3] | {"state": "read"}, row, body="b").split("\n")
    assert lines[3:] == ["To       you", "         read 12:00", "", "| b"]


@pytest.mark.parametrize("replies", [0, 1])
def test_a_question_without_an_answer_stands_below_the_first_line(
    replies: int,
) -> None:
    message = {
        "message_id": FIRST,
        "from": "ag-q5m2xw7rta",
        "sent_at": ago(minutes=1),
        "subject": "s",
        "body": "b",
    }
    names = ["m-h5t2n6vz", "m-w4b2k7sd"]
    reply = {"messages": [message] * replies, "left": 0, "no_answer": names}
    asked = {"message_id": None}
    shown = mail_view.shown("mail read", asked, reply, size=screen(80), now=NOW)
    lines = [
        f"No answer will come to {name}: that conversation has ended." for name in names
    ]
    if replies:
        lines.insert(0, "1 reply for you.")
    assert shown.split("\n\n")[0].split("\n") == lines
    assert ("Reply with:" in shown) == bool(replies)
