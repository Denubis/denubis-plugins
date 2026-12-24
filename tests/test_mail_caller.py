"""Who is writing: a session's program, or the human in a terminal."""

from __future__ import annotations

import os
import pty
import shlex
import signal
import subprocess
import time
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from denubis_supervision.mail_caller import (
    HUMAN,
    Caller,
    find_caller,
    shares_codex_server,
)
from denubis_supervision.processes import Process, read_process

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

TMUX = Process(10, 0, 10, 10, "S", False, 1, "tmux: server", ("tmux",))
SHELL = Process(20, 10, 20, 20, "S", True, 2, "fish", ("-fish",))
CALLER = Process(90, 20, 90, 20, "S", True, 9, "supervision-ctl", ("python3",))
# Seen with Codex 0.179.0 and 0.180.0. The first window starts it with these arguments.
SHARED_SERVER = "codex app-server --listen unix:// --managed-daemon"


def _find(*processes: Process) -> Caller | None:
    return find_caller(CALLER.pid, {p.pid: p for p in processes}.get)


def _under(*programs: Process) -> Caller | None:
    """Ask with the programs between the caller and the shell, nearest first."""
    parent = SHELL.pid
    chain = []
    for program in reversed(programs):
        chain.append(replace(program, parent=parent))
        parent = program.pid
    return _find(TMUX, SHELL, *chain, replace(CALLER, parent=parent))


def _program(pid: int, name: str, command: str) -> Process:
    words = tuple(command.split())
    return Process(pid, 0, pid, SHELL.session, "S", True, 3, name, words)


def test_a_command_in_the_humans_shell() -> None:
    lineage = ((90, 9), (20, 2), (10, 1))
    assert _find(TMUX, SHELL, CALLER) == Caller(HUMAN, lineage, (None, None, None))


@pytest.mark.parametrize("program", ["claude", "codex", "agy"])
def test_a_command_under_a_program(program: str) -> None:
    caller = _under(_program(30, program, f"/usr/local/bin/{program}"))
    lineage = ((90, 9), (30, 3), (20, 2), (10, 1))
    assert caller == Caller(program, lineage, (None, program, None, None))


def test_a_teammate_named_by_its_version() -> None:
    command = "/home/someone/.local/share/claude/versions/2.1.354"
    caller = _under(_program(30, "2.1.354", command))
    assert caller is not None
    assert caller.writer == "claude"


def test_the_wrapper_above_claude_is_not_claude() -> None:
    caller = _under(_program(30, "bash", "bash"))
    assert caller is not None
    assert caller.writer == HUMAN


def test_the_nearest_program_writes() -> None:
    codex = _program(40, "codex", "codex")
    claude = _program(30, "claude", "claude")
    caller = _under(codex, claude)
    assert caller is not None
    assert caller.writer == "codex"


def test_a_program_needs_no_terminal() -> None:
    server = replace(_program(30, "codex", "codex"), session=30, has_terminal=False)
    caller = _find(server, replace(CALLER, parent=30, session=90, has_terminal=False))
    assert caller == Caller("codex", ((90, 9), (30, 3)), (None, "codex"))


def test_nobody_is_known_without_a_terminal_or_a_program() -> None:
    assert _find(TMUX, SHELL, replace(CALLER, has_terminal=False)) is None


def test_a_parent_that_cannot_be_read_is_not_the_human() -> None:
    assert _find(SHELL, CALLER) is None
    assert _find(TMUX, SHELL) is None


def test_a_caller_whose_agent_has_ended_is_not_the_human() -> None:
    """Its children pass to the system, which is no agent, and keep the terminal."""
    system = Process(1, 0, 1, 1, "S", False, 1, "systemd", ("/sbin/init",))
    assert _find(system, replace(CALLER, parent=1)) is None


@pytest.mark.parametrize(
    "after",
    [
        pytest.param(replace(CALLER, parent=10), id="its parent ended"),
        pytest.param(replace(CALLER, start_time=99), id="its number was reused"),
    ],
)
def test_a_chain_that_changes_while_it_is_read(after: Process) -> None:
    readings = iter([CALLER, after])
    others = {process.pid: process for process in (TMUX, SHELL)}

    def read(pid: int) -> Process | None:
        return next(readings) if pid == CALLER.pid else others.get(pid)

    assert find_caller(CALLER.pid, read) is None


def test_a_parent_that_starts_to_work_while_it_is_read() -> None:
    """A program runs and waits by turns, and stays the same program."""
    states = iter("SR")
    others = {process.pid: process for process in (TMUX, CALLER)}

    def read(pid: int) -> Process | None:
        if pid == SHELL.pid:
            return replace(SHELL, state=next(states))
        return others.get(pid)

    assert find_caller(CALLER.pid, read) is not None


@pytest.mark.parametrize("state", ["Z", "X"])
def test_an_exited_or_unreadable_process_is_no_caller(
    monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    from denubis_supervision import mail_caller

    table = {process.pid: process for process in (TMUX, SHELL, CALLER)}

    def read(pid: int, *, with_command: bool) -> Process | None:
        assert with_command
        return table.get(pid)

    monkeypatch.setattr(mail_caller, "read_process", read)
    assert find_caller(CALLER.pid) is not None
    table[CALLER.pid] = replace(CALLER, state=state)
    assert find_caller(CALLER.pid) is None

    def refuse(pid: int, *, with_command: bool) -> Process | None:
        raise PermissionError(pid)

    monkeypatch.setattr(mail_caller, "read_process", refuse)
    assert find_caller(CALLER.pid) is None
    assert not shares_codex_server(CALLER.pid)


def test_a_process_that_the_system_does_not_show_is_no_caller() -> None:
    assert find_caller(0) is None


@pytest.mark.parametrize(
    ("command", "shared"),
    [
        (SHARED_SERVER, True),
        ("codex app-server --listen unix:///tmp/codexw.sock", False),
        ("codex", False),
        ("other --managed-daemon", False),
    ],
)
def test_the_server_that_plain_codex_windows_share(command: str, shared: bool) -> None:
    server = _program(30, "codex", command)
    first_window = replace(_program(25, "codex", "codex"), parent=SHELL.pid)
    tool = replace(CALLER, pid=60, parent=server.pid)
    caller = replace(CALLER, parent=tool.pid)
    for above in (first_window, replace(TMUX, pid=1)):
        table = [replace(server, parent=above.pid), above, SHELL, TMUX, tool, caller]
        read = {process.pid: process for process in table}.get
        assert shares_codex_server(caller.pid, read) == shared


@pytest.fixture
def run_in_terminal(tmp_path: Path) -> Iterator[Callable[..., int]]:
    """Run `sleep` under a named shell that opened a terminal; give its number."""
    if not Path("/proc/self/stat").is_file():
        pytest.skip("callers are read from /proc")
    main, terminal = pty.openpty()
    started: list[subprocess.Popen[str]] = []

    def run(shell: str, script: str) -> int:
        named = tmp_path / shell
        named.symlink_to("/bin/sh")
        # The first to open a terminal in a new session takes it as its own.
        script = f"exec <{os.ttyname(terminal)}; {script}"
        process = subprocess.Popen(
            [str(named), "-c", script],
            stdout=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        started.append(process)
        assert process.stdout is not None
        pid = int(process.stdout.readline())
        deadline = time.monotonic() + 10
        while (found := read_process(pid)) is None or found.name != "sleep":
            assert time.monotonic() < deadline, f"sleep did not start: {found}"
            time.sleep(0.01)
        assert found.has_terminal
        return pid

    yield run
    for process in started:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
    os.close(main)
    os.close(terminal)


SLEEP = "sleep 60 & echo $!; wait"


def test_a_real_command_in_a_terminal(run_in_terminal: Callable[..., int]) -> None:
    pid = run_in_terminal("odd) (shell", SLEEP)
    caller = find_caller(pid)
    assert caller is not None
    assert caller.writer == HUMAN
    assert (caller.lineage[0][0], caller.lineage[-1][0]) == (pid, os.getpid())


@pytest.mark.parametrize(
    ("path", "program"),
    [("claude", "claude"), ("codex", "codex"), ("claude/versions/2.1.354", "claude")],
)
def test_a_real_command_under_a_program(
    run_in_terminal: Callable[..., int], tmp_path: Path, path: str, program: str
) -> None:
    named = tmp_path / "programs" / path
    named.parent.mkdir(parents=True)
    named.symlink_to("/bin/sh")
    pid = run_in_terminal("shell", f"{shlex.join([str(named), '-c', SLEEP])}; true")
    caller = find_caller(pid)
    assert caller is not None
    assert caller.writer == program


def test_a_real_command_whose_parent_ended(
    run_in_terminal: Callable[..., int],
) -> None:
    """The subshell stands for an agent that quit and left a command running."""
    pid = run_in_terminal("shell", "(sleep 60 & echo $!); read -r line")
    assert find_caller(pid) is None


def test_a_real_process_that_has_ended() -> None:
    process = subprocess.Popen(["true"])
    os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT)
    assert find_caller(process.pid) is None, "exited, and not yet collected"
    process.wait()
    assert find_caller(process.pid) is None
