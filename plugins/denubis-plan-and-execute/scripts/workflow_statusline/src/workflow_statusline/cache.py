"""Files the status line keeps: short-lived caches, and the account's weekly usage."""

from __future__ import annotations

import fcntl
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from workflow_statusline.quota_cell import read_snapshot
from workflow_statusline.ratelimit import Reading, account_history, without_repeats

if TYPE_CHECKING:
    from typing import TextIO

DEFAULT_NAMESPACE = "claude-statusline"
AGY_NAMESPACE = "agy-statusline"

# A reading this old belongs to a finished window, so its session has nothing to repeat.
_READING_MAX_AGE = 7 * 86400.0
_LOCK_WAIT = 0.5  # seconds; a writer holds the lock for a few milliseconds
_LOCK_RETRY = 0.005


def rate_cache_path(window_key: str, *, namespace: str = DEFAULT_NAMESPACE) -> str:
    """Return the per-user cache file path for a rate-limit window.

    Uses $XDG_CACHE_HOME if set, else $HOME/.cache. Shared across sessions
    so samples persist across restarts.
    """
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = xdg or str(Path(os.environ.get("HOME", "/tmp")) / ".cache")
    return str(Path(base) / namespace / f"rate-{window_key}")


def quota_snapshot_path(window_key: str, *, namespace: str = DEFAULT_NAMESPACE) -> str:
    """Return the per-user snapshot file path for a rate-limit window.

    Sits beside the rate-sample buffers. The packaged Byobu quota commands
    read this snapshot to render their toolbar cells.
    """
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = xdg or str(Path(os.environ.get("HOME", "/tmp")) / ".cache")
    return str(Path(base) / namespace / f"quota-{window_key}")


class AccountUsage(NamedTuple):
    """What every session's readings together say about the weekly window."""

    used_pct: float
    resets_at: float
    history: list[Reading]


def read_if_fresh(cache_file: str, max_age: float) -> str | None:
    """Return file contents if the file exists and is younger than max_age seconds.

    Returns None if the file is missing or stale.
    """
    try:
        if (time.time() - Path(cache_file).stat().st_mtime) <= max_age:
            with Path(cache_file).open() as f:
                return f.read().strip()
    except OSError:
        pass
    return None


def write(cache_file: str, data: str) -> None:
    """Write data to cache file, creating parent dirs if needed."""
    Path(cache_file).parent.mkdir(parents=True, exist_ok=True)
    with Path(cache_file).open("w") as f:
        f.write(data)


def read_readings(rate_file: str) -> list[Reading]:
    """Read ``timestamp|used_pct|pid|session_id`` lines, skipping malformed ones."""
    try:
        lines = Path(rate_file).read_text().splitlines()
    except OSError:
        return []

    readings: list[Reading] = []
    for line in lines:
        try:
            timestamp, used_pct, pid, session_id = line.split("|")
            readings.append(
                Reading(float(timestamp), float(used_pct), int(pid), session_id)
            )
        except ValueError:
            continue
    return readings


def record_reading(
    reading: Reading, resets_at: float, *, namespace: str = DEFAULT_NAMESPACE
) -> AccountUsage:
    """Record one session's reading if it is news, and return the account's usage.

    A reading joins the sample file when it changes its session's figure. It replaces
    the snapshot when it shows the account's own figure (``account_history``), or when
    the snapshot's window is over. A reading from a finished window does neither.

    One process at a time writes. If the lock stays taken, nothing is written, and the
    session's next redraw finds the same news.
    """
    now = reading.timestamp
    rate_file = rate_cache_path("seven_day", namespace=namespace)
    snapshot_file = quota_snapshot_path("seven_day", namespace=namespace)
    Path(rate_file).parent.mkdir(parents=True, exist_ok=True)

    with Path(f"{rate_file}.lock").open("w") as lock:
        may_write = _lock(lock)
        readings = read_readings(rate_file)
        is_current = resets_at > now
        if is_current:
            readings.append(reading)
        changes = without_repeats(readings)
        history = account_history(changes)

        snapshot = read_snapshot(Path(snapshot_file))
        is_over = snapshot is None or snapshot[2] <= now
        if is_current and (is_over or history[-1] is reading):
            snapshot = (now, reading.used_pct, resets_at)
            if may_write:
                _replace(snapshot_file, f"{now}|{reading.used_pct}|{resets_at}\n")
        # Samples go last: if this process is stopped first, the news comes again.
        if may_write and changes and changes[-1] is reading:
            _replace(
                rate_file,
                "".join(
                    f"{r.timestamp}|{r.used_pct}|{r.pid}|{r.session_id}\n"
                    for r in changes
                    if r.timestamp >= now - _READING_MAX_AGE
                ),
            )

    if snapshot is None:
        return AccountUsage(reading.used_pct, resets_at, history)
    return AccountUsage(snapshot[1], snapshot[2], history)


def _lock(lock_file: TextIO) -> bool:
    """Take the lock until the file closes; return False if it stays taken."""
    deadline = time.monotonic() + _LOCK_WAIT
    while True:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(_LOCK_RETRY)
        else:
            return True


def _replace(path: str, text: str) -> None:
    """Replace a file in one step, so that no reader sees half of it."""
    new = Path(f"{path}.tmp")
    new.write_text(text)
    new.replace(path)
