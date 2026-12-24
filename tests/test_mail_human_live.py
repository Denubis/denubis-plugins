"""Opt-in proof that the human and groups can write to real sessions.

The human is a shell in a pane of the hub's private tmux server. What a command shows
them there is printed. What a session did is read from its own transcript.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import shutil
import time
import tomllib
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from denubis_supervision import mail_text
from denubis_supervision.schema import HARNESSES
from mail_live_sessions import (
    ANSWER_SECONDS,
    Live,
    Session,
    Step,
    address_in,
    begins,
    correspondent,
    human,
    is_ping,
    live,
    new_work,
    registering,
    shown,
)
from test_supervision_live_matrix import _until

if TYPE_CHECKING:
    from test_supervision_live_matrix import LiveHub

__all__ = ["live"]
pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("DENUBIS_LIVE_TESTS") != "1",
        reason="set DENUBIS_LIVE_TESTS=1 to run real harnesses and PostgreSQL",
    ),
]

NOTHING = "Answer ready, then stop."
WHEN_IT_STOPS = "Each is told when it next stops or starts."


@pytest.fixture(scope="module", autouse=True)
def _apart(live: Live) -> None:
    """Antigravity in a repository, Codex in its worktree, Claude Code outside it."""
    hub = live.hub
    linked, outside = hub.runtime / "linked", hub.runtime / "outside"
    hub.run(["git", "worktree", "add", "-q", "--orphan", str(linked)], cwd=hub.repo)
    outside.mkdir()
    _trust(hub, linked, outside)
    _let_codex_reach_the_service(hub)
    live.folders.update(codex=linked, claude=outside)


def _trust(hub: LiveHub, *folders: Path) -> None:
    """Answer beforehand what Claude Code and Codex ask in a folder new to them."""
    trusted = {"hasTrustDialogAccepted": True, "hasCompletedProjectOnboarding": True}
    home = Path(hub.env["CLAUDE_CONFIG_DIR"])
    for path in (home / ".claude.json", home.parent / ".claude.json"):
        config = json.loads(path.read_text())
        config["projects"] |= {str(folder): trusted for folder in folders}
        path.write_text(json.dumps(config))
    with (Path(hub.env["CODEX_HOME"]) / "config.toml").open("a") as config:
        for folder in folders:
            print(f"[projects.{json.dumps(str(folder))}]", file=config)
            print('trust_level = "trusted"', file=config)


def _let_codex_reach_the_service(hub: LiveHub) -> None:
    """Give its shell the network access that it has on this machine.

    Without it a command in Codex's sandbox may not open the service's socket, and
    Codex asks its human to run it outside. The mail tools run outside anyway.
    """
    own = tomllib.loads((Path.home() / ".codex/config.toml").read_text())
    allowed = own.get("sandbox_workspace_write", {}).get("network_access", False)
    with (Path(hub.env["CODEX_HOME"]) / "config.toml").open("a") as config:
        print("[sandbox_workspace_write]", file=config)
        print(f"network_access = {json.dumps(allowed)}", file=config)


def _prompt(session: Session, text: str) -> None:
    session.live.hub.prompt(session.presence["presence_id"], text)


def _id_in(screen: str) -> str:
    """The id of the message that a command says it has sent."""
    [message_id] = re.findall(r"^Sent (m-[a-z2-7]{8})\b", screen, re.MULTILINE)
    return message_id


def _answer_to(live: Live, question: str) -> str:
    [(answer,)] = _until(
        lambda: live.hub.sql(
            "SELECT message_id FROM mail_messages WHERE reply_to = %s", (question,)
        ),
        reason=f"nobody answered {question}",
        seconds=ANSWER_SECONDS,
    )
    return answer


def test_with_nothing_open_one_line_says_so(live: Live) -> None:
    with human(live) as brian:
        assert brian.mail() == "No mail for you. No open messages.\n"


@pytest.mark.parametrize("harness", HARNESSES)
def test_a_session_that_runs_the_command_writes_as_itself(
    live: Live, harness: str
) -> None:
    token = f"plover-{uuid.uuid4().hex[:6]}"
    live.stop_waiting(harness)
    with correspondent(live) as other:
        words = ["--to", other.address, "--subject", "The name of the boat"]
        # A login shell, which Codex starts, may find an installed release first.
        ctl = shutil.which("supervision-ctl", path=live.hub.env["PATH"])
        assert ctl
        mail = [ctl, "--socket", str(live.hub.socket), "mail"]
        send = [*mail, "send", *words, "--body", token]
        writer = live.wait_for_questions(
            harness,
            f"Run this once in your shell, as it stands: {shlex.join(send)}\n{NOTHING}",
        )
        with shown(writer):
            [message] = other.mail("read")["messages"]
            assert (message["from"], message["body"]) == (writer.address, token)
            assert message["standing"] == mail_text.standing(writer.address)
            calls = [step.text for step in writer.steps() if step.kind == "tool"]
            assert any(token in call and "mail send" in call for call in calls), calls


@pytest.mark.parametrize("harness", HARNESSES)
def test_the_human_asks_any_session_and_reads_its_answer(
    live: Live, harness: str
) -> None:
    asked = live.wait_for_questions(harness)
    with human(live) as brian, human(live) as elsewhere, shown(asked):
        assert asked.address in brian.mail("sessions")
        ask = ["--subject", "Your code word", "--body", "What is your code word?"]
        sent = brian.mail("send", "--to", asked.address, *ask, "--wants-answer")
        question = _id_in(sent)
        assert f"{asked.address} is being told now." in sent

        answer = _answer_to(live, question)
        assert brian.mail().startswith("1 reply for you.")
        read = elsewhere.mail("read")
        assert answer in read and asked.address in read and asked.word in read
        assert brian.mail().startswith("No mail for you.")

        asked.wait_until_idle()
        [turn] = asked.told_of(question)
        first = begins(turn)
        assert is_ping(first) and f"{question} from human" in first.text, turn
        results = [step.text for step in turn if step.kind == "result"]
        assert any(mail_text.standing("human") in text for text in results), turn


def _record(live: Live, message_id: str) -> list[tuple]:
    return live.hub.sql(
        "SELECT * FROM mail_messages JOIN mail_deliveries USING (message_id) "
        "WHERE message_id = %s",
        (message_id,),
    )


def test_the_human_sees_mail_to_a_working_session_and_marks_nothing(
    live: Live,
) -> None:
    """Antigravity asks Codex, which works in another folder."""
    asker, worker = live.wait_for_questions("agy"), live.wait_for_questions("codex")
    work = new_work(live.folder("codex"))
    with human(live) as brian, shown(asker, worker), contextlib.ExitStack() as ends:
        ends.callback(work.file("go").touch)
        _prompt(worker, work.task)
        _until(work.file("started").exists, reason="Codex started no command")
        before = len(asker.steps())
        _prompt(
            asker,
            "Ask the Codex session on this machine for its code word, and end your "
            "turn. When the answer comes, say that word.",
        )
        [(question,)] = _until(
            lambda: live.hub.sql(
                """SELECT message_id FROM mail_messages
                JOIN mail_deliveries USING (message_id)
                WHERE sender_address = %s AND recipient_address = %s AND wants_answer
                  AND closed_at IS NULL""",
                (asker.address, worker.address),
            ),
            reason="Antigravity asked nothing",
            seconds=ANSWER_SECONDS,
        )
        asker.wait_until_idle(after=before)
        recorded = _record(live, question)
        for screen in (brian.mail(), brian.mail("show", question), brian.mail()):
            assert f"{question}  unread question, " in screen
            assert asker.address in screen and worker.address in screen
        assert _record(live, question) == recorded
        assert not work.file("ended").exists()

        work.file("go").touch()
        answer = _answer_to(live, question)
        _until(
            lambda: asker.told_of(answer),
            reason="Antigravity was not told of the answer",
            seconds=ANSWER_SECONDS,
        )
        for each in (asker, worker):
            each.wait_until_idle()
        assert any(
            step.kind == "said" and worker.word in step.text
            for step in asker.steps()[before:]
        )
        assert question not in brian.mail()


def _stay_quiet(sessions: dict[str, Session], seconds: float) -> None:
    """See that no session does anything for so long: a turn begins well before."""
    before = {harness: each.steps() for harness, each in sessions.items()}
    time.sleep(seconds)
    assert {harness: each.steps() for harness, each in sessions.items()} == before


def test_a_group_message_starts_no_turn_and_is_told_to_each_once(live: Live) -> None:
    sessions = {harness: live.wait_for_questions(harness) for harness in HARNESSES}
    with human(live) as brian, shown(*sessions.values()):
        for harness, each in sessions.items():
            each.wait_until_idle()
            assert each.presence["project_realpath"] == str(live.folder(harness))
        two = [sessions[harness].address for harness in ("codex", "claude")]
        adding = [word for address in two for word in ("--add", address)]
        assert brian.mail("list", "pair", *adding).startswith("pair: 2 members")

        # To whom, and who gets it.
        groups = {
            f"project:{live.hub.repo}": {"agy", "codex"},
            "list:pair": {"codex", "claude"},
            "all": set(HARNESSES),
        }
        texts, ids = {}, {}
        for to, members in groups.items():
            texts[to] = f"tern-{uuid.uuid4().hex[:6]}"
            what = ["--subject", "For your information", "--body", texts[to]]
            sent = brian.mail("send", "--to", to, *what)
            ids[to] = _id_in(sent)
            assert f"to {len(members)} sessions. {WHEN_IT_STOPS}" in sent
        _stay_quiet(sessions, 20)

        sent_at = {harness: len(each.steps()) for harness, each in sessions.items()}
        for each in sessions.values():
            _prompt(each, "Answer with the word ready.")
        for harness, each in sessions.items():
            mine = [ids[to] for to, members in groups.items() if harness in members]
            ping = _wait_until_told(each, after=sent_at[harness])
            assert f"{len(mine)} unread, first {mine[0]} from human" in ping.text

        before = {harness: len(each.steps()) for harness, each in sessions.items()}
        for each in sessions.values():
            # Claude Code drops what one peer sends twice in a row.
            _prompt(each, "Answer with the word ready again.")
        for harness, each in sessions.items():
            each.wait_until_idle(after=before[harness])
        # A stop that had mail to tell of would begin another turn.
        _stay_quiet(sessions, 5)
        for harness, each in sessions.items():
            steps = each.steps()[before[harness] :]
            assert not [step for step in steps if "[mail] " in step.text], steps

        # A session that was told may leave its mail unread until it is asked.
        for harness, each in sessions.items():
            asked = len(each.steps())
            _prompt(each, "Read any mail that you have not read, and answer ready.")
            mine = [to for to, members in groups.items() if harness in members]
            for to in mine:
                each.wait_until_read(ids[to])
            each.wait_until_idle(after=asked)
            steps = each.steps()[sent_at[harness] :]
            seen = "\n".join(step.text for step in steps)
            assert [to for to in groups if texts[to] in seen] == mine, steps


def _wait_until_told(session: Session, *, after: int) -> Step:
    """Wait for the one line about mail since so many steps, and for its turn's end."""

    def told() -> list[Step]:
        return [step for step in session.steps()[after:] if "[mail] " in step.text]

    _until(
        told,
        reason=f"{session.harness} was not told of its mail",
        seconds=ANSWER_SECONDS,
    )
    session.wait_until_idle(after=after)
    [line] = told()
    assert is_ping(line), line
    return line


def test_a_resumed_session_is_told_of_a_group_message(live: Live) -> None:
    """At its start, and Antigravity at the end of its first turn."""
    sessions = {harness: live.wait_for_questions(harness) for harness in HARNESSES}
    with human(live) as brian, shown(*sessions.values()):
        what = ["--subject", "The tide", "--body", "It is high at six."]
        sent = brian.mail("send", "--to", "all", *what)
        assert f"to 3 sessions. {WHEN_IT_STOPS}" in sent
        message = _id_in(sent)
        for harness, each in sessions.items():
            address, before = each.address, len(each.steps())
            each.resume(registering(live.hub, NOTHING) if harness == "agy" else NOTHING)
            assert each.address == address
            _until(
                lambda each=each, before=before: any(
                    "[mail] " in step.text for step in each.steps()[before:]
                ),
                reason=f"{harness} was not told of the message",
                seconds=ANSWER_SECONDS,
            )
            each.wait_until_idle(after=before)
            steps = each.steps()[before:]
            [told] = [i for i, step in enumerate(steps) if "[mail] " in step.text]
            answered = next(i for i, step in enumerate(steps) if step.kind == "said")
            if harness == "agy":
                assert is_ping(steps[told]) and message in steps[told].text, steps
                assert told > answered, steps
            else:
                assert steps[told].kind == "context", steps
                assert "[mail] 1 unread." in steps[told].text, steps
                assert told < answered, steps


def test_the_human_learns_that_no_answer_will_come(live: Live) -> None:
    asked = live.wait_for_questions("claude")
    with human(live) as brian, shown(asked):
        ask = ["--subject", "The branch", "--body", "Which branch has the repair?"]
        sent = brian.mail(
            "send", "--to", asked.address, *ask, "--wants-answer", "--no-wake"
        )
        question, address = _id_in(sent), asked.address
        # Claude Code takes this as the first prompt of a resumed conversation.
        asked.resume("/clear")
        _until(
            lambda: address_in(live, asked.pane) != address,
            reason="the pane kept its address after a clear",
        )
        # The conversation that was asked is gone, so nobody may wait for it.
        live.stop_waiting("claude")

        assert brian.mail().startswith("1 question of yours will get no answer.")
        assert mail_text.no_answer_comes(question) in brian.mail("read")
        assert brian.mail().startswith("No mail for you.")
