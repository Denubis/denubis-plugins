"""What many sessions' redraws, taken together, record and show about one account."""

from __future__ import annotations

import datetime
import io
import json
import re
import subprocess
import sys
import time
from typing import TYPE_CHECKING
from unittest import mock

import pytest
from workflow_statusline.__main__ import main
from workflow_statusline.quota_cell import parse_snapshot

if TYPE_CHECKING:
    from pathlib import Path

    from workflow_statusline.quota_cell import QuotaSnapshot

HOUR = 3600.0
NOON = datetime.datetime(2026, 4, 18, 12, 0).timestamp()
RESETS_AT = NOON + 3 * 24 * HOUR
# Forecasts are read just after noon, so that none falls on the edge of a minute.
NOW = NOON + 10


@pytest.fixture(autouse=True)
def cache_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.delenv("TMUX", raising=False)
    return tmp_path


def _redraw(payload: dict[str, object], at: float) -> str:
    """Redraw one session's status line at a given time, and return its second line."""
    printed = io.StringIO()
    with (
        mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
        mock.patch.object(sys, "stdout", printed),
        mock.patch("workflow_statusline.__main__.time") as clock,
    ):
        clock.time.return_value = at
        main()
    return re.sub(r"\033\[[0-9;]*m", "", printed.getvalue().splitlines()[1])


def _claude(
    session: str, used: float, at: float, *, resets_at: float = RESETS_AT
) -> str:
    window = {"used_percentage": used, "resets_at": resets_at}
    return _redraw(
        {
            "cwd": "/nonexistent",
            "session_id": session,
            "rate_limits": {"seven_day": window},
        },
        at,
    )


def _samples(home: Path) -> list[tuple[str, float]]:
    """Return the session and figure of every recorded reading, oldest first."""
    lines = (home / "claude-statusline" / "rate-seven_day").read_text().splitlines()
    return [(line.split("|")[3], float(line.split("|")[1])) for line in lines]


def _snapshot(home: Path) -> QuotaSnapshot | None:
    text = (home / "claude-statusline" / "quota-seven_day").read_text()
    return parse_snapshot(text)


def _seed(home: Path, samples: list[tuple[float, float, str]]) -> None:
    """Write a sample file as a version that recorded every redraw left it."""
    folder = home / "claude-statusline"
    folder.mkdir()
    (folder / "rate-seven_day").write_text(
        "".join(f"{at}|{used}|4242|{session}\n" for at, used, session in samples)
    )


class TestIdleSession:
    def test_repeated_reading_is_not_recorded(self, cache_home: Path) -> None:
        _claude("idle", 2, NOON)
        _claude("busy", 20, NOON + HOUR)
        snapshot = _snapshot(cache_home)

        _claude("idle", 2, NOON + 2 * HOUR)

        assert _samples(cache_home) == [("idle", 2), ("busy", 20)]
        assert _snapshot(cache_home) == snapshot

    def test_shows_what_the_account_has_used(self) -> None:
        _claude("idle", 2, NOON)
        _claude("busy", 20, NOON + HOUR)

        assert "7d:20%" in _claude("idle", 2, NOON + 2 * HOUR)

    def test_old_first_reading_does_not_count(self, cache_home: Path) -> None:
        """A session the file does not know may bring a figure from hours ago."""
        _claude("busy", 20, NOON)

        assert "7d:20%" in _claude("unknown", 2, NOON + HOUR)
        assert _snapshot(cache_home) == (NOON, 20, RESETS_AT)

    def test_counts_again_when_its_figure_changes(self) -> None:
        _claude("busy", 20, NOON)
        _claude("idle", 2, NOON + HOUR)

        # Still below the account's figure, so only a session that counts can set it.
        assert "7d:3%" in _claude("idle", 3, NOON + 2 * HOUR)

    def test_reading_from_a_finished_window_is_not_recorded(
        self, cache_home: Path
    ) -> None:
        after = RESETS_AT + HOUR
        _claude("busy", 3, after, resets_at=RESETS_AT + 7 * 24 * HOUR)

        _claude("idle", 47, after + HOUR)

        assert _samples(cache_home) == [("busy", 3)]


class TestReset:
    def test_reset_inside_the_window_shows_at_once(self) -> None:
        _claude("one", 98, NOON)
        _claude("two", 99, NOON + HOUR)

        assert "7d:0%" in _claude("one", 0, NOON + 2 * HOUR)

    def test_same_figure_in_a_new_window_replaces_the_old_one(
        self, cache_home: Path
    ) -> None:
        """The figure alone cannot show this news: the recorded window is over."""
        _claude("one", 5, RESETS_AT - HOUR)
        next_reset = RESETS_AT + 7 * 24 * HOUR

        _claude("one", 5, RESETS_AT + HOUR, resets_at=next_reset)

        assert _snapshot(cache_home) == (RESETS_AT + HOUR, 5, next_reset)


class TestForecast:
    def test_reset_inside_the_window_does_not_flatten_it(
        self, cache_home: Path
    ) -> None:
        # 80 to 99 before the reset, then 10 points an hour for the last six hours.
        before = [(NOON - 11 * HOUR + i * 450, 80 + i / 2, "one") for i in range(39)]
        after = [(NOON - 6 * HOUR + i * 360, float(i), "one") for i in range(60)]
        _seed(cache_home, [*before, *after])

        # 40 points to go at 10 an hour.
        assert "WeekStop:4pm" in _claude("one", 60, NOW)

    def test_flat_stretch_slows_it(self, cache_home: Path) -> None:
        # 60 points in two hours, then nothing for ten: 5 an hour, 40 to go.
        climb = [(NOON - 12 * HOUR + i * 120, float(i), "one") for i in range(61)]
        _seed(cache_home, climb)

        assert "WeekStop:8pm" in _claude("one", 60, NOW)

    def test_use_before_the_last_twelve_hours_does_not_count(
        self, cache_home: Path
    ) -> None:
        # 40 points long ago, then 20 in the last twelve hours: a day for the other 40.
        long_ago = [(NOON - 30 * HOUR, 0.0, "one"), (NOON - 13 * HOUR, 40.0, "one")]
        _seed(cache_home, long_ago)

        assert "WeekStop:Sun 12pm" in _claude("one", 60, NOW)

    def test_history_with_idle_repeats_gives_the_real_rate(
        self, cache_home: Path
    ) -> None:
        # One session climbs 5 an hour; an idle one repeats itself ten times a step.
        history = []
        for step in range(24):
            at = NOON - 12 * HOUR + step * HOUR / 2
            history += [(at + 60 * n, 2.0, "idle") for n in range(10)]
            history.append((at + 700, 2.5 * step, "busy"))
        _seed(cache_home, history)

        # At noon 60 are used: about 5 an hour and 40 to go, so about eight hours.
        line = _claude("busy", 60, NOW)
        assert re.search(r"WeekStop:(7:[345]\d|8(:[012]\d)?)pm", line)

    def test_no_forecast_before_two_hours_of_history(self) -> None:
        _claude("one", 10, NOON)

        assert "WeekStop" not in _claude("one", 60, NOON + 1.9 * HOUR)
        assert "WeekStop" in _claude("one", 61, NOON + 2.1 * HOUR)

    def test_day_stop_when_past_the_pace_for_tonight(self) -> None:
        # The window opened this morning, so tonight's pace is a seventh.
        resets_at = NOON - 4 * HOUR + 7 * 24 * HOUR
        _claude("one", 40, NOON - 3 * HOUR, resets_at=resets_at)

        line = _claude("one", 50, NOON, resets_at=resets_at)
        assert "DayStop:go to sleep!" in line

    def test_no_week_stop_when_the_reset_comes_first(self) -> None:
        # At 10 points an hour the other 80 take eight hours; the reset is in one.
        _claude("one", 0, NOON - 2 * HOUR, resets_at=NOON + HOUR)

        line = _claude("one", 20, NOON, resets_at=NOON + HOUR)
        assert "WeekStop" not in line

    def test_small_fall_between_fractions_is_not_a_reset(self) -> None:
        """Antigravity's figure moves down a little as well as up."""

        def redraw(used: float, at: float) -> str:
            reset = datetime.datetime.fromtimestamp(RESETS_AT, datetime.UTC)
            weekly = {
                "remaining_fraction": 1 - used / 100,
                "reset_time": reset.isoformat(),
            }
            return _redraw(
                {
                    "cwd": "/nonexistent",
                    "product": "antigravity",
                    "conversation_id": "one",
                    "quota": {"gemini-weekly": weekly},
                },
                at,
            )

        redraw(40.0, NOON - 4 * HOUR)
        redraw(61.0, NOON - HOUR)

        # 20 points in four hours; the fall to 60 must not restart the history.
        assert "WeekStop:8pm" in redraw(60.0, NOW)


class TestTogether:
    def test_readings_taken_at_once_all_land(self, cache_home: Path) -> None:
        resets_at = time.time() + 24 * HOUR
        redraws = []
        for i in range(12):
            window = {"used_percentage": 20 + i, "resets_at": resets_at}
            payload = {
                "cwd": "/nonexistent",
                "session_id": f"session-{i}",
                "rate_limits": {"seven_day": window},
            }
            redraw = subprocess.Popen(
                [sys.executable, "-m", "workflow_statusline"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                text=True,
            )
            redraws.append((redraw, json.dumps(payload)))
        for redraw, payload in redraws:
            assert redraw.stdin is not None
            redraw.stdin.write(payload)
            redraw.stdin.close()
        assert [redraw.wait(timeout=30) for redraw, _payload in redraws] == [0] * 12

        assert sorted(_samples(cache_home)) == sorted(
            (f"session-{i}", 20 + i) for i in range(12)
        )
        snapshot = _snapshot(cache_home)
        assert snapshot is not None
        assert snapshot[1] == 31


def test_five_hour_window_is_shown_and_leaves_no_file(cache_home: Path) -> None:
    window = {"used_percentage": 23, "resets_at": NOON + HOUR}
    line = _redraw(
        {
            "cwd": "/nonexistent",
            "session_id": "one",
            "rate_limits": {"five_hour": window},
        },
        NOON,
    )

    assert "5h:23%" in line
    assert not list(cache_home.rglob("*five_hour*"))
