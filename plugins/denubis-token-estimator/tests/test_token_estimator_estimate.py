"""Tests for the report engine (estimate.py): per-leaf collection with month
faceting, and the rollup that collapses leaves to (person, project) totals.

This covers the "up and down" the disclosure needs: the per-(source, person,
project, month) leaf grain, and that rolling those up sums correctly.
"""

from __future__ import annotations

import collections
import json

import estimate as E
import pytest
import verify as V


def _write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


def _attr_r(cwd):
    return V.attribute(cwd, ["/r"])


def test_collect_claude_leaf_grain(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    _write_jsonl(
        root / "proj" / "main.jsonl",
        [
            {
                "type": "assistant",
                "cwd": "/r/Alice/ProjX",
                "timestamp": "2026-06-15T10:00:00Z",
                "message": {
                    "id": "A",
                    "model": "claude-opus-4",
                    "usage": {"output_tokens": 300},
                },
            },
            {
                "type": "user",
                "uuid": "u1",
                "cwd": "/r/Alice/ProjX",
                "timestamp": "2026-06-15T10:00:01Z",
                "message": {"content": [{"type": "text", "text": "hello there world"}]},
            },
        ],
    )
    monkeypatch.setattr(V, "CLAUDE_ROOT", root)
    leaves = collections.defaultdict(E._blank)
    E.collect_claude(leaves, _attr_r)
    assert leaves[("claude", "Alice", "ProjX", "2026-06")] == [300, 0, 3, 0]


def test_collect_claude_separates_injected_text_and_pasted_words(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    common = {"cwd": "/r/Alice/ProjX", "timestamp": "2026-06-15T10:00:01Z"}
    _write_jsonl(
        root / "proj" / "main.jsonl",
        [
            {  # compaction summary: not a human turn
                "type": "user",
                "uuid": "c1",
                "isCompactSummary": True,
                "message": {
                    "content": "This session is being continued from a previous one"
                },
                **common,
            },
            {  # relay from another Claude session: not a human turn
                "type": "user",
                "uuid": "x1",
                "message": {
                    "content": "Another Claude session sent a message:\n"
                    '<teammate-message teammate_id="a">\nreport body here\n'
                    "</teammate-message>"
                },
                **common,
            },
            {  # Escape boilerplate: not a human turn
                "type": "user",
                "uuid": "i1",
                "message": {"content": "[Request interrupted by user for tool use]"},
                **common,
            },
            {  # human turn with a paste: 3 original words, 4 pasted words
                "type": "user",
                "uuid": "h1",
                "message": {
                    "content": 'fix this\n<pasted_content id="1">\nalpha beta gamma '
                    'delta\n</pasted_content id="1">\nplease'
                },
                **common,
            },
        ],
    )
    monkeypatch.setattr(V, "CLAUDE_ROOT", root)
    leaves = collections.defaultdict(E._blank)
    E.collect_claude(leaves, _attr_r)
    assert leaves[("claude", "Alice", "ProjX", "2026-06")] == [0, 0, 3, 4]


def test_csv_leaf_grain_carries_pasted_words_column(tmp_path):
    import csv

    leaves = {("claude", "A", "P", "2026-06"): [20, 3, 4, 6]}
    out = tmp_path / "out.csv"
    E.write_csv(leaves, out)
    with out.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert rows == [
        {
            "source": "claude",
            "person": "A",
            "project": "P",
            "month": "2026-06",
            "main_tok": "20",
            "sub_tok": "3",
            "human_words": "4",
            "pasted_words": "6",
        }
    ]


def test_collect_claude_equal_max_attribution_is_traversal_order_independent(
    tmp_path, monkeypatch
):
    root = tmp_path / "projects"
    bob = root / "proj" / "bob.jsonl"
    alice = root / "proj" / "alice.jsonl"
    _write_jsonl(
        bob,
        [
            {
                "type": "assistant",
                "cwd": "/r/Bob/ProjY",
                "timestamp": "2026-06-15T10:00:01Z",
                "message": {
                    "id": "same-message",
                    "model": "claude-opus-4",
                    "usage": {"output_tokens": 300},
                },
            }
        ],
    )
    _write_jsonl(
        alice,
        [
            {
                "type": "assistant",
                "cwd": "/r/Alice/ProjX",
                "timestamp": "2026-06-15T10:00:00Z",
                "message": {
                    "id": "same-message",
                    "model": "claude-opus-4",
                    "usage": {"output_tokens": 300},
                },
            }
        ],
    )
    monkeypatch.setattr(V, "claude_files", lambda: [bob, alice])
    leaves = collections.defaultdict(E._blank)
    E.collect_claude(leaves, _attr_r)

    assert leaves[("claude", "Alice", "ProjX", "2026-06")] == [300, 0, 0, 0]
    assert leaves[("claude", "Bob", "ProjY", "2026-06")] == [0, 0, 0, 0]


def test_collect_claude_window_uses_message_origin_not_replay_time(
    tmp_path, monkeypatch
):
    root = tmp_path / "projects"
    _write_jsonl(
        root / "proj" / "main.jsonl",
        [
            {
                "type": "assistant",
                "cwd": "/r/Alice/ProjX",
                "timestamp": "2026-08-11T10:00:00Z",
                "message": {
                    "id": "inside",
                    "model": "claude-opus-4",
                    "usage": {"output_tokens": 100},
                },
            },
            {
                "type": "assistant",
                "cwd": "/r/Alice/ProjX",
                "timestamp": "2026-08-10T10:00:00Z",
                "message": {
                    "id": "before",
                    "model": "claude-opus-4",
                    "usage": {"output_tokens": 200},
                },
            },
            {
                "type": "user",
                "uuid": "inside-user",
                "cwd": "/r/Alice/ProjX",
                "timestamp": "2026-08-11T11:00:00Z",
                "message": {"content": "three human words"},
            },
            {
                "type": "user",
                "uuid": "before-user",
                "cwd": "/r/Alice/ProjX",
                "timestamp": "2026-08-10T11:00:00Z",
                "message": {"content": "excluded human words"},
            },
        ],
    )
    _write_jsonl(
        root / "proj" / "subagents" / "sub.jsonl",
        [
            {
                "type": "assistant",
                "cwd": "/r/Alice/ProjX",
                "timestamp": "2026-08-12T10:00:00Z",
                "message": {
                    "id": "inside",
                    "model": "claude-opus-4",
                    "usage": {"output_tokens": 300},
                },
            },
            {
                "type": "assistant",
                "cwd": "/r/Alice/ProjX",
                "timestamp": "2026-08-11T12:00:00Z",
                "message": {
                    "id": "before",
                    "model": "claude-opus-4",
                    "usage": {"output_tokens": 500},
                },
            },
        ],
    )
    monkeypatch.setattr(V, "CLAUDE_ROOT", root)
    leaves = collections.defaultdict(E._blank)
    E.collect_claude(
        leaves,
        _attr_r,
        start=V.parse_timestamp("2026-08-11T00:00:00Z"),
        end=V.parse_timestamp("2026-08-12T00:00:00Z"),
    )

    # "inside" is counted once at its main-thread origin, using its global MAX.
    # "before" is excluded even though a replay lands inside the window.
    assert leaves[("claude", "Alice", "ProjX", "(window)")] == [300, 0, 3, 0]


def test_collect_claude_window_user_dedup_is_traversal_order_independent(
    tmp_path, monkeypatch
):
    root = tmp_path / "projects"
    replay = root / "proj" / "replay.jsonl"
    origin = root / "proj" / "origin.jsonl"
    _write_jsonl(
        replay,
        [
            {
                "type": "user",
                "uuid": "same-turn",
                "cwd": "/r/Alice/ProjX",
                "timestamp": "2026-08-12T01:00:00Z",
                "message": {"content": "three human words"},
            }
        ],
    )
    _write_jsonl(
        origin,
        [
            {
                "type": "user",
                "uuid": "same-turn",
                "cwd": "/r/Alice/ProjX",
                "timestamp": "2026-08-11T01:00:00Z",
                "message": {"content": "three human words"},
            }
        ],
    )
    monkeypatch.setattr(V, "claude_files", lambda: [replay, origin])
    leaves = collections.defaultdict(E._blank)
    E.collect_claude(
        leaves,
        _attr_r,
        start=V.parse_timestamp("2026-08-11T00:00:00Z"),
        end=V.parse_timestamp("2026-08-12T00:00:00Z"),
    )

    assert leaves[("claude", "Alice", "ProjX", "(window)")] == [0, 0, 3, 0]


def test_collect_codex_leaf_grain(tmp_path, monkeypatch):
    root = tmp_path / "sessions"
    _write_jsonl(
        root / "2026" / "06" / "rollout-2026-06-15T09-00-00.jsonl",
        [
            {
                "type": "session_meta",
                "payload": {"id": "M1", "source": "cli", "cwd": "/r/Alice/ProjX"},
            },
            {
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {"total_token_usage": {"output_tokens": 800}},
                },
            },
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "text", "text": "two words here"}],
                },
            },
        ],
    )
    monkeypatch.setattr(V, "CODEX_ROOT", root)
    leaves = collections.defaultdict(E._blank)
    E.collect_codex(leaves, _attr_r)
    # month comes from the rollout filename; main-thread tokens land in slot 0.
    assert leaves[("codex", "Alice", "ProjX", "2026-06")] == [800, 0, 3, 0]


def test_collect_codex_uses_child_owned_counter_after_replay(tmp_path, monkeypatch):
    root = tmp_path / "sessions"
    parent = root / "2026" / "08" / "rollout-2026-08-16-parent.jsonl"
    child = root / "2026" / "08" / "rollout-2026-08-16-child.jsonl"
    _write_jsonl(
        parent,
        [
            {
                "timestamp": "2026-08-16T00:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "M1",
                    "source": "cli",
                    "cwd": "/r/Alice/ProjX",
                },
            },
            {
                "timestamp": "2026-08-16T00:00:05Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {"total_token_usage": {"output_tokens": 5_000}},
                },
            },
        ],
    )
    _write_jsonl(
        child,
        [
            {
                "timestamp": "2026-08-16T00:00:05Z",
                "type": "session_meta",
                "payload": {
                    "id": "S1",
                    "forked_from_id": "M1",
                    "source": {
                        "subagent": {"thread_spawn": {"parent_thread_id": "M1"}}
                    },
                    "cwd": "/r/Alice/ProjX",
                },
            },
            {
                "timestamp": "2026-08-16T00:00:05.100Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {"total_token_usage": {"output_tokens": 5_000}},
                },
            },
            {
                "timestamp": "2026-08-16T00:00:06Z",
                "type": "response_item",
                "payload": {
                    "type": "agent_message",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "Message Type: NEW_TASK\nDo the child work.",
                        }
                    ],
                },
            },
            {
                "timestamp": "2026-08-16T00:00:07Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {"total_token_usage": {"output_tokens": 6_500}},
                },
            },
        ],
    )
    monkeypatch.setattr(V, "CODEX_ROOT", root)
    leaves = collections.defaultdict(E._blank)
    E.collect_codex(leaves, _attr_r)

    assert leaves[("codex", "Alice", "ProjX", "2026-08")] == [5_000, 1_500, 0, 0]


def test_collect_codex_window_uses_owned_counter_delta(tmp_path, monkeypatch):
    root = tmp_path / "sessions"
    _write_jsonl(
        root / "2026" / "08" / "rollout-2026-08-16-main.jsonl",
        [
            {
                "timestamp": "2026-08-10T00:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "M1",
                    "source": "cli",
                    "cwd": "/r/Alice/ProjX",
                },
            },
            {
                "timestamp": "2026-08-10T23:59:59Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {"total_token_usage": {"output_tokens": 100}},
                },
            },
            {
                "timestamp": "2026-08-11T01:00:00Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {"total_token_usage": {"output_tokens": 900}},
                },
            },
            {
                "timestamp": "2026-08-12T00:00:00Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {"total_token_usage": {"output_tokens": 1_200}},
                },
            },
            {
                "timestamp": "2026-08-11T02:00:00Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "text", "text": "inside human words"}],
                },
            },
            {
                "timestamp": "2026-08-10T02:00:00Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "text", "text": "outside human words"}],
                },
            },
        ],
    )
    monkeypatch.setattr(V, "CODEX_ROOT", root)
    leaves = collections.defaultdict(E._blank)
    E.collect_codex(
        leaves,
        _attr_r,
        start=V.parse_timestamp("2026-08-11T00:00:00Z"),
        end=V.parse_timestamp("2026-08-12T00:00:00Z"),
    )

    # Inclusive start, exclusive end: 900 - 100; the 1,200 event is excluded.
    assert leaves[("codex", "Alice", "ProjX", "(window)")] == [800, 0, 3, 0]


def test_rollup_collapses_to_person_project():
    leaves = {
        ("claude", "A", "P", "2026-05"): [10, 1, 2, 5],
        ("claude", "A", "P", "2026-06"): [20, 3, 4, 6],
        ("codex", "A", "P", "2026-06"): [5, 0, 1, 0],
    }
    agg = E.rollup(leaves)
    assert agg[("A", "P")] == [35, 4, 7, 11]


def test_rollup_keeps_month_when_asked():
    leaves = {
        ("claude", "A", "P", "2026-05"): [10, 1, 2, 5],
        ("claude", "A", "P", "2026-06"): [20, 3, 4, 6],
        ("codex", "A", "P", "2026-06"): [5, 0, 1, 0],
    }
    aggm = E.rollup(leaves, keep_month=True)
    assert aggm[("A", "P", "2026-06")] == [25, 3, 5, 6]
    assert aggm[("A", "P", "2026-05")] == [10, 1, 2, 5]


PERSON_LEAVES = {
    ("claude", "Jo", "Maps", "2026-05"): [1000, 200, 30, 4],
    ("codex", "Jo", "Maps", "2026-05"): [500, 0, 10, 0],
    ("claude", "Jo", "Maps", "2026-06"): [0, 300, 5, 1],
    ("claude", "Jo", "Birds", "2026-06"): [0, 0, 7, 0],
    ("claude", "Al", "Maps", "2026-06"): [9999, 9999, 9999, 9999],
}
PERSON_REPORT = [
    "",
    "=" * 72,
    "Jo \u2014 all projects",
    "=" * 72,
    "project                                      main_tok    sub_tok  sub%"
    "  own_words   pasted",
    "",
    "Birds                                               0          0    0%"
    "          7        0",
    "   2026-06                                          0          0    0%"
    "          7        0",
    "",
    "Maps                                            1,500        500   25%"
    "         45        5",
    "   2026-05                                      1,500        200   12%"
    "         40        4",
    "   2026-06                                          0        300  100%"
    "          5        1",
    "",
    "=" * 72,
    "Jo TOTAL: 2,000 output tokens (25% subagent), 52 own human words + 5 pasted",
]


@pytest.mark.parametrize("by_month", [True, False])
def test_print_person_totals_each_project_and_the_person(capsys, by_month):
    E.print_person(PERSON_LEAVES, "Jo", by_month)
    expected = [
        line for line in PERSON_REPORT if by_month or not line.startswith("   2026")
    ]
    assert capsys.readouterr().out.splitlines() == expected


def test_print_project_totals_its_months(capsys):
    E.print_project(PERSON_LEAVES, "Jo", "Maps", by_month=True)
    rows = capsys.readouterr().out.splitlines()
    assert rows[6:8] == [
        "2026-05              1,500         200   12%          40         4",
        "2026-06                  0         300  100%           5         1",
    ]
    assert rows[9] == (
        "TOTAL                1,500         500   25%          45         5"
    )


def test_codex_words_and_months_follow_the_window(monkeypatch):
    """Only a root thread's typed words count; an undated turn is outside a window."""
    start, end = (V.parse_timestamp(f"2026-06-0{day}T00:00:00Z") for day in (2, 3))
    inside = V.parse_timestamp("2026-06-02T12:00:00Z")

    def thread(file, kind, output):
        return {
            "file": file,
            "cwd": "/r/Alice/ProjX",
            "kind": kind,
            "output_tokens": output,
            "owned_events": [(inside, output)],
            "user_texts": [
                (inside, "two words"),
                (start, "now"),
                (end, "too late"),
                (None, "no date at all"),
                (inside, "<skill>injected text</skill>"),
            ],
        }

    monkeypatch.setattr(
        V,
        "codex_threads",
        lambda: [
            thread("/s/rollout-2026-06-02T12-00-00-a.jsonl", "main", 70),
            thread("/s/rollout-2026-06-02T12-00-00-b.jsonl", "sub", 5),
            thread("/s/rollout-odd.jsonl", "main", 1),
        ],
    )
    leaves = collections.defaultdict(E._blank)
    E.collect_codex(leaves, _attr_r)
    assert leaves == {
        ("codex", "Alice", "ProjX", "2026-06"): [70, 5, 9, 0],
        ("codex", "Alice", "ProjX", "(no-date)"): [1, 0, 9, 0],
    }
    leaves = collections.defaultdict(E._blank)
    E.collect_codex(leaves, _attr_r, start=start, end=end)
    assert leaves == {("codex", "Alice", "ProjX", "(window)"): [71, 5, 6, 0]}


def test_share():
    assert E.share(3, 1) == 25.0
    assert E.share(0, 0) == 0.0


def test_parse_args_accepts_paired_aware_window():
    args = E.parse_args(
        [
            "--dir",
            ".",
            "--start",
            "2026-08-11T05:37:40.185+00:00",
            "--end",
            "2026-08-16T07:44:15.657Z",
        ]
    )

    assert args.start == V.parse_timestamp("2026-08-11T05:37:40.185Z")
    assert args.end == V.parse_timestamp("2026-08-16T07:44:15.657Z")


@pytest.mark.parametrize(
    "window_args",
    [
        ["--start", "2026-08-11T00:00:00Z"],
        [
            "--start",
            "2026-08-11T00:00:00",
            "--end",
            "2026-08-12T00:00:00Z",
        ],
        [
            "--start",
            "2026-08-12T00:00:00Z",
            "--end",
            "2026-08-11T00:00:00Z",
        ],
        [
            "--month",
            "--start",
            "2026-08-11T00:00:00Z",
            "--end",
            "2026-08-12T00:00:00Z",
        ],
    ],
)
def test_parse_args_rejects_invalid_window(window_args):
    with pytest.raises(SystemExit):
        E.parse_args(["--dir", ".", *window_args])
