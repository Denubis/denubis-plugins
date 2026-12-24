"""The Claude counting pass, over small corpora with known answers.

A subagent transcript replays the parent's assistant messages under the parent's
message.id, so counting by file would count the main thread twice. Each id counts once,
at its largest output, and as main if a main-thread file holds it.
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
    assert c["crossing_reasons"] == {}
    assert c["unexplained_crossings"] == []


ALICE, BOB = "/r/Alice/ProjX", "/r/Bob/ProjY"


@pytest.mark.parametrize(
    ("main", "other", "reasons"),
    [
        pytest.param(
            [("u1", 3, ALICE), ("u2", 200, BOB)],
            [],
            {"the session changed folder during the message": 1},
            id="folder changed between two records of the message",
        ),
        pytest.param(
            [("u1", 200, ALICE)],
            [("u1", 200, BOB)],
            {"a copy of the record names another folder": 1},
            id="session carried on in another folder",
        ),
        pytest.param(
            [("u1", 200, ALICE)], [("u2", 500, BOB)], {}, id="nothing explains it"
        ),
    ],
)
def test_claude_ids_in_two_projects_are_sorted_by_the_reason(
    tmp_path, monkeypatch, main, other, reasons
):
    root = tmp_path / "projects"
    for name, records in (("one", main), ("two", other)):
        _write_jsonl(
            root / "p" / f"{name}.jsonl",
            [_asst("D", out, cwd) | {"uuid": uuid} for uuid, out, cwd in records],
        )
    monkeypatch.setattr(V, "CLAUDE_ROOT", root)
    monkeypatch.setattr(V, "ROOTS", ["/r"])
    c = V.claude_pass()
    assert (c["cross_person"], c["cross_person_project"]) == (1, 1)
    assert c["crossing_reasons"] == reasons
    assert c["unexplained_crossings"] == ([] if reasons else ["D"])
