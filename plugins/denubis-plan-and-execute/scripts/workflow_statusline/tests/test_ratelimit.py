"""Tests for rate limit burn rate projection."""

from __future__ import annotations

import datetime

from workflow_statusline.ratelimit import (
    active_seconds_in_range,
    elapsed_active_fraction,
    format_clock_time,
    next_active_end,
)


def _ts(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> float:
    import datetime as _dt

    return _dt.datetime(year, month, day, hour, minute).timestamp()


class TestNextActiveEnd:
    def test_midday_returns_today_end(self) -> None:
        # noon local → next active end is today at 22:00
        now = _ts(2026, 4, 18, 12, 0)
        expected = _ts(2026, 4, 18, 22, 0)
        assert next_active_end(now, active_end_hour=22) == expected

    def test_already_past_end_returns_tomorrow(self) -> None:
        # 23:00 → next active end is tomorrow at 22:00
        now = _ts(2026, 4, 18, 23, 0)
        expected = _ts(2026, 4, 19, 22, 0)
        assert next_active_end(now, active_end_hour=22) == expected

    def test_exact_boundary_rolls_forward(self) -> None:
        # At 22:00 exactly, "end of today" is already reached → roll to tomorrow
        now = _ts(2026, 4, 18, 22, 0)
        expected = _ts(2026, 4, 19, 22, 0)
        assert next_active_end(now, active_end_hour=22) == expected

    def test_early_morning_returns_today_end(self) -> None:
        # 03:00 → today's 22:00 is still in the future
        now = _ts(2026, 4, 18, 3, 0)
        expected = _ts(2026, 4, 18, 22, 0)
        assert next_active_end(now, active_end_hour=22) == expected


def _ts(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> float:
    """Local-time epoch helper for active-hours tests."""
    return datetime.datetime(year, month, day, hour, minute).timestamp()


class TestActiveSecondsInRange:
    def test_full_active_day(self) -> None:
        # 7am to 10pm on one day = 15h
        start = _ts(2026, 4, 18, 7, 0)
        end = _ts(2026, 4, 18, 22, 0)
        assert active_seconds_in_range(start, end) == 15 * 3600

    def test_midnight_to_midnight_spans_one_active_block(self) -> None:
        # 00:00 to 24:00 same day = 15h active
        start = _ts(2026, 4, 18, 0, 0)
        end = _ts(2026, 4, 19, 0, 0)
        assert active_seconds_in_range(start, end) == 15 * 3600

    def test_range_entirely_inside_inactive_hours(self) -> None:
        # 23:00 to 06:00 = all inactive
        start = _ts(2026, 4, 18, 23, 0)
        end = _ts(2026, 4, 19, 6, 0)
        assert active_seconds_in_range(start, end) == 0

    def test_spans_partial_active_at_each_end(self) -> None:
        # 2pm to 8am next day = 8h (2pm-10pm) + 1h (7am-8am) = 9h
        start = _ts(2026, 4, 18, 14, 0)
        end = _ts(2026, 4, 19, 8, 0)
        assert active_seconds_in_range(start, end) == 9 * 3600

    def test_seven_days_exact(self) -> None:
        # 7 * 15h = 105h
        start = _ts(2026, 4, 11, 7, 0)
        end = _ts(2026, 4, 18, 7, 0)
        assert active_seconds_in_range(start, end) == 7 * 15 * 3600

    def test_custom_active_hours(self) -> None:
        # 9am-5pm = 8h per day
        start = _ts(2026, 4, 18, 0, 0)
        end = _ts(2026, 4, 19, 0, 0)
        assert (
            active_seconds_in_range(start, end, active_start_hour=9, active_end_hour=17)
            == 8 * 3600
        )


class TestElapsedActiveFraction:
    def test_zero_at_window_start(self) -> None:
        start = _ts(2026, 4, 11, 14, 0)
        window_length = 7 * 86400.0
        resets_at = start + window_length
        assert (
            elapsed_active_fraction(
                now=start, resets_at=resets_at, window_length=window_length
            )
            == 0.0
        )

    def test_one_at_window_end(self) -> None:
        start = _ts(2026, 4, 11, 14, 0)
        window_length = 7 * 86400.0
        resets_at = start + window_length
        assert (
            elapsed_active_fraction(
                now=resets_at, resets_at=resets_at, window_length=window_length
            )
            == 1.0
        )

    def test_midnight_does_not_advance_pace(self) -> None:
        """From 10pm to 7am next day, pace stays flat (no active seconds elapse)."""
        start = _ts(2026, 4, 11, 14, 0)  # window start 2pm
        window_length = 7 * 86400.0
        resets_at = start + window_length

        # Compare pace at 10pm day 0 vs 7am day 1 — both should equal the same fraction.
        frac_at_22 = elapsed_active_fraction(
            now=_ts(2026, 4, 11, 22, 0),
            resets_at=resets_at,
            window_length=window_length,
        )
        frac_at_7_next = elapsed_active_fraction(
            now=_ts(2026, 4, 12, 7, 0),
            resets_at=resets_at,
            window_length=window_length,
        )
        assert frac_at_22 == frac_at_7_next

    def test_during_day_advances_smoothly(self) -> None:
        """1 hour of activity during daytime increments pace by 1/105 of the week."""
        start = _ts(2026, 4, 11, 7, 0)  # window start at 7am so first day is clean 15h
        window_length = 7 * 86400.0
        resets_at = start + window_length

        frac_at_8am = elapsed_active_fraction(
            now=_ts(2026, 4, 11, 8, 0),
            resets_at=resets_at,
            window_length=window_length,
        )
        # 1 hour of active time out of 7 * 15 = 105
        assert abs(frac_at_8am - 1.0 / 105.0) < 1e-9


# ---------------------------------------------------------------------------
# format_clock_time
# ---------------------------------------------------------------------------
class TestFormatClockTime:
    def test_none_returns_empty(self) -> None:
        assert format_clock_time(None, now=0.0) == ""

    def test_same_day_shows_time_only(self) -> None:
        midday = _ts(2026, 4, 18, 12, 0)
        assert format_clock_time(midday + 60 * 60, now=midday) == "1pm"

    def test_other_day_includes_weekday(self) -> None:
        import time as _time

        now = _time.time()
        three_days = now + 3 * 86400
        result = format_clock_time(three_days, now=now)
        assert any(
            day in result for day in ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        )
