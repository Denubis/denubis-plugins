"""What the start and stop hooks of Antigravity do to a pane's address.

Antigravity gives no reason for a start. The service reads in Antigravity's record of
conversations whether one belongs to a sub-agent. As in `test_mail_hooks`, the real hook
runs below a stand-in for the program and asks a real service.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
from contextlib import closing
from functools import partial
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision.adapters.agy import AgyAdapter
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.agy_transcript import parent_of
from denubis_supervision.build import EphemeralSecretStore, build_service
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux
from test_mail_addresses import has_ended, link, register
from test_mail_calling_session import _serving
from test_mail_hooks import Program, session_in

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

STARTED = (0, "{}\n")
STOPPED = (0, '{"decision": "stop"}\n')
SERVER = {"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:4", "ANTIGRAVITY_CSRF_TOKEN": "t"}


class Antigravity(Program):
    """A process named `agy`, and its record of conversations."""

    def __init__(self, folder: Path, summaries: Path) -> None:
        super().__init__(folder, "agy", subprocess.Popen)
        self.summaries = summaries

    def tell(
        self,
        event: str,
        conversation: str | None,
        pane: str = "%0",
        environment: dict[str, str] | None = None,
    ) -> tuple[int, str]:
        said = {"hookEventName": event, "cwd": str(self.folder)}
        if conversation is not None:
            said["conversationId"] = conversation
        socket = self.folder.parent / "run" / "hub.sock"
        inherited = {
            "PATH": "/usr/bin:/bin",
            "DENUBIS_SUPERVISION_SOCKET": str(socket),
            "TMUX_PANE": pane,
            "TMUX": f"/tmp/t,{os.getpid()},0",
        }
        command = ["scripts/agy_hook.py", "--event", event]
        return self.run(command, said, inherited | (environment or {}))

    def start(
        self, conversation: str, environment: dict[str, str] | None = None
    ) -> None:
        assert self.tell("SessionStart", conversation, "%0", environment) == STARTED

    def stop(self, conversation: str | None, pane: str = "%0") -> None:
        assert self.tell("Stop", conversation, pane) == STOPPED

    def write_down(self, conversation: str, parent: str = "") -> None:
        with closing(sqlite3.connect(self.summaries)) as record, record:
            record.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?)",
                (conversation, parent),
            )


class Endpoint(AgyAdapter):
    """An adapter that keeps the wakes it is given instead of sending them."""

    def __init__(self) -> None:
        super().__init__(secret_store=EphemeralSecretStore())
        self.woken: list[tuple[str, str]] = []

    def wake(self, presence: dict[str, Any], **options: Any) -> AdapterResult:
        self.woken.append((presence["vendor_session_id"], options["pointer"]))
        return AdapterResult(ok=True, status="ok")


@pytest.fixture
def summaries(tmp_path: Path) -> Path:
    path = tmp_path / "conversation_summaries.db"
    with closing(sqlite3.connect(path)) as record, record:
        record.execute("PRAGMA journal_mode = WAL")
        record.execute(
            "CREATE TABLE conversation_summaries (conversation_id text PRIMARY KEY, "
            "parent_conversation_id text NOT NULL DEFAULT '')"
        )
    return path


@pytest.fixture
def tmux() -> FakeTmux:
    return FakeTmux(os.getpid(), {"%3": ("@1", 1)})


@pytest.fixture
def agy(tmp_path: Path, summaries: Path, tmux: FakeTmux) -> Iterator[Antigravity]:
    """The program that runs in pane %0."""
    with Antigravity(tmp_path / "pane", summaries) as running:
        tmux.panes["%0"] = ("@1", running.process.pid)
        yield running


@pytest.fixture
def endpoint() -> Endpoint:
    return Endpoint()


@pytest.fixture
def service(tmux: FakeTmux, summaries: Path, endpoint: Endpoint) -> SupervisionService:
    return SupervisionService(
        InMemoryStore(),
        tmux=tmux,
        adapters={"agy": endpoint},
        sync_push_wake=True,
        agy_parent_of=partial(parent_of, summaries=summaries),
    )


def stops(service: SupervisionService, session: dict[str, Any]) -> list[str]:
    found = service.store.list_events_for_presence(
        session["presence_id"], wake_only=False
    )
    return [event["kind"] for event in found]


@pytest.mark.parametrize("reported_at", ["start", "stop"])
def test_a_conversation_without_a_parent_is_a_clear(
    service: SupervisionService, agy: Antigravity, tmp_path: Path, reported_at: str
) -> None:
    agy.write_down("two")
    with _serving(service, tmp_path):
        agy.start("one")
        before = session_in(service)
        getattr(agy, reported_at)("two")
        after = session_in(service)
        assert after["vendor_session_id"] == "two"
        assert after["address"] != before["address"]
        assert has_ended(service, before["address"])
        # A stop belongs to the conversation that it reports.
        assert stops(service, after) == (["stop"] if reported_at == "stop" else [])

        # A turn of the cleared conversation that ends late does not bring it back.
        agy.write_down("one")
        agy.stop("one")
        assert session_in(service) == after


@pytest.mark.parametrize("reported_at", ["start", "stop"])
def test_a_sub_agents_conversation_changes_nothing(
    service: SupervisionService,
    agy: Antigravity,
    endpoint: Endpoint,
    tmp_path: Path,
    reported_at: str,
) -> None:
    """Its stop is not its session's: that would take the wakes that wait for it."""
    with _serving(service, tmp_path):
        agy.start("one")
        before = session_in(service)
        pointer = waiting_event(service, before)
        agy.write_down("two", parent="one")
        getattr(agy, reported_at)("two")
        assert session_in(service) == before
        assert not has_ended(service, before["address"])
        assert stops(service, before) == []
        # The control: the same event is told at the stop of the session itself.
        assert pointer in agy.tell("Stop", "one")[1]


def token(endpoint: Endpoint, session: dict[str, Any]) -> str | None:
    return endpoint.secret_store.get(session["presence_id"], "antigravity_csrf_token")


def waiting_event(service: SupervisionService, supervisor: dict[str, Any]) -> str:
    """Give a session a worker in pane %3 that has finished, and name the event."""
    worker = register(service, "the worker's", pane="%3", harness="claude")
    instance = service.start_supervisor_instance(
        supervisor["presence_id"], granted_by="human"
    )
    edge = service.bind_edge(
        instance["instance_id"], worker["presence_id"], mandate="execute"
    )
    event = service.record_event(
        producer_key="done",
        kind="stop",
        presence_id=worker["presence_id"],
        edge_id=edge["edge_id"],
    )
    return f"event={event['event_id']}"


@pytest.mark.parametrize("record", ["no row", "no file"])
def test_an_unknown_conversation_counts_as_a_clear_only_at_a_stop(
    service: SupervisionService,
    agy: Antigravity,
    summaries: Path,
    tmp_path: Path,
    record: str,
) -> None:
    if record == "no file":
        summaries.unlink()
    with _serving(service, tmp_path):
        # A pane without a registration gets one.
        agy.start("one")
        before = session_in(service)
        assert before["vendor_session_id"] == "one"
        agy.start("two")
        assert session_in(service) == before
        agy.stop("two")
        assert session_in(service)["vendor_session_id"] == "two"
        assert has_ended(service, before["address"])


@pytest.mark.parametrize(("left_by", "pid"), [("claude", 7), ("agy", 8)])
def test_an_unknown_start_replaces_what_no_longer_runs_in_the_pane(
    service: SupervisionService, tmux: FakeTmux, left_by: str, pid: int
) -> None:
    """Another program was quit in the same shell, or the pane has a new process."""
    tmux.panes["%0"] = ("@1", pid)
    before = register(service, "one", harness=left_by)
    tmux.panes["%0"] = ("@1", 7)
    register(service, "two", harness="agy")
    assert session_in(service)["vendor_session_id"] == "two"
    # The conversation before can still be resumed.
    assert not has_ended(service, before["address"])


def test_a_sub_agent_does_not_register_a_pane(
    service: SupervisionService, agy: Antigravity, tmp_path: Path
) -> None:
    agy.write_down("two", parent="one")
    with _serving(service, tmp_path):
        agy.start("two")
        assert service.store.list_active_presences() == []


@pytest.mark.parametrize("parent", ["one", ""])
def test_a_stop_from_another_pane_changes_nothing(
    service: SupervisionService,
    agy: Antigravity,
    summaries: Path,
    tmp_path: Path,
    parent: str,
) -> None:
    agy.write_down("two", parent)
    with _serving(service, tmp_path):
        agy.start("one")
        before = session_in(service)
        with Antigravity(tmp_path / "other", summaries) as other:
            other.stop("two")
        assert session_in(service) == before
        assert not has_ended(service, before["address"])
        assert stops(service, before) == []


def test_a_stop_that_names_no_conversation_is_the_panes(
    service: SupervisionService, agy: Antigravity, tmp_path: Path
) -> None:
    with _serving(service, tmp_path):
        agy.start("one")
        before = session_in(service)
        agy.stop(None)
        assert session_in(service) == before
        assert stops(service, before) == ["stop"]


def test_the_first_stop_names_the_conversation_of_a_worker(
    service: SupervisionService, agy: Antigravity, tmp_path: Path
) -> None:
    """The start hook of a worker may not have reached the service."""
    worker = register(service, None, harness="agy")
    with _serving(service, tmp_path):
        edge = link(service, worker)
        agy.stop("one")
    after = session_in(service)
    assert after["vendor_session_id"] == "one"
    kept = ("presence_id", "address")
    assert [after[key] for key in kept] == [worker[key] for key in kept]
    assert service.binding.require_active_edge(edge)["edge_id"] == edge


def test_after_an_unknown_start_nothing_is_pushed_until_the_next_stop(
    service: SupervisionService, agy: Antigravity, endpoint: Endpoint, tmp_path: Path
) -> None:
    with _serving(service, tmp_path):
        agy.start("one", SERVER)
        session = session_in(service)
        assert service.events.has_push_wake_endpoint(session)
        agy.start("two")
        assert session_in(service) == session
        pointer = waiting_event(service, session)
        assert endpoint.woken == []
        assert pointer in agy.tell("Stop", "one")[1]
        assert endpoint.woken == []
        assert service.events.has_push_wake_endpoint(session)


def test_an_unknown_start_on_another_tmux_server_holds_nothing_back(
    service: SupervisionService, agy: Antigravity, tmp_path: Path
) -> None:
    """Each tmux server numbers its panes from %0."""
    with _serving(service, tmp_path):
        agy.start("one", SERVER)
        session = session_in(service)
        agy.start("two", {"TMUX": "/tmp/other,1,0"})
        assert session_in(service) == session
        assert service.events.has_push_wake_endpoint(session)


def test_the_stop_of_a_sub_agent_settles_only_its_own_start(
    service: SupervisionService, agy: Antigravity, endpoint: Endpoint, tmp_path: Path
) -> None:
    """Of two unknown conversations, one is a sub-agent's. The other may be a clear."""
    with _serving(service, tmp_path):
        agy.start("one", SERVER)
        agy.start("two")
        agy.start("three")
        pointer = waiting_event(service, session_in(service))
        agy.write_down("three", parent="two")
        agy.stop("three")
        assert endpoint.woken == []
        agy.write_down("two", parent="one")
        agy.stop("two")
        # The session is idle, so no stop of its own will tell it.
        [(conversation, text)] = endpoint.woken
        assert conversation == "one"
        assert pointer in text


def test_a_start_without_a_server_forgets_the_one_before(
    service: SupervisionService, agy: Antigravity, endpoint: Endpoint, tmp_path: Path
) -> None:
    """The server and its token belonged to a program that was quit."""
    with _serving(service, tmp_path):
        agy.start("one", SERVER)
        named = session_in(service)
        assert named["endpoint_addr"] == SERVER["ANTIGRAVITY_LS_ADDRESS"]
        agy.start("one", SERVER)
        again = session_in(service)
        assert again["endpoint_addr"] == named["endpoint_addr"]
        agy.start("one")
        session = session_in(service)
        assert session["endpoint_addr"] is None
        kept = ("presence_id", "address", "endpoint_kind", "vendor_session_id")
        assert [session[key] for key in kept] == [named[key] for key in kept]
        # An address that is learnt later does not go out with the old token.
        assert token(endpoint, session) is None


def test_a_new_program_in_a_workers_pane_has_no_token(
    service: SupervisionService, agy: Antigravity, endpoint: Endpoint, tmp_path: Path
) -> None:
    """A supervisor's `new` starts the program again."""
    with _serving(service, tmp_path):
        agy.start("one", SERVER)
        worker = session_in(service)
        assert token(endpoint, worker) == SERVER["ANTIGRAVITY_CSRF_TOKEN"]
        service.sessions.begin_conversation(worker["presence_id"], None, pid=1)
        assert token(endpoint, worker) is None


@pytest.mark.parametrize(
    ("parent", "registered"), [("one", "one"), (None, "one"), ("", "two")]
)
def test_a_command_registers_by_the_same_rule(
    service: SupervisionService,
    agy: Antigravity,
    tmp_path: Path,
    parent: str | None,
    registered: str,
) -> None:
    """The shell of a sub-agent names the sub-agent's conversation."""
    if parent is not None:
        agy.write_down("two", parent)
    with _serving(service, tmp_path):
        agy.start("one")
        before = session_in(service)
        agy.command("two")
        assert session_in(service)["vendor_session_id"] == registered
        assert has_ended(service, before["address"]) == (registered == "two")


@pytest.mark.parametrize("written_down", [True, False])
def test_a_shell_that_outlived_a_clear_does_not_take_the_pane_back(
    service: SupervisionService, agy: Antigravity, tmp_path: Path, written_down: bool
) -> None:
    agy.write_down("two")
    if written_down:
        agy.write_down("one")
    with _serving(service, tmp_path):
        agy.start("one", SERVER)
        agy.start("two", SERVER)
        after = session_in(service)
        assert after["vendor_session_id"] == "two"
        agy.command("one")
        assert session_in(service) == after
        # It is known to be no clear, so nothing is held back.
        assert service.events.has_push_wake_endpoint(after)
        if written_down:
            # The control: a start of the same conversation resumes it.
            agy.start("one")
            assert session_in(service)["vendor_session_id"] == "one"


@pytest.mark.parametrize(("parent", "named"), [("one", None), (None, "two")])
def test_a_command_in_a_worker_that_has_named_no_conversation(
    service: SupervisionService,
    agy: Antigravity,
    tmp_path: Path,
    parent: str | None,
    named: str | None,
) -> None:
    """A sub-agent's stop would take the wakes that wait for the worker."""
    worker = register(service, None, harness="agy")
    if parent is not None:
        agy.write_down("two", parent)
    with _serving(service, tmp_path):
        pointer = waiting_event(service, worker)
        agy.command("two")
        session = session_in(service)
        assert session["vendor_session_id"] == named
        kept = ("presence_id", "address")
        assert [session[key] for key in kept] == [worker[key] for key in kept]
        if parent is not None:
            agy.stop("two")
        # Where the parent is unknown, it is far more likely the worker's own.
        assert pointer in agy.tell("Stop", named or parent)[1]


def test_the_service_reads_the_record_in_the_home_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tmux: FakeTmux, summaries: Path
) -> None:
    home = tmp_path / "home"
    folder = home / ".gemini/antigravity-cli"
    folder.mkdir(parents=True)
    summaries.rename(folder / summaries.name)
    with closing(sqlite3.connect(folder / summaries.name)) as record, record:
        record.execute("INSERT INTO conversation_summaries VALUES ('two', 'one')")
    monkeypatch.setenv("HOME", str(home))
    service = build_service(tmp_path / "hub.sock", InMemoryStore(), tmux=tmux)
    assert service.callers.parent_of("two") == "one"
