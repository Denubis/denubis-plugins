from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from workflow_statusline import codex_quota


def _rate_event(
    *, primary: dict | None, secondary: dict | None, limit_id: str | None = None
) -> str:
    return json.dumps(
        {
            "timestamp": "2026-08-11T08:00:00Z",
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "rate_limits": {
                    "limit_id": limit_id,
                    "primary": primary,
                    "secondary": secondary,
                },
            },
        }
    )


class CodexQuotaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.original_timezone = os.environ.get("TZ")
        os.environ["TZ"] = "Australia/Sydney"
        time.tzset()

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.original_timezone is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = cls.original_timezone
        time.tzset()

    def test_selects_the_seven_day_window_when_it_is_primary(self) -> None:
        quota = codex_quota
        event = json.loads(
            _rate_event(
                primary={
                    "used_percent": 14.0,
                    "window_minutes": 10_080,
                    "resets_at": 1_787_011_993,
                },
                secondary=None,
            )
        )

        self.assertEqual(
            quota.quota_from_event(event),
            (14.0, 10_080, 1_787_011_993),
        )

    def test_selects_the_seven_day_window_when_it_is_secondary(self) -> None:
        quota = codex_quota
        event = json.loads(
            _rate_event(
                primary={
                    "used_percent": 40.0,
                    "window_minutes": 300,
                    "resets_at": 1_786_000_000,
                },
                secondary={
                    "used_percent": 15.0,
                    "window_minutes": 10_080,
                    "resets_at": 1_787_011_993,
                },
            )
        )

        self.assertEqual(
            quota.quota_from_event(event),
            (15.0, 10_080, 1_787_011_993),
        )

    def test_reads_main_quota_before_newer_spark_event(self) -> None:
        quota = codex_quota
        main = _rate_event(
            primary={
                "used_percent": 24.0,
                "window_minutes": 10_080,
                "resets_at": 1_789_860_845,
            },
            secondary=None,
            limit_id="codex",
        )
        spark = _rate_event(
            primary={
                "used_percent": 0.0,
                "window_minutes": 300,
                "resets_at": 1_789_447_457,
            },
            secondary={
                "used_percent": 0.0,
                "window_minutes": 10_080,
                "resets_at": 1_790_034_257,
            },
            limit_id="codex_bengalfox",
        )
        with tempfile.TemporaryDirectory() as directory:
            rollout = Path(directory) / "rollout.jsonl"
            rollout.write_text(main + "\n" + spark + "\n")
            self.assertEqual(
                quota.quota_from_rollout(rollout), (24.0, 10_080, 1_789_860_845)
            )

    def test_only_main_and_legacy_buckets_are_accepted(self) -> None:
        quota = codex_quota
        for limit_id in ("codex", None, "codex_bengalfox", "another_pool"):
            with self.subTest(limit_id=limit_id):
                event = json.loads(
                    _rate_event(
                        primary={
                            "used_percent": 24.0,
                            "window_minutes": 10_080,
                            "resets_at": 1_789_860_845,
                        },
                        secondary=None,
                        limit_id=limit_id,
                    )
                )
                expected = (
                    (24.0, 10_080, 1_789_860_845)
                    if limit_id in ("codex", None)
                    else None
                )
                self.assertEqual(quota.quota_from_event(event), expected)
        del event["payload"]["rate_limits"]["limit_id"]
        self.assertEqual(quota.quota_from_event(event), (24.0, 10_080, 1_789_860_845))

    def test_pace_uses_the_same_active_hours_as_claude(self) -> None:
        quota = codex_quota
        start = time.mktime((2026, 8, 11, 7, 0, 0, 0, 0, -1))
        reset = start + 7 * 86_400

        at_8am = quota.pace_percent(
            now=start + 3_600,
            resets_at=reset,
            window_minutes=10_080,
        )
        at_10pm = quota.pace_percent(
            now=start + 15 * 3_600,
            resets_at=reset,
            window_minutes=10_080,
        )
        next_7am = quota.pace_percent(
            now=start + 24 * 3_600,
            resets_at=reset,
            window_minutes=10_080,
        )

        self.assertAlmostEqual(at_8am, 100 / 105)
        self.assertEqual(next_7am, at_10pm)

    def test_pace_never_exceeds_one_hundred_after_the_reset(self) -> None:
        quota = codex_quota
        start = time.mktime((2026, 8, 11, 7, 0, 0, 0, 0, -1))
        reset = start + 7 * 86_400

        # 22:00 on reset day: 120 active hours since the window opened against
        # 105 in the window, so an unclamped pace would read 114.
        past_reset = quota.pace_percent(
            now=reset + 15 * 3_600,
            resets_at=reset,
            window_minutes=10_080,
        )

        self.assertEqual(past_reset, 100.0)

    def test_renders_usage_over_pace_in_red(self) -> None:
        quota = codex_quota
        reset = time.mktime((2026, 8, 18, 10, 13, 0, 0, 0, -1))

        self.assertEqual(
            quota.render_quota(14.0, 7.0, reset, now=reset - 2 * 86_400),
            "#[bg=#26282e,fg=#ff8585]14\u00a77 Tu#[default]",
        )

    def test_renders_usage_under_pace_in_green(self) -> None:
        quota = codex_quota
        reset = time.mktime((2026, 8, 18, 10, 13, 0, 0, 0, -1))

        self.assertEqual(
            quota.render_quota(6.0, 7.0, reset, now=reset - 2 * 86_400),
            "#[bg=#26282e,fg=#86efac]6\u00a77 Tu#[default]",
        )

    def test_reset_switches_weekday_to_hour_at_24h_and_minutes_in_last_hour(
        self,
    ) -> None:
        quota = codex_quota
        reset = time.mktime((2026, 9, 17, 14, 30, 0, 0, 0, -1))
        for remaining, label in (
            (86_401, "Th"),
            (86_400, "14h"),
            (3_601, "14h"),
            (3_600, "14:30"),
            (60, "14:30"),
        ):
            with self.subTest(remaining=remaining):
                self.assertEqual(
                    quota.status_text(
                        Path("/not/read"),
                        now=reset - remaining,
                        snapshot=(10.0, 10_080, int(reset)),
                    ).split()[-1],
                    label + "#[default]",
                )

    def test_reads_the_latest_local_rollout(self) -> None:
        quota = codex_quota
        with tempfile.TemporaryDirectory() as directory:
            codex_home = Path(directory) / ".codex"
            sessions = codex_home / "sessions"
            sessions.mkdir(parents=True)
            older = sessions / "older.jsonl"
            newest = sessions / "newest.jsonl"
            older.write_text(
                _rate_event(
                    primary={
                        "used_percent": 3.0,
                        "window_minutes": 10_080,
                        "resets_at": 1_787_011_993,
                    },
                    secondary=None,
                )
                + "\n"
            )
            newest.write_text(
                _rate_event(
                    primary={
                        "used_percent": 14.0,
                        "window_minutes": 10_080,
                        "resets_at": 1_787_011_993,
                    },
                    secondary=None,
                )
                + "\n{partially-written"
            )

            database = sqlite3.connect(codex_home / "state_5.sqlite")
            database.execute(
                "CREATE TABLE threads ("
                "rollout_path TEXT NOT NULL, updated_at_ms INTEGER NOT NULL)"
            )
            database.executemany(
                "INSERT INTO threads VALUES (?, ?)",
                [(os.fspath(older), 1), (os.fspath(newest), 2)],
            )
            database.commit()
            database.close()

            self.assertEqual(
                quota.latest_quota(codex_home),
                (14.0, 10_080, 1_787_011_993),
            )

    def test_thread_activity_does_not_override_newer_quota_evidence(self) -> None:
        quota = codex_quota
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            paths = [home / f"thread-{i}.jsonl" for i in range(3)]
            for path, used, stamp in zip(
                paths,
                (27, 24, 25),
                (
                    "2026-09-10T08:00:00Z",
                    "2026-09-14T22:00:00Z",
                    "2026-09-14T23:00:00Z",
                ),
                strict=True,
            ):
                event = json.loads(
                    _rate_event(
                        primary={
                            "used_percent": used,
                            "window_minutes": 10_080,
                            "resets_at": 1_789_860_845,
                        },
                        secondary=None,
                        limit_id="codex",
                    )
                )
                event["timestamp"] = stamp
                path.write_text(json.dumps(event) + "\n")
            # A complete non-event JSON line has no timestamp and must not hide
            # the newest quota record earlier in that file.
            with paths[-1].open("a") as stream:
                stream.write("{}\n")
            # The busiest thread has the oldest main-quota evidence.
            with sqlite3.connect(home / "state_5.sqlite") as connection:
                connection.execute(
                    "CREATE TABLE threads (rollout_path TEXT, updated_at_ms INTEGER)"
                )
                connection.executemany(
                    "INSERT INTO threads VALUES (?, ?)",
                    [(str(path), 3 - i) for i, path in enumerate(paths)],
                )
            self.assertEqual(quota.latest_quota(home), (25.0, 10_080, 1_789_860_845))

    def test_evidence_without_a_usable_time_never_replaces_dated_evidence(
        self,
    ) -> None:
        def event(used: int, **timestamp: object) -> str:
            window = {
                "used_percent": used,
                "window_minutes": 10_080,
                "resets_at": 1_789_860_845,
            }
            fields = json.loads(_rate_event(primary=window, secondary=None))
            del fields["timestamp"]
            return json.dumps({**fields, **timestamp})

        dated = event(20, timestamp="2026-09-14T22:00:00Z")
        older = event(10, timestamp="2026-09-10T08:00:00Z")
        undated = event(90)
        for lines, alone, after_dated in (
            # An unreadable time is passed over, wherever the line stands.
            ([older, event(90, timestamp="soon")], 10, 20),
            # No time at all counts only while nothing better is known.
            ([undated], 90, 20),
            ([older, undated], 90, 20),
            # Lines that are not events are passed over.
            ([dated, "[1]", "not json"], 20, 20),
        ):
            with self.subTest(lines=lines), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                for name, content in (("dated", [dated]), ("other", lines)):
                    (home / name).write_text("\n".join(content))
                rollout = codex_quota.quota_from_rollout(home / "other")
                assert rollout is not None
                self.assertEqual(rollout[0], alone)
                with sqlite3.connect(home / "state_5.sqlite") as connection:
                    connection.execute(
                        "CREATE TABLE threads (rollout_path TEXT, updated_at_ms INT)"
                    )
                    connection.executemany(
                        "INSERT INTO threads VALUES (?, ?)",
                        [(str(home / "dated"), 2), (str(home / "other"), 1)],
                    )
                latest = codex_quota.latest_quota(home)
                assert latest is not None
                self.assertEqual(latest[0], after_dated)

    def test_a_rollout_that_cannot_be_read_gives_no_quota(self) -> None:
        self.assertIsNone(codex_quota.quota_from_rollout(Path("/not/there")))

    def test_does_not_display_an_expired_or_invalid_snapshot(self) -> None:
        quota = codex_quota
        for snapshot in (
            (14.0, 10_080, 199),
            (14.0, 10_080, 200),
            (float("nan"), 10_080, 500),
            (-1.0, 10_080, 500),
            (101.0, 10_080, 500),
            (14.0, 10_080, 10**20),
            (14.0, 10_080, 10**400),
        ):
            with self.subTest(snapshot=snapshot):
                self.assertEqual(
                    quota.status_text(
                        Path("/not/read"),
                        now=200.0,
                        snapshot=snapshot,
                    ),
                    "",
                )


if __name__ == "__main__":
    unittest.main()
