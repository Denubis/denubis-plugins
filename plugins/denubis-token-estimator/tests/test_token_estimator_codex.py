"""The Codex counting rule, over hand-made rollouts in the shape Codex writes.

Each reading holds the thread's output so far and the output of the response that has
just ended. A copied log is stamped with the moment its file was opened. The tests ask
for whole totals, exact windows and months, because the one rule serves all three.
"""

from __future__ import annotations

import collections
import json
from datetime import UTC, datetime, timedelta

import estimate as E
import pytest
import verify as V

OPENED = datetime(2026, 8, 16, tzinfo=UTC)
PROJECT = "/r/Alice/ProjX"
LEAF = ("codex", "Alice", "ProjX")


def _at(minute):
    return (OPENED + timedelta(minutes=minute)).isoformat()


def _opening(thread, minute, *, parent=None, subagent=False, cwd=PROJECT):
    source = {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}
    return {
        "timestamp": _at(minute),
        "type": "session_meta",
        "payload": {
            "id": thread,
            "forked_from_id": parent,
            "source": source if subagent else "cli",
            "cwd": cwd,
        },
    }


def _reading(minute, output, response):
    """The counter at ``output`` after a response of ``response`` tokens."""
    return {
        "timestamp": _at(minute),
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {
                "total_token_usage": {
                    "output_tokens": output,
                    "total_tokens": output * 20,
                },
                "last_token_usage": {
                    "output_tokens": response,
                    "total_tokens": response * 20,
                },
            },
        },
    }


def _typed(minute, text):
    return {
        "timestamp": _at(minute),
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": text}],
        },
    }


def _task(minute):
    """The message that hands a subagent its work."""
    text = "Message Type: NEW_TASK\nImplement the bounded task."
    return {
        "timestamp": _at(minute),
        "type": "response_item",
        "payload": {
            "type": "agent_message",
            "content": [{"type": "input_text", "text": text}],
        },
    }


def _copied(records, minute):
    """The records of a parent's log as a child's file repeats them on opening."""
    return [record | {"timestamp": _at(minute + 0.001)} for record in records]


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    """Return a function that writes rollout files, in an order unlike their age."""
    root = tmp_path / "sessions"
    monkeypatch.setattr(V, "CODEX_ROOT", root)
    monkeypatch.setattr(V, "ROOTS", ["/r"])

    def write(*rollouts):
        for place, records in enumerate(rollouts):
            path = root / "2026" / "08" / f"rollout-{len(rollouts) - place}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            lines = [json.dumps(record) + "\n" for record in records]
            path.write_text("".join(lines), encoding="utf-8")

    return write


def _leaves(start=None, end=None):
    leaves = collections.defaultdict(E._blank)
    E.collect_codex(leaves, lambda cwd: V.attribute(cwd, ["/r"]), start=start, end=end)
    return leaves


def _window(start, end=1_000_000):
    """The root and subagent output between two minutes."""
    leaves = _leaves(OPENED + timedelta(minutes=start), OPENED + timedelta(minutes=end))
    return leaves[(*LEAF, "(window)")][:2]


def _total():
    result = V.codex_pass()
    return [result["main_tok"], result["sub_tok"]]


PARENT = [
    _opening("M1", 0),
    _reading(1, 1_000, 1_000),
    _reading(2, 5_000, 4_000),
]


def _child(*records, parent="M1"):
    return [_opening("S1", 3, parent=parent, subagent=True), *records]


# ------------------------------------------------- one series for each thread
def test_a_resumed_thread_is_one_series(corpus):
    corpus(
        [_opening("M1", 0), _reading(1, 100, 100), _reading(2, 300, 200)],
        [_opening("M1", 10), _reading(11, 350, 50), _reading(12, 600, 250)],
    )
    assert _total() == [600, 0]
    assert _window(1.5, 11.5) == [250, 0]
    assert _window(11.5) == [250, 0]


def test_a_resumed_thread_that_took_up_an_older_count_loses_nothing(corpus):
    corpus(
        [_opening("M1", 0), _reading(1, 100, 100), _reading(2, 300, 200)],
        # The last 200 were never saved to the counter that this file carries on.
        [_opening("M1", 10), _reading(11, 350, 250), _reading(12, 360, 10)],
    )
    assert _total() == [300 + 260, 0]
    assert _window(10.5) == [260, 0]


def test_a_resumed_thread_takes_up_a_count_it_held_before_a_restart(corpus):
    corpus(
        [*PARENT, _reading(2.5, 60, 60)],
        [_opening("M1", 10), _reading(11, 5_010, 10)],
    )
    assert _total() == [5_000 + 60 + 10, 0]
    assert _window(10) == [10, 0]


def test_going_back_to_an_older_count_does_not_count_its_response_again(corpus):
    """Codex can repeat the reading that it goes back to before the next response."""
    corpus(
        [*PARENT, _reading(2.5, 9_000, 4_000)],
        [_opening("M1", 10), _reading(11, 5_000, 4_000), _reading(12, 5_010, 10)],
    )
    assert _total() == [9_000 + 10, 0]
    assert V.codex_pass()["counter_starts"] == {
        "opened at zero": 1,
        "went back to an earlier count": 1,
    }


def test_output_on_both_sides_of_a_restart_is_counted(corpus):
    corpus(
        [
            _opening("M1", 0),
            _reading(1, 100, 100),
            _reading(2, 300, 200),
            _reading(3, 50, 50),
            _reading(4, 90, 40),
        ]
    )
    assert _total() == [390, 0]
    assert _window(1.5, 3.5) == [250, 0]
    assert _window(3.5) == [40, 0]


def test_a_restart_that_begins_above_the_last_count_is_still_a_restart(corpus):
    corpus([_opening("M1", 0), _reading(1, 100, 100), _reading(2, 500, 500)])
    assert _total() == [600, 0]


def test_a_restart_in_a_resumed_thread(corpus):
    corpus(
        [_opening("M1", 0), _reading(1, 100, 100), _reading(2, 300, 200)],
        [
            _opening("M1", 10),
            _reading(11, 340, 40),
            _reading(12, 30, 30),
            _reading(13, 70, 40),
        ],
    )
    assert _total() == [410, 0]
    assert _window(1.5, 12.5) == [270, 0]
    assert _window(12.5) == [40, 0]


def test_a_repeated_reading_adds_nothing(corpus):
    corpus(
        [
            _opening("M1", 0),
            _reading(1, 100, 100),
            _reading(2, 100, 100),
            _reading(3, 100, 0),
            _reading(4, 130, 30),
        ]
    )
    assert _total() == [130, 0]
    assert _window(1.5) == [30, 0]


def test_a_reading_lost_to_a_torn_line_is_still_in_the_count(corpus, tmp_path):
    corpus([_opening("M1", 0), _reading(1, 500, 500)])
    (rollout,) = (tmp_path / "sessions").rglob("rollout-*.jsonl")
    with rollout.open("a", encoding="utf-8") as log:
        log.write('{"type": "event_msg", "payload": {"type": "token_co\n\n')
        log.write(json.dumps(_reading(3, 900, 100)) + "\n")
    assert _total() == [900, 0]


# ------------------------------------------------------- what a parent's log explains
@pytest.mark.parametrize(
    ("child", "own"),
    [
        pytest.param(
            _child(_reading(4, 400, 400), _reading(5, 900, 500)),
            900,
            id="no copy, counter from zero",
        ),
        pytest.param(
            _child(_reading(4, 6_000, 1_000), _reading(5, 7_000, 1_000)),
            2_000,
            id="no copy, counter from the parent's count",
        ),
        pytest.param(
            _child(
                *_copied(PARENT[1:], 3),
                _reading(4, 5_200, 200),
                _reading(5, 6_500, 1_300),
            ),
            1_500,
            id="copy, counter goes on from it",
        ),
        pytest.param(
            _child(
                *_copied(PARENT[1:], 3),
                _reading(4, 400, 400),
                _reading(5, 2_000, 1_600),
            ),
            2_000,
            id="copy, counter from zero",
        ),
        pytest.param(
            _child(*_copied(PARENT[2:], 3), _reading(4, 5_200, 200)),
            200,
            id="copy of the last part of the parent's log",
        ),
        pytest.param(
            _child(*_copied(PARENT[1:], 3), _reading(4, 5_000, 4_000)),
            0,
            id="copy whose last reading is repeated later",
        ),
        pytest.param(
            _child(*_copied(PARENT[1:], 3)), 0, id="copy, and no work of its own"
        ),
    ],
)
def test_a_child_is_credited_with_its_own_output_only(corpus, child, own):
    corpus(PARENT, child)
    assert _total() == [5_000, own]
    assert _window(3) == [0, own]


def test_a_window_can_hold_only_the_first_response_after_a_copy(corpus):
    corpus(
        PARENT,
        _child(
            *_copied(PARENT[1:], 3), _reading(4, 5_200, 200), _reading(5, 6_500, 1_300)
        ),
    )
    assert _window(3.5, 5) == [0, 200]
    assert _window(4, 5) == [0, 200]
    assert _window(5, 6) == [0, 1_300]


def test_a_child_with_a_copy_and_a_restart(corpus):
    corpus(
        PARENT,
        _child(
            *_copied(PARENT[1:], 3),
            _task(3.5),
            _reading(4, 5_200, 200),
            _reading(5, 300, 300),
            _reading(6, 700, 400),
        ),
    )
    assert _total() == [5_000, 900]
    assert _window(4.5) == [0, 700]


def test_a_child_of_a_resumed_parent_copies_from_both_of_its_files(corpus):
    resumed = [_opening("M1", 2.5), _reading(2.8, 5_100, 100)]
    corpus(
        PARENT,
        resumed,
        _child(*_copied([*PARENT[1:], resumed[1]], 3), _reading(4, 5_130, 30)),
    )
    assert _total() == [5_100, 30]


def test_a_forked_root_keeps_neither_the_output_nor_the_words_it_copied(corpus):
    parent = [_opening("M1", 0), _typed(0.5, "one two"), _reading(1, 1_000, 1_000)]
    corpus(
        parent,
        [
            _opening("M2", 3, parent="M1"),
            *_copied(parent[1:], 3),
            _typed(3.001, "typed when it was opened"),
            _reading(4, 1_300, 300),
        ],
    )
    assert _total() == [1_300, 0]
    assert V.codex_pass()["node4_words"] == 7
    assert _leaves()[(*LEAF, "2026-08")] == [1_300, 0, 7, 0]


SHORT_PARENT = [_opening("M1", 0), _typed(0.5, "one two"), _reading(1, 1_000, 1_000)]
PROMPT_THEN_REPEAT = [_typed(1.5, "three more words"), _reading(1.6, 1_000, 1_000)]


@pytest.mark.parametrize(
    ("before_fork", "after_fork"),
    [
        pytest.param([], [], id="the parent never repeated its reading"),
        pytest.param(PROMPT_THEN_REPEAT, [], id="the copy ends in a repeat"),
        pytest.param(
            [],
            [_typed(6, "the parent goes on"), _reading(6.1, 1_000, 1_000)],
            id="the parent repeated its reading after the fork",
        ),
    ],
)
def test_a_repeat_after_a_prompt_leaves_the_prompt_with_the_thread_that_typed_it(
    corpus, before_fork, after_fork
):
    parent = [*SHORT_PARENT, *before_fork]
    corpus(
        [*parent, *after_fork],
        [
            _opening("M2", 3, parent="M1"),
            *_copied(parent[1:], 3),
            _typed(4, "typed in the fork"),
            _reading(4.1, 1_000, 1_000),
            _reading(5, 1_300, 300),
        ],
    )
    fork_opened = 3
    words = _leaves(
        OPENED + timedelta(minutes=fork_opened), OPENED + timedelta(minutes=6)
    )
    assert words[(*LEAF, "(window)")] == [300, 0, 4, 0]
    assert V.codex_pass()["doubtful_copies"] == []


def test_a_fork_from_before_a_repeat_is_named(corpus):
    """The log alone cannot say whose repeat this is, but the clock can."""
    corpus(
        [*SHORT_PARENT, *PROMPT_THEN_REPEAT],
        [
            _opening("M2", 3, parent="M1"),
            *_copied(SHORT_PARENT[1:], 3),
            _typed(4, "typed in the fork"),
            _reading(4.1, 1_000, 1_000),
            _reading(5, 1_300, 300),
        ],
    )
    assert V.codex_pass()["doubtful_copies"] == ["M2"]


# ----------------------------------------------------------- months and folders
def test_a_month_holds_what_an_exact_window_of_that_month_holds(corpus):
    august, september = OPENED.replace(day=1), OPENED.replace(day=1, month=9)
    october = OPENED.replace(day=1, month=10)
    late = (september - OPENED) / timedelta(minutes=1)
    corpus(
        [
            _opening("M1", 0),
            _typed(0.5, "in August"),
            _reading(1, 100, 100),
            _reading(late - 1, 300, 200),
            _reading(late, 340, 40),
        ],
        [
            _opening("M1", late + 5),
            _typed(late + 5.5, "and now September"),
            _reading(late + 6, 20, 20),
        ],
    )
    months = _leaves()
    assert months == {
        (*LEAF, "2026-08"): [300, 0, 2, 0],
        (*LEAF, "2026-09"): [60, 0, 3, 0],
    }
    assert months[(*LEAF, "2026-08")] == _leaves(august, september)[(*LEAF, "(window)")]
    assert (
        months[(*LEAF, "2026-09")] == _leaves(september, october)[(*LEAF, "(window)")]
    )


def test_words_on_the_start_of_a_window_count_and_on_its_end_do_not(corpus):
    corpus([_opening("M1", 0), _typed(1, "on the start"), _typed(2, "on end")])
    start, end = (OPENED + timedelta(minutes=minute) for minute in (1, 2))
    assert _leaves(start, end) == {(*LEAF, "(window)"): [0, 0, 3, 0]}


def test_output_and_words_belong_to_the_folder_of_the_file_that_holds_them(corpus):
    corpus(
        [_opening("M1", 0), _typed(0.5, "two words"), _reading(1, 100, 100)],
        [
            _opening("M1", 10, cwd="/r/Bob/Other"),
            _typed(10.5, "three more words"),
            _reading(11, 130, 30),
        ],
    )
    assert _leaves() == {
        (*LEAF, "2026-08"): [100, 0, 2, 0],
        ("codex", "Bob", "Other", "2026-08"): [30, 0, 3, 0],
    }


def test_undated_work_is_in_the_total_and_in_no_window(corpus):
    undated = _reading(1, 100, 100) | {"timestamp": None}
    corpus([_opening("M1", 0), undated, _typed(1, "a word") | {"timestamp": None}])
    assert _leaves() == {(*LEAF, "(no-date)"): [100, 0, 2, 0]}
    assert _leaves(OPENED, OPENED + timedelta(days=1)) == {}


# ------------------------------------------------------------- words and the pass
def test_only_the_words_typed_into_a_root_thread_count(corpus):
    corpus(
        [
            *PARENT,
            _typed(1, "do the thing"),
            _typed(1, "<turn_aborted> interrupted"),
            _typed(1, "# Claude do X"),
        ],
        _child(_typed(4, "work for the subagent"), _reading(4, 400, 400)),
    )
    result = V.codex_pass()
    assert result["node4_turns"] == 2
    assert result["node4_words"] == 7
    assert result["node4_excl"] == {"turn_aborted": 1}
    assert _leaves()[(*LEAF, "2026-08")] == [5_000, 400, 7, 0]


def test_the_pass_names_each_way_a_counter_was_begun(corpus):
    corpus(
        [*PARENT, _reading(2.5, 60, 60)],
        [_opening("M1", 2.7), _reading(2.8, 5_010, 10)],
        _child(*_copied(PARENT[1:], 3), _reading(4, 5_200, 200)),
    )
    result = V.codex_pass()
    assert (result["files"], result["n_main"], result["n_sub"]) == (3, 1, 1)
    assert result["resumed_threads"] == 1
    assert result["counter_starts"] == {
        "opened at zero": 1,
        "opened at the parent's count": 1,
        "restarted from zero": 1,
        "went back to an earlier count": 1,
    }
    assert result["unexplained_starts"] == []
    assert result["doubtful_copies"] == []


def test_a_counter_begun_at_a_count_nobody_held_is_named(corpus):
    """The file that led up to 700 is missing, so only the later growth is known."""
    corpus([_opening("M1", 0), _reading(1, 750, 50)])
    result = V.codex_pass()
    assert result["main_tok"] == 50
    assert result["unexplained_starts"] == ["M1"]


def test_a_copy_of_a_log_that_is_gone_is_named(corpus):
    corpus(_child(*_copied(PARENT[1:], 3), _reading(4, 5_200, 200), parent="gone"))
    assert V.codex_pass()["doubtful_copies"] == ["S1"]


def test_a_child_of_a_missing_parent_that_copied_nothing_is_not_in_doubt(corpus):
    corpus(_child(_reading(4, 400, 400), parent="gone"))
    result = V.codex_pass()
    assert result["sub_tok"] == 400
    assert result["doubtful_copies"] == []
