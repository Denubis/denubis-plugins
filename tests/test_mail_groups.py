"""Mail to a project, a list or everybody: who gets it, and what the writer learns."""

from __future__ import annotations

import os
import select
import shlex
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

import psycopg
import pytest
from denubis_supervision import mail_groups, mail_view
from denubis_supervision.delivery import caller_gone
from denubis_supervision.mail_caller import calling_process
from denubis_supervision.mail_store import NewMessage, Refusal, RefusedError, Sent
from denubis_supervision.protocol import ErrorCode, ProtocolError
from supervision_fake_tmux import fake_tmux_script
from supervision_postgres import dsn, new_schema
from test_mail_human import (
    NOW,
    Ran,
    _where_the_human_lives,
    command,
    hub,
    screen,
    terminal,
)
from test_mail_requests import (
    FIRST,
    SECOND,
    THIRD,
    asker,
    needs_proc,
    new,
    open_session,
    other,
    programs,
    record,
    review,
    service,
    third,
    tmux,
)
from test_mail_store import (
    QUESTION,
    A,
    B,
    C,
    Pause,
    Record,
    at_once,
    let_go_after,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from denubis_supervision.mail_store import MailStore
    from denubis_supervision.service import SupervisionService
    from test_mail_human import Terminal
    from test_mail_requests import Open, Session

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
pytestmark = needs_proc
NOBODY = "Nobody else is running there, so nothing was sent."
PLAIN = "Mail to a group wakes nobody and asks nothing. Write to one address for that."


# ---- folders ----


def git(*words: str, folder: Path) -> None:
    clean = {key: value for key, value in os.environ.items() if key[:4] != "GIT_"}
    who = ["-c", "user.name=t", "-c", "user.email=t@example.org"]
    subprocess.run(
        ["git", "-C", str(folder), *who, *words],
        env=clean | {"GIT_CONFIG_GLOBAL": "/dev/null"},
        capture_output=True,
        check=True,
    )


def repository(folder: Path) -> Path:
    folder.mkdir()
    git("init", "-q", folder=folder)
    git("commit", "-q", "--allow-empty", "-m", "one", folder=folder)
    return folder


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """Two repositories, the first with a worktree, and a folder outside Git."""
    work = tmp_path / "work"
    work.mkdir()
    plugins = repository(work / "plugins")
    git("worktree", "add", "-q", ".worktrees/mail", folder=plugins)
    (plugins / "docs").mkdir()
    repository(work / "thesis")
    (work / "notes").mkdir()
    return work


def watched_git(folder: Path, script: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have the service find a `git` that does this before it answers."""
    folder.mkdir()
    fake_tmux_script(folder / "git", f'{script}\nexec {shutil.which("git")} "$@"')
    monkeypatch.setenv("PATH", str(folder), prepend=":")


def test_a_project_is_a_repository_with_all_its_worktrees(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The service may itself have been started from a hook of Git.
    monkeypatch.setenv("GIT_DIR", str(work / "thesis/.git"))
    plugins = work / "plugins"
    git("clone", "-q", "--bare", str(plugins), str(work / "bare.git"), folder=work)
    expected = {
        plugins: plugins,
        plugins / "docs": plugins,
        plugins / ".worktrees/mail": plugins,
        work / "thesis": work / "thesis",
        work / "bare.git": work / "bare.git",
        work / "notes": work / "notes",
        work / "gone": work / "gone",
    }
    assert mail_groups.projects(map(str, expected)) == {
        str(folder): str(project) for folder, project in expected.items()
    }


def test_a_folder_on_which_git_hangs_stands_for_itself(
    work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The others do not wait for it one after another, and get their answer."""
    monkeypatch.setattr(mail_groups, "GIT_SECONDS", 1)
    hangs = 'case "$2" in *hangs*) exec sleep 60;; esac'
    watched_git(tmp_path / "bin", hangs, monkeypatch)
    slow = [str(work / f"hangs{number}") for number in range(8)]
    docs = str(work / "plugins/docs")
    started = time.monotonic()
    found = mail_groups.projects([*slow, docs])
    assert time.monotonic() - started < 6
    assert found == {folder: folder for folder in slow} | {docs: str(work / "plugins")}


def test_without_git_each_folder_stands_for_itself(
    work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    docs = str(work / "plugins/docs")
    assert mail_groups.projects([docs]) == {docs: docs}


# ---- who gets it ----


def recipients(record: Record, message_id: str = FIRST) -> set[str]:
    rows = record.rows(
        "SELECT recipient_address FROM {s}.mail_deliveries WHERE message_id = %(id)s",
        id=message_id,
    )
    return {row["recipient_address"] for row in rows}


@pytest.fixture
def in_folders(
    service: SupervisionService, open_session: Open, work: Path
) -> dict[str, Session]:
    """One session in each of these folders."""
    sessions = {}
    places = ("plugins", "plugins/.worktrees/mail", "plugins/docs", "thesis", "notes")
    for place in places:
        sessions[place] = open_session(service, "codex")
        sessions[place].register(place, folder=work / place)
    return sessions


@live
@pytest.mark.parametrize(
    ("sender", "to", "expected"),
    [
        ("plugins/.worktrees/mail", "project", ["plugins", "plugins/docs"]),
        (
            "thesis",
            "project:{}/plugins/docs",
            ["plugins", "plugins/.worktrees/mail", "plugins/docs"],
        ),
        ("notes", "project:../thesis", ["thesis"]),
        ("thesis", "project:{}/notes", ["notes"]),
    ],
)
def test_a_message_to_a_project(
    *,
    in_folders: dict[str, Session],
    record: Record,
    work: Path,
    sender: str,
    to: str,
    expected: list[str],
) -> None:
    sent = in_folders[sender].send(to=to.format(work))
    assert sent == {"message_id": FIRST, "recipients": {"later": len(expected)}}
    assert recipients(record) == {in_folders[name].address for name in expected}
    project = work / (expected[0] if expected[0] in ("thesis", "notes") else "plugins")
    for name in expected:
        [message] = in_folders[name].get("read_mail")["messages"]
        assert message["to"] == f"project:{project}"
        assert message["from"] == in_folders[sender].address
        assert "how_to_answer" not in message


@live
def test_a_tilde_is_the_home_folder(
    in_folders: dict[str, Session], work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No shell replaces one that stands behind a colon."""
    monkeypatch.setenv("HOME", str(work))
    writer = in_folders["thesis"]
    writer.send(to="project:~/notes")
    assert in_folders["notes"].unread() == [FIRST]
    of_nobody = new(SECOND, to="project:~there-is-no-such-user/notes")
    assert writer.refused("send_mail", **of_nobody) == NOBODY


@live
def test_git_is_asked_once_for_each_folder(
    *,
    service: SupervisionService,
    open_session: Open,
    in_folders: dict[str, Session],
    work: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    again = open_session(service, "claude")
    again.register("a second one", folder=work / "plugins/docs")
    asked = tmp_path / "asked"
    watched_git(tmp_path / "bin", f'echo "$2" >>{shlex.quote(str(asked))}', monkeypatch)
    assert in_folders["plugins"].send(to="project")["recipients"] == {"later": 3}
    assert sorted(asked.read_text().split()) == sorted(
        str(work / place) for place in in_folders
    )


def _pipe(path: Path) -> int:
    os.mkfifo(path)
    return os.open(path, os.O_RDWR)


@live
@pytest.mark.parametrize("goes", ["ended", "on review"])
def test_a_session_that_goes_between_the_choice_and_the_storing_is_left_out(
    *,
    goes: str,
    service: SupervisionService,
    in_folders: dict[str, Session],
    record: Record,
    work: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """While Git is asked nothing is locked, so the ending does not wait."""
    monkeypatch.setattr(mail_groups, "GIT_SECONDS", 30)
    asked, go = tmp_path / "asked", tmp_path / "go"
    # Open for both, so that neither end waits for the other to be opened.
    was_asked, let_go = map(_pipe, (asked, go))
    thesis = shlex.quote(str(work / "thesis"))
    script = f'if [ "$2" = {thesis} ]; then echo >{asked}; read -r _ <{go}; fi'
    watched_git(tmp_path / "bin", script, monkeypatch)
    leaves, stays = in_folders["plugins"], in_folders["plugins/docs"]
    in_folders["plugins/.worktrees/mail"].quit()
    with ThreadPoolExecutor() as pool:
        sending = pool.submit(in_folders["notes"].send, to="project:../plugins")
        assert select.select([was_asked], [], [], 10)[0], sending
        # Only a superuser sees what the connections of other roles are doing.
        with psycopg.connect(dsn()) as connection:
            held = connection.execute(
                "SELECT query FROM pg_stat_activity "
                "WHERE state LIKE 'idle in transaction%'"
            ).fetchall()
        if goes == "ended":
            service.store.addresses.end(leaves.address)
        else:
            review(service, leaves, stays)
        os.write(let_go, b"\n")
        sent = sending.result(30)
    os.close(was_asked)
    os.close(let_go)
    assert held == []
    assert sent["recipients"] == {"later": 1}
    assert recipients(record) == {stays.address}


@live
def test_a_message_to_all_reaches_each_session_that_runs(
    *,
    service: SupervisionService,
    open_session: Open,
    record: Record,
    asker: Session,
    other: Session,
    third: Session,
) -> None:
    same = open_session(service, "codex")
    same.register("the other's")
    has_quit = open_session(service, "claude")
    has_quit.register("one that quit")
    has_quit.quit()
    open_session(service, "claude").register(None)
    reviewer = open_session(service, "claude")
    reviewer.register("a reviewer's")
    review(service, reviewer, asker)

    assert asker.send(to="all")["recipients"] == {"later": 2}
    assert recipients(record) == {other.address, third.address}
    later = open_session(service, "claude")
    later.register("one that starts later")
    assert later.unread() == []
    [message] = same.get("read_mail")["messages"]
    assert message["to"] == "all"


@live
def test_a_message_to_a_list_says_which_members_got_nothing(
    *,
    service: SupervisionService,
    open_session: Open,
    record: Record,
    asker: Session,
    other: Session,
    third: Session,
) -> None:
    reviewer = open_session(service, "claude")
    reviewer.register("a reviewer's")
    members = [asker, other, third, reviewer]
    add = [session.address for session in members]
    asker.get("change_mail_list", name="reviewers", add=add)
    review(service, reviewer, asker)
    third.quit()
    assert asker.send(to="list:reviewers") == {
        "message_id": FIRST,
        "recipients": {"later": 1},
        "not_sent_to": sorted([third.address, reviewer.address]),
    }
    assert recipients(record) == {other.address}


@live
@pytest.mark.parametrize("to", ["project", "all", "list:mine"])
def test_a_group_of_the_sender_alone_is_refused(
    record: Record, asker: Session, to: str
) -> None:
    asker.get("change_mail_list", name="mine", add=[asker.address])
    assert asker.refused("send_mail", **new(to=to)) == NOBODY
    assert record.message_ids() == []


@live
def test_a_list_that_does_not_exist(asker: Session) -> None:
    unknown = "No list is called reviewers."
    assert asker.refused("send_mail", **new(to="list:reviewers")) == unknown


@live
@pytest.mark.parametrize("asks", ["wake", "wants_answer"])
def test_a_group_is_neither_woken_nor_asked(
    record: Record, asker: Session, other: Session, asks: str
) -> None:
    question, wakes = asks == "wants_answer", asks == "wake"
    asked = new(to="all", wants_answer=question, wake=wakes)
    assert asker.refused("send_mail", **asked) == PLAIN
    assert record.message_ids() == []
    asker.send(to="all", wants_answer=False, wake=False)
    assert other.unread() == [FIRST]


@live
@pytest.mark.parametrize("to", ["project:", "list", "all:here", "list:", "list:Team"])
def test_a_group_that_is_not_written_as_one(asker: Session, to: str) -> None:
    response = asker.ask("send_mail", **new(to=to))
    assert response.error is not None
    assert response.error.code == ErrorCode.INVALID_REQUEST
    expected = "A list name has" if to in ("list:", "list:Team") else "A group is"
    assert expected in response.error.message


@live
@pytest.mark.parametrize("to", ["project", "list:reviewers", "all"])
def test_a_second_try_finds_its_message_whatever_the_group_is_by_then(
    record: Record, asker: Session, other: Session, third: Session, to: str
) -> None:
    for session in (asker, other, third):
        session.register(f"the {session.harness} in one folder", folder=Path("/work"))
    asker.get("change_mail_list", name="reviewers", add=[other.address])
    first = asker.send(to=to)
    asker.get("change_mail_list", name="reviewers", remove=[other.address])
    other.quit()
    third.quit()
    assert asker.send(to=to) == first
    assert record.message_ids() == [FIRST]


@live
def test_a_message_to_many_is_one_entry_for_its_sender(
    service: SupervisionService, open_session: Open, asker: Session
) -> None:
    for number in range(30):
        open_session(service, "agy").register(f"conversation {number}")
    assert asker.send(to="all")["recipients"] == {"later": 30}
    [entry] = asker.get("list_mail")["messages"]
    to = {"group": "all", "recipients": 30, "unread": 30, "doing": {}}
    assert entry["to"] == to


# ---- the human ----


@live
def test_the_human_writes_to_the_project_they_stand_in(
    terminal: Terminal, in_folders: dict[str, Session], record: Record, work: Path
) -> None:
    note = ("--subject", "Leave the tests alone", "--body", "Until nine.")
    mail = command("send", "--to", "project", *note)
    ran = terminal.run(f"cd {work}/plugins/.worktrees/mail; exec {mail}")
    sent = ran.screen.split()[1]
    told = "Each is told when it next stops or starts."
    assert ran == Ran(0, f"Sent {sent} to 3 sessions. {told}", "")
    assert recipients(record, sent) == {
        session.address
        for name, session in in_folders.items()
        if name.startswith("plugins")
    }
    entry = f"{sent}  unread by 3 of 3, just now  Leave the tests alone\n"
    entry += "  from  you\n  to    project plugins\n"
    assert entry in terminal.mail().screen

    ran = terminal.run(f"cd {work}/plugins; exec {mail.replace('project', 'all')}")
    assert " to 5 sessions. " in ran.screen
    ran = terminal.run(f"cd /; exec {mail}")
    assert (ran.status, ran.error) == (1, NOBODY + "\n")


@live
def test_the_human_keeps_a_list(
    terminal: Terminal, asker: Session, other: Session
) -> None:
    both = sorted([asker, other], key=lambda session: session.address)
    add = [word for each in both for word in ("--add", each.address)]
    made = terminal.mail("list", "reviewers", *add)
    assert made.status == 0
    assert made.screen.split("\n")[:3] == [
        "reviewers: 2 members",
        *[f"{each.address}  {each.harness:<6}  {each.harness}" for each in both],
    ]
    names = f"  reviewers: {both[0].address}, {both[1].address}"
    assert names in terminal.mail("sessions").screen.split("\n")
    out = [word for each in both for word in ("--remove", each.address)]
    gone = Ran(0, "reviewers: no members, so the list is gone.", "")
    assert terminal.mail("list", "reviewers", *out) == gone
    unknown = Ran(1, "", "No list is called reviewers.\n")
    assert terminal.mail("list", "reviewers") == unknown


def test_a_human_whose_command_has_gone_stands_nowhere() -> None:
    """Its number may by now be that of a process in some other folder."""
    human = {"address": "human"}
    with subprocess.Popen(["true"]) as ran:
        pass
    # The folder of a process that has exited cannot be read.
    for pid, gone in ((ran.pid, False), (os.getpid(), True)):
        with (
            calling_process.set(pid),
            caller_gone.set(partial(bool, gone)),
            pytest.raises(ProtocolError, match="Give it in full"),
        ):
            mail_groups.find(("project", ""), human, [], {})


# ---- lists ----


@live
def test_a_list_is_made_shown_and_changed(
    asker: Session, other: Session, third: Session
) -> None:
    assert asker.get("mail_sessions")["lists"] == {}
    made = asker.get("change_mail_list", name="team", add=[other.address] * 2)
    member = {
        "address": other.address,
        "program": "codex",
        "project": "/work/codex",
    }
    assert made == {"name": "team", "members": [member]}
    changed = {"add": [third.address, asker.address], "remove": [other.address]}
    third.get("change_mail_list", name="team", **changed)
    third.quit()
    shown = other.get("change_mail_list", name="team")["members"]
    expected = {asker.address: None, third.address: "not_running"}
    assert {row["address"]: row.get("doing") for row in shown} == expected
    # To take out an address that is no member changes nothing.
    other.get("change_mail_list", name="team", remove=[other.address, "ag-zzzzzzzzzz"])
    assert other.get("mail_sessions")["lists"] == {"team": sorted(expected)}
    asker.clear()
    assert other.get("mail_sessions")["lists"] == {"team": [third.address]}


@live
def test_a_list_name_that_is_none(asker: Session) -> None:
    response = asker.ask("change_mail_list", name="Team", add=[asker.address])
    assert response.error is not None
    assert "A list name has" in response.error.message


@live
@pytest.mark.parametrize("wrong", ["unknown", "ended", "no conversation", "on review"])
def test_one_address_that_takes_no_mail_refuses_the_whole_change(
    *,
    service: SupervisionService,
    open_session: Open,
    asker: Session,
    other: Session,
    third: Session,
    wrong: str,
) -> None:
    asker.get("change_mail_list", name="team", add=[third.address])
    address, why = "ag-zzzzzzzzzz", "No session has the address ag-zzzzzzzzzz. "
    if wrong == "ended":
        address, why = other.address, "That conversation has ended."
        other.clear()
    if wrong == "no conversation":
        unnamed = open_session(service, "claude")
        unnamed.register(None)
        address, why = unnamed.address, "No session has the address "
    if wrong == "on review":
        address, why = other.address, "A conversation on a read-only review "
        review(service, other, asker)
    change = {"add": [asker.address, address], "remove": [third.address]}
    refused = asker.refused("change_mail_list", name="team", **change)
    begins = f"The list is unchanged, because of {address}. {why}"
    assert refused.startswith(begins)
    assert asker.get("mail_sessions")["lists"] == {"team": [third.address]}


@live
def test_the_human_is_on_no_list(asker: Session) -> None:
    add = [asker.address, "human"]
    assert asker.refused("change_mail_list", name="team", add=add).startswith(
        "The list is unchanged, because of human. The human takes only replies."
    )
    assert asker.get("mail_sessions")["lists"] == {}


# ---- two at once ----


@pytest.fixture
def three() -> Record:
    """A record of three sessions, each with a conversation that is running."""
    record = Record(new_schema())
    record.migrate()
    for address in (A, B, C):
        record.add_address(address, f"conversation of {address}")
        record.register(address, f"conversation of {address}")
    return record


def group(message_id: str = QUESTION, sender: str = A) -> NewMessage:
    to = tuple({A, B, C} - {sender})
    return NewMessage(
        message_id=message_id,
        sender=sender,
        to=to,
        audience="all",
        subject="s",
        body="b",
    )


def change(
    *, add: tuple[str, ...] = (), remove: tuple[str, ...] = ()
) -> Callable[[MailStore], list[str]]:
    return lambda mail: list(mail.change_list("team", add, remove))


@live
def test_a_group_message_leaves_out_whoever_takes_no_mail(three: Record) -> None:
    mail = three.mail()
    three.add_address("ag-dddddddddd")
    mail.end(B)
    given = NewMessage(
        message_id=QUESTION,
        sender=A,
        to=(B, C, "ag-dddddddddd", "ag-zzzzzzzzzz"),
        audience="all",
        subject="s",
        body="b",
    )
    assert mail.send(given) == Sent([C], wakes=False)
    # A sender that nobody could answer is refused all the same.
    with pytest.raises(RefusedError, match=Refusal.NO_SENDER):
        mail.send(group(SECOND, sender=B))
    mail.end(C)
    assert mail.send(group(THIRD)) == Sent([], wakes=False)
    assert three.message_ids() == [QUESTION]


@live
def test_a_group_send_and_then_the_ending_of_a_recipient(three: Record) -> None:
    sent, _ = at_once(three, lambda m: m.send(group()), lambda m: m.end(B))
    assert sent.recipients == [B, C]
    assert three.delivery(QUESTION, B)["close_reason"] == "ended"
    assert three.delivery(QUESTION, C)["close_reason"] is None


@live
def test_the_ending_of_a_recipient_and_then_a_group_send(three: Record) -> None:
    _, sent = at_once(three, lambda m: m.end(B), lambda m: m.send(group()))
    assert sent.recipients == [C]


def beside[First, Second](
    record: Record,
    first: Callable[[MailStore], First],
    second: Callable[[MailStore], Second],
) -> tuple[First, Second]:
    """Have the second finish while the first has not yet committed."""
    pause = Pause()
    with let_go_after(pause) as pool:
        one = pool.submit(first, record.mail(pause.store()))
        assert pause.reached.wait(30), one
        done = pool.submit(second, record.mail()).result(10)
        assert not one.done()
        pause.go.set()
        return one.result(30), done


@live
def test_two_group_sends_do_not_wait_for_each_other(three: Record) -> None:
    first, second = beside(
        three, lambda m: m.send(group()), lambda m: m.send(group(SECOND, C))
    )
    assert (first.recipients, second.recipients) == ([B, C], [A, B])


@live
def test_nobody_waits_for_the_change_of_a_list(three: Record) -> None:
    three.mail().change_list("team", (B,), ())

    def to_the_list(mail: MailStore) -> Sent:
        members = tuple(mail.lists()["team"])
        to_team = {"to": members, "audience": "list", "audience_name": "team"}
        return mail.send(replace(group(), **to_team))

    _, sent = beside(three, change(add=(C,)), to_the_list)
    assert sent.recipients == [B]


@live
@pytest.mark.parametrize("ends_first", [False, True])
def test_a_list_gets_a_member_that_ends(three: Record, *, ends_first: bool) -> None:
    three.mail().change_list("team", (C,), ())
    if ends_first:

        def refused(mail: MailStore) -> RefusedError:
            with pytest.raises(RefusedError) as raised:
                mail.change_list("team", (A, B), (C,))
            return raised.value

        _, error = at_once(three, lambda m: m.end(B), refused)
        assert (error.refusal, error.about) == (Refusal.RECIPIENT_ENDED, B)
    else:
        added, _ = at_once(three, change(add=(B,)), lambda m: m.end(B))
        assert added == [B, C]
    assert three.mail().lists() == {"team": [C]}


@live
@pytest.mark.parametrize("ends_first", [False, True])
def test_a_list_is_changed_while_another_member_ends(
    three: Record, *, ends_first: bool
) -> None:
    three.mail().change_list("team", (B,), ())

    def end(mail: MailStore) -> list[str]:
        return mail.end(B)

    if ends_first:
        _, members = at_once(three, end, change(add=(C,)))
        assert members == [C]
    else:
        members, _ = at_once(three, change(add=(C,)), end)
        assert members == [B, C]
    assert three.mail().lists() == {"team": [C]}


@live
@pytest.mark.parametrize("exists", [False, True])
def test_two_changes_of_a_list_come_one_after_the_other(
    three: Record, *, exists: bool
) -> None:
    if exists:
        three.mail().change_list("team", (A, B, C), ())
    first, second = at_once(
        three, change(add=(A,), remove=(B,)), change(add=(B,), remove=(A,))
    )
    rest = [C] if exists else []
    assert (first, second) == ([A, *rest], [B, *rest])
    assert three.mail().lists() == {"team": second}


# ---- the words ----


def view(command: str, reply: dict[str, Any], *, width: int = 80, **asked: Any) -> str:
    size = screen(width)
    return mail_view.shown(command, asked, reply, size=size, now=NOW)


@pytest.mark.parametrize(
    ("reply", "text"),
    [
        (
            {"recipients": {"later": 3}},
            "Sent m-w2c6t4zd to 3 sessions. Each is told when it next stops or starts.",
        ),
        (
            {"recipients": {"later": 1}},
            "Sent m-w2c6t4zd to 1 session. It is told when it next stops or starts.",
        ),
        (
            {
                "recipients": {"later": 2},
                "not_sent_to": ["ag-c4v6n2pjye", "ag-m3z5t7wq2c"],
            },
            "Sent m-w2c6t4zd to 2 sessions. "
            "Each is told when it next stops or starts.\n"
            "Not sent to ag-c4v6n2pjye, ag-m3z5t7wq2c: not running, or on a review.",
        ),
    ],
)
def test_what_the_human_reads_after_a_send(reply: dict[str, Any], text: str) -> None:
    given = {"message_id": "m-w2c6t4zd"} | reply
    assert view("mail send", given, wants_answer=False) == text


PLUGINS = {
    "address": "ag-7h2kd53mzx",
    "program": "codex",
    "project": "/work/plugins",
    "window": "main:4",
}
GONE = {
    "address": "ag-c4v6n2pjye",
    "program": "agy",
    "project": "/work/brian-ed3d-plugins",
}


def test_a_list_as_the_plan_shows_it() -> None:
    members = [PLUGINS | {"doing": "idle"}, GONE | {"doing": "not_running"}]
    shown = view("mail list", {"name": "reviewers", "members": members})
    assert (
        shown
        == """\
reviewers: 2 members
ag-7h2kd53mzx  codex   plugins, main:4, idle
ag-c4v6n2pjye  agy     brian-ed3d-plugins, not running

Write with:
  supervision-ctl mail send --to list:reviewers --subject "..." --body "..."\
"""
    )
    one = view("mail list", {"name": "reviewers", "members": members[:1]})
    assert one.startswith("reviewers: 1 member\n")


@pytest.mark.parametrize(
    ("width", "lines"),
    [
        (80, ["  reviewers: ag-7h2kd53mzx, ag-c4v6n2pjye (takes no mail now)"]),
        (
            60,
            [
                "  reviewers: ag-7h2kd53mzx, ag-c4v6n2pjye (takes no mail",
                "             now)",
            ],
        ),
    ],
)
def test_the_lists_stand_below_the_sessions(width: int, lines: list[str]) -> None:
    session = PLUGINS | {"can_wake": True, "state": "idle"}
    lists = {
        "export": ["ag-7h2kd53mzx"],
        "reviewers": ["ag-7h2kd53mzx", "ag-c4v6n2pjye"],
    }
    reply = {"address": "human", "sessions": [session], "lists": lists}
    shown = view("mail sessions", reply, width=width).split("\n")
    assert shown == [
        "ag-7h2kd53mzx  codex   plugins, main:4, idle",
        "",
        "Lists, each written to with --to list:NAME",
        "  export: ag-7h2kd53mzx",
        *lines,
        "",
        "Write with:",
        '  supervision-ctl mail send --to ADDRESS --subject "..." --body "..."',
    ]


def test_a_message_read_by_its_id_names_the_group_it_went_to() -> None:
    message = {
        "message_id": "m-w2c6t4zd",
        "from": "ag-7h2kd53mzx",
        "to": "list:reviewers",
        "sent_at": "2026-12-25T03:05:00+00:00",
        "subject": "Leave the test suite alone",
        "body": "Until nine.",
    }
    assert (
        view("mail read", {"messages": [message], "left": 0}, message_id="m-w2c6t4zd")
        == """\
m-w2c6t4zd  14:05
Subject  Leave the test suite alone
From     ag-7h2kd53mzx
To       list reviewers

| Until nine.\
"""
    )


def test_the_topmost_folder_has_a_name_too() -> None:
    to = {"group": "project:/", "recipients": 1, "unread": 1, "doing": {}}
    message = {
        "message_id": "m-w2c6t4zd",
        "state": "unread",
        "sent_at": "2026-12-25T03:05:00+00:00",
        "subject": "s",
        "from": {"address": "human", "program": "human"},
        "to": to,
    }
    reply = {"messages": [message], "replies": 0, "no_answer": 0}
    assert "  to    project /\n" in view("mail", reply, closed_too=False)
