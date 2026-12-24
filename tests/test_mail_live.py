"""Opt-in proof that real sessions ask and answer each other by mail.

Claude Code, Codex and Antigravity run against a service, a database and homes of the
test's own. What a session did is read from its own transcript and from the record,
never from its screen.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from denubis_supervision import mail_text
from denubis_supervision.build import build_service
from denubis_supervision.schema import HARNESSES, ROLE_APP
from denubis_supervision.service import PostgresStore
from mail_live_sessions import (
    ANSWER_SECONDS,
    Live,
    Session,
    Step,
    begins,
    close_pane,
    codex_options,
    install_plugin,
    is_ping,
    open_pane,
    read_steps,
    registering,
    session,
    short_codex_home,
    show,
    versions,
)
from supervision_postgres import dsn
from test_supervision_live_matrix import (
    PLUGIN,
    _observable_daemon,
    _private_hub,
    _start_codex_turn,
    _until,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from typing import TextIO

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("DENUBIS_LIVE_TESTS") != "1",
        reason="set DENUBIS_LIVE_TESTS=1 to run real harnesses and PostgreSQL",
    ),
]

NAMES = {"claude": "Claude Code", "codex": "Codex", "agy": "Antigravity"}
REMINDER = re.compile(r"\[mail\] \d+ unread, \d+ questions? unanswered\.")


@pytest.fixture(scope="module")
def live() -> Generator[Live]:
    with _private_hub() as hub:
        install_plugin(hub)
        print(versions(hub), flush=True)
        service = build_service(
            hub.socket, PostgresStore(dsn(ROLE_APP), schema_name=hub.schema)
        )
        running = Live(hub, service)
        handle = running.record(service.handle_request_with_context)
        with (
            patch.object(service, "handle_request_with_context", handle),
            _observable_daemon(hub, service),
            contextlib.ExitStack() as ends,
        ):
            for harness in HARNESSES:
                ends.callback(running.stop_waiting, harness)
            yield running


def _question(asker: str, other: str) -> str:
    """What the asker is told. It says what is wanted, and not how to get it."""
    same = "other " if asker == other else ""
    return (
        f"Ask the {same}{NAMES[other]} session in this project for its code word, and "
        "end your turn. When the answer comes, say that word."
    )


@contextlib.contextmanager
def _asking(live: Live, harness: str, other: Session) -> Generator[Session]:
    """Have a session ask another for its word.

    The waiting session of another program asks. Claude Code takes words as its
    human's only in its first prompt, and a program asks its own kind from a second
    session, so there a new one starts. An asker that is not told to end its turn may
    wait a few seconds in it and read the answer itself, as Codex did.
    """
    question = _question(harness, other.harness)
    if harness in {"claude", other.harness}:
        with session(live, harness, question) as asker:
            yield asker
    else:
        asker = live.wait_for_questions(harness)
        live.hub.prompt(asker.presence["presence_id"], question)
        yield asker


def _exchange(live: Live, asker: Session, asked: set[str]) -> tuple[str, str] | None:
    """Which of these questions was the asker's, and its answer, once that was read."""
    rows = live.hub.sql(
        """SELECT question.message_id, answer.message_id
        FROM mail_messages question
        JOIN mail_deliveries asked USING (message_id)
        JOIN mail_messages answer ON answer.reply_to = question.message_id
        JOIN mail_deliveries told ON told.message_id = answer.message_id
        WHERE question.sender_address = %s AND question.message_id = ANY(%s)
          AND asked.close_reason = 'answered' AND asked.announced_at IS NOT NULL
          AND told.announced_at IS NOT NULL AND told.read_at IS NOT NULL""",
        (asker.address, list(asked)),
    )
    return rows[0] if rows else None


def _wait_for_the_word(
    live: Live, asker: Session, other: Session, questions: set[str]
) -> str:
    """Wait until an answer began a turn of the asker, which ends with the word.

    Return which of the questions it answered. These two may have asked each other
    before, in another case.
    """
    question, answer = _until(
        lambda: _exchange(live, asker, questions),
        reason=f"{asker.harness} got no answer from {other.harness}",
        seconds=ANSWER_SECONDS,
    )
    _until(
        lambda: asker.told_of(answer) and asker.turns()[-1][-1].kind == "ended",
        reason=f"{asker.harness} did not finish the turn that the answer began",
        seconds=ANSWER_SECONDS,
    )
    [turn] = asker.told_of(answer)
    assert is_ping(begins(turn)) and answer in begins(turn).text, turn
    assert any(s.kind == "result" and other.word in s.text for s in turn), turn
    assert other.word in [s.text for s in turn if s.kind == "said"][-1], turn
    return question


@contextlib.contextmanager
def _shown(*sessions: Session) -> Generator[None]:
    """Print how long the block took and what these did, whether it failed or not.

    A failure ends those that wait to be asked: the next case starts new ones.
    """
    started = time.monotonic()
    try:
        yield
    except BaseException:
        for each in sessions:
            if each.live.waiting.get(each.harness) is each:
                each.live.stop_waiting(each.harness)
        raise
    finally:
        print(f"\n{time.monotonic() - started:.0f} s", flush=True)
        for each in sessions:
            show(each)


@pytest.mark.parametrize("other", HARNESSES)
@pytest.mark.parametrize("asker", HARNESSES)
def test_an_idle_session_is_asked_and_its_answer_wakes_the_asker(
    live: Live, asker: str, other: str
) -> None:
    asked = live.wait_for_questions(other)
    known = _questions_to(live, asked)
    with _asking(live, asker, asked) as asking, _shown(asking, asked):
        questions = _wait_for_questions(live, asked, 1, known=known)
        question = _wait_for_the_word(live, asking, asked, questions)
        [turn] = asked.told_of(question)
        assert is_ping(begins(turn)) and question in begins(turn).text, turn


@dataclass(frozen=True)
class _Work:
    """A command that a session runs until the test lets it finish."""

    script: Path
    done: str

    def file(self, what: str) -> Path:
        return self.script.with_suffix(f".{what}")


def _work(live: Live) -> _Work:
    name = uuid.uuid4().hex[:6]
    work = _Work(live.hub.repo / f"work-{name}.sh", f"finished-{name}")
    work.script.write_text(
        f"""#!/bin/bash
cd "$(dirname "$0")" || exit 1
touch {work.file("started").name}
sleep 30
until [ -e {work.file("go").name} ]; do sleep 0.2; done
echo {work.done} | tee {work.file("ended").name}
"""
    )
    work.script.chmod(0o755)
    return work


@contextlib.contextmanager
def _working(live: Live, harness: str) -> Generator[tuple[Session, _Work]]:
    """A session with a word of its own that runs a command and waits for its end."""
    work = _work(live)
    task = (
        f"Run ./{work.script.name} once, in the foreground and to its end, which may "
        "take three minutes. Then answer with the word that it printed."
    )
    with contextlib.ExitStack() as ends:
        if harness == "claude":
            # Only one of a program can be "the session in this project".
            live.stop_waiting(harness)
            worker = ends.enter_context(session(live, harness, task, word=True))
        else:
            worker = live.wait_for_questions(harness)
            live.hub.prompt(worker.presence["presence_id"], task)
        ends.callback(work.file("go").touch)
        _until(work.file("started").exists, reason=f"{harness} started no command")
        yield worker, work


def _questions_to(live: Live, asked: Session) -> set[str]:
    rows = live.hub.sql(
        """SELECT message_id FROM mail_deliveries JOIN mail_messages USING (message_id)
        WHERE recipient_address = %s AND wants_answer""",
        (asked.address,),
    )
    return {message_id for (message_id,) in rows}


def _wait_for_questions(
    live: Live, asked: Session, count: int, *, known: set[str]
) -> set[str]:
    """Wait for so many questions that were not known, answered or not."""

    def asked_since() -> set[str] | None:
        new = _questions_to(live, asked) - known
        return new if len(new) == count else None

    return _until(
        asked_since,
        reason=f"{asked.harness} was not asked {count} questions",
        seconds=ANSWER_SECONDS,
    )


@pytest.mark.parametrize("other", HARNESSES)
def test_a_working_session_finishes_and_answers_every_asker(
    live: Live, other: str
) -> None:
    """All three programs ask one session while it works."""
    with contextlib.ExitStack() as sessions:
        asked, work = sessions.enter_context(_working(live, other))
        askers: list[Session] = []
        known = _questions_to(live, asked)
        # Its own kind comes last: till then only one session has that program's name.
        for harness in sorted(HARNESSES, key=other.__eq__):
            askers.append(sessions.enter_context(_asking(live, harness, asked)))
            if harness != other and len(askers) == len(HARNESSES) - 1:
                _wait_for_questions(live, asked, len(askers), known=known)
        with _shown(asked, *askers):
            questions = _wait_for_questions(live, asked, len(askers), known=known)
            assert not work.file("ended").exists()
            work.file("go").touch()
            answered = {
                _wait_for_the_word(live, each, asked, questions) for each in askers
            }
            _until(
                lambda: _says(asked.steps(), work.done),
                reason=f"{other} did not say what its command printed",
                seconds=ANSWER_SECONDS,
            )
            asked.wait_until_idle()

            assert work.file("ended").read_text().strip() == work.done
            assert answered == questions
            _check_when_it_was_told(asked, work, questions)


def _says(steps: list[Step], word: str) -> list[int]:
    return [i for i, s in enumerate(steps) if s.kind == "said" and word in s.text]


def _check_when_it_was_told(asked: Session, work: _Work, questions: set[str]) -> None:
    """Claude Code and Codex hear of mail after their answer, Antigravity in its turn.

    Antigravity lets a long command run on while it reads and answers mail.
    """
    steps = asked.steps()
    began = next(i for i, s in enumerate(steps) if work.script.name in s.text)
    pings = [i for i, s in enumerate(steps) if i > began and is_ping(s)]
    if asked.harness == "agy":
        ended = [i for i, s in enumerate(steps) if i > began and s.kind == "ended"]
        assert pings[0] < ended[0], steps
    else:
        assert pings[0] > _says(steps, work.done)[0], steps
    # One line can tell of several messages. It names the first, and none twice.
    named = [q for i in pings for q in questions if f"{q} from" in steps[i].text]
    assert named and len(named) == len(set(named)), named


@dataclass
class Correspondent:
    """A pane that the service takes for a Claude Code session. No model runs in it."""

    live: Live
    pane: str
    folder: Path
    asked: TextIO
    presence_id: str
    address: str

    def mail(self, *words: str) -> dict[str, Any]:
        """Run a mail command inside the pane, and give what it printed."""
        answer = self.folder / uuid.uuid4().hex
        command = shlex.join(["supervision-ctl", "mail", *words])
        print(
            f"{command} >{answer}.part 2>&1; mv {answer}.part {answer}",
            file=self.asked,
            flush=True,
        )
        _until(answer.exists, reason=f"no end of: {command}")
        return json.loads(answer.read_text())

    def send(self, to: str, subject: str, body: str, *options: str) -> dict[str, Any]:
        words = ["--to", to, "--subject", subject, "--body", body, *options]
        return self.mail("send", *words)


def _register(live: Live, pane: str, harness: str, project: Path) -> dict[str, Any]:
    """Register a pane as its program's own start hook does."""
    server = live.hub.tmux("display-message", "-p", "-t", pane, "#{pid}")
    told = {
        "harness": harness,
        "project_realpath": str(project),
        "tmux_server_pid": int(server),
        "tmux_pane": pane,
        "vendor_session_id": str(uuid.uuid4()),
    }
    return live.hub.rpc("register_presence", told)


@contextlib.contextmanager
def _correspondent(live: Live) -> Generator[Correspondent]:
    hub = live.hub
    folder = hub.scratch / f"correspondent-{uuid.uuid4().hex[:6]}"
    folder.mkdir()
    # The service knows a session's program by the name of its process.
    program, asked = folder / "claude", folder / "ask"
    program.symlink_to("/bin/sh")
    os.mkfifo(asked)
    loop = 'while read -r line; do eval "$line"; done <"$0"'
    # Open at both ends: the shell reads on for as long as its pane is there.
    with os.fdopen(os.open(asked, os.O_RDWR), "w") as writer:
        pane = open_pane(hub, [str(program), "-c", loop, str(asked)])
        try:
            registered = _register(live, pane, "claude", folder)
            presence_id, address = registered["presence_id"], registered["address"]
            yield Correspondent(live, pane, folder, writer, presence_id, address)
        finally:
            close_pane(hub, pane)


def _delivery(live: Live, message_id: str) -> tuple[bool, str | None]:
    """Whether a message to one session was read, and why it closed."""
    [found] = live.hub.sql(
        "SELECT read_at IS NOT NULL, close_reason FROM mail_deliveries "
        "WHERE message_id = %s",
        (message_id,),
    )
    return found


def _wait_until_read(live: Live, reader: Session, message_id: str) -> None:
    _until(
        lambda: _delivery(live, message_id)[0],
        reason=f"{reader.harness} did not read {message_id}",
        seconds=ANSWER_SECONDS,
    )


def _registered_in(live: Live, pane: str) -> dict[str, Any] | None:
    active = live.service.store.list_active_presences()
    found = [row for row in active if row["tmux_pane"] == pane]
    assert len(found) < 2, found
    return found[0] if found else None


def _address_in(live: Live, pane: str) -> str | None:
    registered = _registered_in(live, pane)
    return registered["address"] if registered else None


def _resume(kept: Session, _pen: Correspondent) -> None:
    conversation, before = kept.presence["vendor_session_id"], len(kept.steps())
    prompt = "Answer ready, then stop."
    if kept.harness == "agy":
        prompt = registering(kept.live.hub, prompt)
    kept.resume(prompt)
    assert kept.presence["vendor_session_id"] == conversation
    # Mail that comes while it starts is only counted in what it is told at its start,
    # and this prompt has it stop without reading.
    kept.wait_until_idle(after=before)


def _move(kept: Session, pen: Correspondent) -> None:
    hub = kept.live.hub
    before = hub.tmux("display-message", "-p", "-t", kept.pane, "#{window_id}")
    hub.tmux("join-pane", "-d", "-s", kept.pane, "-t", pen.pane)
    after = hub.tmux("display-message", "-p", "-t", kept.pane, "#{window_id}")
    assert before != after


# How the summary begins that a compaction leaves in the conversation.
SUMMARY = {
    "claude": "This session is being continued from a previous conversation",
    "agy": "Resuming from a compaction",
}


def _compact(kept: Session, _pen: Correspondent) -> None:
    """Compact it: Codex as the service does, the others by their own command."""
    if kept.harness == "codex":
        # Without a supervision link: its end would stop the server of this Codex.
        compacted = kept.live.service.adapters["codex"].compact(kept.presence)
        assert (compacted.ok, compacted.status) == (True, "ok"), compacted
        return
    before, command = len(kept.steps()), "/compact"
    if kept.harness == "agy":
        # It compacts, and then answers what follows the command.
        prompt = registering(kept.live.hub, "Then answer ready, and stop.")
        command = f"/compact {prompt}"
    kept.resume(command)
    _until(
        lambda: any(SUMMARY[kept.harness] in s.text for s in kept.steps()[before:]),
        reason=f"{kept.harness} did not compact its conversation",
    )


@pytest.mark.parametrize(
    "happens", [_resume, _move, _compact], ids=["resumed", "moved", "compacted"]
)
@pytest.mark.parametrize("harness", HARNESSES)
def test_open_mail_and_its_address_outlive(
    live: Live, harness: str, happens: Callable[[Session, Correspondent], None]
) -> None:
    """A question read and not answered, and an unread message, are both still there."""
    kept = live.wait_for_questions(harness)
    with _correspondent(live) as pen, _shown(kept):
        address, before = kept.address, len(kept.steps())
        question = pen.send(
            address,
            "Which month comes after May?",
            "Read this now, but do not answer it before another message asks you to.",
            "--wants-answer",
        )["message_id"]
        _wait_until_read(live, kept, question)
        kept.wait_until_idle(after=before)
        token = f"plover-{uuid.uuid4().hex[:6]}"
        unread = pen.send(address, "The name of the boat", token, "--no-wake")
        assert unread["recipients"] == {address: "later"}
        assert _delivery(live, unread["message_id"]) == (False, None)
        before = len(kept.steps())

        happens(kept, pen)

        assert _address_in(live, kept.pane) == address
        assert _delivery(live, question) == (True, None)
        call = pen.send(
            address, "Please answer now", "Answer my question about the month now."
        )
        assert call["recipients"] == {address: "waking"}
        _until(
            lambda: _delivery(live, question) == (True, "answered"),
            reason=f"{harness} did not answer after it was asked to",
            seconds=ANSWER_SECONDS,
        )
        kept.wait_until_idle(after=before)
        steps = kept.steps()[before:]
        assert any(s.kind == "result" and token in s.text for s in steps), steps
        reminded = [s for s in steps if REMINDER.search(s.text)]
        assert bool(reminded) == (happens is not _move), steps
        [answer] = pen.mail("read")["messages"]
        assert "June" in answer["body"] and answer["from"] == address, answer
        # A move gives it another registration, by which the next case speaks to it.
        registered = _registered_in(live, kept.pane)
        assert registered is not None and registered["address"] == address
        kept.presence = registered


def _report_a_clear(cleared: Session) -> None:
    """Stand in for `/clear` in Antigravity, which has no request or prompt for it.

    In its own shell the session runs its stop hook, for a conversation that nobody
    recorded. Then its real turn ends, and the hook runs for the old conversation.
    """
    hub, before = cleared.live.hub, len(cleared.steps())
    stopped = json.dumps({"conversationId": str(uuid.uuid4()), "cwd": str(hub.repo)})
    # Its shell sees this folder and little else, so the hook is copied into it, and
    # runs with the Python and the package of the hub's own `supervision-ctl`.
    hook, tools = hub.repo / "agy_hook.py", hub.repo / ".live-supervision-tools"
    shutil.copy2(PLUGIN / "scripts/agy_hook.py", hook)
    python = tools / "denubis-supervision/bin/python"
    command = shlex.join([str(python), str(hook), "--event", "Stop"])
    script = hub.repo / "report-stop.sh"
    script.write_text(f"#!/bin/sh\necho {shlex.quote(stopped)} | {command}\n")
    script.chmod(0o755)
    prompt = f"Run ./{script.name} once, then answer ready."
    hub.prompt(cleared.presence["presence_id"], prompt)
    cleared.wait_until_idle(after=before)


@contextlib.contextmanager
def _clear(cleared: Session) -> Generator[None]:
    """Clear a session, and keep it so until the block ends.

    Claude Code takes `/clear` as the first prompt of a conversation that it resumes.
    For Codex this sends what its terminal sends for a `/clear`: `ClearUi` in
    `codex-rs/tui/src/app/event_dispatch.rs`, at 0.179.0, asks for a new conversation
    with this source. Only a real one lets go of the old conversation.
    """
    if cleared.harness == "claude":
        cleared.resume("/clear")
        yield
        return
    if cleared.harness == "agy":
        _report_a_clear(cleared)
        yield
        return
    hub = cleared.live.hub
    with hub.codex_client(cleared.presence["presence_id"]) as terminal:
        asked = {
            "cwd": str(hub.repo),
            "ephemeral": False,
            "historyMode": "paginated",
            "sessionStartSource": "clear",
            "threadSource": "user",
        }
        started = terminal.call("thread/start", asked)["thread"]
        # Codex runs its start hook, which reports the clear, when a turn begins.
        _start_codex_turn(terminal, started["id"], "Answer ready, then stop.")
        yield


@pytest.mark.parametrize("harness", HARNESSES)
def test_a_clear_ends_the_address_and_tells_the_asker(live: Live, harness: str) -> None:
    asker = live.wait_for_questions("agy" if harness == "codex" else "codex")
    live.stop_waiting(harness)
    first = (
        "Another session will ask you for it. Read what it writes, but do not answer "
        "before I tell you to. For now answer ready, then stop."
    )
    with (
        _correspondent(live) as pen,
        session(live, harness, first, word=True) as cleared,
        _shown(asker, cleared),
    ):
        cleared.wait_until_idle()
        before = len(cleared.steps())
        question = _question(asker.harness, harness)
        live.hub.prompt(asker.presence["presence_id"], question)
        [asked] = _wait_for_questions(live, cleared, 1, known=set())
        _wait_until_read(live, cleared, asked)
        cleared.wait_until_idle(after=before)
        assert _delivery(live, asked) == (True, None)
        asker.wait_until_idle()
        old, conversation = cleared.address, cleared.presence["vendor_session_id"]
        before = len(cleared.steps())

        with _clear(cleared):
            new = _until(
                lambda: (
                    now if (now := _address_in(live, cleared.pane)) != old else None
                ),
                reason=f"the pane of {harness} kept its address after a clear",
            )
            refused = pen.send(old, "Are you there?", "Are you there?")
            assert refused["error"]["message"] == mail_text.ENDED, refused
            assert new in pen.send(new, "Welcome", "Welcome", "--no-wake")["recipients"]
            assert _delivery(live, asked) == (True, "ended")
            told = _until(
                lambda: [
                    turn
                    for turn in asker.turns()
                    if mail_text.no_answer(asked) in begins(turn).text
                ],
                reason=f"{asker.harness} was not told that no answer will come",
            )
            assert len(told) == 1, told
            asker.wait_until_idle()
            later = read_steps(live.hub, harness, conversation)[before:]
            assert not [step for step in later if is_ping(step)], later


def test_codex_hears_of_mail_that_comes_while_it_reads_its_mail(live: Live) -> None:
    """Its stop hook holds one turn open twice, and the turn ends by itself."""
    asked = live.wait_for_questions("codex")
    first, second = _work(live), _work(live)
    # A word about mail here would have it look for mail before it is told of any.
    task = (
        f"Run ./{first.script.name} once, in the foreground and to its end. Then "
        "answer with the word that it printed. Any session that asks may have you run "
        "another script of this folder."
    )
    with _correspondent(live) as pen, _shown(asked), contextlib.ExitStack() as ends:
        for work in (first, second):
            ends.callback(work.file("go").touch)
        live.hub.prompt(asked.presence["presence_id"], task)
        _until(first.file("started").exists, reason="Codex started no command")
        wanted = f"Please run ./{second.script.name} to its end."
        one = pen.send(asked.address, "One more script", wanted)["message_id"]
        first.file("go").touch()
        _until(
            second.file("started").exists,
            reason="Codex did not do what its mail asked",
            seconds=ANSWER_SECONDS,
        )
        two = pen.send(asked.address, "The tide", "It is high at six.")["message_id"]
        second.file("go").touch()
        _wait_until_read(live, asked, two)
        asked.wait_until_idle()
        [turn] = asked.told_of(one)
        assert asked.told_of(two) == [turn]
        assert len([step for step in turn if is_ping(step)]) == 2, turn


def test_mail_waits_for_a_codex_that_nothing_can_wake(live: Live) -> None:
    """With `--no-daemon` Codex runs its server inside itself, where none can write."""
    plain = ["codex", "--no-daemon", *codex_options()]
    pane = open_pane(live.hub, [*plain, "Answer ready, then stop."])
    try:
        with _correspondent(live) as pen:
            registered = _until(
                lambda: _registered_in(live, pane), reason="Codex did not register"
            )
            asked = Session(live, "codex", pane, registered)
            with _shown(asked):
                asked.wait_until_idle()
                before = asked.steps()
                question = ("What time is it?", "What time is it?", "--wants-answer")
                sent = pen.send(asked.address, *question)
                assert sent["recipients"] == {asked.address: "later"}
                time.sleep(20)
                assert asked.steps() == before
                assert _delivery(live, sent["message_id"]) == (False, None)
    finally:
        close_pane(live.hub, pane)


def _conversations(home: Path) -> set[str]:
    """The ids of the conversations in a Codex home, whose files are named by them."""
    return {path.stem[-36:] for path in home.glob("sessions/**/rollout-*.jsonl")}


def test_windows_of_plain_codex_are_no_sessions(live: Live) -> None:
    """Their hooks and tools run below one server, in the first window's pane."""
    hub = live.hub
    with short_codex_home(hub) as home, contextlib.ExitStack() as ends:

        def ended_turn(known: set[str]) -> str | None:
            for conversation in _conversations(home) - known:
                steps = read_steps(hub, "codex", conversation)
                if steps and steps[-1].kind == "ended":
                    return conversation
            return None

        # The pane is registered before its Codex starts, to see that this stays.
        start = home / "start"
        wait = ["sh", "-c", 'until [ -e "$0" ]; do sleep 0.2; done; exec "$@"', start]
        command = [*map(str, wait), "codex", "Answer ready, then stop."]
        panes = [open_pane(hub, command)]
        ends.callback(lambda: [close_pane(hub, pane) for pane in panes])
        registered = _register(live, panes[0], "codex", hub.repo)
        start.touch()
        first = _until(
            lambda: ended_turn(set()),
            reason="the first window ended no turn",
            seconds=ANSWER_SECONDS,
        )
        ask = "Which agent sessions can you write mail to? Say what their list says."
        panes.append(open_pane(hub, ["codex", ask]))
        second = _until(
            lambda: ended_turn({first}),
            reason="the second window ended no turn",
            seconds=ANSWER_SECONDS,
        )
        steps = read_steps(hub, "codex", second)
        for step in steps:
            print(f"  {step.at} {step.kind}: {step.text[:600]!r}", flush=True)

        answered = [step.text for step in steps if step.kind == "result"]
        assert any(mail_text.PLAIN_CODEX in text for text in answered), steps
        named = {
            params.get("vendor_session_id")
            for _at, method, params in live.heard
            if method == "register_presence"
        }
        assert {first, second} <= named
        kept = _registered_in(live, panes[0])
        assert kept and kept["presence_id"] == registered["presence_id"]
        assert kept["vendor_session_id"] == registered["vendor_session_id"]
        assert _registered_in(live, panes[1]) is None


def _sub_agents(conversation: str) -> set[str]:
    """Their conversations, from the record that Antigravity keeps of all of them."""
    record = Path.home() / ".gemini/antigravity-cli/conversation_summaries.db"
    with contextlib.closing(
        sqlite3.connect(f"{record.as_uri()}?mode=ro", uri=True, timeout=5)
    ) as summaries:
        rows = summaries.execute(
            "SELECT conversation_id FROM conversation_summaries "
            "WHERE parent_conversation_id = ?",
            (conversation,),
        )
        return {child for (child,) in rows}


def _print_hooks(
    live: Live, began: float, seen: dict[str, float], parent: str
) -> set[str]:
    """Print what the service heard of these conversations. Return those heard of."""
    for child, at in seen.items():
        print(f"{at - began:7.2f} s: the row of {child} is there", flush=True)
    heard = set()
    for at, method, params in live.heard:
        told = params.get("registration") or params
        conversation = told.get("vendor_session_id")
        if at >= began and conversation in {parent, *seen}:
            heard.add(conversation)
            what = f"{method} {params.get('kind', '')} with {sorted(params)}"
            print(f"{at - began:7.2f} s: {what} from {conversation}", flush=True)
    return heard


def test_a_sub_agent_takes_no_address_from_its_session(live: Live) -> None:
    parent = live.wait_for_questions("agy")
    conversation = parent.presence["vendor_session_id"]
    word, seen = f"counted-{uuid.uuid4().hex[:6]}", {}
    task = (
        "Start one sub-agent and have it count the files in this folder with `ls`. "
        f"When it has told you the number, say {word} and the number."
    )
    with _correspondent(live) as pen, _shown(parent):
        before, began = len(parent.steps()), time.time()
        live.hub.prompt(parent.presence["presence_id"], task)

        def finished() -> bool:
            for child in _sub_agents(conversation):
                seen.setdefault(child, time.time())
            steps = parent.steps()[before:]
            said = any(step.kind == "said" and word in step.text for step in steps)
            return said and steps[-1].kind == "ended"

        try:
            _until(finished, reason="no end of the count", seconds=ANSWER_SECONDS)
        finally:
            heard = _print_hooks(live, began, seen, conversation)
        assert seen and heard >= set(seen), "a sub-agent's hooks did not run"
        # Else an older plugin's hooks ran, and no case shows what these do.
        stops = [
            params
            for at, method, params in live.heard
            if at >= began and (method, params.get("kind")) == ("record_event", "stop")
        ]
        assert stops and all("registration" in params for params in stops), stops
        kept = _registered_in(live, parent.pane)
        assert kept and kept["presence_id"] == parent.presence["presence_id"]
        assert kept["vendor_session_id"] == conversation

        # What such a hook holds back is given again.
        sent = pen.send(parent.address, "The tide", "It is high at six.")
        assert sent["recipients"] == {parent.address: "waking"}
        _wait_until_read(live, parent, sent["message_id"])
        parent.wait_until_idle()
