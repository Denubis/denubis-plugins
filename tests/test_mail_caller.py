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
    Process,
    find_caller,
    read_process,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

TMUX = Process(10, 0, 10, False, 1, "tmux: server", "tmux")
SHELL = Process(20, 10, 20, True, 2, "fish", "-fish")
CALLER = Process(90, 20, 20, True, 9, "supervision-ctl", "/usr/bin/python3")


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
    return Process(pid, 0, SHELL.session, True, 3, name, command)


def test_a_command_in_the_humans_shell() -> None:
    assert _find(TMUX, SHELL, CALLER) == Caller(HUMAN, (90, 20, 10))


@pytest.mark.parametrize("program", ["claude", "codex", "agy"])
def test_a_command_under_a_program(program: str) -> None:
    caller = _under(_program(30, program, f"/usr/local/bin/{program}"))
    assert caller == Caller(program, (90, 30, 20, 10))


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
    server = Process(30, 0, 30, False, 3, "codex", "codex")
    caller = _find(server, replace(CALLER, parent=30, session=90, has_terminal=False))
    assert caller == Caller("codex", (90, 30))


def test_nobody_is_known_without_a_terminal_or_a_program() -> None:
    assert _find(TMUX, SHELL, replace(CALLER, has_terminal=False)) is None


def test_a_parent_that_cannot_be_read_is_not_the_human() -> None:
    assert _find(SHELL, CALLER) is None
    assert _find(TMUX, SHELL) is None


def test_a_caller_whose_agent_has_ended_is_not_the_human() -> None:
    """Its children pass to the system, which is no agent, and keep the terminal."""
    system = Process(1, 0, 1, False, 1, "systemd", "/sbin/init")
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


def _below_this_test(pid: int) -> Process | None:
    """Read real processes, without the agent or shell that runs the tests."""
    process = read_process(pid)
    if process is not None and pid == os.getpid():
        return replace(process, parent=0, name="pytest", command="", has_terminal=False)
    return process


def test_a_real_command_in_a_terminal(run_in_terminal: Callable[..., int]) -> None:
    pid = run_in_terminal("odd) (shell", SLEEP)
    caller = find_caller(pid, _below_this_test)
    assert caller is not None
    assert caller.writer == HUMAN
    assert caller.lineage[0] == pid
    assert caller.lineage[-1] == os.getpid()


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
    caller = find_caller(pid, _below_this_test)
    assert caller is not None
    assert caller.writer == program


def test_a_real_command_whose_parent_ended(
    run_in_terminal: Callable[..., int],
) -> None:
    """The subshell stands for an agent that quit and left a command running."""
    pid = run_in_terminal("shell", "(sleep 60 & echo $!); read -r line")
    assert find_caller(pid) is None


def test_a_process_that_has_ended() -> None:
    process = subprocess.Popen(["true"])
    os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT)
    assert read_process(process.pid) is None, "exited, and not yet collected"
    process.wait()
    assert find_caller(process.pid) is None
