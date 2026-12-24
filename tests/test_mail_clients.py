"""What a model gives and gets when it uses mail, by tool and by command."""

from __future__ import annotations

import json
import re
import socketserver
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision import cli, daemon, mail_text
from denubis_supervision.daemon import SupervisionDaemon
from denubis_supervision.mcp_server import SupervisionMCPServer
from denubis_supervision.requests import tool_definitions
from denubis_supervision.service import InMemoryStore, SupervisionService
from test_mail_requests import (
    asker,
    needs_proc,
    open_session,
    other,
    programs,
    record,
    review,
    service,
    third,
    tmux,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from test_mail_requests import Open, Session

__all__ = [
    "asker",
    "open_session",
    "other",
    "programs",
    "record",
    "service",
    "third",
    "tmux",
]
live = pytest.mark.live
SKILL = (
    Path(__file__).resolve().parents[1]
    / "plugins/denubis-external-agents/skills/mail-between-sessions/SKILL.md"
)


# ---- what every session carries ----


def _mail_tools() -> dict[str, dict[str, Any]]:
    return {
        tool["name"]: tool
        for tool in tool_definitions()
        if tool["name"].startswith("mail_")
    }


def test_the_descriptions_are_the_designs() -> None:
    """Every session with the plugin carries these words, whether it has mail or not."""
    assert {name: tool["description"] for name, tool in _mail_tools().items()} == {
        "mail_sessions": (
            "List agent sessions running on this machine, your own address, and "
            "named lists."
        ),
        "mail_send": (
            "Write to another session, a project, a list or all. Not for agents you "
            "started inside your own session. Do not send thanks or acknowledgements."
        ),
        "mail_read": "Read your unread mail, or one message by id.",
        "mail_withdraw": "Withdraw a message you sent.",
        "mail_list": "Add addresses to a named list, or remove them.",
    }


def test_the_parameters_are_described_only_where_their_names_do_not_say_it() -> None:
    described = {
        f"{name}.{parameter}": schema["description"]
        for name, tool in _mail_tools().items()
        for parameter, schema in tool["inputSchema"]["properties"].items()
        if "description" in schema
    }
    assert described == {
        "mail_send.to": (
            'An address, "project", "project:<folder>", "list:<name>" or "all"'
        ),
        "mail_send.reply_to": "Message id, instead of to",
        "mail_send.subject": "At most 120 characters",
        "mail_send.body": "At most 16 KiB",
        "mail_send.wants_answer": "True for a question: its answer wakes you",
        "mail_send.wake": (
            "Start a turn if the recipient is idle. Default: true, except for a "
            "reply that answers no question"
        ),
    }


def test_the_size_of_what_every_session_carries() -> None:
    sizes = {
        name: len(json.dumps(tool, separators=(",", ":")))
        for name, tool in _mail_tools().items()
    }
    assert sizes == {
        "mail_sessions": 204,
        "mail_send": 796,
        "mail_read": 159,
        "mail_withdraw": 209,
        "mail_list": 276,
    }


def test_the_skill_is_listed_with_the_designs_line() -> None:
    header = SKILL.read_text(encoding="utf-8").split("---\n")[1]
    fields = dict(line.split(": ", 1) for line in header.splitlines())
    assert fields["name"] == SKILL.parent.name
    assert fields["description"] == (
        "Use to message, ask or answer another agent session on this machine."
    )


# ---- both clients, against the real service ----


class Line:
    """The socket that a client uses. It can keep replies from the client."""

    def __init__(self, folder: Path) -> None:
        self.hub = folder / "run" / "hub.sock"
        self.path = folder / "line.sock"
        self.asked: list[dict[str, Any]] = []
        self.lose: list[tuple[str, bytes]] = []
        self.meanwhile: Callable[[], object] = lambda: None
        self.stop: str | None = None
        self.speaker: Session | None = None

    def relay(self, raw: bytes) -> bytes:
        """Pass a request on, and return as much of the reply as arrives."""
        request = json.loads(raw)
        self.asked.append(request)
        if request["method"] == self.stop:
            return b""
        with daemon.socket.socket(daemon.socket.AF_UNIX) as hub:
            hub.connect(str(self.hub))
            hub.sendall(raw)
            with hub.makefile("rb") as reply:
                answer = reply.readline()
        if self.lose and self.lose[0][0] == request["method"]:
            self.meanwhile()
            return self.lose.pop(0)[1]
        return answer

    def methods(self) -> list[str]:
        return [request["method"] for request in self.asked]


@pytest.fixture(autouse=True)
def _never_the_real_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever a test forgets to say, it asks the socket of `line` or nobody."""
    monkeypatch.setenv("DENUBIS_SUPERVISION_SOCKET", str(Line(tmp_path).path))


@pytest.fixture
def line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Line]:
    """The tests ask for a session, whose command the service then sees calling."""
    line = Line(tmp_path)

    class Relay(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            self.wfile.write(line.relay(self.rfile.readline()))

    def process_of(_connection: Any) -> int:
        assert line.speaker is not None
        return line.speaker.command

    monkeypatch.setattr(daemon, "_process_of", process_of)
    with socketserver.ThreadingUnixStreamServer(str(line.path), Relay) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        yield line
        server.shutdown()
        thread.join()


@pytest.fixture
def hub(line: Line, service: SupervisionService) -> Iterator[None]:
    yield from _serve(line, service)


def _serve(line: Line, service: SupervisionService) -> Iterator[None]:
    running = SupervisionDaemon(line.hub, service)
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()
    assert running.wait_until_ready()
    yield
    running.shutdown()
    thread.join(timeout=5)


type Use = Callable[..., dict[str, Any]]


def _tool(line: Line, name: str, given: dict[str, Any]) -> tuple[bool, str]:
    reply = SupervisionMCPServer(line.path).handle_message(
        {
            "id": 1,
            "method": "tools/call",
            "params": {"name": f"mail_{name}", "arguments": given},
        }
    )
    assert reply is not None
    [content] = reply["result"]["content"]
    return not reply["result"]["isError"], content["text"]


def _words(name: str, given: dict[str, Any]) -> list[str]:
    words = ["mail", name]
    for key, value in given.items():
        flag = key.replace("_", "-")
        if key in {"message_id", "name"}:
            words.append(value)
        elif isinstance(value, list):
            words += [word for each in value for word in (f"--{flag}", each)]
        elif isinstance(value, bool):
            words.append(f"--{flag}" if value else f"--no-{flag}")
        else:
            words += [f"--{flag}", value]
    return words


@pytest.fixture(params=["tool", "command"])
def use(
    request: pytest.FixtureRequest, line: Line, capsys: pytest.CaptureFixture[str]
) -> Use:
    """Use mail as the session that is named, and return the text that it sees."""

    def used(session: Session, name: str, /, **given: Any) -> dict[str, Any]:
        line.speaker = session
        if request.param == "tool":
            ok, text = _tool(line, name, given)
        else:
            capsys.readouterr()
            code = cli.main(_words(name, given))
            ok, text = code == 0, capsys.readouterr().out
        shown = json.loads(text)
        assert ok == ("error" not in shown), shown
        return shown

    return used


@live
@pytest.mark.usefixtures("hub")
def test_a_question_goes_and_its_answer_returns(
    use: Use, asker: Session, other: Session
) -> None:
    listed = use(asker, "sessions")
    assert listed["address"] == asker.address
    assert {row["address"] for row in listed["sessions"]} == {
        asker.address,
        other.address,
    }

    question = {"subject": "Wo?", "body": "Übergröße\n\u2014", "wants_answer": True}
    sent = use(asker, "send", to=other.address, **question)
    mail_text.check_message_id(sent["message_id"])
    assert sent["recipients"] == {other.address: "waking"}

    inbox = use(other, "read")
    [message] = inbox["messages"]
    assert message["body"] == question["body"]
    assert "more" not in inbox
    assert use(other, "read")["messages"] == []

    answered = use(
        other, "send", reply_to=sent["message_id"], subject="Da", body="Hier."
    )
    assert answered["message_id"] != sent["message_id"]
    [answer] = use(asker, "read")["messages"]
    assert answer["reply_to"] == sent["message_id"]
    del message["how_to_answer"]
    again = use(asker, "read", message_id=sent["message_id"])
    assert again["messages"] == [message]


@live
@pytest.mark.usefixtures("hub")
def test_a_list_is_made_written_to_and_emptied(
    use: Use, asker: Session, other: Session, third: Session
) -> None:
    both = [other.address, third.address]
    made = use(asker, "list", name="reviewers", add=both)
    assert [member["address"] for member in made["members"]] == sorted(both)
    assert use(third, "sessions")["lists"] == {"reviewers": sorted(both)}
    note = {"subject": "s", "body": "b"}
    sent = use(asker, "send", to="list:reviewers", **note)
    assert sent["recipients"] == {"later": 2}
    [message] = use(other, "read")["messages"]
    assert message["to"] == "list:reviewers"
    assert use(other, "list", name="reviewers", remove=both)["members"] == []
    refused = use(other, "list", name="reviewers")["error"]
    assert refused["message"] == "No list is called reviewers."


@live
@pytest.mark.usefixtures("hub")
def test_a_session_sees_whether_an_answer_can_wake_it(
    use: Use, asker: Session, third: Session
) -> None:
    for session, can_wake in ((asker, True), (third, False)):
        rows = {row["address"]: row for row in use(session, "sessions")["sessions"]}
        assert rows[session.address]["can_wake"] is can_wake


@live
@pytest.mark.usefixtures("hub")
@pytest.mark.parametrize("named", ["received", "sent"])
def test_reading_one_message_leaves_the_others_unread(
    use: Use, asker: Session, other: Session, named: str
) -> None:
    mail = {"subject": "s", "body": "b"}
    waiting = [
        use(asker, "send", to=other.address, **mail)["message_id"] for _ in range(2)
    ]
    own = use(other, "send", to=asker.address, **mail)["message_id"]
    asked_for = own if named == "sent" else waiting[1]
    [shown] = use(other, "read", message_id=asked_for)["messages"]
    assert shown["message_id"] == asked_for
    assert other.unread() == [name for name in waiting if name != asked_for]
    assert asker.unread() == [own]


@live
@pytest.mark.usefixtures("hub")
def test_a_tool_takes_null_for_what_is_left_out(
    line: Line, asker: Session, other: Session
) -> None:
    line.speaker = asker
    given = {"to": other.address, "subject": "s", "body": "b"}
    ok, text = _tool(
        line, "send", given | dict.fromkeys(("reply_to", "wants_answer", "wake"))
    )
    assert ok, text
    assert json.loads(text)["recipients"] == {other.address: "waking"}


@live
@pytest.mark.usefixtures("hub")
def test_a_message_is_withdrawn_and_may_be_quiet(
    use: Use, asker: Session, other: Session
) -> None:
    sent = use(asker, "send", to=other.address, subject="s", body="b", wake=False)
    assert sent["recipients"] == {other.address: "later"}
    closed = use(asker, "withdraw", message_id=sent["message_id"], reason="Found it.")
    assert closed["message"]["withdrawn"] == "Found it."
    assert closed["recipients"] == {other.address: "withdrawn"}
    assert use(other, "read")["messages"] == []


@live
@pytest.mark.usefixtures("hub")
@pytest.mark.parametrize(
    "arrives",
    [
        b"",
        b'{"ok":true,',
        b'{"version":1,"request_id":"r","ok":false,'
        b'"error":{"code":"internal_error","message":"lost the database"}}\n',
    ],
    ids=["nothing", "a part", "a failure on the way"],
)
def test_a_send_whose_reply_is_lost_is_sent_once_more(
    use: Use, line: Line, asker: Session, other: Session, arrives: bytes
) -> None:
    line.lose = [("send_mail", arrives)]
    sent = use(asker, "send", to=other.address, subject="s", body="b")
    assert line.methods() == ["send_mail", "send_mail"]
    assert sent["recipients"] == {other.address: "waking"}
    assert other.unread() == [sent["message_id"]]


@live
@pytest.mark.usefixtures("hub")
def test_a_send_that_is_never_answered_says_how_to_find_out(
    use: Use, line: Line, asker: Session, other: Session
) -> None:
    line.lose = [("send_mail", b"")] * 2
    error = use(asker, "send", to=other.address, subject="s", body="b")["error"]
    assert line.methods() == ["send_mail", "send_mail"]
    [message_id] = other.unread()
    assert error["message"] == (
        f"No answer came from the service, so {message_id} may have been stored. "
        "Read it by that id before you send again: if it is there, it was."
    )
    [stored] = use(asker, "read", message_id=message_id)["messages"]
    assert stored["message_id"] == message_id


@live
@pytest.mark.usefixtures("hub")
def test_the_human_too_reads_how_to_find_out(
    line: Line, asker: Session, other: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    line.speaker = asker
    failed = (
        b'{"version":1,"request_id":"r","ok":false,"error":{"code":"internal_error",'
        b'"message":"lost the database","details":{"reader":"human"}}}\n'
    )
    line.lose = [("send_mail", failed)] * 2
    given = {"to": other.address, "subject": "s", "body": "b"}
    assert cli.main(_words("send", given)) == 1
    printed = capsys.readouterr()
    [message_id] = other.unread()
    assert printed.out == ""
    assert " ".join(printed.err.split()) == mail_text.may_be_stored(message_id)


@live
@pytest.mark.usefixtures("hub")
@pytest.mark.parametrize(
    "happens",
    [
        lambda asker, _other: asker.service.store.addresses.end(asker.address),
        lambda asker, other: review(asker.service, worker=asker, owner=other),
    ],
    ids=["the address ends", "a review begins"],
)
def test_a_refused_second_try_does_not_hide_that_the_first_may_be_stored(
    use: Use, line: Line, asker: Session, other: Session, happens: Any
) -> None:
    line.lose = [("send_mail", b"")]
    line.meanwhile = lambda: happens(asker, other)
    given = {"to": other.address, "subject": "s", "body": "b"}
    error = use(asker, "send", **given)["error"]
    assert line.methods() == ["send_mail", "send_mail"]
    [message_id] = other.unread()
    refused = asker.ask("send_mail", message_id=message_id, **given).error
    assert refused is not None
    assert error["code"] == refused.code
    assert error["message"] == (
        f"The first try got no answer, so {message_id} may have been stored. "
        "Read it by that id before you send again: if it is there, it was. "
        f"The second try was refused: {refused.message}"
    )


@needs_proc
def test_a_send_that_never_left_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    nobody = Line(tmp_path)
    given = {"to": "ag-aaaaaaaaaa", "subject": "s", "body": "b"}
    assert cli.main(_words("send", given)) == 1
    printed = json.loads(capsys.readouterr().out)
    ok, text = _tool(nobody, "send", given)
    assert not ok
    assert json.loads(text) == printed
    assert printed["error"]["message"].startswith("Nothing was sent. ")


@live
@pytest.mark.usefixtures("hub")
def test_mail_whose_confirmation_fails_is_shown_and_stays_unread(
    use: Use, line: Line, asker: Session, other: Session
) -> None:
    sent = use(asker, "send", to=other.address, subject="s", body="b")
    line.stop = "confirm_mail"
    first = use(other, "read")
    line.stop = None
    assert "confirm_mail" in line.methods()
    assert [message["message_id"] for message in first["messages"]] == [
        sent["message_id"]
    ]
    assert use(other, "read") == first
    assert use(other, "read")["messages"] == []


@live
@pytest.mark.usefixtures("hub")
def test_a_read_that_does_not_arrive_marks_nothing(
    use: Use, line: Line, asker: Session, other: Session
) -> None:
    sent = use(asker, "send", to=other.address, subject="s", body="b")
    line.lose = [("read_mail", b'{"ok":true,"request_id":"r","result":{"messages"')]
    assert "error" in use(other, "read")
    assert other.unread() == [sent["message_id"]]


@live
@pytest.mark.usefixtures("hub")
def test_a_read_says_how_to_get_the_rest(
    use: Use, asker: Session, other: Session, third: Session
) -> None:
    for recipient in (other, third):
        for _ in range(3):
            use(asker, "send", to=recipient.address, subject="s", body="x" * 16384)
    seen = [use(other, "read") for _ in range(3)]
    assert [len(inbox["messages"]) for inbox in seen] == [1, 1, 1]
    assert [inbox.get("more") for inbox in seen] == [
        "2 more unread. Read them with mail_read.",
        "1 more unread. Read it with mail_read.",
        None,
    ]
    assert use(third, "read")["more"] == (
        "2 more unread. Read them with supervision-ctl mail read."
    )


@live
@pytest.mark.usefixtures("hub")
def test_a_body_that_is_too_long_is_refused_in_words(
    line: Line, asker: Session, other: Session
) -> None:
    """The service closes the line on so long a request, before it has read it all."""
    line.speaker = asker
    given = {"to": other.address, "subject": "s", "body": "x" * 3_000_000}
    ok, text = _tool(line, "send", given)
    assert not ok
    assert json.loads(text)["error"]["message"] == (
        "A body has at most 16384 bytes; this one has 3000000 bytes. "
        "Put the text in a file and name the file in the message."
    )


# ---- what a session sees that the service refuses ----


GIVEN: dict[str, dict[str, Any]] = {
    "sessions": {},
    "send": {"to": "ag-aaaaaaaaaa", "subject": "s", "body": "b"},
    "read": {},
    "withdraw": {"message_id": "m-aaaaaaa2", "reason": "r"},
    "list": {"name": "reviewers", "add": ["ag-aaaaaaaaaa"]},
}


@needs_proc
@pytest.mark.parametrize("name", GIVEN)
def test_a_service_without_postgresql_says_so(
    use: Use, line: Line, tmux: Any, open_session: Open, name: str
) -> None:
    service = SupervisionService(InMemoryStore(), tmux=tmux)
    session = open_session(service, "claude")
    session.register("one")
    serving = _serve(line, service)
    next(serving)
    refused = use(session, name, **GIVEN[name])
    next(serving, None)
    assert refused["error"]["message"] == mail_text.NO_RECORD


@live
@pytest.mark.usefixtures("hub")
@pytest.mark.parametrize("name", GIVEN)
def test_a_session_without_an_address_sees_the_services_sentence(
    use: Use, service: SupervisionService, open_session: Open, name: str
) -> None:
    unknown = open_session(service, "codex")
    refused = use(unknown, name, **GIVEN[name])
    assert refused == {
        "error": {"code": "refused", "message": mail_text.NO_ADDRESS, "details": {}}
    }


@live
@pytest.mark.usefixtures("hub")
def test_a_worker_on_a_review_is_told_what_it_may_call(
    use: Use, service: SupervisionService, asker: Session, other: Session
) -> None:
    review(service, worker=other, owner=asker)
    assert "may call only supervision_return" in use(other, "read")["error"]["message"]


# ---- the words of the command ----


@live
@pytest.mark.usefixtures("hub")
@pytest.mark.parametrize("source", ["answer.txt", "-"])
def test_the_command_that_an_open_question_names_answers_it(
    use: Use,
    asker: Session,
    third: Session,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
) -> None:
    question = {"subject": "s", "body": "b", "wants_answer": True}
    sent = use(asker, "send", to=third.address, **question)
    [asked] = use(third, "read")["messages"]
    named = re.fullmatch(
        r"Answer with supervision-ctl (.*) \(- reads standard input\)\.",
        asked["how_to_answer"],
    )
    assert named is not None
    body = "Zeile\r\n  „eins“\n"
    words = named[1].replace("FILE", source).replace('"..."', "Antwort").split()
    with TemporaryDirectory() as folder, monkeypatch.context() as there:
        answer = Path(folder) / "answer.txt"
        answer.write_bytes(body.encode())
        there.chdir(folder)
        there.setattr("sys.stdin", answer.open(encoding="utf-8"))
        assert cli.main(words) == 0
    [received] = use(asker, "read")["messages"]
    assert (received["reply_to"], received["body"]) == (sent["message_id"], body)


SEND = ("mail", "send", "--to", "ag-aaaaaaaaaa", "--subject", "s")


@pytest.mark.parametrize(
    ("words", "text"),
    [
        ((*SEND, "--body-file", "{}/absent"), "There is no file {}/absent."),
        ((*SEND, "--body-file", "{}"), "{} cannot be read: Is a directory."),
        ((*SEND, "--body-file", "{}/latin"), "{}/latin is not UTF-8 text."),
        (SEND, "one of the arguments --body --body-file is required"),
        ((*SEND, "--body", "b", "--body-file", "{}/plain"), "not allowed with"),
        (("mail", "send", "--subject", "s", "--body", "b"), "--to --reply-to is"),
        (
            ("--socket", "{}/nothing", "mail", "--all", "read"),
            "--all is not an option of `mail read`",
        ),
    ],
)
def test_a_command_that_cannot_be_right_is_refused_at_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], words: Any, text: str
) -> None:
    (tmp_path / "plain").write_text("Plain.")
    (tmp_path / "latin").write_bytes("Größe".encode("latin-1"))
    with pytest.raises(SystemExit) as stopped:
        cli.main([word.replace("{}", str(tmp_path)) for word in words])
    assert stopped.value.code == 2
    printed = capsys.readouterr()
    assert text.replace("{}", str(tmp_path)) in printed.err
    assert "Traceback" not in printed.err
    assert printed.out == ""
