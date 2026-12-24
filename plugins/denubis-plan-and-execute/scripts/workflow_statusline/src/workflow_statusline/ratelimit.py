"""Active-hours pace, and the account's rate of use, for the rate-limit windows.

Pace advances only during the configured working hours. The rate of use comes from the
readings of every session: an idle session keeps reporting the figure of its last
answer, so only a changed figure says anything new about the account.
"""

from __future__ import annotations

import datetime
import time
from typing import NamedTuple

# Sessions disagree by about a point; a reset takes the figure to about 0.
_RESET_FALL = 5.0


class Reading(NamedTuple):
    """The account's used percentage, as one session reported it."""

    timestamp: float
    used_pct: float
    pid: int
    session_id: str


# ---------------------------------------------------------------------------
# Readings to rate of use
# ---------------------------------------------------------------------------
def without_repeats(readings: list[Reading]) -> list[Reading]:
    """Drop each reading that repeats its own session's previous figure."""
    latest: dict[str, float] = {}
    changes: list[Reading] = []
    for reading in readings:
        if latest.get(reading.session_id) != reading.used_pct:
            latest[reading.session_id] = reading.used_pct
            changes.append(reading)
    return changes


def account_history(changes: list[Reading]) -> list[Reading]:
    """Return the changes that show the account's own figure, oldest first.

    A session's first reading may be hours old, so one below the account's present
    figure is left out. The session counts from its next change.
    """
    known: set[str] = set()
    history: list[Reading] = []
    for reading in changes:
        if (
            not history
            or reading.session_id in known
            or reading.used_pct >= history[-1].used_pct
        ):
            history.append(reading)
        known.add(reading.session_id)
    return history


def since_last_reset(history: list[Reading]) -> list[Reading]:
    """Return the readings from the last reset on, or all of them if there was none."""
    start = 0
    for i in range(1, len(history)):
        if history[i - 1].used_pct - history[i].used_pct > _RESET_FALL:
            start = i
    return history[start:]


def rate_of_use(
    history: list[Reading],
    used_pct: float,
    now: float,
    *,
    lookback: float,
    min_span: float,
) -> float | None:
    """Return the mean rise to ``used_pct``, in points per second, idle time included.

    Measures from ``lookback`` seconds ago, or from the last reset or the first reading
    when that is later. Returns None when that is less than ``min_span`` seconds ago.
    """
    readings = since_last_reset(history)
    if not readings:
        return None
    start, start_pct = readings[0].timestamp, readings[0].used_pct
    for reading in readings:
        if reading.timestamp > now - lookback:
            break
        start, start_pct = now - lookback, reading.used_pct
    if now - start < min_span:
        return None
    return (used_pct - start_pct) / (now - start)


# ---------------------------------------------------------------------------
# Active-hours pace — advance only during the configured working window
# ---------------------------------------------------------------------------
def active_seconds_in_range(
    start_ts: float,
    end_ts: float,
    active_start_hour: int = 7,
    active_end_hour: int = 22,
) -> float:
    """Return seconds between ``start_ts`` and ``end_ts`` that fall within
    ``[active_start_hour, active_end_hour)`` in local time.

    Walks day-by-day in local time; handles DST transitions via
    :func:`datetime.datetime.timestamp`. Returns 0 if the range is empty or
    inverted.
    """
    if end_ts <= start_ts:
        return 0.0

    start_dt = datetime.datetime.fromtimestamp(start_ts)
    end_dt = datetime.datetime.fromtimestamp(end_ts)

    total = 0.0
    day = start_dt.date()
    while day <= end_dt.date():
        day_active_start = datetime.datetime.combine(
            day, datetime.time(active_start_hour, 0, 0), tzinfo=None
        )
        day_active_end = datetime.datetime.combine(
            day, datetime.time(active_end_hour, 0, 0), tzinfo=None
        )
        overlap_start = max(day_active_start, start_dt)
        overlap_end = min(day_active_end, end_dt)
        if overlap_end > overlap_start:
            total += (overlap_end - overlap_start).total_seconds()
        day += datetime.timedelta(days=1)

    return total


def next_active_end(now: float, active_end_hour: int = 22) -> float:
    """Return the next clock time at which active hours end, as Unix seconds.

    If ``now`` is strictly before today's ``active_end_hour``, returns today's
    boundary. Otherwise returns tomorrow's.
    """
    dt = datetime.datetime.fromtimestamp(now)
    today_end = datetime.datetime.combine(
        dt.date(), datetime.time(active_end_hour, 0, 0), tzinfo=None
    )
    if dt < today_end:
        return today_end.timestamp()
    return (today_end + datetime.timedelta(days=1)).timestamp()


def elapsed_active_fraction(
    now: float,
    resets_at: float,
    window_length: float,
    active_start_hour: int = 7,
    active_end_hour: int = 22,
) -> float:
    """Return the fraction of the rate-limit window that has elapsed during
    active hours, clamped to [0, 1].

    Pace advances only during ``[active_start_hour, active_end_hour)`` local
    time. At steady even consumption *across working hours*, ``used_pct``
    should equal ``elapsed_active_fraction * 100``.
    """
    window_start = resets_at - window_length
    active_total = active_seconds_in_range(
        window_start, resets_at, active_start_hour, active_end_hour
    )
    if active_total <= 0:
        return 0.0
    active_elapsed = active_seconds_in_range(
        window_start, now, active_start_hour, active_end_hour
    )
    frac = active_elapsed / active_total
    if frac < 0.0:
        return 0.0
    if frac > 1.0:
        return 1.0
    return frac


# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def format_clock_time(ts: float | None, now: float) -> str:
    """Format a projected clock-time relative to ``now``.

    Same local day → ``"3pm"`` / ``"3:30pm"``.
    Other day within a week → ``"Fri 3pm"``.
    Empty string when ``ts`` is None.
    """
    if ts is None:
        return ""

    local_ts = time.localtime(ts)
    local_now = time.localtime(now)

    hour = local_ts.tm_hour
    minute = local_ts.tm_min
    suffix = "am" if hour < 12 else "pm"
    disp_hour = hour % 12
    if disp_hour == 0:
        disp_hour = 12
    time_str = (
        f"{disp_hour}{suffix}" if minute == 0 else f"{disp_hour}:{minute:02d}{suffix}"
    )

    same_day = (
        local_ts.tm_year == local_now.tm_year and local_ts.tm_yday == local_now.tm_yday
    )
    if same_day:
        return time_str

    weekday = _WEEKDAYS[local_ts.tm_wday]
    return f"{weekday} {time_str}"
