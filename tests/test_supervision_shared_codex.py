"""Windows opened with plain `codex` share one server, which the first one started.

Each hook, tool and command of such a window names the pane of that first window and
stands below the server, or below no window once the first one has closed. The process
tree and the pane are those of a trial with Codex 0.179.0 on 2026-12-24.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision import mail_text
from denubis_supervision.daemon import SupervisionDaemon
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/denubis-external-agents"
PANES = {f"%{n}": ("@1", 200 + n) for n in range(3)}
SHARED_SERVER = ("app-server", "--listen", "unix://", "--managed-daemon")
OWN_SERVER = ("app-server", "--listen", "unix:///tmp/codexw.sock")
CTL = "import sys; from denubis_supervision.cli import main; sys.exit(main())"
START = {"hook_event_name": "SessionStart", "session_id": "second-window"}
START_HOOKS = [
    pytest.param("hooks/supervision-codex.py", (), "", id="codex"),
    pytest.param("hooks/supervision-claude.py", (), "", id="claude"),
    pytest.param("scripts/agy_hook.py", ("--event", "SessionStart"), "{}\n", id="agy"),
]


@pytest.fixture
def service(tmp_path: Path) -> Iterator[SupervisionService]:
    """Serve a socket; whatever a test runs finds it in `DENUBIS_SUPERVISION_SOCKET`."""
    service = SupervisionService(InMemoryStore(), tmux=FakeTmux(100, PANES))
    daemon = SupervisionDaemon(tmp_path / "run" / "hub.sock", service)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    assert daemon.wait_until_ready()
    yield service
    daemon.shutdown()
    thread.join(timeout=5)


@pytest.fixture
def below_codex(tmp_path: Path) -> Callable[..., subprocess.CompletedProcess[str]]:
    """Run a Python program as the child of a `codex` with the given arguments."""
    codex = tmp_path / "codex"
    codex.symlink_to("/bin/sh")

    def run(
        server: tuple[str, ...], *program: str, stdin: Any
    ) -> subprocess.CompletedProcess[str]:
        command = shlex.join([sys.executable, *program])
        return subprocess.run(
            [str(codex), "-c", f"{command}; exit $?", *server],
            input=json.dumps(stdin) + "\n",
            env={
                "PATH": "/usr/bin:/bin",
                "TMUX_PANE": "%0",
                "TMUX": "/tmp/tmux.sock,100,0",
                "CODEX_THREAD_ID": START["session_id"],
                "CODEX_HOME": str(tmp_path),
                "DENUBIS_SUPERVISION_SOCKET": str(tmp_path / "run" / "hub.sock"),
            },
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    return run


def _supervise(service: SupervisionService, harness: str) -> str:
    """Register a session in the pane that is named, with a worker and a review."""
    parent, worker, reviewer = (
        str(
            service.register_presence(
                harness=harness if pane == "%0" else "claude",
                project_realpath="/repo",
                tmux_pane=pane,
                vendor_session_id=f"session-{pane}",
            )["presence_id"]
        )
        for pane in PANES
    )
    instance = service.start_supervisor_instance(parent, granted_by="human")
    for presence, mandate in ((worker, "execute"), (reviewer, "review")):
        service.bind_edge(instance["instance_id"], presence, mandate=mandate)
    return parent


def _session_in_pane(service: SupervisionService) -> dict[str, Any]:
    [current] = [
        row for row in service.store.list_active_presences() if row["tmux_pane"] == "%0"
    ]
    return current


@pytest.mark.parametrize("harness", ["codex", "claude"])
def test_a_second_window_takes_over_nothing(
    service: SupervisionService, below_codex: Callable[..., Any], harness: str
) -> None:
    parent = _supervise(service, harness)
    before = service.store.get_presence(parent)
    hook = str(PLUGIN / "hooks/supervision-codex.py")
    started = below_codex(SHARED_SERVER, "-S", hook, stdin=START)
    assert (started.returncode, started.stdout, started.stderr) == (0, "", "")
    assert _session_in_pane(service) == before
    assert len(service.store.list_active_edges()) == 2


@pytest.mark.parametrize("transcript", ["written", "missing"])
@pytest.mark.parametrize("server", [SHARED_SERVER, OWN_SERVER])
def test_a_stop_reaches_no_other_window(
    service: SupervisionService,
    below_codex: Callable[..., Any],
    tmp_path: Path,
    server: tuple[str, ...],
    transcript: str,
) -> None:
    """The conversation is still registered where `codexw` was quit.

    Without a transcript the hook names only the conversation.
    """
    elsewhere = service.register_presence(
        harness="codex",
        project_realpath="/repo",
        tmux_pane="%0",
        vendor_session_id=START["session_id"],
    )
    path = tmp_path / "rollout.jsonl"
    if transcript == "written":
        path.write_text(json.dumps({"payload": {"source": "cli"}}) + "\n")
    stop = START | {"hook_event_name": "Stop", "transcript_path": str(path)}
    hook = str(PLUGIN / "hooks/supervision-codex.py")
    stopped = below_codex(server, "-S", hook, stdin=stop)
    assert (stopped.returncode, stopped.stdout, stopped.stderr) == (0, "", "")
    assert service.store.list_active_presences() == [elsewhere]
    events = service.store.list_events_for_presence(
        elsewhere["presence_id"], wake_only=False
    )
    assert len(events) == (server == OWN_SERVER)


def test_a_codex_with_a_server_of_its_own_registers(
    service: SupervisionService, below_codex: Callable[..., Any]
) -> None:
    """The control: the same hook and pane, below a server that is not shared."""
    parent = _supervise(service, "claude")
    hook = str(PLUGIN / "hooks/supervision-codex.py")
    assert below_codex(OWN_SERVER, "-S", hook, stdin=START).returncode == 0
    current = _session_in_pane(service)
    assert current["presence_id"] != parent
    assert current["vendor_session_id"] == "second-window"


@pytest.mark.parametrize(("hook", "arguments", "printed"), START_HOOKS)
def test_a_refused_registration_does_not_disturb_the_session(
    service: SupervisionService,
    below_codex: Callable[..., Any],
    hook: str,
    arguments: tuple[str, ...],
    printed: str,
) -> None:
    started = below_codex(
        SHARED_SERVER, "-S", str(PLUGIN / hook), *arguments, stdin=START
    )
    assert (started.returncode, started.stdout, started.stderr) == (0, printed, "")
    assert service.store.list_active_presences() == []


def test_a_refused_tool_says_how_to_get_a_window_of_its_own(
    service: SupervisionService, below_codex: Callable[..., Any]
) -> None:
    parent = _supervise(service, "codex")
    before = service.store.get_presence(parent)
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "supervision_workers", "arguments": {}},
    }
    server = "import sys; from denubis_supervision.mcp_server import main; main([])"
    answered = below_codex(SHARED_SERVER, "-c", server, stdin=call)
    reply = json.loads(answered.stdout)["result"]
    assert reply["isError"]
    assert mail_text.PLAIN_CODEX in reply["content"][0]["text"]
    assert _session_in_pane(service) == before


@pytest.mark.parametrize(
    "command", [("register", "--harness", "codex", "--pane", "%1"), ("workers",)]
)
def test_a_refused_command_says_how_to_get_a_window_of_its_own(
    service: SupervisionService,
    below_codex: Callable[..., Any],
    command: tuple[str, ...],
) -> None:
    _supervise(service, "codex")
    before = service.store.list_active_presences()
    answered = below_codex(SHARED_SERVER, "-c", CTL, *command, stdin=None)
    assert answered.returncode == 1
    error = json.loads(answered.stdout)["error"]
    assert (error["code"], error["message"]) == ("refused", mail_text.PLAIN_CODEX)
    assert service.store.list_active_presences() == before
    assert len(service.store.list_active_edges()) == 2


def test_a_command_that_names_no_session_is_answered(
    service: SupervisionService, below_codex: Callable[..., Any]
) -> None:
    """Only what would act for another window's session is refused."""
    _supervise(service, "codex")
    asks = ("--no-auto-caller", "status")
    answered = below_codex(SHARED_SERVER, "-c", CTL, *asks, stdin=None)
    assert (answered.returncode, json.loads(answered.stdout)["ok"]) == (0, True)
