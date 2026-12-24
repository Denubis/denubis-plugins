"""Which address a session gets: one for each conversation, whatever pane it runs in."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision import schema
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.callers import INSIDE_A_SESSION
from denubis_supervision.event_keys import Key
from denubis_supervision.mail_caller import calling_process
from denubis_supervision.mail_store import NewMessage
from denubis_supervision.protocol import Request
from denubis_supervision.service import (
    InMemoryStore,
    PostgresStore,
    SupervisionService,
)
from denubis_supervision.store_memory import InMemoryAddresses
from supervision_fake_tmux import FakeTmux
from supervision_postgres import dsn, new_schema
from test_mail_calling_session import (
    CALLER,
    PROGRAM,
    SERVER,
    SHELL,
    _run,
    processes,
)
from test_mail_store import Pause, Record, let_go_after, wait_until_blocked

if TYPE_CHECKING:
    from denubis_supervision.processes import Process
    from denubis_supervision.service import SupervisionStore

__all__ = ["processes"]


class Program:
    """A program whose `new` and first turn may tell which conversation they began."""

    capabilities = ()

    def __init__(self, tmux: FakeTmux) -> None:
        self.tmux = tmux
        self.conversation: str | None = None
        self.sent_to: list[dict[str, Any]] = []

    def _began(self) -> AdapterResult:
        named = {"thread_id": self.conversation} if self.conversation else {}
        return AdapterResult(ok=True, status="ok", payload={"pane_id": "%2"} | named)

    def spawn(self, _window: str, **_options: Any) -> AdapterResult:
        return self._began()

    def new(self, presence: dict[str, Any], **_options: Any) -> AdapterResult:
        """Start again in the pane, which gives it a new process."""
        window, pid = self.tmux.panes[presence["tmux_pane"]]
        self.tmux.panes[presence["tmux_pane"]] = (window, pid + 1000)
        return self._began()

    def send(self, presence: dict[str, Any], **_options: Any) -> AdapterResult:
        self.sent_to.append(presence)
        return self._began()


@pytest.fixture(params=["memory", "postgres"])
def store(request: pytest.FixtureRequest) -> SupervisionStore:
    if request.param == "memory":
        return InMemoryStore()
    name = new_schema()
    schema.apply_migrations(dsn(schema.ROLE_OWNER), schema=name, apply_grants=True)
    return PostgresStore(dsn(schema.ROLE_APP), schema_name=name)


@pytest.fixture
def tmux() -> FakeTmux:
    return FakeTmux(100, {f"%{pane}": ("@1", 200 + pane) for pane in range(4)})


@pytest.fixture
def program(tmux: FakeTmux) -> Program:
    return Program(tmux)


@pytest.fixture
def service(
    store: SupervisionStore, tmux: FakeTmux, program: Program
) -> SupervisionService:
    adapters = dict.fromkeys(("claude", "codex", "agy"), program)
    return SupervisionService(store, tmux=tmux, adapters=adapters)


def register(
    service: SupervisionService,
    conversation: str | None = "one",
    *,
    pane: str = "%0",
    harness: str = "codex",
    **options: Any,
) -> dict[str, Any]:
    return service.register_presence(
        harness=harness,
        project_realpath="/repo",
        tmux_pane=pane,
        vendor_session_id=conversation,
        **options,
    )


def address_row(store: SupervisionStore, address: str) -> dict[str, Any]:
    """Read an address as the record has it."""
    if isinstance(store.addresses, InMemoryAddresses):
        return store.addresses.rows[address]
    assert isinstance(store, PostgresStore)
    with store.transaction() as run:
        [row] = run("SELECT * FROM {s}.participants WHERE address = %(a)s", a=address)
    return row


def has_ended(service: SupervisionService, address: str) -> bool:
    return address_row(service.store, address)["ended_at"] is not None


def link(service: SupervisionService, worker: dict[str, Any]) -> str:
    """Let the session of pane %3 supervise this one."""
    # Only another program's session may be given a grant.
    harness = "codex" if worker["harness"] == "claude" else "claude"
    owner = register(service, "the supervisor's", pane="%3", harness=harness)
    instance = service.start_supervisor_instance(
        owner["presence_id"], granted_by="human"
    )
    edge = service.bind_edge(
        instance["instance_id"], worker["presence_id"], mandate="execute"
    )
    return str(edge["edge_id"])


SAME, OTHER = True, False


@pytest.mark.parametrize(
    ("conversations", "place", "registration_and_address"),
    [
        pytest.param(("one", "one"), None, (SAME, SAME), id="again in its pane"),
        pytest.param(("one", None), None, (SAME, SAME), id="a command names nothing"),
        pytest.param(
            (None, "one"), None, (SAME, SAME), id="the conversation is learnt"
        ),
        pytest.param((None, None), None, (SAME, SAME), id="still not known"),
        pytest.param(("one", "two"), None, (OTHER, OTHER), id="another conversation"),
        pytest.param(("one", "one"), "pane", (OTHER, SAME), id="resumed elsewhere"),
        pytest.param(("one", "two"), "pane", (OTHER, OTHER), id="another, elsewhere"),
        pytest.param((None, None), "pane", (OTHER, OTHER), id="two that name nothing"),
        pytest.param(("one", "one"), "window", (OTHER, SAME), id="its pane moved"),
        pytest.param(("one", None), "window", (OTHER, SAME), id="moved, names nothing"),
        pytest.param((None, None), "window", (OTHER, SAME), id="moved, never known"),
        pytest.param((None, "one"), "window", (OTHER, SAME), id="moved, then learnt"),
        pytest.param(("one", "one"), "process", (OTHER, SAME), id="a new pane process"),
        pytest.param(("one", None), "process", (OTHER, OTHER), id="replaced, unnamed"),
        pytest.param(("one", "one"), "program", (OTHER, OTHER), id="another program"),
        pytest.param(("one", None), "program", (OTHER, OTHER), id="another, unnamed"),
    ],
)
def test_the_address_of_a_second_registration(
    service: SupervisionService,
    tmux: FakeTmux,
    conversations: tuple[str | None, str | None],
    place: str | None,
    registration_and_address: tuple[bool, bool],
) -> None:
    first, second = conversations
    before = register(service, first)
    if place == "window":
        tmux.panes["%0"] = ("@7", 200)
    if place == "process":
        tmux.panes["%0"] = ("@1", 999)
    after = register(
        service,
        second,
        pane="%1" if place == "pane" else "%0",
        harness="agy" if place == "program" else "codex",
    )
    assert registration_and_address == (
        after["presence_id"] == before["presence_id"],
        after["address"] == before["address"],
    )
    stored = service.store.get_presence(after["presence_id"])
    assert stored is not None and stored["address"] == after["address"]
    # Only a clear ends an address.
    assert not has_ended(service, before["address"])


def test_a_worker_keeps_its_address_when_its_start_hook_names_the_conversation(
    service: SupervisionService,
) -> None:
    owner = register(service, "the supervisor's", pane="%3", harness="claude")
    spawned = service.workers.handle_spawn_worker(
        {"harness": "claude", "cwd": "/repo"}, caller_presence_id=owner["presence_id"]
    )
    worker = service.store.get_presence(spawned["supervisee_presence_id"])
    assert worker is not None and worker["vendor_session_id"] is None
    hook = register(service, pane="%2", harness="claude")
    assert hook["presence_id"] == worker["presence_id"]
    assert hook["address"] == worker["address"]
    # From now on it is the conversation's.
    elsewhere = register(service, pane="%1", harness="claude")
    assert elsewhere["address"] == worker["address"]


def test_a_worker_keeps_its_address_when_its_first_turn_names_the_conversation(
    service: SupervisionService, program: Program
) -> None:
    worker = register(service, None, endpoint_addr="a.sock")
    edge = link(service, worker)
    program.conversation = "one"
    service.create_dispatch(edge, mandate="execute", subject="s", prompt_text="p")
    after = service.store.get_presence(worker["presence_id"])
    assert after is not None and after["vendor_session_id"] == "one"
    assert after["address"] == worker["address"]
    # From now on it is the conversation's.
    assert register(service, pane="%1")["address"] == worker["address"]


def test_a_session_that_learns_a_known_conversation_takes_its_address(
    service: SupervisionService,
) -> None:
    known = register(service)
    worker = register(service, None, pane="%1")
    edge = link(service, worker)
    after = register(service, "one", pane="%1")
    assert after["presence_id"] == worker["presence_id"]
    assert after["address"] == known["address"]
    assert has_ended(service, worker["address"])
    assert not has_ended(service, known["address"])
    assert service.binding.require_active_edge(edge)["edge_id"] == edge


@pytest.mark.parametrize("known", ["one", None])
@pytest.mark.parametrize("harness", ["claude", "codex", "agy"])
def test_new_in_the_pane_of_a_worker(
    service: SupervisionService, program: Program, harness: str, known: str | None
) -> None:
    """The registration stays, and with it the link and all that belongs to the link."""
    worker = register(service, known, harness=harness, endpoint_addr="a.sock")
    edge = link(service, worker)
    grant = service.grant_approval_mandate(
        edge,
        task_statement="t",
        cwd_root="/repo",
        expires_at="2999-01-01T00:00:00Z",
        granted_by="human",
    )
    service.record_event(
        producer_key="ask", kind="permission_request", presence_id=worker["presence_id"]
    )

    # Codex names its new conversation and keeps its server. The others do neither.
    program.conversation = "two" if harness == "codex" else None
    server = "a.sock" if harness == "codex" else None
    assert service.workers.handle_new_session({"edge_id": edge, "cwd": "/other"})["ok"]
    begun = service.store.get_presence(worker["presence_id"])
    assert begun is not None and begun["ended_at"] is None
    assert begun["pid"] == worker["pid"] + 1000
    assert begun["project_realpath"] == "/other"
    assert begun["vendor_session_id"] == program.conversation
    assert begun["endpoint_addr"] == server
    assert has_ended(service, worker["address"])
    # Without a conversation, nobody can see the new address.
    row = address_row(service.store, begun["address"])
    assert (row["conversation_id"], row["ended_at"]) == (program.conversation, None)

    hook = register(
        service, "two", harness=harness, endpoint_addr="b.sock", source="startup"
    )
    assert hook["presence_id"] == worker["presence_id"]
    assert hook["address"] == begun["address"]
    assert address_row(service.store, hook["address"])["conversation_id"] == "two"

    sent = service.create_dispatch(
        edge, mandate="execute", subject="s", prompt_text="p"
    )
    assert sent["delivery_state"] == "confirmed"
    [reached] = program.sent_to
    assert (reached["vendor_session_id"], reached["endpoint_addr"]) == ("two", "b.sock")
    grants = service.store.list_active_approval_mandates_for_edge(edge)
    assert [row["mandate_id"] for row in grants] == [grant["mandate_id"]]
    events = service.store.list_events_for_edge(edge, limit=10)
    assert "ask" in [event["producer_key"] for event in events]


def test_an_ended_address_that_is_given_a_conversation_takes_mail_again(
    service: SupervisionService,
) -> None:
    """It ends after 30 days without a conversation, and its session can still run."""
    unnamed = register(service, None)
    service.store.addresses.end(unnamed["address"])
    named = register(service)
    assert named["address"] == unnamed["address"]
    assert not has_ended(service, named["address"])


def test_a_clear_ends_the_address_until_its_conversation_is_resumed(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    _run(processes, "codex")
    cleared = register(service)
    after = register(service, "two", source="clear")
    assert after["address"] != cleared["address"]
    assert has_ended(service, cleared["address"])
    # A hook that is sent again ends nothing more.
    assert register(service, "two", source="clear")["address"] == after["address"]
    assert not has_ended(service, after["address"])

    resumed = register(service, pane="%1", source="resume")
    assert resumed["address"] == cleared["address"]
    assert not has_ended(service, cleared["address"])


@pytest.mark.parametrize("source", [None, "startup", "resume", "compact", "fork"])
def test_no_other_start_ends_an_address(
    service: SupervisionService, processes: dict[int, Process], source: str | None
) -> None:
    """The conversation that the pane had before can still be resumed."""
    _run(processes, "codex")
    before = register(service)
    after = register(service, "two", source=source)
    assert after["address"] != before["address"]
    assert not has_ended(service, before["address"])


@pytest.mark.parametrize("caller", ["in another pane", "unknown"])
def test_a_clear_from_elsewhere_ends_no_address(
    service: SupervisionService, processes: dict[int, Process], caller: str
) -> None:
    _run(processes, "codex")
    pane = "%1" if caller == "in another pane" else "%0"
    own, before = register(service, "its own"), register(service, pane=pane)
    with calling_process.set(None if caller == "unknown" else CALLER):
        after = register(service, "two", pane=pane, source="clear")
    assert after["address"] != before["address"]
    replaced = service.store.get_presence(before["presence_id"])
    assert replaced is not None and replaced["ended_at"] is not None
    assert not has_ended(service, before["address"])
    assert not has_ended(service, own["address"])


def stop(
    service: SupervisionService, conversation: str, pane: str | None = "%0"
) -> Any:
    """Record a stop as the hooks report it. One without a pane describes nothing."""
    told: dict[str, Any] = {
        "producer_key": f"codex:{conversation}:stop:{pane}",
        "kind": "stop",
        "vendor_session_id": conversation,
    }
    if pane is not None:
        told["registration"] = {
            "harness": "codex",
            "project_realpath": "/repo",
            "tmux_pane": pane,
            "vendor_session_id": conversation,
        }
    return service.handle_request(Request(method="record_event", params=told))


def test_a_stop_of_another_conversation_is_a_clear_that_was_missed(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    _run(processes, "codex")
    before = register(service)
    recorded = stop(service, "two")
    assert recorded.ok, recorded.error
    after = service.store.get_presence(recorded.result["presence_id"])
    assert after is not None and after["vendor_session_id"] == "two"
    assert after["address"] != before["address"]
    assert has_ended(service, before["address"])


def test_a_stop_teaches_a_registration_its_conversation(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    """The service missed the start, and nothing was cleared."""
    _run(processes, "codex")
    before = register(service, None)
    assert stop(service, "one").ok
    after = service.store.get_presence(before["presence_id"])
    assert after is not None and after["vendor_session_id"] == "one"
    assert after["address"] == before["address"]
    assert not has_ended(service, before["address"])


def test_a_stop_of_the_registered_conversation_registers_nothing(
    service: SupervisionService,
    processes: dict[int, Process],
    tmux: FakeTmux,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nearly every stop is one, so it may cost no question to tmux and no lock."""
    _run(processes, "codex")
    presence_id = register(service)["presence_id"]
    before = service.store.get_presence(presence_id)
    asked: list[str] = []
    query = tmux.query_pane
    monkeypatch.setattr(
        tmux, "query_pane", lambda pane: asked.append(pane) or query(pane)
    )
    assert stop(service, "one", pane=None).ok
    plain = asked.copy()
    asked.clear()
    assert stop(service, "one").ok
    assert asked == plain
    # Registering would have set the time at which it was last seen.
    assert service.store.get_presence(presence_id) == before


def test_a_late_stop_does_not_bring_an_ended_conversation_back(
    service: SupervisionService, processes: dict[int, Process], program: Program
) -> None:
    """Codex completes the turn that ran when its worker was given a `new`."""
    _run(processes, "codex")
    worker = register(service, endpoint_addr="a.sock")
    edge = link(service, worker)
    program.conversation = "two"
    assert service.workers.handle_new_session({"edge_id": edge, "cwd": "/repo"})["ok"]
    begun = service.store.get_presence(worker["presence_id"])
    assert begun is not None
    processes[begun["pid"]] = replace(processes[SHELL], pid=begun["pid"])
    processes[PROGRAM] = replace(processes[PROGRAM], parent=begun["pid"])
    assert not stop(service, "one").ok
    assert service.store.get_presence(worker["presence_id"]) == begun
    assert has_ended(service, worker["address"])
    assert service.binding.require_active_edge(edge)["edge_id"] == edge
    # The control: a conversation that has not ended is a clear that was missed.
    assert stop(service, "three").ok
    after = service.store.get_presence(worker["presence_id"])
    assert after is not None and after["ended_at"] is not None


def command(service: SupervisionService, conversation: str) -> dict[str, Any]:
    """Run a command in a conversation's shell. Give the session that it acts for."""
    params = {
        "caller_harness": "codex",
        "caller_tmux_pane": "%0",
        "caller_vendor_session_id": conversation,
        "caller_cwd": "/repo",
    }
    answer, presence_id = service.handle_request_with_context(
        Request(method="ping", params=params)
    )
    assert answer.ok, answer.error
    assert presence_id is not None
    session = service.store.get_presence(presence_id)
    assert session is not None
    return session


def test_a_command_before_the_first_stop_finds_the_clear_that_was_missed(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    _run(processes, "codex")
    before = register(service)
    after = command(service, "two")
    assert after["vendor_session_id"] == "two"
    assert after["address"] != before["address"]
    assert has_ended(service, before["address"])
    # The stop after it has nothing more to find.
    assert stop(service, "two").result["presence_id"] == after["presence_id"]


def test_a_command_from_outside_the_pane_ends_no_address(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    _run(processes, "codex")
    before = register(service)
    with calling_process.set(None):
        assert command(service, "two")["vendor_session_id"] == "two"
    assert not has_ended(service, before["address"])


@pytest.mark.parametrize("shell", ["below the program", "left without a parent"])
@pytest.mark.parametrize("after", ["a clear", "a new program"])
def test_a_shell_that_outlived_its_conversation_does_not_take_the_pane_back(
    service: SupervisionService,
    processes: dict[int, Process],
    after: str,
    shell: str,
) -> None:
    _run(processes, "codex")
    ended = register(service)
    if after == "a clear":
        register(service, "two", source="clear")
    else:
        # A supervisor's `new`. The start hook has not named the conversation yet.
        service.sessions.begin_conversation(ended["presence_id"], None, pid=SHELL)
    [running] = service.store.list_active_presences()
    with calling_process.set(CALLER if shell == "below the program" else None):
        assert command(service, "one") == running
    assert service.store.list_active_presences() == [running]
    assert has_ended(service, ended["address"])
    assert not has_ended(service, running["address"])


def register_as_codexw_does(service: SupervisionService, pane: str) -> Any:
    """Send the request of `codexw`, which it makes whatever its arguments are."""
    told = {
        "harness": "codex",
        "project_realpath": "/repo",
        "tmux_server_pid": 100,
        "tmux_window": "@1",
        "tmux_pane": pane,
        "pid": 1,
        "endpoint_kind": "codex_rpc",
        "endpoint_addr": "/tmp/codexw.sock",
        "vendor_session_id": None,
        "capabilities": [],
    }
    return service.handle_request(Request(method="register_presence", params=told))


def start_inside(processes: dict[int, Process], *programs: str) -> None:
    """Put the caller below these programs, each started by the one before it."""
    parent = SHELL
    for pid, program in enumerate(programs, start=400):
        row = replace(processes[SHELL], pid=pid, parent=parent, start_time=pid)
        processes[pid] = replace(row, name=program, command=(program,))
        parent = pid
    processes[CALLER] = replace(processes[CALLER], parent=parent)


@pytest.mark.parametrize("asks", ["to register", "a command"])
@pytest.mark.parametrize(
    "programs",
    [("claude", "bash"), ("codex", "bash", "codex"), ("agy", "sh", "claude")],
)
def test_a_program_inside_a_session_does_not_take_its_pane(
    service: SupervisionService,
    processes: dict[int, Process],
    programs: tuple[str, ...],
    asks: str,
) -> None:
    """As when a helper of a Claude session ran `codexw --version` in its shell."""
    session = register(service, harness=programs[0])
    edge = link(service, session)
    before = service.store.list_active_presences()
    start_inside(processes, *programs)
    if asks == "to register":
        answer = register_as_codexw_does(service, "%0")
    else:
        params = {"caller_harness": "codex", "caller_tmux_pane": "%0"}
        params["caller_vendor_session_id"] = "two"
        answer = service.handle_request(Request(method="ping", params=params))
    assert answer.error is not None
    assert (answer.error.code, answer.error.message) == ("refused", INSIDE_A_SESSION)
    assert service.store.list_active_presences() == before
    assert service.binding.require_active_edge(edge)["edge_id"] == edge
    assert not has_ended(service, session["address"])


@pytest.mark.parametrize(
    ("programs", "pane"),
    [
        pytest.param((), "%0", id="from the shell, after the program was quit"),
        pytest.param(("claude", "bash"), "%1", id="a supervisor names another pane"),
        pytest.param(("codex",), "%0", id="the program of the pane"),
        # A window of Codex 0.180.0 is two processes, seen on 2026-12-25.
        pytest.param(("codex", "codex"), "%0", id="with its server below it"),
    ],
)
def test_who_still_registers_a_pane(
    service: SupervisionService,
    processes: dict[int, Process],
    programs: tuple[str, ...],
    pane: str,
) -> None:
    register(service, harness="claude")
    start_inside(processes, *programs)
    answer = register_as_codexw_does(service, pane)
    assert answer.ok, answer.error
    assert (answer.result["harness"], answer.result["tmux_pane"]) == ("codex", pane)


def test_an_agent_that_opened_the_pane_does_not_keep_its_program_out(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    """A teammate or a worker runs in a pane of its own, below no other session."""
    register(service, harness="claude")
    opener = replace(processes[SERVER], pid=50, name="claude", command=("claude",))
    processes[50] = opener
    processes[SERVER] = replace(processes[SERVER], parent=50)
    start_inside(processes, "codex")
    assert register_as_codexw_does(service, "%0").ok


class Inbox:
    """A supervisor that is told by push."""

    def __init__(self) -> None:
        self.told: list[tuple[str, str]] = []

    def wake(self, presence: dict[str, Any], *, pointer: str) -> AdapterResult:
        self.told.append((presence["presence_id"], pointer))
        return AdapterResult(ok=True, status="woken")


@pytest.fixture
def inbox() -> Inbox:
    return Inbox()


@pytest.fixture
def pushing(
    store: SupervisionStore, tmux: FakeTmux, inbox: Inbox
) -> SupervisionService:
    return SupervisionService(
        store, tmux=tmux, adapters={"claude": inbox}, sync_push_wake=True
    )


def supervise(service: SupervisionService, worker: dict[str, Any]) -> tuple[str, str]:
    """Link a worker to a supervisor that can be woken. Name the link and the latter."""
    edge = link(service, worker)
    owner = register(
        service,
        "the supervisor's",
        pane="%3",
        harness="claude",
        endpoint_kind="claude_inbox",
        endpoint_addr="/tmp/inbox.sock",
    )
    return edge, str(owner["presence_id"])


@pytest.mark.parametrize(
    "by",
    [
        "a clear",
        "another program",
        "a move of its pane",
        "a move that the service notices",
    ],
)
def test_a_supervisor_is_told_once_that_its_link_has_ended(
    pushing: SupervisionService,
    processes: dict[int, Process],
    tmux: FakeTmux,
    inbox: Inbox,
    by: str,
) -> None:
    """No later event of the worker would tell it: they belong to no link."""
    start_inside(processes, "codex")
    edge, owner = supervise(pushing, register(pushing))
    assert inbox.told == []
    if by == "a clear":
        register(pushing, "two", source="clear")
    if by == "another program":
        start_inside(processes, "agy")
        register(pushing, "two", harness="agy")
    if by == "a move of its pane":
        tmux.panes["%0"] = ("@7", SHELL)
        register(pushing)
    if by == "a move that the service notices":
        tmux.panes["%0"] = ("@7", SHELL)
        pushing.reconcile_live_panes()
    ended = pushing.store.get_edge(edge)
    assert ended is not None and ended["retired_at"] is not None
    [(told, pointer)] = inbox.told
    assert told == owner
    assert f" edge={edge} kind=link_ended " in pointer
    # It was told, so its next stop says nothing.
    stopped = pushing.record_event(
        producer_key="the supervisor's stop", kind="stop", presence_id=owner
    )
    assert "pending_wake" not in stopped
    assert len(inbox.told) == 1


@pytest.mark.parametrize(
    "case", ["a read-only review", "no supervisor", "a supervisor that was replaced"]
)
def test_nobody_is_told_of_these_links(
    pushing: SupervisionService,
    processes: dict[int, Process],
    tmux: FakeTmux,
    inbox: Inbox,
    case: str,
) -> None:
    start_inside(processes, "codex")
    worker = register(pushing)
    edge, _owner = supervise(pushing, worker)
    if case == "a read-only review":
        # Its own ending tells the supervisor.
        pushing.events.record_resolved_event(
            producer_key=Key.REVIEW_START.build(edge),
            kind="session_start",
            resolved_presence=worker["presence_id"],
            edge_id=edge,
        )
    if case == "no supervisor":
        tmux.kill_pane("%3")
    if case == "a supervisor that was replaced":
        register(pushing, "another", pane="%3", harness="claude")
    else:
        register(pushing, "two", source="clear")
    ended = pushing.store.get_edge(edge)
    assert ended is not None and ended["retired_at"] is not None
    assert inbox.told == []
    kinds = {row["kind"] for row in pushing.store.list_events_for_edge(edge, limit=10)}
    assert kinds <= {"session_start"}


@pytest.mark.parametrize("caller", ["in another pane", "another program", "unknown"])
def test_a_stop_from_elsewhere_reaches_no_registration(
    service: SupervisionService, processes: dict[int, Process], caller: str
) -> None:
    _run(processes, "claude" if caller == "another program" else "codex")
    pane = "%1" if caller == "in another pane" else "%0"
    with calling_process.set(None):
        before = [register(service, "its own"), register(service, pane=pane)]
    active = service.store.list_active_presences()
    with calling_process.set(None if caller == "unknown" else CALLER):
        assert not stop(service, "two", pane).ok
    assert service.store.list_active_presences() == active
    for row in before:
        assert not has_ended(service, row["address"])


@pytest.mark.live
@pytest.mark.parametrize("names", ["neither", "the second names none yet"])
def test_two_panes_that_register_one_conversation_at_once(names: str) -> None:
    """The second waits for the first, and gets the address that the first made."""
    record = Record(new_schema())
    record.migrate()
    first, second = "ag-aaaaaaaaaa", "ag-bbbbbbbbbb"
    if names != "neither":
        record.store().addresses.create(second, "codex")
    pause = Pause()
    with let_go_after(pause) as pool:
        one = pool.submit(
            record.store(pause.store()).addresses.of_conversation,
            *("codex", "one", first),
        )
        assert pause.reached.wait(30), one
        two = pool.submit(
            record.store().addresses.of_conversation, *("codex", "one", second)
        )
        wait_until_blocked(record, two)
        pause.go.set()
        assert (one.result(30), two.result(30)) == (first, first)


@pytest.mark.live
def test_a_registration_does_not_wait_for_a_send_to_its_address(tmux: FakeTmux) -> None:
    record = Record(new_schema())
    record.migrate()
    service = SupervisionService(record.store(), tmux=tmux)
    sender, recipient = register(service, "a"), register(service, "b", pane="%1")
    mail = NewMessage(
        message_id="m-aaaaaaa2",
        sender=sender["address"],
        to=(recipient["address"],),
        subject="s",
        body="b",
    )
    pause = Pause()
    with let_go_after(pause) as pool:
        sending = pool.submit(record.mail(pause.store()).send, mail)
        assert pause.reached.wait(30), sending
        resumed = pool.submit(register, service, "b", pane="%2").result(30)
        assert not sending.done()
        assert resumed["address"] == recipient["address"]
        pause.go.set()
        assert sending.result(30).recipients == [recipient["address"]]
