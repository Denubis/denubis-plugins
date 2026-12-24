"""Active-hours pace and burn-rate forecasting for the rate-limit windows.

Pace advances only during the configured working hours. The forecast takes the
Theil-Sen slope of the recorded samples, so the periodic drops of a sliding-window
counter do not turn it negative.
"""

from __future__ import annotations

import datetime
import time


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


def theil_sen_slope(samples: list[tuple[float, float]], cap: int = 500) -> float | None:
    """Theil-Sen robust slope estimator: median of pairwise slopes.

    Returns slope in ``pct/second`` (units determined by the input).
    Returns ``None`` when fewer than 2 distinct-time samples are available.

    The sliding-window counter's periodic downward drops are a minority of
    pairwise slopes, so the median remains positive and reflects the net
    climb — no outlier-detection heuristic required.

    ``cap`` limits input size via deterministic even subsampling so the
    O(n^2) pair count stays bounded at ~``cap^2 / 2``.
    """
    if len(samples) < 2:
        return None

    # Subsample if over cap, preserving even stride.
    if len(samples) > cap:
        stride = len(samples) / cap
        indices = sorted({int(i * stride) for i in range(cap)})
        samples = [samples[i] for i in indices if i < len(samples)]

    slopes: list[float] = []
    n = len(samples)
    for i in range(n):
        t_i, v_i = samples[i]
        for j in range(i + 1, n):
            t_j, v_j = samples[j]
            dt = t_j - t_i
            if dt > 0:
                slopes.append((v_j - v_i) / dt)

    if not slopes:
        return None

    slopes.sort()
    mid = len(slopes) // 2
    if len(slopes) % 2 == 1:
        return slopes[mid]
    return (slopes[mid - 1] + slopes[mid]) / 2.0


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
