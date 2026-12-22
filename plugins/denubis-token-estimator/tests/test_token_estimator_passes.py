"""Fixture-driven tests for the two counting passes — the methodology lock.

These build tiny synthetic ~/.claude and ~/.codex corpora with known-correct answers
and assert the exact token split and word count. They exist because the two worst
bugs this code ever had were *counting* bugs that prose review missed:

  * Claude: a subagent transcript REPLAYS the parent's assistant messages under the
    parent's message.id. Counting by file location double-counts the main thread.
    Correct rule: dedup globally by id (MAX output), classify main if the id appears
    in any main-thread file.
  * Codex: modern subagent rollouts may replay the parent's counter before NEW_TASK,
    then continue that cumulative counter. Correct rule: remove replay and subtract
    the inherited baseline before adding the child's owned output.

If either rule regresses, these fail.
"""

from __future__ import annotations

import json

import pytest
import verify as V


def _write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


def _asst(mid, out, cwd):
    return {
        "type": "assistant",
        "cwd": cwd,
        "message": {
            "id": mid,
            "model": "claude-opus-4",
            "usage": {"output_tokens": out},
        },
    }


def _user(text, uuid, cwd="/r/Alice/ProjX", list_form=True, **extra):
    content = [{"type": "text", "text": text}] if list_form else text
    rec = {"type": "user", "uuid": uuid, "cwd": cwd, "message": {"content": content}}
    rec.update(extra)
    return rec


def _codex_token(output, timestamp):
    return {
        "timestamp": timestamp,
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {"total_token_usage": {"output_tokens": output}},
        },
    }


def _new_task(timestamp):
    return {
        "timestamp": timestamp,
        "type": "response_item",
        "payload": {
            "type": "agent_message",
            "content": [
                {
                    "type": "input_text",
                    "text": "Message Type: NEW_TASK\nImplement the bounded task.",
                }
            ],
        },
    }


# ----------------------------------------------------------------- Claude
@pytest.fixture
def claude_corpus(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    _write_jsonl(
        root / "proj" / "main.jsonl",
        [
            _asst("A", 100, "/r/Alice/ProjX"),
            _asst(
                "A", 300, "/r/Alice/ProjX"
            ),  # same id, streamed higher -> max 300 so far
            _asst("B", 50, "/r/Alice/ProjX"),
            _user("Hello human prompt", "u1"),  # 3 human words
            _user(
                "<system-reminder>x</system-reminder>", "u2", list_form=False
            ),  # machine
            _user("<p>pasted html kept</p>", "u3"),  # human-pasted markup -> 3 words
            _user("dupe ignored", "u1"),  # duplicate uuid -> skipped
            {  # tool result -> skipped
                "type": "user",
                "uuid": "u4",
                "cwd": "/r/Alice/ProjX",
                "toolUseResult": {"x": 1},
                "message": {"content": [{"type": "text", "text": "tr"}]},
            },
            {  # isMeta -> skipped
                "type": "user",
                "uuid": "u5",
                "isMeta": True,
                "cwd": "/r/Alice/ProjX",
                "message": {"content": [{"type": "text", "text": "meta"}]},
            },
            {  # automatic continuation summary after compaction -> record dropped
                "type": "user",
                "uuid": "u6",
                "isCompactSummary": True,
                "isVisibleInTranscriptOnly": True,
                "cwd": "/r/Alice/ProjX",
                "message": {
                    "content": [
                        {
                            "type": "text",
                            "text": "This session is being continued from a previous "
                            "conversation that ran out of context. Summary: lots",
                        }
                    ]
                },
            },
            _user(  # relay from another Claude session -> machine block
                "Another Claude session sent a message:\n"
                '<teammate-message teammate_id="reader" color="cyan">\n'
                "Note written and verified against the source.\n"
                "</teammate-message>",
                "u7",
            ),
            _user("[Request interrupted by user]", "u8"),  # Escape boilerplate
            _user(  # original words around a paste: 3 own, 4 pasted
                'fix this\n\n<pasted_content id="863a">\nalpha beta gamma delta\n'
                '</pasted_content id="863a">\n\nplease',
                "u9",
            ),
        ],
    )
    _write_jsonl(
        root / "proj" / "subagents" / "sub.jsonl",
        [
            _asst(
                "A", 999, "/r/Alice/ProjX"
            ),  # REPLAY of A -> counted once at max, still main
            _asst("C", 900, "/r/Alice/ProjX"),  # sub-only id
            _user("subagent text", "us1"),  # user text in a sub file -> not counted
        ],
    )
    monkeypatch.setattr(V, "CLAUDE_ROOT", root)
    monkeypatch.setattr(V, "ROOTS", ["/r"])
    return root


@pytest.mark.usefixtures("claude_corpus")
def test_claude_origin_dedup_and_words():
    c = V.claude_pass()
    assert c["distinct_ids"] == 3  # A, B, C
    assert c["main_tok"] == 1049  # A(max 999) + B(50); A NOT double-counted by file
    assert c["sub_tok"] == 900  # C only; A is main despite the subagent replay
    assert c["cross_partition"] == 1  # A appears in both a main and a sub file
    # "Hello..." + "<p>..." + "fix this ... please"; subfile user text excluded
    assert c["node3_blocks"] == 3
    assert c["node3_words"] == 9  # 3 + 3 + 3 own words; pasted words are not here
    assert c["node3_pasted_words"] == 4
    # Every dropped block and record is named, so an auditor can see what was removed.
    assert sum(c["wrap_hist"].values()) == 3  # system-reminder, relay, interrupt
    assert c["wrap_hist"]["system-reminder"] == 1
    assert c["record_drop_hist"]["isCompactSummary"] == 1
    assert sum(c["record_drop_hist"].values()) == 3  # + toolUseResult + isMeta
    assert c["node3_largest"][0]["words"] == 3  # hand-check list is populated
    assert c["cross_person"] == 0
    assert c["cross_person_project"] == 0


def test_claude_cross_person_reconciliation(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    _write_jsonl(root / "p" / "main.jsonl", [_asst("D", 200, "/r/Alice/ProjX")])
    _write_jsonl(
        root / "p" / "subagents" / "s.jsonl", [_asst("D", 500, "/r/Bob/ProjY")]
    )
    monkeypatch.setattr(V, "CLAUDE_ROOT", root)
    monkeypatch.setattr(V, "ROOTS", ["/r"])
    c = V.claude_pass()
    # one id whose recorded cwds span two people -> both reconciliation counters tick.
    assert c["cross_person"] == 1
    assert c["cross_person_project"] == 1


# ----------------------------------------------------------------- Codex
@pytest.fixture
def codex_corpus(tmp_path, monkeypatch):
    root = tmp_path / "sessions"

    def tok(n):
        return {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {"total_token_usage": {"output_tokens": n}},
            },
        }

    def uitem(text):
        return {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "text", "text": text}],
            },
        }

    _write_jsonl(
        root / "2026" / "06" / "rollout-main.jsonl",
        [
            {
                "type": "session_meta",
                "payload": {"id": "M1", "source": "cli", "cwd": "/r/Alice/ProjX"},
            },
            tok(500),
            tok(1500),  # parent max
            uitem("do the thing"),  # 3 human words
            uitem("<turn_aborted> interrupted"),  # machine marker -> excluded
            uitem("# Claude do X"),  # markdown-heading prompt -> kept, 4 words
        ],
    )
    _write_jsonl(
        root / "2026" / "06" / "rollout-sub.jsonl",
        [
            {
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
            tok(400),  # fresh start, well below the parent total
            tok(900),  # the subagent's own max
        ],
    )
    monkeypatch.setattr(V, "CODEX_ROOT", root)
    monkeypatch.setattr(V, "ROOTS", ["/r"])
    return root


@pytest.mark.usefixtures("codex_corpus")
def test_codex_subagents_additive():
    x = V.codex_pass()
    assert x["files"] == 2
    assert x["n_main"] == 1  # source is a string -> root thread
    assert x["n_sub"] == 1  # source is a structured dict -> subagent
    assert x["main_tok"] == 1500  # parent thread max
    assert x["sub_tok"] == 900  # ADDITIVE — the child's own counter, not merged away
    assert x["distinct_ids"] == 2  # node2 "no resumes": one id per file
    assert x["sub_all"] == [(400, 900, 1500)]  # (first_out, own_max, parent_max)


@pytest.mark.usefixtures("codex_corpus")
def test_codex_node4_words():
    x = V.codex_pass()
    assert x["node4_turns"] == 2  # "do the thing" + "# Claude do X"
    assert x["node4_words"] == 7  # 3 + 4
    assert x["node4_excl"] == {"turn_aborted": 1}


def test_codex_continued_child_subtracts_pre_task_replay(tmp_path, monkeypatch):
    root = tmp_path / "sessions"
    parent = root / "2026" / "08" / "rollout-parent.jsonl"
    child = root / "2026" / "08" / "rollout-child.jsonl"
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
            _codex_token(1_000, "2026-08-16T00:00:01Z"),
            _codex_token(5_000, "2026-08-16T00:00:05Z"),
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
            # Parent events replay before the child's task boundary.
            _codex_token(1_000, "2026-08-16T00:00:05.100Z"),
            _codex_token(5_000, "2026-08-16T00:00:05.200Z"),
            _new_task("2026-08-16T00:00:06Z"),
            # The child continues the inherited cumulative counter.
            _codex_token(5_200, "2026-08-16T00:00:07Z"),
            _codex_token(6_500, "2026-08-16T00:00:08Z"),
        ],
    )
    monkeypatch.setattr(V, "CODEX_ROOT", root)

    threads = {thread["id"]: thread for thread in V.codex_threads()}
    assert threads["S1"]["counter_mode"] == "continued-parent-counter"
    assert threads["S1"]["replay_baseline"] == 5_000
    assert threads["S1"]["parent_at_fork"] == 5_000
    assert threads["S1"]["output_tokens"] == 1_500
    assert (
        V.windowed_output(
            threads["S1"],
            V.parse_timestamp("2026-08-16T00:00:06Z"),
            V.parse_timestamp("2026-08-16T00:00:08Z"),
        )
        == 200
    )

    result = V.codex_pass()
    assert result["main_tok"] == 5_000
    assert result["sub_tok"] == 1_500
    assert result["unresolved_replay_parents"] == []
    assert result["replay_parent_mismatches"] == []


def test_codex_child_reset_after_replay_counts_fresh_counter(tmp_path, monkeypatch):
    root = tmp_path / "sessions"
    _write_jsonl(
        root / "2026" / "08" / "rollout-parent.jsonl",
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
            _codex_token(5_000, "2026-08-16T00:00:05Z"),
        ],
    )
    _write_jsonl(
        root / "2026" / "08" / "rollout-child.jsonl",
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
            _codex_token(5_000, "2026-08-16T00:00:05.100Z"),
            _new_task("2026-08-16T00:00:06Z"),
            # A future runtime may reset rather than continue after replay.
            _codex_token(400, "2026-08-16T00:00:07Z"),
            _codex_token(2_000, "2026-08-16T00:00:08Z"),
        ],
    )
    monkeypatch.setattr(V, "CODEX_ROOT", root)

    threads = {thread["id"]: thread for thread in V.codex_threads()}
    assert threads["S1"]["counter_mode"] == "fresh-after-replay"
    assert threads["S1"]["output_tokens"] == 2_000
    assert V.codex_pass()["sub_tok"] == 2_000


def test_codex_replay_without_resolvable_parent_is_reported(tmp_path, monkeypatch):
    root = tmp_path / "sessions"
    _write_jsonl(
        root / "2026" / "08" / "rollout-orphan-child.jsonl",
        [
            {
                "timestamp": "2026-08-16T00:00:05Z",
                "type": "session_meta",
                "payload": {
                    "id": "S1",
                    "forked_from_id": "missing-parent",
                    "source": {
                        "subagent": {
                            "thread_spawn": {"parent_thread_id": "missing-parent"}
                        }
                    },
                    "cwd": "/r/Alice/ProjX",
                },
            },
            _codex_token(5_000, "2026-08-16T00:00:05.100Z"),
            _new_task("2026-08-16T00:00:06Z"),
            _codex_token(5_500, "2026-08-16T00:00:07Z"),
        ],
    )
    monkeypatch.setattr(V, "CODEX_ROOT", root)

    assert V.codex_pass()["unresolved_replay_parents"] == ["S1"]


def _session(thread_id, timestamp, parent=None):
    """The opening record of a rollout: a root thread, or a child of ``parent``."""
    payload = {"id": thread_id, "source": "cli", "cwd": "/r/Alice/ProjX"}
    if parent is not None:
        payload["forked_from_id"] = parent
        payload["source"] = {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}
    return {"timestamp": timestamp, "type": "session_meta", "payload": payload}


def _codex_threads_by_id(monkeypatch, root, rollouts):
    """Write one rollout file per name, and return the counted threads by id."""
    for name, records in rollouts.items():
        _write_jsonl(root / "2026" / "08" / f"rollout-{name}.jsonl", records)
    monkeypatch.setattr(V, "CODEX_ROOT", root)
    return {thread["id"]: thread for thread in V.codex_threads()}


def test_codex_root_thread_counts_its_whole_counter(tmp_path, monkeypatch):
    threads = _codex_threads_by_id(
        monkeypatch,
        tmp_path / "sessions",
        {
            "main": [
                _session("M1", "2026-08-16T00:00:00Z"),
                _codex_token(500, "2026-08-16T00:00:01Z"),
                # A task message splits a child's counter, never a root thread's.
                _new_task("2026-08-16T00:00:02Z"),
                _codex_token(1_500, "2026-08-16T00:00:03Z"),
            ]
        },
    )
    main = threads["M1"]
    assert main["kind"] == "main"
    assert main["counter_mode"] == "root"
    assert main["replay_baseline"] == 0
    assert main["first_output"] == 500
    assert main["output_tokens"] == 1_500
    assert main["parent_max"] is None
    assert main["parent_at_fork"] is None


def test_codex_child_without_task_boundary_counts_its_whole_counter(
    tmp_path, monkeypatch
):
    threads = _codex_threads_by_id(
        monkeypatch,
        tmp_path / "sessions",
        {
            "parent": [
                _session("M1", "2026-08-16T00:00:00Z"),
                _codex_token(1_000, "2026-08-16T00:00:04Z"),
                _codex_token(5_000, "2026-08-16T00:00:09Z"),
            ],
            "child": [
                _session("S1", "2026-08-16T00:00:05Z", parent="M1"),
                _codex_token(400, "2026-08-16T00:00:06Z"),
                _codex_token(900, "2026-08-16T00:00:07Z"),
            ],
        },
    )
    child = threads["S1"]
    assert child["kind"] == "sub"
    assert child["counter_mode"] == "legacy-independent"
    assert child["replay_baseline"] == 0
    assert child["first_output"] == 400
    assert child["output_tokens"] == 900
    # The parent's counter when the child started, and at the end of its file.
    assert child["parent_at_fork"] == 1_000
    assert child["parent_max"] == 5_000
    assert [value for _when, value in child["owned_events"]] == [400, 900]


def test_codex_child_without_replay_starts_a_fresh_counter(tmp_path, monkeypatch):
    threads = _codex_threads_by_id(
        monkeypatch,
        tmp_path / "sessions",
        {
            "parent": [
                _session("M1", "2026-08-16T00:00:00Z"),
                _codex_token(5_000, "2026-08-16T00:00:04Z"),
            ],
            "child": [
                _session("S1", "2026-08-16T00:00:05Z", parent="M1"),
                _new_task("2026-08-16T00:00:06Z"),
                _codex_token(6_000, "2026-08-16T00:00:07Z"),
                _codex_token(7_000, "2026-08-16T00:00:08Z"),
            ],
        },
    )
    child = threads["S1"]
    assert child["counter_mode"] == "fresh-counter"
    assert child["replay_baseline"] == 0
    assert child["first_output"] == 6_000
    # Nothing was replayed, so the parent's 5,000 is not subtracted.
    assert child["output_tokens"] == 7_000


def test_codex_unreadable_line_is_skipped(tmp_path, monkeypatch):
    root = tmp_path / "sessions"
    rollout = root / "2026" / "08" / "rollout-main.jsonl"
    _write_jsonl(
        rollout,
        [
            _session("M1", "2026-08-16T00:00:00Z"),
            _codex_token(500, "2026-08-16T00:00:01Z"),
        ],
    )
    with rollout.open("a", encoding="utf-8") as fh:
        fh.write('{"type": "event_msg", "payload": {"type": "token_co\n\n')
        fh.write(json.dumps(_codex_token(900, "2026-08-16T00:00:02Z")) + "\n")
    monkeypatch.setattr(V, "CODEX_ROOT", root)

    (thread,) = V.codex_threads()
    assert [value for _when, value in thread["owned_events"]] == [500, 900]
    assert thread["output_tokens"] == 900


def test_codex_child_of_a_missing_parent_keeps_its_own_count(tmp_path, monkeypatch):
    threads = _codex_threads_by_id(
        monkeypatch,
        tmp_path / "sessions",
        {
            "orphan": [
                _session("S1", "2026-08-16T00:00:05Z", parent="missing-parent"),
                _codex_token(400, "2026-08-16T00:00:06Z"),
                _codex_token(900, "2026-08-16T00:00:07Z"),
            ]
        },
    )
    child = threads["S1"]
    assert child["output_tokens"] == 900
    assert child["parent_max"] is None
    assert child["parent_at_fork"] is None
    result = V.codex_pass()
    assert result["sub_all"] == [(400, 900, None)]
    # With no replay to subtract, a missing parent leaves nothing unresolved.
    assert result["unresolved_replay_parents"] == []


def test_codex_pass_names_each_thread_whose_counter_is_doubtful(tmp_path, monkeypatch):
    _codex_threads_by_id(
        monkeypatch,
        tmp_path / "sessions",
        {
            "parent": [
                _session("M1", "2026-08-16T00:00:00Z"),
                _codex_token(5_000, "2026-08-16T00:00:04Z"),
            ],
            "mismatch": [
                _session("S-mismatch", "2026-08-16T00:00:05Z", parent="M1"),
                _codex_token(4_000, "2026-08-16T00:00:05.100Z"),
                _new_task("2026-08-16T00:00:06Z"),
                _codex_token(4_500, "2026-08-16T00:00:07Z"),
            ],
            "falling": [
                _session("S-falling", "2026-08-16T00:00:05Z", parent="M1"),
                _new_task("2026-08-16T00:00:06Z"),
                _codex_token(300, "2026-08-16T00:00:07Z"),
                _codex_token(200, "2026-08-16T00:00:08Z"),
            ],
            "legacy": [
                _session("S-legacy", "2026-08-16T00:00:05Z", parent="M1"),
                _codex_token(2_000, "2026-08-16T00:00:06Z"),
            ],
        },
    )
    result = V.codex_pass()
    assert result["replay_parent_mismatches"] == ["S-mismatch"]
    assert result["post_task_nonmonotonic"] == ["S-falling"]
    assert result["legacy_large_starts"] == ["S-legacy"]
    assert result["counter_modes"] == {
        "continued-parent-counter": 1,
        "fresh-counter": 1,
        "legacy-independent": 1,
    }
    assert result["main_tok"] == 5_000
    assert result["sub_tok"] == 500 + 300 + 2_000
