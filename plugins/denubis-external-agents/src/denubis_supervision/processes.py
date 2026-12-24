"""Read processes from `/proc`, and tell agent programs from others. Linux only."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.schema import HARNESSES

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable


@dataclass(frozen=True)
class Process:
    """One process. A number is reused, so compare it together with its start time."""

    pid: int
    parent: int
    group: int
    session: int
    # It changes all the time, and the process stays the same one.
    state: str = field(compare=False)
    has_terminal: bool
    start_time: int
    name: str
    command: tuple[str, ...] = ()

    @property
    def exited(self) -> bool:
        return self.state in {"Z", "X"}


def read_process(pid: int, *, with_command: bool = False) -> Process | None:
    """Read a process, one that has exited and is not collected included.

    Returns None when there is none, and raises OSError when it cannot be read. The
    command is read on request: it comes from the process's own memory, which a
    caller that looks at every process does not need.
    """
    folder = Path("/proc") / str(pid)
    try:
        stat = (folder / "stat").read_text(errors="replace")
        command = (
            (folder / "cmdline").read_text(errors="replace") if with_command else ""
        )
    except FileNotFoundError, ProcessLookupError:
        return None
    # The name can hold spaces and parentheses. The suffix starts at field 3.
    start, end = stat.index("("), stat.rindex(")")
    fields = stat[end + 2 :].split()
    return Process(
        pid=pid,
        parent=int(fields[1]),
        group=int(fields[2]),
        session=int(fields[3]),
        state=fields[0],
        has_terminal=fields[4] != "0",
        start_time=int(fields[19]),
        name=stat[start + 1 : end],
        command=tuple(command.removesuffix("\0").split("\0")) if command else (),
    )


def read_running(pid: int) -> Process | None:
    """Read a running process with its command, or None when there is none to read."""
    try:
        process = read_process(pid, with_command=True)
    except OSError:
        return None
    return None if process is None or process.exited else process


def working_folder(pid: int) -> str | None:
    """Return the folder that a process is in, or None if that cannot be read."""
    try:
        return str(Path("/proc", str(pid), "cwd").readlink())
    except OSError:
        return None


def agent_program(process: Process) -> str | None:
    """Name the agent program that a process runs, one of `HARNESSES`, or None."""
    if process.name in HARNESSES:
        return process.name
    # A Claude Code teammate runs its version's file, `claude/versions/2.1.354`.
    program = Path(process.command[0]) if process.command else Path()
    if program.parent.parts[-2:] == ("claude", "versions"):
        return "claude"
    return None


def still_running(registrations: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Leave out the panes whose program was quit: they stay registered."""
    rows = list(registrations)
    programs = programs_below({row["pid"] for row in rows})
    return [row for row in rows if row["harness"] in programs[row["pid"]]]


def programs_below(pane_pids: Collection[int]) -> dict[int, set[str]]:
    """Return the agent programs that run in each pane, given its first process.

    An agent program below another one is that program's own, and is not the pane's.
    A process that cannot be read raises OSError: it may be a session's program.
    """
    children = _children()
    return {pane: _programs(pane, children) for pane in pane_pids}


def _children() -> dict[int, list[int]]:
    """Look at the process table once."""
    children = defaultdict(list)
    for folder in Path("/proc").iterdir():
        if folder.name.isdecimal():
            try:
                process = read_process(int(folder.name))
            except PermissionError:
                # A system may hide other users' processes, which are no session's.
                continue
            if process is not None:
                children[process.parent].append(process.pid)
    return children


def _programs(pane: int, children: dict[int, list[int]]) -> set[str]:
    found: set[str] = set()
    below = [pane]
    for pid in below:
        process = read_process(pid, with_command=True)
        if process is None or process.exited:
            continue
        if program := agent_program(process):
            found.add(program)
        else:
            below += [child for child in children.get(pid, ()) if child not in below]
    return found
