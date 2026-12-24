"""Mail for a session whose pane was moved to another window while it was idle.

It runs no hook and no command then, so only the service can notice the move.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest
from denubis_supervision.adapters.agy import AgyAdapter
from denubis_supervision.adapters.claude import ClaudeAdapter
from denubis_supervision.build import EphemeralSecretStore
from denubis_supervision.service import SupervisionService
from denubis_supervision.tmux import default_runner, query_pane
from supervision_fake_tmux import FakeTmux
from test_mail_delivery import (
    CODEX,
    asker,
    inbox,
    other,
    ping,
    server,
    service,
    start,
    texts,
)
from test_mail_requests import (
    FIRST,
    SECOND,
    THIRD,
    Session,
    needs_proc,
    open_session,
    record,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from denubis_supervision.tmux import PaneMembership
    from test_mail_delivery import ClaudeInbox, CodexServer
    from test_mail_requests import Open
    from test_mail_store import Record

__all__ = [
    "asker",
    "inbox",
    "open_session",
    "other",
    "record",
    "server",
    "service",
    "start",
]
pytestmark = [pytest.mark.live, needs_proc]

# A program that tells through a pipe that it runs, and then waits for its terminal.
PANE = '"$0" -c "$1" "$2"; :'
PROGRAM = 'echo ready > "$0"; read _; :'


class Terminal(FakeTmux):
    """The stand-in, and beside its panes those of a tmux server of this test's own."""

    def __init__(self, socket: Path) -> None:
        super().__init__(os.getpid(), {})
        self.own = ("tmux", "-S", str(socket), "-f", "/dev/null")

    def really(self, *arguments: str) -> str:
        return default_runner((*self.own, *arguments)).strip()

    def query_pane(self, pane_id: str) -> PaneMembership:
        if pane_id in self.panes:
            return super().query_pane(pane_id)
        return query_pane(
            pane_id, runner=lambda command: default_runner((*self.own, *command[1:]))
        )

    def move(self, session: Session, window: str = "@7") -> None:
        self.panes[session.pane] = (window, session.process.pid)


@pytest.fixture
def tmux(tmp_path: Path) -> Terminal:
    return Terminal(tmp_path / "tmux.sock")


@pytest.fixture
def real_pane(tmux: Terminal, tmp_path: Path) -> Iterator[str]:
    """Run a program named `codex` in a real pane, with a second window beside it."""
    program, ready = tmp_path / "codex", tmp_path / "ready"
    program.symlink_to("/bin/sh")
    os.mkfifo(ready)
    command = ("/bin/sh", "-c", PANE, str(program), PROGRAM, str(ready))
    pane = tmux.really("new-session", "-d", "-P", "-F", "#{pane_id}", *command)
    try:
        tmux.really("split-window", "-d", "-t", pane, "/bin/sh")
        tmux.really("new-window", "-d", "-n", "another", "/bin/sh")
        assert ready.read_text() == "ready\n"
        yield pane
    finally:
        tmux.really("kill-server")


@pytest.mark.parametrize("by", ["join-pane", "break-pane"])
def test_an_idle_session_whose_pane_was_moved_is_told_there(
    service: SupervisionService,
    asker: Session,
    server: CodexServer,
    tmux: Terminal,
    real_pane: str,
    *,
    by: str,
) -> None:
    before = service.register_presence(
        harness="codex",
        project_realpath="/work/codex",
        tmux_pane=real_pane,
        vendor_session_id=CODEX,
        endpoint_addr=str(server.socket_path),
    )
    to = ("-t", ":another") if by == "join-pane" else ()
    tmux.really(by, "-d", "-s", real_pane, *to)

    sent = asker.send(to=before["address"])
    assert sent["recipients"] == {before["address"]: "waking"}
    assert texts(server) == [ping(FIRST, asker)]
    now = service.store.find_active_presence(vendor_session_id=CODEX)
    assert now is not None and now["address"] == before["address"]
    assert now["tmux_window"] == tmux.query_pane(real_pane).window_id
    assert now["tmux_window"] != before["tmux_window"]

    asker.send(SECOND, to=before["address"])
    [told] = texts(server)
    assert told.startswith(f"[mail] 2 unread, first {SECOND} from {asker.address} ")


def test_another_process_in_a_moved_pane_is_not_taken_for_the_session(
    asker: Session, other: Session, server: CodexServer, tmux: Terminal
) -> None:
    tmux.panes[other.pane] = ("@7", asker.process.pid)
    asker.send(to=other.address)
    assert texts(server) == []
    active = other.service.store.list_active_presences()
    assert [row["presence_id"] for row in active] == [asker.presence]


def test_two_sessions_moved_at_once_are_told_of_what_they_do_not_know(
    asker: Session,
    other: Session,
    server: CodexServer,
    inbox: ClaudeInbox,
    tmux: Terminal,
) -> None:
    asker.send(to=other.address, wants_answer=True)
    assert texts(server) == [ping(FIRST, asker, wanted=True)]
    server.load(CODEX, state="active")
    asker.send(SECOND, to=other.address)
    for session in (asker, other):
        tmux.move(session)
    server.load(CODEX)
    other.service.reconcile_live_panes()
    [told] = texts(server)
    assert told.startswith(f"[mail] 2 unread, first {SECOND} from {asker.address} ")
    assert inbox.pings.empty()
    other.send(THIRD, reply_to=FIRST)
    assert inbox.pings.get(timeout=10)["message"]["content"] == ping(THIRD, other)


def test_a_moved_antigravity_is_reached_through_the_server_it_had(
    record: Record, open_session: Open, tmux: Terminal
) -> None:
    """The token of its server is kept in memory only."""
    told: list[tuple[str, str | None]] = []

    def run(command: tuple[str, ...], env: Mapping[str, str]) -> str:
        told.append((command[-1], env.get("ANTIGRAVITY_CSRF_TOKEN")))
        return "{}"

    secrets = EphemeralSecretStore()
    adapters = {
        "claude": ClaudeAdapter(),
        "agy": AgyAdapter(secret_store=secrets, agy_runner=run),
    }
    service = SupervisionService(
        record.store(), tmux=tmux, adapters=adapters, sync_push_wake=True
    )
    asker, other = open_session(service, "claude"), open_session(service, "agy")
    asker.register("the asker's")
    other.register("the other's", "127.0.0.1:1")
    secrets.set(other.presence, "antigravity_csrf_token", "the token")
    tmux.move(other)
    asker.send(to=other.address)
    text = ping(FIRST, asker).replace("mail_read", "supervision-ctl mail read")
    assert told == [(text, "the token")]
