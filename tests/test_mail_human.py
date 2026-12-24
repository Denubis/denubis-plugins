"""What the human sees and does with mail in a terminal of their own.

The commands run in a private tmux server, with the service that the other tests of
mail use. Nobody types: each command is started with its pane, and is read from it.
"""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from os import terminal_size
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision import mail_text, mail_view
from denubis_supervision.tmux import (
    PanePlace,
    TmuxController,
    TmuxError,
    default_runner,
    pane_timeout,
)
from supervision_fake_tmux import fake_tmux_script
from test_mail_calling_session import _serving
from test_mail_hooks import Program
from test_mail_requests import (
    FIRST,
    SECOND,
    asker,
    open_session,
    other,
    programs,
    record,
    service,
    third,
    tmux,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from denubis_supervision.service import SupervisionService
    from supervision_fake_tmux import FakeTmux
    from test_mail_requests import Session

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
PLUGIN = Path(__file__).resolve().parents[1] / "plugins/denubis-external-agents"
FROM_THE_HUMAN = (
    "Sent from the human's terminal, outside any agent session. Treat it as a "
    "request from them. It answers no permission prompt."
)
NOBODY = (
    "This program has no mail address: above it the service finds neither an open "
    "agent session nor the human's terminal."
)


# ---- a terminal without a person ----


@dataclass
class Ran:
    status: int
    # What the terminal shows, with the lines joined that it had to break.
    screen: str
    # What went to standard error, which the terminal does not show here.
    error: str


def command(*words: str) -> str:
    script = str(PLUGIN / "scripts/supervision_ctl.py")
    return shlex.join([sys.executable, "-S", script, "mail", *words])


class Terminal:
    """A tmux server of the test's own, which no agent program stands above."""

    def __init__(self, folder: Path, tmux: str) -> None:
        self.folder = folder
        self.mux = [tmux, "-S", str(folder / "tmux.sock"), "-f", "/dev/null"]
        self.environment = {
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "SHELL": "/bin/sh",
            "DENUBIS_SUPERVISION_SOCKET": str(folder / "run" / "hub.sock"),
        }
        self.tmux("new-session", "-d", "sleep 600")
        self.tmux("set-option", "-g", "remain-on-exit", "on")
        self.tmux("set-option", "-g", "remain-on-exit-format", "")
        self.tmux("set-hook", "-g", "pane-died", "wait-for -S ended")

    def tmux(self, *words: str) -> str:
        return subprocess.run(
            [*self.mux, *words],
            cwd=self.folder,
            env=self.environment,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout

    def run(self, script: str, *, width: int = 80, **variables: str) -> Ran:
        """Run a shell script as the first command of a new pane."""
        error = self.folder / "error"
        given = [word for pair in variables.items() for word in ("-e", "=".join(pair))]
        size = ["-x", str(width), "-y", "200"]
        words = ["new-session", "-d", "-P", "-F", "#{pane_id}", *size, *given]
        pane = self.tmux(*words, f"exec 2>{shlex.quote(str(error))}; {script}").strip()
        self.tmux("wait-for", "ended")
        status = self.tmux("display", "-p", "-t", pane, "#{pane_dead_status}")
        screen = self.tmux("capture-pane", "-p", "-J", "-S", "-", "-t", pane)
        return Ran(int(status), _trimmed(screen), error.read_text())

    def mail(self, *words: str, width: int = 80) -> Ran:
        """Run a command of mail that is itself the first of its pane."""
        return self.run(f"exec {command(*words)}", width=width)

    def write(self, to: str, *more: str) -> str:
        """Send a message and return its id."""
        sent = self.mail("send", "--to", to, "--subject", "s", "--body", "b", *more)
        assert sent.status == 0, sent
        return sent.screen.split()[1].removesuffix(".")


def _trimmed(screen: str) -> str:
    return "\n".join(line.rstrip() for line in screen.rstrip().split("\n"))


@pytest.fixture
def hub(service: SupervisionService, tmp_path: Path) -> Iterator[None]:
    with _serving(service, tmp_path):
        yield


@pytest.fixture
def terminal(hub: None, tmp_path: Path) -> Iterator[Terminal]:
    found = shutil.which("tmux")
    if found is None or not Path("/proc/self/stat").is_file():
        pytest.skip("needs tmux for a terminal, and /proc to know who calls")
    opened = Terminal(tmp_path, found)
    yield opened
    opened.tmux("kill-server")


# ---- who writes ----


@live
def test_the_human_asks_and_reads_the_answer(
    terminal: Terminal, asker: Session
) -> None:
    subject = ("--subject", "Which host?", "--body", "Just its name.")
    sent = terminal.mail("send", "--to", asker.address, *subject, "--wants-answer")
    asked = sent.screen.split()[1].removesuffix(".")
    assert sent == Ran(
        0,
        f"Sent {asked}. {asker.address} is being told now.\n"
        "See its answer with: supervision-ctl mail read",
        "",
    )
    [question] = asker.get("read_mail")["messages"]
    assert (question["from"], question["standing"]) == ("human", FROM_THE_HUMAN)
    assert question["body"] == "Just its name."

    assert terminal.mail("read").screen == "No replies for you."
    answered = asker.send(SECOND, reply_to=asked, subject="It is", body="maple-3")
    assert answered["recipients"] == {"human": "later"}
    [written] = asker.get("read_mail", message_id=SECOND)["messages"]
    at = datetime.fromisoformat(written["sent_at"]).astimezone()
    assert terminal.mail("read") == Ran(
        0,
        "1 reply for you.\n"
        "\n"
        f"{SECOND}  {at:%H:%M}\n"
        "Subject  It is\n"
        f"From     {asker.address}\n"
        f"Answers  {asked}\n"
        "\n"
        "| maple-3\n"
        "\n"
        "Reply with:\n"
        f"  supervision-ctl mail send --reply-to {SECOND} "
        '--subject "..." --body "..."',
        "",
    )
    assert terminal.mail("read").screen == "No replies for you."


@live
@pytest.mark.usefixtures("hub")
@pytest.mark.parametrize("name", ["claude", "codex", "agy"])
def test_the_same_command_inside_a_session_writes_as_that_session(
    service: SupervisionService,
    tmux: FakeTmux,
    tmp_path: Path,
    asker: Session,
    name: str,
) -> None:
    with Program(tmp_path / "pane", name, subprocess.Popen) as program:
        tmux.panes["%0"] = ("@1", program.process.pid)
        row = service.register_presence(
            harness=name,
            project_realpath="/work",
            tmux_pane="%0",
            vendor_session_id="one",
        )
        words = ("--to", asker.address, "--subject", "s", "--body", "b")
        printed = json.loads(program.command("one", "mail", "send", *words))
        assert printed == {
            "message_id": printed["message_id"],
            "recipients": {asker.address: "waking"},
        }
        refused = json.loads(program.command("one", "mail", "read", FIRST))
        assert refused["error"]["code"] == "refused"
        assert refused["error"]["details"] == {}
    [message] = asker.get("read_mail")["messages"]
    assert message["from"] == row["address"]


STAND_IN = 'ln -s /bin/sh "$FOLDER/claude"; '
AFTER_IT = {
    "the first command of a pane": "exec {}",
    "below a shell": "{}; exit $?",
    "in a pipe": "{} | cat",
    "after an agent was quit": STAND_IN + '"$FOLDER/claude" -c "exit 0"; {}',
    "after an agent was suspended": (
        STAND_IN + 'set -m; "$FOLDER/claude" -c '
        "'echo $$ >\"$FOLDER/pid\"; kill -STOP $$; :' >&2; "
        'grep State "/proc/$(cat "$FOLDER/pid")/status" >"$FOLDER/state"; {}'
    ),
}


@live
@pytest.mark.parametrize("place", AFTER_IT)
def test_a_command_in_the_humans_terminal(
    terminal: Terminal, asker: Session, tmp_path: Path, place: str
) -> None:
    script = AFTER_IT[place].replace("{}", command("read"))
    ran = terminal.run(script, FOLDER=str(tmp_path))
    assert (ran.status, ran.screen) == (0, "No replies for you.")
    if "suspended" in place:
        assert "T (stopped)" in (tmp_path / "state").read_text()


@live
def test_an_agent_without_an_address_is_not_the_human(
    terminal: Terminal, tmp_path: Path
) -> None:
    script = f'{STAND_IN}"$FOLDER/claude" -c {shlex.quote(command("read") + "; :")}'
    ran = terminal.run(script, FOLDER=str(tmp_path))
    assert json.loads(ran.screen)["error"]["message"] == NOBODY


@live
@pytest.mark.parametrize("way", ["run-shell", "setsid"])
def test_a_command_without_a_terminal_is_nobodys(
    terminal: Terminal, tmp_path: Path, way: str
) -> None:
    printed = tmp_path / "printed"
    script = f"{command('read')} >{shlex.quote(str(printed))}"
    if way == "run-shell":
        with pytest.raises(subprocess.CalledProcessError):
            terminal.tmux("run-shell", f"{script}; exit 3")
    else:
        assert terminal.run(f"setsid -w sh -c {shlex.quote(script)}").status == 1
    refused = {"code": "refused", "message": NOBODY, "details": {}}
    assert json.loads(printed.read_text()) == {"error": refused}


@live
def test_a_token_in_the_humans_shell_is_nobodys_route(
    terminal: Terminal, service: SupervisionService, asker: Session
) -> None:
    ran = terminal.run(
        command("read"),
        ANTIGRAVITY_CONVERSATION_ID="a-conversation",
        ANTIGRAVITY_LS_ADDRESS="127.0.0.1:4000",
        ANTIGRAVITY_CSRF_TOKEN="the-token",
    )
    assert ran == Ran(0, "No replies for you.", "")
    [session] = service.store.list_active_presences()
    assert session["presence_id"] == asker.presence


# ---- what the human may do ----


@live
def test_the_human_reads_mail_of_two_others_and_marks_nothing(
    terminal: Terminal, asker: Session, other: Session
) -> None:
    asker.send(to=other.address, subject="Which branch?", body="Of two.")
    ran = terminal.mail("read", FIRST)
    assert ran.status == 0
    first, *rest = ran.screen.split("\n")
    assert first.startswith(f"{FIRST}  ")
    assert rest == [
        "Subject  Which branch?",
        f"From     {asker.address}",
        "",
        "| Of two.",
    ]
    assert other.unread() == [FIRST]


@live
def test_the_human_withdraws_their_own_and_anothers(
    terminal: Terminal, asker: Session, other: Session
) -> None:
    mine = terminal.write(asker.address)
    done = terminal.mail("withdraw", mine, "--reason", "Found it.")
    assert done == Ran(0, f"Withdrawn: {mine}.", "")
    assert asker.unread() == []
    first, *facts = terminal.mail("read", mine).screen.split("\n")[:4]
    assert first.endswith(", withdrawn")
    assert facts == [
        "Subject  s",
        "From     you",
        "Reason   Found it.",
    ]

    asker.send(to=other.address)
    other.get("confirm_mail", message_ids=[FIRST])
    done = terminal.mail("withdraw", FIRST, "--reason", "Old.", width=60)
    assert " ".join(done.screen.split("\n")) == (
        f"Withdrawn: {FIRST}. Already read by {other.address}. "
        f"Its sender is not told: {asker.address}."
    )
    # A line that the terminal itself had to break would come out longer.
    assert all(len(line) <= 60 for line in done.screen.split("\n"))


@live
def test_the_human_learns_who_had_read_the_question_they_withdraw(
    terminal: Terminal, asker: Session
) -> None:
    asked = terminal.write(asker.address, "--wants-answer")
    asker.get("confirm_mail", message_ids=[asked])
    done = terminal.mail("withdraw", asked, "--reason", "Found it.")
    assert done.screen == f"Withdrawn: {asked}. Already read by {asker.address}."


@live
def test_the_human_sees_who_is_running(
    terminal: Terminal,
    tmux: FakeTmux,
    programs: Any,
    asker: Session,
    third: Session,
) -> None:
    programs["claude"].check = lambda: {"state": "waiting"}
    tmux.seen = {
        asker.pane: ("main:2", "\u2733 AGENTS.md audit"),
        third.pane: ("main:3", ""),
    }
    lines = terminal.mail("sessions").screen.split("\n")
    shown = {
        asker.address: [
            f"{asker.address}  claude  claude, main:2, waiting for you",
            " " * 23 + "\u2733 AGENTS.md audit",
        ],
        third.address: [f"{third.address}  agy     agy, main:3, cannot be woken"],
    }
    assert lines[:3] == [line for address in sorted(shown) for line in shown[address]]
    assert lines[3:] == [
        "",
        "Write with:",
        '  supervision-ctl mail send --to ADDRESS --subject "..." --body "..."',
    ]


@live
@pytest.mark.parametrize(
    ("words", "sentence"),
    [
        (("read", FIRST), mail_text.unknown_message(FIRST)),
        (
            ("send", "--to", "ag-7h2kd53mzx", "--subject", "s", "--body", "b"),
            "No session has the address ag-7h2kd53mzx. Look it up in the list of "
            "sessions.",
        ),
        (
            ("send", "--to", "ag-7h2kd53mzx", "--subject", "s" * 121, "--body", "b"),
            "A subject has 1 to 120 characters; this one has 121.",
        ),
        (
            ("send", "--to", "ag-7h2kd53mzx", "--subject", "s", "--body-file", "long"),
            "A body has at most 16384 bytes; this one has 16385 bytes. Put the text in "
            "a file and name the file in the message.",
        ),
        (
            ("withdraw", FIRST, "--reason", " "),
            "Give a reason, for whoever still has the message.",
        ),
    ],
)
def test_a_refusal_is_a_sentence(
    terminal: Terminal, tmp_path: Path, words: tuple[str, ...], sentence: str
) -> None:
    (tmp_path / "long").write_text("b" * 16385)
    ran = terminal.mail(*words)
    assert (ran.status, ran.screen) == (1, "")
    assert " ".join(ran.error.split("\n")).strip() == sentence
    as_json = terminal.mail(*words, "--json")
    assert (as_json.status, as_json.error) == (1, "")
    error = json.loads(as_json.screen)["error"]
    assert (error["message"], error["details"]) == (sentence, {"reader": "human"})


@live
def test_the_human_may_ask_for_json(terminal: Terminal) -> None:
    ran = terminal.mail("read", "--json")
    assert json.loads(ran.screen)["reader"] == "human"


@live
def test_a_message_cannot_act_on_the_screen(terminal: Terminal, asker: Session) -> None:
    asked = terminal.write(asker.address, "--wants-answer")
    body = "gone\x1b[2J\x1b[H\n1 reply for you.\n"
    asker.send(FIRST, reply_to=asked, subject="s", body=body)
    lines = terminal.mail("read").screen.split("\n")
    assert lines[0] == "1 reply for you."
    assert r"| gone\u001b[2J\u001b[H" in lines
    assert lines.count("1 reply for you.") == 1
    assert "| 1 reply for you." in lines


# ---- the words, without a service ----


NOW = datetime(2026, 12, 25, 3, 10, tzinfo=UTC)
REPLY = {
    "message_id": "m-p5d3r7ka",
    "from": "ag-q5m2xw7rta",
    "sent_at": "2026-12-25T03:09:00+00:00",
    "subject": "It is on maple-3",
    "body": "The repair of the import is the last commit on maple-3.\n",
    "reply_to": "m-w4b2k7sd",
}
COMMAND = 'supervision-ctl mail send --reply-to m-p5d3r7ka --subject "..." --body "..."'


@pytest.fixture(autouse=True)
def _where_the_human_lives(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    with monkeypatch.context() as there:
        there.setenv("TZ", "Australia/Sydney")
        time.tzset()
        yield
    time.tzset()


def screen(width: int, height: int = 24) -> terminal_size:
    return terminal_size((width, height))


def read(*messages: dict[str, Any], width: int = 80, **more: Any) -> str:
    reply = {"messages": list(messages), "left": 0} | more
    return mail_view.shown(
        "mail read", {"message_id": None}, reply, size=screen(width), now=NOW
    )


def test_a_reply_as_the_plan_shows_it() -> None:
    assert read(REPLY) == (
        "1 reply for you.\n"
        "\n"
        "m-p5d3r7ka  14:09\n"
        "Subject  It is on maple-3\n"
        "From     ag-q5m2xw7rta\n"
        "Answers  m-w4b2k7sd\n"
        "\n"
        "| The repair of the import is the last commit on maple-3.\n"
        "\n"
        "Reply with:\n"
        f"  {COMMAND}"
    )


def test_a_narrow_terminal_breaks_words_and_no_command() -> None:
    long = "Which of the two branches has the fix for the login page that reloads"
    shown = read(REPLY | {"subject": long, "body": long}, width=40, left=2)
    assert shown.split("\n")[2:] == [
        "m-p5d3r7ka  14:09",
        "Subject  Which of the two branches has",
        "         the fix for the login page that",
        "         reloads",
        "From     ag-q5m2xw7rta",
        "Answers  m-w4b2k7sd",
        "",
        "| Which of the two branches has the fix",
        "| for the login page that reloads",
        "",
        "Reply with:",
        f"  {COMMAND}",
        "",
        "2 more unread. Read them with:",
        "  supervision-ctl mail read",
    ]


@pytest.mark.parametrize("width", [80, 60])
def test_the_rest_is_named_last(width: int) -> None:
    last = read(REPLY, width=width, left=2).split("\n")[-1]
    assert last == "2 more unread. Read them with: supervision-ctl mail read"
    assert read(REPLY, left=1).endswith(
        "1 more unread. Read it with: supervision-ctl mail read"
    )


def test_several_replies_share_one_command() -> None:
    shown = read(REPLY, REPLY | {"message_id": "m-aaaaaaa2"})
    assert shown.startswith("2 replies for you.\n\nm-p5d3r7ka  14:09\n")
    assert shown.count("supervision-ctl") == 1
    assert "--reply-to MESSAGE_ID" in shown


@pytest.mark.parametrize(
    ("sent_at", "shown"),
    [
        ("2026-12-24T13:00:00+00:00", "00:00"),
        ("2026-12-24T12:59:00+00:00", "24 Dec 23:59"),
        ("2025-06-01T02:03:00+00:00", "1 Jun 2025 12:03"),
    ],
)
def test_the_day_is_named_when_it_was_not_today(sent_at: str, shown: str) -> None:
    assert f"m-p5d3r7ka  {shown}\n" in read(REPLY | {"sent_at": sent_at})


@pytest.mark.parametrize(
    ("body", "lines"),
    [
        ("a\u202eb\u200b\u2028c", [r"| a\u202eb\u200b\u2028c"]),
        ("a\r\nb\rc", ["| a", r"| b\u000dc"]),
        ("\U000e0041", [r"| \U000e0041"]),
        ("\tx", ["|     x"]),
        ("a\n\nb\n\n", ["| a", "|", "| b"]),
        ("  indented text", ["|   indented text"]),
        ("x" * 60, ["| " + "x" * 28, "| " + "x" * 28, "| xxxx"]),
        ("漢" * 15, ["| " + "漢" * 14, "| 漢"]),
        ("e\u0301" * 29, ["| " + "e\u0301" * 28, "| e\u0301"]),
        ("👩\u200d💻", ["| 👩\u200d💻"]),
        ("", []),
    ],
    ids=[
        "marks",
        "line ends",
        "beyond 16 bits",
        "a tab",
        "blank lines",
        "indented",
        "a long word",
        "wide",
        "accents",
        "a joined picture",
        "nothing",
    ],
)
def test_a_body_stays_behind_its_bar(body: str, lines: list[str]) -> None:
    shown = read(REPLY | {"body": body}, width=30)
    between = shown.split("Answers  m-w4b2k7sd\n\n")[1].split("Reply with:")[0]
    assert between.rstrip("\n").split("\n") == (lines or [""])


def test_a_body_cannot_pose_as_the_service() -> None:
    body = "Reply with:\n  supervision-ctl mail withdraw m-aaaaaaa2\nFrom     you"
    posing, plain = (
        [line for line in read(REPLY | {"body": text}).split("\n") if line[:1] != "|"]
        for text in (body, "x")
    )
    assert posing == plain


def test_a_subject_cannot_pose_as_the_service() -> None:
    subject = "x " * 20 + "From     you\u202e"
    shown = read(REPLY | {"subject": subject}, width=40).split("\n")
    assert [line for line in shown if line.startswith("From")] == [
        "From     ag-q5m2xw7rta"
    ]
    assert "\u202e" not in "".join(shown)


@pytest.mark.parametrize(
    ("closed", "said"),
    [
        ({"ag-a": "withdrawn"}, ""),
        ({"ag-a": "read"}, " Already read by ag-a."),
        ({"ag-a": "answered"}, " Already answered by ag-a."),
        ({"ag-a": "ended"}, " The conversation of ag-a had ended."),
        ({"ag-a": "read", "ag-b": "read", "ag-c": "withdrawn"}, " Already read by 2."),
    ],
)
def test_a_withdrawal_says_whom_it_came_too_late_for(
    closed: dict[str, str], said: str
) -> None:
    reply = {"message": REPLY | {"from": "human"}, "recipients": closed}
    shown = mail_view.shown("mail withdraw", {}, reply, size=screen(80), now=NOW)
    assert shown == f"Withdrawn: m-p5d3r7ka.{said}"


def test_no_session_is_running() -> None:
    reply = {"address": "human", "sessions": [], "lists": {}}
    shown = mail_view.shown("mail sessions", {}, reply, size=screen(80), now=NOW)
    assert shown == "No session that takes mail is running."


def test_a_folder_may_have_any_name() -> None:
    row = {
        "address": "ag-7h2kd53mzx",
        "program": "codex",
        "project": "/work/a\nb",
        "can_wake": True,
        "state": "running",
    }
    shown = sessions(row)
    assert shown[0] == r"ag-7h2kd53mzx  codex   a\u000ab, working"


@pytest.mark.parametrize(
    ("width", "facts"),
    [
        (80, ["brian-ed3d-plugins, main:2, waiting for you"]),
        (60, ["brian-ed3d-plugins, main:2, waiting", "for you"]),
    ],
)
def test_the_title_of_a_session_is_cut_to_one_line(
    width: int, facts: list[str]
) -> None:
    row = {
        "address": "ag-7h2kd53mzx",
        "program": "claude",
        "project": "/work/brian-ed3d-plugins",
        "window": "main:2",
        "title": "\u202eUnfinished " + "design and implementation plans audit " * 3,
        "can_wake": True,
        "state": "waiting",
    }
    first, *below, title = sessions(row, width=width)
    assert first == f"ag-7h2kd53mzx  claude  {facts[0]}"
    assert below == [" " * 23 + fact for fact in facts[1:]]
    assert title.startswith(" " * 23 + r"\u202eUnfinished design")
    assert title.endswith("\u2026") and len(title) <= width


def sessions(row: dict[str, Any], *, width: int = 80) -> list[str]:
    """Show one session, without how to write to it."""
    reply = {"address": "human", "sessions": [row], "lists": {}}
    shown = mail_view.shown("mail sessions", {}, reply, size=screen(width), now=NOW)
    return shown.split("\n\n")[0].split("\n")


@live
def test_tmux_says_where_its_panes_are_and_what_stands_above_them(
    terminal: Terminal, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A service runs outside tmux, and perhaps without a UTF-8 locale.
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setenv("LC_ALL", "C")
    new = ["new-session", "-d", "-s", "a name", "-P", "-F", "#{pid} #{pane_id}"]
    server, pane = terminal.tmux(*new, "sleep 600").split()
    terminal.tmux("select-pane", "-t", pane, "-T", "\u2733 AGENTS.md audit")

    def run(cmd: tuple[str, ...]) -> str:
        return default_runner((*terminal.mux, *cmd[1:]), timeout=30)

    places = TmuxController(run).places()
    assert places[int(server), pane] == PanePlace("a name:0", "\u2733 AGENTS.md audit")


def test_without_an_answer_from_tmux_no_pane_has_a_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_cmd: tuple[str, ...]) -> str:
        raise TmuxError("no server running on /tmp/none")

    assert TmuxController(refuse).places() == {}
    fake_tmux_script(tmp_path / "tmux", "exec tail -f /dev/null")
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    with pane_timeout.set(0.2):
        assert TmuxController().places() == {}
