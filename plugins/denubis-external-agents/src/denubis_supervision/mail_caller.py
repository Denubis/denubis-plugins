"""Say whether a process runs under an agent program or in the human's terminal.

Linux only: without `/proc` no caller is known.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from denubis_supervision.schema import HARNESSES

if TYPE_CHECKING:
    from collections.abc import Callable

HUMAN = "human"


@dataclass(frozen=True)
class Process:
    pid: int
    parent: int
    session: int
    has_terminal: bool
    start_time: int
    name: str
    command: str


@dataclass(frozen=True)
class Caller:
    """The writer: one of `HARNESSES`, or `HUMAN`.

    `lineage` is the caller's process number and those of all its parents, among
    which a session's pane is found. Codex runs its commands under an app server
    outside the pane, so there it holds the app server and no pane.
    """

    writer: str
    lineage: tuple[int, ...]


def read_process(pid: int) -> Process | None:
    """Read one process, or None when it has ended or cannot be read."""
    folder = Path("/proc") / str(pid)
    try:
        stat = (folder / "stat").read_text(errors="replace")
        arguments = (folder / "cmdline").read_text(errors="replace")
    except OSError:
        return None
    # The name can hold spaces and parentheses. The suffix starts at field 3.
    start, end = stat.index("("), stat.rindex(")")
    fields = stat[end + 2 :].split()
    if fields[0] in {"Z", "X"}:
        return None
    return Process(
        pid=pid,
        parent=int(fields[1]),
        session=int(fields[3]),
        has_terminal=fields[4] != "0",
        start_time=int(fields[19]),
        name=stat[start + 1 : end],
        command=arguments.split("\0", 1)[0],
    )


def find_caller(
    pid: int, read: Callable[[int], Process | None] = read_process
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
    lineage = tuple(process.pid for process in parents)
    for process in parents:
        if program := _program(process):
            return Caller(program, lineage)
    if not parents[0].has_terminal or _is_orphan(parents):
        return None
    return Caller(HUMAN, lineage)


def _parents(
    pid: int, read: Callable[[int], Process | None]
) -> tuple[Process, ...] | None:
    """Read a process and all its parents, nearest first."""
    found: dict[int, Process] = {}
    while pid:
        process = read(pid)
        if process is None or pid in found:
            return None
        found[pid] = process
        pid = process.parent
    return tuple(found.values())


def _program(process: Process) -> str | None:
    if process.name in HARNESSES:
        return process.name
    # A Claude Code teammate runs its version's file, `claude/versions/2.1.354`.
    if Path(process.command).parent.parts[-2:] == ("claude", "versions"):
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
