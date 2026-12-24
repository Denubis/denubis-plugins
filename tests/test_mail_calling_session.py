"""The service finds the session a request comes from, whatever the request says."""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import socket
import subprocess
import sys
import threading
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision import mail_text, schema
from denubis_supervision import processes as process_table
from denubis_supervision.adapters.agy import AgyAdapter
from denubis_supervision.build import EphemeralSecretStore
from denubis_supervision.client import SupervisionClient
from denubis_supervision.daemon import SupervisionDaemon
from denubis_supervision.delivery import caller_gone
from denubis_supervision.mail_caller import calling_process
from denubis_supervision.operation import Caller, Operation
from denubis_supervision.process_owner import ProcessOwner
from denubis_supervision.processes import Process, read_process
from denubis_supervision.protocol import ErrorCode, Request, Response, encode_message
from denubis_supervision.requests import OPERATIONS
from denubis_supervision.service import (
    InMemoryStore,
    PostgresStore,
    SupervisionService,
)
from supervision_fake_tmux import FakeTmux
from supervision_postgres import dsn, new_schema

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator
    from pathlib import Path

    from denubis_supervision.service import SupervisionStore

SERVER, SHELL, PROGRAM, CALLER = 100, 200, 300, 900
WHO = "mail_who"


class Answering(SupervisionService):
    """Answer one request that mail could make: whose session is this?"""

    def who(self, presence_id: str | None) -> dict[str, Any]:
        return {"session": presence_id}


@pytest.fixture(autouse=True)
def who(monkeypatch: pytest.MonkeyPatch) -> None:
    row = Operation("who", arguments="caller", caller=Caller.CALLING_PROCESS)
    monkeypatch.setitem(OPERATIONS, WHO, row)


@pytest.fixture
def processes(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[int, Process]]:
    """A tmux server, the shell of its pane %0, a program, and the program's command."""
    table: dict[int, Process] = {}
    parent = 0
    for pid, name in {
        SERVER: "tmux: server",
        SHELL: "fish",
        PROGRAM: "claude",
        CALLER: "python3",
    }.items():
        table[pid] = Process(pid, parent, pid, pid, "S", True, pid, name, (name,))
        parent = pid

    def read(pid: int, *, with_command: bool = False) -> Process | None:
        del with_command
        return table.get(pid)

    monkeypatch.setattr(process_table, "read_process", read)
    with calling_process.set(CALLER):
        yield table


@pytest.fixture(params=["memory", "postgres"])
def store(request: pytest.FixtureRequest) -> SupervisionStore:
    if request.param == "memory":
        return InMemoryStore()
    owner, name = dsn(schema.ROLE_OWNER), new_schema()
    schema.apply_migrations(owner, schema=name)
    return PostgresStore(owner, schema_name=name)


@pytest.fixture
def service(store: SupervisionStore, tmp_path: Path) -> SupervisionService:
    return Answering(
        store,
        tmux=FakeTmux(SERVER, {"%0": ("@1", SHELL), "%1": ("@1", 201)}),
        adapters={"agy": AgyAdapter(secret_store=EphemeralSecretStore())},
        process_owner=ProcessOwner(tmp_path / "owned"),
    )


def _register(service: SupervisionService, harness: str, pane: str = "%0") -> str:
    row = service.register_presence(
        harness=harness,
        project_realpath="/repo",
        tmux_pane=pane,
        vendor_session_id=f"{harness}-conversation",
    )
    return str(row["presence_id"])


def _run(processes: dict[int, Process], program: str, *words: str) -> None:
    """Let another program stand between the pane's shell and the command."""
    processes[PROGRAM] = replace(
        processes[PROGRAM], name=program, command=(program, *words)
    )


def _ask(service: SupervisionService, **params: Any) -> Response:
    return service.handle_request(Request(method=WHO, params=params))


def _assert_no_address(response: Response) -> None:
    assert response.error is not None
    assert response.error.code == ErrorCode.REFUSED
    assert response.error.message == mail_text.NO_ADDRESS


@pytest.mark.parametrize("harness", ["claude", "codex", "agy"])
def test_a_command_below_a_pane_is_its_sessions(
    service: SupervisionService, processes: dict[int, Process], harness: str
) -> None:
    other = _register(service, "claude", "%1")
    session = _register(service, harness)
    _run(processes, harness)
    before = service.store.list_active_presences()
    # What the request says about its caller decides nothing.
    answer = service.handle_request(
        Request(
            method=WHO,
            params={"caller_tmux_pane": "%1", "caller_harness": "claude"},
            caller_presence_id=other,
        )
    )
    assert answer.result == {"session": session}
    assert service.store.list_active_presences() == before


def test_a_session_whose_pane_moved_to_another_window(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    session = _register(service, "claude")
    assert isinstance(service.sessions.tmux, FakeTmux)
    service.sessions.tmux.panes["%0"] = ("@7", SHELL)
    before = service.store.list_active_presences()
    assert _ask(service).result == {"session": session}
    assert service.store.list_active_presences() == before


def test_codex_exec_in_a_codex_pane_writes_as_that_session(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    session = _register(service, "codex")
    _run(processes, "codex")
    nested = Process(400, PROGRAM, 400, 400, "S", False, 4, "codex", ("codex", "exec"))
    processes[400] = nested
    processes[CALLER] = replace(processes[CALLER], parent=nested.pid)
    assert _ask(service, caller_vendor_session_id="its-own").result == {
        "session": session
    }


def test_another_program_in_the_pane_has_no_address(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    """`codex exec` below Claude: the nearest program is not the pane's session."""
    _register(service, "claude")
    assert _ask(service).ok
    nested = Process(400, PROGRAM, 400, 400, "S", False, 4, "codex", ("codex", "exec"))
    processes[400] = nested
    processes[CALLER] = replace(processes[CALLER], parent=nested.pid)
    before = service.store.list_active_presences()
    _assert_no_address(
        _ask(service, caller_harness="codex", caller_tmux_pane="%0", caller_cwd="/")
    )
    assert service.store.list_active_presences() == before


@pytest.mark.parametrize(
    "case", ["no session", "session ended", "no connection", "gone"]
)
def test_a_caller_without_a_session_has_no_address(
    service: SupervisionService, processes: dict[int, Process], case: str
) -> None:
    pid: int | None = CALLER
    if case != "no session":
        session = _register(service, "claude")
        assert _ask(service).ok
        if case == "session ended":
            service.store.end_review_presence(session, "2026-12-24T00:00:00Z")
    if case == "no connection":
        pid = None
    with calling_process.set(pid), caller_gone.set(lambda: case == "gone"):
        _assert_no_address(_ask(service))


@pytest.fixture
def in_the_shell(processes: dict[int, Process]) -> None:
    """The human's command, in a pane whose program was quit or suspended."""
    processes[CALLER] = replace(processes[CALLER], parent=SHELL)


@pytest.mark.usefixtures("in_the_shell")
def test_the_human_has_an_address_and_no_registration(
    service: SupervisionService, tmp_path: Path
) -> None:
    _register(service, "claude")
    before = service.store.list_active_presences()
    params = {
        "caller_harness": "agy",
        "caller_tmux_pane": "%0",
        "caller_vendor_session_id": "claude-conversation",
        "caller_endpoint_addr": "127.0.0.1:4000",
        "antigravity_csrf_token": "the-token",
    }
    request = Request(method=WHO, params=params)
    daemon = SupervisionDaemon(tmp_path / "hub.sock", service)
    answer = daemon.process_raw_line(encode_message(request).encode())
    assert answer.result == {"session": "human", "reader": "human"}
    assert service.store.list_active_presences() == before
    assert service.handle_request_with_context(request)[1] is None


@pytest.mark.usefixtures("in_the_shell")
def test_a_caller_that_has_gone_is_not_the_human(service: SupervisionService) -> None:
    """Its number may by now be that of a command in the human's shell."""
    assert _ask(service).ok
    with caller_gone.set(lambda: True):
        _assert_no_address(_ask(service))


def test_no_request_can_claim_to_be_the_humans(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    _run(processes, "claude")
    claims = {"reader": "human", "caller_harness": "human", "human": True}
    request = Request(method=WHO, params=claims, caller_presence_id="human")
    _assert_no_address(service.handle_request(request))
    other = service.handle_request(Request(method="doctor", caller_presence_id="human"))
    assert "reader" not in (other.result or {})


def test_a_pane_that_closed_does_not_lend_its_number(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    """The registration stays until somebody looks, and the system reuses numbers."""
    _register(service, "claude")
    assert _ask(service).ok
    service.sessions.tmux.kill_pane("%0")
    before = service.store.list_active_presences()
    assert len(before) == 1
    _assert_no_address(_ask(service))
    assert service.store.list_active_presences() == before


def test_a_dead_pane_that_tmux_keeps_does_not_lend_its_number(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    """With `remain-on-exit` tmux still names the process that has gone."""
    _register(service, "claude")
    assert _ask(service).ok
    elsewhere = replace(processes[SERVER], pid=150, name="sshd", command=("sshd",))
    processes[150] = elsewhere
    processes[SHELL] = replace(processes[SHELL], parent=150, start_time=999)
    _assert_no_address(_ask(service))


@pytest.fixture
def app_server(
    service: SupervisionService, processes: dict[int, Process]
) -> Iterator[Process]:
    """A Codex server that the service started, and the caller below it."""
    child = service.process_owner.start(["sleep", "60"], kind="codex_app_server")
    child.set_presence(_register(service, "codex"))
    found = read_process(child.pid)
    assert found is not None
    server = replace(found, parent=0, name="codex", command=("codex", "app-server"))
    processes[server.pid] = server
    processes[CALLER] = replace(processes[CALLER], parent=server.pid)
    yield server
    service.process_owner.stop(child)


def test_a_command_below_a_server_that_the_service_started(
    service: SupervisionService, app_server: Process
) -> None:
    [session] = service.store.list_active_presences()
    assert _ask(service).result == {"session": session["presence_id"]}


def test_a_server_that_outlived_the_service_that_started_it(
    service: SupervisionService, app_server: Process, tmp_path: Path
) -> None:
    """A service that is killed leaves its servers running and their records."""
    [session] = service.store.list_active_presences()
    (tmp_path / "owned" / "broken.owner.json").write_text("{")
    restarted = Answering(
        service.store,
        tmux=service.sessions.tmux,
        process_owner=ProcessOwner(tmp_path / "owned"),
    )
    assert _ask(restarted).result == {"session": session["presence_id"]}


@pytest.mark.parametrize("change", ["another server", "a reused number"])
def test_a_command_below_a_server_that_is_not_the_services(
    service: SupervisionService,
    processes: dict[int, Process],
    app_server: Process,
    change: str,
) -> None:
    if change == "another server":
        processes[500] = replace(app_server, pid=500)
        processes[CALLER] = replace(processes[CALLER], parent=500)
    else:
        later = replace(app_server, start_time=app_server.start_time + 1)
        processes[app_server.pid] = later
    _assert_no_address(_ask(service))


def test_a_window_opened_with_plain_codex_is_told_what_to_do(
    service: SupervisionService, processes: dict[int, Process]
) -> None:
    """The first window's pane is above the shared server, and still not found."""
    _register(service, "codex")
    _run(processes, "codex")
    assert _ask(service).ok
    _run(processes, "codex", "app-server", "--listen", "unix://", "--managed-daemon")
    assert service.callers.calling_session() is None
    refused = _ask(service).error
    assert refused is not None
    assert (refused.code, refused.message) == ("refused", mail_text.PLAIN_CODEX)


@pytest.mark.parametrize("reported", ["agy-conversation", "a-sub-agents", None])
def test_only_the_registered_conversation_brings_a_route(
    service: SupervisionService,
    processes: dict[int, Process],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reported: str | None,
) -> None:
    """Antigravity gives its server's address and token to commands and to no hook."""
    session = _register(service, "agy")
    _run(processes, "agy")
    before = service.store.get_presence(session)
    woken: list[str] = []
    monkeypatch.setattr(service.events, "resume_wakes", woken.append)
    daemon = SupervisionDaemon(tmp_path / "hub.sock", service)
    params = {
        "caller_harness": "agy",
        "caller_tmux_pane": "%0",
        "caller_vendor_session_id": reported,
        "caller_endpoint_kind": "agy_agentapi",
        "caller_endpoint_addr": "127.0.0.1:4000",
        "antigravity_csrf_token": "the-token",
        "antigravity_project_id": "the-project",
    }
    line = encode_message(Request(method=WHO, params=params)).encode()
    response = daemon.process_raw_line(line)
    assert response.result == {"session": session}
    after = service.store.get_presence(session)
    assert before is not None and after is not None
    token = daemon.secret_store.get(session, "antigravity_csrf_token")
    if reported == "agy-conversation":
        assert after.pop("endpoint_addr") == "127.0.0.1:4000"
        assert before.pop("endpoint_addr") is None
        assert after.pop("seen_at") >= before.pop("seen_at")
        assert token == "the-token"
        # What waited for a route is sent: once for the address, once for the token.
        assert woken == [session, session]
    else:
        assert token is None
        assert woken == []
    assert after == before
    assert "the-token" not in json.dumps([response.to_dict(), after])


@contextlib.contextmanager
def _serving(service: SupervisionService, folder: Path) -> Generator[str]:
    """Answer requests on a real socket, and give its path."""
    daemon = SupervisionDaemon(folder / "run" / "hub.sock", service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    assert daemon.wait_until_ready()
    try:
        yield str(daemon.socket_path)
    finally:
        daemon.shutdown()
        thread.join(timeout=5)


def test_a_system_that_does_not_name_the_calling_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """macOS has no such constant. Supervision works there, and mail refuses."""
    monkeypatch.delattr(socket, "SO_PEERCRED")
    service = Answering(
        InMemoryStore(), tmux=FakeTmux(os.getpid(), {"%0": ("@1", os.getpid())})
    )
    session = _register(service, "claude")
    with _serving(service, tmp_path) as socket_path:
        client = SupervisionClient(socket_path)
        listed = client.call("list_workers", caller_presence_id=session)
        assert listed.ok, listed.error
        _assert_no_address(client.call(WHO, caller_presence_id=session))


def test_the_number_of_the_caller_comes_from_the_connection(
    tmp_path: Path,
) -> None:
    """A real program in a pane, whose command claims to be another session."""
    tmux = FakeTmux(os.getpid(), {"%1": ("@1", 1)})
    service = Answering(InMemoryStore(), tmux=tmux)
    other = _register(service, "claude", "%1")
    claude = tmp_path / "claude"
    claude.symlink_to("/bin/sh")
    ask = (
        "import json, sys; from denubis_supervision.client import SupervisionClient; "
        "reply = SupervisionClient(sys.argv[1]).call(sys.argv[2], "
        "{'caller_tmux_pane': '%1', 'pid': 1}, caller_presence_id=sys.argv[3]); "
        "print(json.dumps(reply.to_dict()))"
    )
    with _serving(service, tmp_path) as socket_path:
        command = shlex.join([sys.executable, "-c", ask, socket_path, WHO, other])
        with subprocess.Popen(
            [str(claude), "-c", f"read -r go; {command}; exit"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as program:
            tmux.panes["%0"] = ("@1", program.pid)
            session = _register(service, "claude")
            printed, _ = program.communicate("go\n", timeout=30)
        assert json.loads(printed)["result"] == {"session": session}
        # This test is no agent program, and stands below no pane.
        reply = SupervisionClient(socket_path).call(WHO, caller_presence_id=other)
        _assert_no_address(reply)
