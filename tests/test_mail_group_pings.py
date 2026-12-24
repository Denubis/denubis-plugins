"""Mail to a group starts no turn by any route, and each session is told of it once.

The routes are the ping, the stop, the start, and the start of the service. All the
sessions here can be pinged, so a ping that should not go would be seen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from test_mail_calling_session import _serving
from test_mail_delivery import (
    CLAUDE,
    CODEX,
    asker,
    inbox,
    look,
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
    needs_proc,
    open_session,
    record,
    tmux,
)
from test_mail_stop_and_start import Hub, announced, hub

if TYPE_CHECKING:
    from pathlib import Path

    from denubis_supervision.service import SupervisionService
    from test_mail_delivery import ClaudeInbox, CodexServer, Start
    from test_mail_requests import Session
    from test_mail_store import Record

__all__ = [
    "asker",
    "hub",
    "inbox",
    "open_session",
    "other",
    "record",
    "server",
    "service",
    "start",
    "tmux",
]
pytestmark = [pytest.mark.live, needs_proc]
GROUPS = ("project", "list:team", "all")


@pytest.fixture(autouse=True)
def _one_folder(asker: Session, other: Session, tmp_path: Path) -> None:
    """Both work in one folder, and both are on a list."""
    for session, conversation in ((asker, CLAUDE), (other, CODEX)):
        session.service.sessions.begin_conversation(
            session.presence, conversation, project_realpath=str(tmp_path)
        )
    both = [asker.address, other.address]
    asker.get("change_mail_list", name="team", add=both)


def named(sender: Session, folder: Path) -> str:
    return f"{sender.address} ({sender.harness}, {folder.name})"


@pytest.mark.parametrize("to", GROUPS)
def test_an_idle_session_is_told_at_its_next_stop_and_then_no_more(
    *,
    hub: Hub,
    asker: Session,
    other: Session,
    server: CodexServer,
    record: Record,
    tmp_path: Path,
    to: str,
) -> None:
    assert asker.send(to=to)["recipients"] == {"later": 1}
    assert look(other) is None
    assert texts(server) == []
    assert not announced(record, FIRST, other)

    line = (
        f'[mail] {FIRST} from {named(asker, tmp_path)}: "s" '
        "Read with mail_read when it suits you."
    )
    assert hub.stop(other, CODEX) == line
    assert announced(record, FIRST, other)
    assert hub.stop(other, CODEX) is None
    assert hub.stop(asker, CLAUDE) is None
    assert texts(server) == []


def test_an_idle_claude_hears_of_it_with_the_next_message_that_wakes(
    hub: Hub, asker: Session, other: Session, inbox: ClaudeInbox, tmp_path: Path
) -> None:
    """Its ping counts the group message, so the next stop has nothing to say."""
    other.send(to="all")
    other.send(SECOND, to=asker.address)
    # Had there been a ping for the group message, it would have come first.
    told = inbox.pings.get(timeout=10)["message"]["content"]
    assert told.startswith(f"[mail] 2 unread, first {FIRST} from {other.address} ")
    assert hub.stop(asker, CLAUDE) is None
    other.send(THIRD, to="all")
    assert inbox.pings.empty()


def test_a_start_counts_it_and_starts_no_turn(
    hub: Hub, asker: Session, other: Session, server: CodexServer, record: Record
) -> None:
    asker.send(to="all")
    endpoint = str(server.socket_path)
    told = hub.begin(other, CODEX, "resume", endpoint)
    assert told == "[mail] 1 unread. Read with mail_read when it suits you."
    assert announced(record, FIRST, other)
    assert hub.stop(other, CODEX) is None
    assert look(other) is None
    assert texts(server) == []


def test_once_it_is_read_nothing_speaks_of_it(
    hub: Hub, asker: Session, other: Session, server: CodexServer
) -> None:
    asker.send(to="all")
    assert hub.stop(other, CODEX) is not None
    other.get("confirm_mail", message_ids=[FIRST])
    assert hub.begin(other, CODEX, "resume", str(server.socket_path)) is None
    assert hub.stop(other, CODEX) is None
    asker.send(SECOND, to=other.address)
    [told] = texts(server)
    assert told.startswith(f"[mail] {SECOND} from ")


def test_the_start_of_the_service_wakes_nobody_for_it(
    *,
    start: Start,
    service: SupervisionService,
    asker: Session,
    other: Session,
    server: CodexServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asker.send(to="all")
    service.events.delivery.close()
    after = start()
    asker.service = other.service = after
    after.start_daemon_epoch()
    assert look(other) is None
    assert texts(server) == []
    with _serving(after, tmp_path) as path:
        restarted = Hub(path, monkeypatch)
        told = restarted.stop(other, CODEX)
        assert told is not None and told.startswith(f"[mail] {FIRST} from ")
        assert restarted.stop(other, CODEX) is None


def test_an_answer_to_a_group_starts_no_turn(
    hub: Hub, asker: Session, other: Session, server: CodexServer, tmp_path: Path
) -> None:
    other.send(to="all")
    answered: dict[str, Any] = asker.send(SECOND, reply_to=FIRST)
    assert answered["recipients"] == {other.address: "later"}
    assert texts(server) == []
    expected = ping(SECOND, asker).replace("claude, claude", f"claude, {tmp_path.name}")
    assert hub.stop(other, CODEX) == expected
