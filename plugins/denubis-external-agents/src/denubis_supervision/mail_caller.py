"""Say whether a process runs under an agent program or in the human's terminal.

Linux only: without `/proc` no caller is known.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING

from denubis_supervision.processes import Process, read_process
from denubis_supervision.schema import HARNESSES

if TYPE_CHECKING:
    from collections.abc import Callable

HUMAN = "human"
# The process at the other end of the connection, or None for a request that came by
# no connection.
calling_process: ContextVar[int | None] = ContextVar("calling_process", default=None)


@dataclass(frozen=True)
class Caller:
    """The writer: one of `HARNESSES`, or `HUMAN`.

    `lineage` holds the number and start time of the caller and of all its parents,
    nearest first, among which a session's pane is found. A Codex that the service
    started runs its commands under an app server outside the pane, so there it holds
    the app server and no pane. `programs` names those of them that are agent
    programs, in the same places.
    """

    writer: str
    lineage: tuple[tuple[int, int], ...]
    programs: tuple[str | None, ...]

    def started_inside(self, program: str) -> tuple[tuple[int, int], ...]:
        """Return the lineage from the agent program that this one runs inside.

        Empty if there is none. The nearest program is `program` itself, if it has
        that name. A window of Codex is two processes, one directly below the other.
        """
        itself: str | None = program
        place = 0
        for name, processes in groupby(self.programs):
            if name is not None and name != itself:
                return self.lineage[place:]
            if name is not None:
                itself = None
            place += len(tuple(processes))
        return ()


def _read(pid: int) -> Process | None:
    """Read a running process, or None when it has exited or cannot be read."""
    try:
        process = read_process(pid, with_command=True)
    except OSError:
        return None
    return None if process is None or process.exited else process


def find_caller(
    pid: int, read: Callable[[int], Process | None] = _read
) -> Caller | None:
    """Say who is calling, or None when that is not known.

    A number names a process only while that process runs, so the answer holds only
    if the caller is still connected after this returns.
    """
    parents = _parents(pid, read)
    # A parent that ended while it was read leaves its child with another parent, and
    # its number may be reused. Two equal readings show that neither happened.
    if parents is None or parents != _parents(pid, read):
        return None
    lineage = tuple((process.pid, process.start_time) for process in parents)
    programs = tuple(map(_program, parents))
    if writer := next(filter(None, programs), None):
        return Caller(writer, lineage, programs)
    if not parents[0].has_terminal or _is_orphan(parents):
        return None
    return Caller(HUMAN, lineage, programs)


def shares_codex_server(
    pid: int, read: Callable[[int], Process | None] = _read
) -> bool:
    """Whether a process stands below the server that plain `codex` windows share.

    All that such a server starts names the pane of the window that started it.
    """
    seen = set()
    while pid not in seen and (process := read(pid)) is not None:
        if {"app-server", "--managed-daemon"} <= set(process.command):
            return True
        seen.add(pid)
        pid = process.parent
    return False


def _parents(
    pid: int, read: Callable[[int], Process | None]
) -> tuple[Process, ...] | None:
    """Read a process and all its parents, nearest first, or None if one is gone."""
    found: dict[int, Process] = {}
    while pid:
        process = read(pid)
        if process is None or pid in found:
            return None
        found[pid] = process
        pid = process.parent
    return tuple(found.values()) or None


def _program(process: Process) -> str | None:
    if process.name in HARNESSES:
        return process.name
    # A Claude Code teammate runs its version's file, `claude/versions/2.1.354`.
    program = Path(process.command[0]) if process.command else Path()
    if program.parent.parts[-2:] == ("claude", "versions"):
        return "claude"
    return None


def _is_orphan(parents: tuple[Process, ...]) -> bool:
    """Whether a parent has ended, which may have been an agent program.

    Whoever opened a terminal is above all that runs in it, until a parent ends and
    the system adopts its children.
    """
    lineage = {process.pid for process in parents}
    return any(
        process.has_terminal and process.session not in lineage for process in parents
    )
