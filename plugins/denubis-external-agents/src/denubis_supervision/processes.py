"""Read one process from `/proc`. Linux only."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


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
