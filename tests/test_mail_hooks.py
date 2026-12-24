"""What the start and stop hooks of Claude Code and Codex do to a pane's address.

Each test runs the installed hooks below a stand-in for the program, in the pane that
the service sees, and asks a real service what became of the conversation.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self

import pytest
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.callers import INSIDE_A_SESSION
from denubis_supervision.process_owner import ProcessOwner
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux
from test_mail_addresses import has_ended, link
from test_mail_calling_session import _serving

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/denubis-external-agents"
SOURCES = ["startup", "resume", "clear", "compact", "fork", "a later word", None]
SILENT = (0, "")
NO_LINK = "no such link"


class Program:
    """A process named as an agent program, which runs hooks when it is told to."""

    def __init__(self, folder: Path, name: str, start: Callable[..., Any]) -> None:
        folder.mkdir()
        self.name, self.folder = name, folder
        program, asked, answered = (folder / each for each in (name, "ask", "answer"))
        program.symlink_to("/bin/sh")
        os.mkfifo(asked)
        os.mkfifo(answered)
        loop = 'while read -r hook; do eval "$hook"; echo "exit $?"; done <"$0" >"$1"'
        self.process = start([str(program), "-c", loop, str(asked), str(answered)])
        self._ask, self._answer = asked.open("w"), answered.open()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_failure: object) -> None:
        self._ask.close()
        self._answer.close()
        self.process.wait(10)

    def hook(
        self,
        event: str,
        conversation: str,
        *,
        pane: str | None = "%0",
        began: dict[str, Any] | None = None,
        **told: Any,
    ) -> tuple[int, str]:
        """Run one hook, and give its exit status and all that it printed."""
        transcript = self.folder / f"{conversation}.jsonl"
        if self.name == "codex":
            payload = {"source": "cli", "thread_source": "user"} | (began or {})
            transcript.write_text(json.dumps({"payload": payload}) + "\n{}\n")
        said = {
            "hook_event_name": event,
            "session_id": conversation,
            "transcript_path": str(transcript),
            "cwd": str(self.folder),
        }
        environment = {
            "PATH": "/usr/bin:/bin",
            "DENUBIS_SUPERVISION_SOCKET": str(self.folder.parent / "run" / "hub.sock"),
        }
        if pane is not None:
            environment |= {"TMUX_PANE": pane, "TMUX": f"/tmp/t,{os.getpid()},0"}
        if headless := told.pop("headless", None):
            environment |= headless
        script = f"hooks/supervision-{self.name}.py"
        return self.run([script], said | told, environment)

    def command(self, conversation: str, *words: str) -> str:
        """Run `supervision-ctl` in a shell of a conversation. Give what it printed.

        Without words it asks for a link that does not exist.
        """
        shell = {
            "claude": {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": conversation},
            "codex": {"CODEX_THREAD_ID": conversation, "CODEX_HOME": str(self.folder)},
            "agy": {"ANTIGRAVITY_CONVERSATION_ID": conversation},
        }[self.name]
        environment = {
            "PATH": "/usr/bin:/bin",
            "DENUBIS_SUPERVISION_SOCKET": str(self.folder.parent / "run" / "hub.sock"),
            "TMUX_PANE": "%0",
        }
        asked = words or ("interrupt", "--edge-id", NO_LINK)
        script = ["scripts/supervision_ctl.py", *asked]
        _, printed = self.run(script, {}, environment | shell)
        assert words or NO_LINK in printed
        return printed

    def run(
        self, command: list[str], said: dict[str, Any], environment: dict[str, str]
    ) -> tuple[int, str]:
        """Run a script of the plugin below the program, with this input."""
        variables = [f"{key}={value}" for key, value in environment.items()]
        script, *options = command
        python = ["env", "-i", *variables, sys.executable, "-S", str(PLUGIN / script)]
        line = shlex.join([*python, *options])
        words = shlex.quote(json.dumps(said))
        self._ask.write(f"printf %s {words} | {line} 2>&1\n")
        self._ask.flush()
        printed = ""
        while not (answer := self._answer.readline()).startswith("exit "):
            assert answer, "the program ended"
            printed += answer
        return int(answer.split()[1]), printed


@pytest.fixture(params=["claude", "codex"])
def name(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture
def tmux() -> FakeTmux:
    return FakeTmux(os.getpid(), {"%3": ("@1", 1)})


@pytest.fixture
def program(tmp_path: Path, tmux: FakeTmux, name: str) -> Iterator[Program]:
    """The program that runs in pane %0."""
    with Program(tmp_path / "pane", name, subprocess.Popen) as running:
        tmux.panes["%0"] = ("@1", running.process.pid)
        yield running


@pytest.fixture
def service(tmp_path: Path, tmux: FakeTmux) -> SupervisionService:
    return serve_record(InMemoryStore(), tmux, tmp_path)


def serve_record(
    store: InMemoryStore, tmux: FakeTmux, folder: Path
) -> SupervisionService:
    """Start the service again on the same record."""
    owner = ProcessOwner(folder / "owned")
    codex = CodexAdapter(tmux=tmux, process_owner=owner)
    return SupervisionService(
        store, tmux=tmux, process_owner=owner, adapters={"codex": codex}
    )


def session_in(service: SupervisionService, pane: str = "%0") -> dict[str, Any]:
    [found] = [
        row for row in service.store.list_active_presences() if row["tmux_pane"] == pane
    ]
    return found


@pytest.mark.parametrize("source", SOURCES)
def test_only_a_clear_ends_the_address_of_the_conversation_before(
    service: SupervisionService,
    program: Program,
    tmp_path: Path,
    source: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    told: list[str | None] = []
    register = service.register_presence

    def listen(**options: Any) -> dict[str, Any]:
        told.append(options.get("source"))
        return register(**options)

    monkeypatch.setattr(service, "register_presence", listen)
    with _serving(service, tmp_path):
        assert program.hook("SessionStart", "one", source="startup") == SILENT
        before = session_in(service)
        reason: dict[str, Any] = {} if source is None else {"source": source}
        assert program.hook("SessionStart", "two", **reason) == SILENT
    after = session_in(service)
    assert (before["vendor_session_id"], after["vendor_session_id"]) == ("one", "two")
    assert after["address"] != before["address"]
    assert has_ended(service, before["address"]) == (source == "clear")
    # A word that means nothing to the service yet still reaches it.
    assert told == ["startup", source]


def test_a_clear_while_the_service_was_stopped_is_taken_at_the_next_stop(
    service: SupervisionService, tmux: FakeTmux, program: Program, tmp_path: Path
) -> None:
    with _serving(service, tmp_path):
        program.hook("SessionStart", "one", source="startup")
    before = session_in(service)
    assert program.hook("SessionStart", "two", source="clear") == SILENT
    assert isinstance(service.store, InMemoryStore)
    again = serve_record(service.store, tmux, tmp_path)
    with _serving(again, tmp_path):
        assert session_in(again) == before
        assert program.hook("Stop", "two") == SILENT
        after = session_in(again)
        assert after["vendor_session_id"] == "two"
        assert after["address"] != before["address"]
        assert has_ended(again, before["address"])
        # The stop itself belongs to the new conversation.
        [stop] = again.store.list_events_for_presence(
            after["presence_id"], wake_only=False
        )
        assert stop["kind"] == "stop"


def test_a_clear_while_the_service_was_stopped_is_taken_at_the_next_command(
    service: SupervisionService, tmux: FakeTmux, program: Program, tmp_path: Path
) -> None:
    with _serving(service, tmp_path):
        program.hook("SessionStart", "one", source="startup")
    before = session_in(service)
    assert program.hook("SessionStart", "two", source="clear") == SILENT
    assert isinstance(service.store, InMemoryStore)
    again = serve_record(service.store, tmux, tmp_path)
    with _serving(again, tmp_path):
        program.command("two")
        after = session_in(again)
        assert after["vendor_session_id"] == "two"
        assert after["address"] != before["address"]
        assert has_ended(again, before["address"])
        # A shell that outlived the clear acts for the session that runs now.
        program.command("one")
        assert session_in(again) == after


def test_a_command_inside_a_session_does_not_give_its_pane_to_another_program(
    service: SupervisionService, program: Program, tmp_path: Path
) -> None:
    other = "codex" if program.name == "claude" else "claude"
    asks = ("register", "--harness", other)
    with _serving(service, tmp_path):
        program.hook("SessionStart", "one", source="startup")
        before = session_in(service)
        assert INSIDE_A_SESSION in program.command("one", *asks)
        assert session_in(service) == before
        # The control: a supervisor may register another pane.
        program.command("one", *asks, "--pane", "%3")
        assert session_in(service, "%3")["harness"] == other


@pytest.mark.parametrize(
    ("name", "inside"),
    [
        ("claude", "another pane"),
        ("codex", "another pane"),
        ("claude", "a headless run"),
        ("codex", "a headless run"),
        # Only Codex says in its transcript who began a conversation.
        ("codex", "no transcript"),
    ],
)
def test_a_stop_from_elsewhere_changes_nothing(
    service: SupervisionService, program: Program, tmp_path: Path, inside: str
) -> None:
    """Each of them names a conversation that is not the pane's."""
    told: dict[str, Any] = {}
    if inside == "a headless run":
        # `claude -p` and `codex exec` run in the pane, below its program.
        told["headless"] = {
            "CLAUDE_CODE_ENTRYPOINT": "sdk-cli",
            "CLAUDE_CODE_SESSION_ATTENDED": "0",
        }
        if program.name == "codex":
            told = {"began": {"source": "exec"}}
    if inside == "no transcript":
        told["transcript_path"] = str(tmp_path / "never written")
    with _serving(service, tmp_path):
        program.hook("SessionStart", "one", source="startup")
        before = session_in(service)
        if inside == "another pane":
            with Program(tmp_path / "other", program.name, subprocess.Popen) as other:
                assert other.hook("Stop", "two") == SILENT
        else:
            assert program.hook("Stop", "two", **told) == SILENT
        assert session_in(service) == before
        assert not has_ended(service, before["address"])
        assert (
            service.store.list_events_for_presence(
                before["presence_id"], wake_only=False
            )
            == []
        )
        # The control: the same stop of the pane's own program.
        program.hook("Stop", "two")
        assert session_in(service)["vendor_session_id"] == "two"


@pytest.fixture(params=["this service", "one that was killed"])
def below_server(
    request: pytest.FixtureRequest,
    service: SupervisionService,
    tmp_path: Path,
    tmux: FakeTmux,
    name: str,
) -> Iterator[Program]:
    """The app server of a Codex worker, outside its pane, and who started it.

    A service that is killed leaves its servers running, and only their records.
    """
    socket = tmp_path / "server.sock"
    owner = service.process_owner
    if request.param == "one that was killed":
        owner = ProcessOwner(tmp_path / "owned")

    def start(argv: list[str]) -> Any:
        return owner.start(argv, kind="codex_app_server", sockets=(socket,))

    tmux.panes["%0"] = ("@1", 2)
    with Program(tmp_path / "server", name, start) as running:
        presence = service.register_presence(
            harness="codex",
            project_realpath="/repo",
            tmux_pane="%0",
            endpoint_kind="codex_rpc",
            endpoint_addr=str(socket),
        )
        running.process.set_presence(presence["presence_id"])
        yield running


@pytest.mark.parametrize("name", ["codex"])
@pytest.mark.parametrize("reported_at", ["SessionStart", "Stop"])
def test_a_clear_below_a_server_that_the_service_started(
    service: SupervisionService,
    below_server: Program,
    tmp_path: Path,
    reported_at: str,
) -> None:
    """Such a hook is given no pane. The server goes on, for the new conversation."""
    worker = session_in(service)
    edge = link(service, worker)
    with _serving(service, tmp_path):
        assert below_server.hook("SessionStart", "one", pane=None) == SILENT
        before = session_in(service)
        assert before["vendor_session_id"] == "one"
        kept = ("presence_id", "address", "tmux_pane", "endpoint_kind", "endpoint_addr")
        assert [before[key] for key in kept] == [worker[key] for key in kept]
        assert below_server.hook("Stop", "one", pane=None) == SILENT
        assert session_in(service) == before

        told: dict[str, Any] = {}
        if reported_at == "SessionStart":
            told["source"] = "clear"
        assert below_server.hook(reported_at, "two", pane=None, **told) == SILENT
        after = session_in(service)
        assert after["vendor_session_id"] == "two"
        assert has_ended(service, before["address"])
        assert [after[key] for key in kept[2:]] == [before[key] for key in kept[2:]]
        # The link was to the conversation that has ended.
        retired = service.store.get_edge(edge)
        assert retired is not None and retired["retired_at"] is not None

        # The server is known as the new conversation's: no clean-up stops it, and
        # the next clear is found as well.
        assert service.health.sweep_processes() == []
        assert below_server.hook("Stop", "three", pane=None) == SILENT
        third = session_in(service)
        assert third["vendor_session_id"] == "three"
        assert has_ended(service, after["address"])

        # A conversation that is only left can be resumed, so its address stays.
        told = {"source": "resume"}
        assert below_server.hook("SessionStart", "one", pane=None, **told) == SILENT
        assert session_in(service)["address"] == before["address"]
        assert not has_ended(service, third["address"])
