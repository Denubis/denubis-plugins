"""Tests for workflow_statusline.cache module."""

from __future__ import annotations

import fcntl
import os
import threading
import time
from pathlib import Path

import pytest
from workflow_statusline import cache
from workflow_statusline.ratelimit import Reading


class TestReadIfFresh:
    def test_returns_contents_when_fresh(self, tmp_path: Path) -> None:
        """Fresh file should return its stripped contents."""
        cache_file = str(tmp_path / "test_cache")
        with Path(cache_file).open("w") as f:
            f.write("hello\n")
        result = cache.read_if_fresh(cache_file, max_age=10)
        assert result == "hello"

    def test_returns_none_when_stale(self, tmp_path: Path) -> None:
        """File older than max_age should return None."""
        cache_file = str(tmp_path / "test_cache")
        with Path(cache_file).open("w") as f:
            f.write("old data")
        # Set mtime to 20 seconds ago
        old_time = time.time() - 20
        os.utime(cache_file, (old_time, old_time))
        result = cache.read_if_fresh(cache_file, max_age=5)
        assert result is None

    def test_returns_none_when_missing(self) -> None:
        """Non-existent file should return None."""
        result = cache.read_if_fresh("/tmp/nonexistent_cache_file_xyz", max_age=10)
        assert result is None

    def test_strips_whitespace(self, tmp_path: Path) -> None:
        """Contents should be stripped of leading/trailing whitespace."""
        cache_file = str(tmp_path / "test_cache")
        with Path(cache_file).open("w") as f:
            f.write("  data  \n")
        result = cache.read_if_fresh(cache_file, max_age=10)
        assert result == "data"


class TestWrite:
    def test_writes_data(self, tmp_path: Path) -> None:
        """Write should create a file with the given data."""
        cache_file = str(tmp_path / "test_cache")
        cache.write(cache_file, "test_data")
        with Path(cache_file).open() as f:
            assert f.read() == "test_data"

    def test_overwrites_existing(self, tmp_path: Path) -> None:
        """Write should overwrite existing file contents."""
        cache_file = str(tmp_path / "test_cache")
        cache.write(cache_file, "old")
        cache.write(cache_file, "new")
        with Path(cache_file).open() as f:
            assert f.read() == "new"


class TestReadReadings:
    def test_returns_nothing_for_a_missing_file(self, tmp_path: Path) -> None:
        assert cache.read_readings(str(tmp_path / "missing")) == []

    def test_skips_malformed_lines(self, tmp_path: Path) -> None:
        rate_file = tmp_path / "rate-seven_day"
        rate_file.write_text(
            "1000.0|50.5|111|one\nbadline\n1500.0|x|1|one\n2000.0|75|222|\n"
        )

        assert cache.read_readings(str(rate_file)) == [
            Reading(1000.0, 50.5, 111, "one"),
            Reading(2000.0, 75.0, 222, ""),
        ]


class TestRecordReading:
    RESETS_AT = 90 * 86400.0

    @pytest.fixture(autouse=True)
    def _cache_home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))

    def _record(self, at: float, used: float, session: str = "one") -> float:
        """Record a reading and return the account's figure."""
        return cache.record_reading(
            Reading(at, used, 1, session), self.RESETS_AT
        ).used_pct

    def test_waits_for_another_writer(self) -> None:
        self._record(1000.0, 10.0)
        with Path(cache.rate_cache_path("seven_day") + ".lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            threading.Timer(0.05, fcntl.flock, (lock, fcntl.LOCK_UN)).start()
            self._record(2000.0, 20.0)

        assert self._record(3000.0, 10.0, "another") == 20.0

    def test_goes_on_without_writing_when_the_lock_stays_taken(self) -> None:
        self._record(1000.0, 10.0)
        with Path(cache.rate_cache_path("seven_day") + ".lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            assert self._record(2000.0, 20.0) == 20.0
        recorded = cache.read_readings(cache.rate_cache_path("seven_day"))
        assert [r.used_pct for r in recorded] == [10.0]

        # The next redraw brings the same news.
        self._record(3000.0, 20.0)
        recorded = cache.read_readings(cache.rate_cache_path("seven_day"))
        assert [r.used_pct for r in recorded] == [10.0, 20.0]

    def test_keeps_readings_for_the_length_of_the_window(self) -> None:
        for day in range(10):
            self._record(1000.0 + day * 86400, float(day))

        recorded = cache.read_readings(cache.rate_cache_path("seven_day"))
        assert [r.used_pct for r in recorded] == [2, 3, 4, 5, 6, 7, 8, 9]


class TestDefaultCachePath:
    def test_returns_path_under_xdg_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
        path = cache.rate_cache_path("seven_day")
        assert str(tmp_path) in path
        assert "claude-statusline" in path
        assert "rate-seven_day" in path

    def test_respects_xdg_cache_home(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        xdg = tmp_path / "xdg"
        monkeypatch.setenv("XDG_CACHE_HOME", str(xdg))
        path = cache.rate_cache_path("seven_day")
        assert str(xdg) in path
        assert "rate-seven_day" in path


class TestQuotaSnapshot:
    """The quota snapshot is the external contract read by the byobu cell
    (workflow_statusline.claude_quota): one line, ``timestamp|used_pct|resets_at``.
    """

    def test_path_lives_beside_rate_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
        path = cache.quota_snapshot_path("seven_day")
        assert str(tmp_path) in path
        assert "claude-statusline" in path
        assert path.endswith("quota-seven_day")

    def test_respects_custom_namespace(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
        rate_path = cache.rate_cache_path("seven_day", namespace=cache.AGY_NAMESPACE)
        snap_path = cache.quota_snapshot_path(
            "seven_day", namespace=cache.AGY_NAMESPACE
        )
        assert rate_path == str(tmp_path / "agy-statusline" / "rate-seven_day")
        assert snap_path == str(tmp_path / "agy-statusline" / "quota-seven_day")
