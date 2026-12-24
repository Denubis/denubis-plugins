"""Antigravity transcript file selection, paging, and question lifecycle."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision.agy_transcript import parent_of, read_transcript
from denubis_supervision.protocol import ErrorCode, ProtocolError

if TYPE_CHECKING:
    from pathlib import Path

_CONVERSATION = "097e8577-dc83-4eda-a863-102801533298"
_QUESTIONS = [
    {
        "is_multi_select": False,
        "options": ["Alpha", "Beta"],
        "question": "Park voice probe test choice?",
    }
]


def _logs(root: Path) -> Path:
    path = root / _CONVERSATION / ".system_generated" / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write(path: Path, *steps: dict[str, Any]) -> None:
    path.write_text(
        "".join(f"{json.dumps(step)}\n" for step in steps), encoding="utf-8"
    )


def _planner(step_index: int, **fields: Any) -> dict[str, Any]:
    return dict(
        step_index=step_index, source="MODEL", type="PLANNER_RESPONSE", **fields
    )


def _typed(step_index: int, text: str, created_at: str) -> dict[str, Any]:
    """A request typed into the agy pane, as agy records it."""
    return {
        "step_index": step_index,
        "source": "USER_EXPLICIT",
        "type": "USER_INPUT",
        "created_at": created_at,
        "content": f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n"
        "<ADDITIONAL_METADATA>\n"
        "The current local time is: 2026-12-18T15:31:31+11:00.\n"
        "</ADDITIONAL_METADATA>",
    }


def _delivery(
    step_index: int, sender: str, body: str, priority: str = "MESSAGE_PRIORITY_HIGH"
) -> dict[str, Any]:
    """A message agy delivered into the conversation, as agy records it."""
    return {
        "step_index": step_index,
        "source": "SYSTEM",
        "type": "SYSTEM_MESSAGE",
        "created_at": "2026-12-18T04:21:51Z",
        "content": "The following is a <SYSTEM_MESSAGE> not actually sent by the "
        "user. It is provided by the system as important information to pay "
        "attention to.\n\n<SYSTEM_MESSAGE>\n[Message] "
        f"timestamp=2026-12-18T04:21:44Z sender={sender} priority={priority} "
        f"content={body}\n</SYSTEM_MESSAGE>",
    }


_PARENT = "9c0e1a2b-3c4d-4e5f-8a6b-7c8d9e0f1a2b"
_WAKE = (
    "[supervision] event=01a27e15-b040-7789-a31f-13b87823114a "
    "edge=01a27e13-76d7-7539-9917-86836fc8e6b6 kind={kind} "
    "turn=01a27e13-bb2d-7170-a18c-b85344c51efe"
)
# One example of each [Message] delivery observed in local agy transcripts.
# agy records the human:voice title nowhere in the transcript, so a voice
# delivery has the same sender and envelope as a supervisor's own dispatch.
_DELIVERIES = {
    "supervision-wake-permission-request": (
        "system",
        _WAKE.format(kind="permission_request"),
    ),
    "supervision-wake-stop": ("system", _WAKE.format(kind="stop")),
    "task-finished": (
        f"{_CONVERSATION}/task-6635",
        f'Task id "{_CONVERSATION}/task-6635" finished with result:\n'
        "Duration: 7s\nCommand exited with code 0.\n\nCommand output:\n"
        '{"ok": true, "request_id": "01a28762-523a-7152-b424-819d6581e00d"}',
    ),
    "parent-agent-message": (
        _PARENT,
        "Run an independent read-only falsification review of the worktree.\n"
        "Do NOT edit any files.",
    ),
    "subagent-idle": (
        "system",
        "Subagent 232a8762-4a63-4b52-8d8f-16da25a976cb has gone idle. This was "
        "the subagent's most recent response: Peer review report delivered to "
        f"parent agent `{_CONVERSATION}`. Ready for any follow-up.",
    ),
    "supervisor-dispatch": (
        "system",
        "Reply with the word matrix immediately followed by 1fc8600c. Use no tools.",
    ),
    "human-voice-delivery": (
        "system",
        "Reply with ONLY the exact token PROBE_TITLE_962ffb49 and nothing else. "
        "Do not call any tools.",
    ),
    "notice": (
        "system",
        "[Notice] All your subagents and background tasks have been stopped due "
        "to server restart.",
        "MESSAGE_PRIORITY_LOW",
    ),
}


@pytest.mark.parametrize(
    "paging",
    [
        {"limit": -1},
        {"limit": True},
        {"limit": False},
        {"limit": 1.5},
        {"after_step_index": True},
        {"after_step_index": 1.5},
        {"after_step_index": "bad"},
    ],
)
def test_invalid_paging_on_empty_transcript(
    tmp_path: Path, paging: dict[str, Any]
) -> None:
    (_logs(tmp_path) / "transcript_full.jsonl").touch()
    with pytest.raises(ProtocolError) as error:
        read_transcript(_CONVERSATION, brain_root=tmp_path, **paging)
    assert error.value.code == ErrorCode.INVALID_REQUEST


def test_full_transcript_reply_pages_and_baseline(tmp_path: Path) -> None:
    logs = _logs(tmp_path)
    long_reply = "CHOICE_RECORDED " * 4096
    _write(
        logs / "transcript_full.jsonl",
        _planner(9, created_at="2026-12-18T13:00:00+11:00", content=long_reply),
        _planner(5, content="Earlier reply"),
        _planner(7, tool_calls=[{"name": "ask_question"}]),
        _planner(10, content="  \t"),
        {"step_index": 11, "source": "SYSTEM", "type": "SYSTEM_MESSAGE"},
    )
    _write(logs / "transcript.jsonl", _planner(9, content="CHOICE_RECORD ..."))

    tail = read_transcript(_CONVERSATION, brain_root=tmp_path, limit=1)
    assert tail == {
        "latest_step_index": 11,
        "truncated": False,
        "messages": [
            {
                "step_index": 9,
                "role": "assistant",
                "created_at": "2026-12-18T13:00:00+11:00",
                "content": long_reply,
            }
        ],
        "replies": [
            {
                "step_index": 9,
                "created_at": "2026-12-18T13:00:00+11:00",
                "content": long_reply,
            }
        ],
        "pending_questions": [],
    }
    forward = read_transcript(
        _CONVERSATION, brain_root=tmp_path, after_step_index=4, limit=1
    )
    assert [reply["step_index"] for reply in forward["replies"]] == [5]
    after_first = read_transcript(
        _CONVERSATION, brain_root=tmp_path, after_step_index=5
    )
    assert [reply["step_index"] for reply in after_first["replies"]] == [9]
    baseline = read_transcript(_CONVERSATION, brain_root=tmp_path, limit=0)
    assert baseline["latest_step_index"] == 11
    assert baseline["replies"] == []


def test_fallback_requires_absence_and_both_files_may_be_missing(
    tmp_path: Path,
) -> None:
    empty = {
        "latest_step_index": -1,
        "truncated": False,
        "replies": [],
        "messages": [],
        "pending_questions": [],
    }
    assert read_transcript(_CONVERSATION, brain_root=tmp_path) == empty

    logs = _logs(tmp_path)
    _write(logs / "transcript.jsonl", _planner(5, content="Short reply"))
    fallback = read_transcript(_CONVERSATION, brain_root=tmp_path)
    assert fallback["truncated"] is True
    assert fallback["latest_step_index"] == 5
    assert fallback["replies"][0]["content"] == "Short reply"

    _write(logs / "transcript_full.jsonl")
    assert read_transcript(_CONVERSATION, brain_root=tmp_path) == empty


def test_unfinished_final_record_is_deferred_until_written(tmp_path: Path) -> None:
    transcript = _logs(tmp_path) / "transcript_full.jsonl"
    _write(transcript, _planner(5, content="First reply"))
    record = json.dumps(_planner(9, content="Ça va"), ensure_ascii=False).encode()
    fragment_end = record.index("Ç".encode()) + 1
    with transcript.open("ab") as stream:
        stream.write(record[:fragment_end])

    partial = read_transcript(_CONVERSATION, brain_root=tmp_path)
    assert partial["latest_step_index"] == 5

    with transcript.open("ab") as stream:
        stream.write(record[fragment_end:])

    complete = read_transcript(_CONVERSATION, brain_root=tmp_path)
    assert complete["latest_step_index"] == 9
    assert complete["replies"][-1]["content"] == "Ça va"


@pytest.mark.parametrize(
    "fragment",
    [
        b'{"step_index":',
        b'{"content":"reply',
        b'{"multi":fal',
        b'{"time":2e-',
        b'{"content":"\\u00',
    ],
)
def test_unfinished_final_json_record_is_deferred(
    tmp_path: Path, fragment: bytes
) -> None:
    transcript = _logs(tmp_path) / "transcript_full.jsonl"
    _write(transcript, _planner(5, content="First reply"))
    with transcript.open("ab") as stream:
        stream.write(fragment)

    partial = read_transcript(_CONVERSATION, brain_root=tmp_path)
    assert partial["latest_step_index"] == 5


@pytest.mark.parametrize("later_record", [b"", b'{"step_index":3}\n'])
def test_framed_corruption_in_preferred_file_fails(
    tmp_path: Path, later_record: bytes
) -> None:
    logs = _logs(tmp_path)
    (logs / "transcript_full.jsonl").write_bytes(
        b'{"step_index":1}\n{bad}\n' + later_record
    )
    _write(logs / "transcript.jsonl", _planner(5, content="Fallback reply"))

    with pytest.raises(ProtocolError, match=r"transcript_full\.jsonl.*line 2") as error:
        read_transcript(_CONVERSATION, brain_root=tmp_path)
    assert error.value.code == ErrorCode.INTERNAL_ERROR
    assert isinstance(error.value.__cause__, json.JSONDecodeError)


def test_read_error_in_preferred_file_fails(tmp_path: Path) -> None:
    logs = _logs(tmp_path)
    (logs / "transcript_full.jsonl").mkdir()
    _write(logs / "transcript.jsonl", _planner(5, content="Fallback reply"))

    with pytest.raises(ProtocolError, match=r"transcript_full\.jsonl") as error:
        read_transcript(_CONVERSATION, brain_root=tmp_path)
    assert error.value.code == ErrorCode.INTERNAL_ERROR
    assert isinstance(error.value.__cause__, IsADirectoryError)


@pytest.mark.parametrize(
    "conversation_id", ["", ".", "..", "../other", "a/b", "a\\b", "a\0"]
)
def test_invalid_conversation_id_is_rejected(
    tmp_path: Path, conversation_id: str
) -> None:
    with pytest.raises(ProtocolError) as error:
        read_transcript(conversation_id, brain_root=tmp_path)
    assert error.value.code == ErrorCode.INVALID_REQUEST


@pytest.mark.parametrize("link_kind", ["conversation", "logs", "full", "fallback"])
def test_symlinks_cannot_escape_brain_root(tmp_path: Path, link_kind: str) -> None:
    root = tmp_path / "brain"
    root.mkdir()
    external = tmp_path / "external"
    external_logs = _logs(external)
    external_transcript = external_logs / "transcript_full.jsonl"
    _write(external_transcript, _planner(9, content="Outside the brain root"))
    if link_kind == "conversation":
        (root / _CONVERSATION).symlink_to(
            external / _CONVERSATION, target_is_directory=True
        )
    elif link_kind == "logs":
        logs = root / _CONVERSATION / ".system_generated" / "logs"
        logs.parent.mkdir(parents=True)
        logs.symlink_to(external_logs, target_is_directory=True)
    else:
        transcript_name = (
            "transcript_full.jsonl" if link_kind == "full" else "transcript.jsonl"
        )
        (_logs(root) / transcript_name).symlink_to(external_transcript)

    with pytest.raises(ProtocolError) as error:
        read_transcript(_CONVERSATION, brain_root=root)
    assert error.value.code == ErrorCode.INVALID_REQUEST


@pytest.mark.parametrize("link_kind", ["conversation", "logs", "full"])
def test_symlinks_cannot_read_a_different_conversation(
    tmp_path: Path, link_kind: str
) -> None:
    other_conversation = tmp_path / "other-conversation"
    other_logs = other_conversation / ".system_generated" / "logs"
    other_logs.mkdir(parents=True)
    other_transcript = other_logs / "transcript_full.jsonl"
    _write(other_transcript, _planner(9, content="Another conversation's reply"))
    if link_kind == "conversation":
        (tmp_path / _CONVERSATION).symlink_to(
            other_conversation, target_is_directory=True
        )
    elif link_kind == "logs":
        logs = tmp_path / _CONVERSATION / ".system_generated" / "logs"
        logs.parent.mkdir(parents=True)
        logs.symlink_to(other_logs, target_is_directory=True)
    else:
        (_logs(tmp_path) / other_transcript.name).symlink_to(other_transcript)

    with pytest.raises(ProtocolError) as error:
        read_transcript(_CONVERSATION, brain_root=tmp_path)
    assert error.value.code == ErrorCode.INVALID_REQUEST


def _ask_step(
    *sibling_tools: dict[str, Any], stringify: bool = False
) -> dict[str, Any]:
    questions = json.dumps(_QUESTIONS) if stringify else _QUESTIONS
    return _planner(
        7,
        tool_calls=[
            *sibling_tools,
            {"name": "ask_question", "args": {"questions": questions}},
        ],
    )


@pytest.mark.parametrize("fallback", [False, True], ids=["full", "fallback"])
def test_pending_question_is_independent_of_reply_page(
    tmp_path: Path, fallback: bool
) -> None:
    filename = "transcript.jsonl" if fallback else "transcript_full.jsonl"
    _write(_logs(tmp_path) / filename, _ask_step(stringify=fallback))

    result = read_transcript(
        _CONVERSATION, brain_root=tmp_path, after_step_index=8, limit=0
    )
    assert result == {
        "latest_step_index": 7,
        "truncated": fallback,
        "replies": [],
        "messages": [],
        "pending_questions": [{"step_index": 7, "questions": _QUESTIONS}],
    }


@pytest.mark.parametrize(
    ("status", "result_content"),
    [("DONE", "A1: Alpha"), ("CANCELED", "Step was canceled")],
)
def test_multi_tool_question_stays_pending_until_its_result(
    tmp_path: Path, status: str, result_content: str
) -> None:
    transcript = _logs(tmp_path) / "transcript_full.jsonl"
    ask = _ask_step({"name": "run_command"})
    sibling = {"step_index": 8, "source": "MODEL", "type": "GENERIC", "status": "DONE"}
    _write(transcript, ask, sibling)
    pending = read_transcript(_CONVERSATION, brain_root=tmp_path)
    assert pending["latest_step_index"] == 8
    assert pending["replies"] == []
    assert pending["pending_questions"] == [{"step_index": 7, "questions": _QUESTIONS}]

    result = sibling | {
        "step_index": 9,
        "status": status,
        "content": f"Created At: ...\nCompleted At: ...\n{result_content}",
    }
    _write(transcript, ask, sibling, result)
    settled = read_transcript(_CONVERSATION, brain_root=tmp_path)
    assert settled["latest_step_index"] == 9
    assert settled["pending_questions"] == []
    assert settled["replies"] == []


@pytest.mark.parametrize(
    "next_step",
    [
        _planner(9, content="CHOICE_RECORDED"),
        {"step_index": 9, "source": "USER", "type": "USER_INPUT"},
        {"step_index": 9, "source": "SYSTEM", "type": "SYSTEM_MESSAGE"},
    ],
    ids=["planner", "user", "system"],
)
def test_next_turn_settles_question(tmp_path: Path, next_step: dict[str, Any]) -> None:
    transcript = _logs(tmp_path) / "transcript_full.jsonl"
    _write(transcript, _ask_step())
    assert read_transcript(_CONVERSATION, brain_root=tmp_path)["pending_questions"]

    _write(transcript, _ask_step(), next_step)
    assert (
        read_transcript(_CONVERSATION, brain_root=tmp_path)["pending_questions"] == []
    )


@pytest.mark.parametrize("tail", [b"{bad}", b'{"step_index": 9}trailing'])
def test_invalid_final_record_without_newline_is_not_a_partial_write(
    tmp_path: Path, tail: bytes
) -> None:
    transcript = _logs(tmp_path) / "transcript_full.jsonl"
    transcript.write_bytes(tail)
    with pytest.raises(ProtocolError, match="line 1") as error:
        read_transcript(_CONVERSATION, brain_root=tmp_path)
    assert isinstance(error.value.__cause__, json.JSONDecodeError)


@pytest.mark.parametrize("delivery", _DELIVERIES.values(), ids=_DELIVERIES.keys())
def test_delivered_messages_are_not_conversation_messages(
    tmp_path: Path, delivery: tuple[str, ...]
) -> None:
    _write(
        _logs(tmp_path) / "transcript_full.jsonl",
        _typed(4, "Show me the last few messages.", "2026-12-18T04:20:00Z"),
        _planner(5, created_at="2026-12-18T04:20:30Z", content="Here they are."),
        _delivery(6, *delivery),
    )

    assert read_transcript(_CONVERSATION, brain_root=tmp_path) == {
        "latest_step_index": 6,
        "truncated": False,
        "replies": [
            {
                "step_index": 5,
                "created_at": "2026-12-18T04:20:30Z",
                "content": "Here they are.",
            }
        ],
        "messages": [
            {
                "step_index": 4,
                "role": "user",
                "created_at": "2026-12-18T04:20:00Z",
                "content": "Show me the last few messages.",
            },
            {
                "step_index": 5,
                "role": "assistant",
                "created_at": "2026-12-18T04:20:30Z",
                "content": "Here they are.",
            },
        ],
        "pending_questions": [],
    }


def test_messages_keep_typed_text_and_replies_and_page_independently(
    tmp_path: Path,
) -> None:
    def step(index, kind, text):
        return {"step_index": index, "type": kind, "content": text}

    _write(
        _logs(tmp_path) / "transcript_full.jsonl",
        _planner(8, content="Answer"),
        step(0, "USER_INPUT", "  plain text  "),
        step(
            1,
            "USER_INPUT",
            "<USER_SETTINGS_CHANGE>secret</USER_SETTINGS_CHANGE>\n"
            "<USER_REQUEST> first\nline </USER_REQUEST>"
            "<ADDITIONAL_METADATA>secret</ADDITIONAL_METADATA>",
        ),
        step(
            2,
            "USER_INPUT",
            "<USER_REQUEST>  </USER_REQUEST>"
            "<ADDITIONAL_METADATA>secret</ADDITIONAL_METADATA>",
        ),
        step(
            3,
            "SYSTEM_MESSAGE",
            "<SYSTEM_MESSAGE>internal content=secret</SYSTEM_MESSAGE>",
        ),
        _delivery(4, *_DELIVERIES["human-voice-delivery"]),
        _delivery(5, *_DELIVERIES["supervision-wake-permission-request"]),
        _planner(6, content="  ", tool_calls=[{"name": "run_command"}]),
        step(7, "GENERIC", "tool output") | {"source": "MODEL"},
        step(9, "PLANNER_RESPONSE", "other source"),
        _planner(10, tool_calls=[{"name": "run_command"}]),
        _typed(11, " Second\nline ", "time"),
    )

    def page(**kwargs):
        return read_transcript(_CONVERSATION, brain_root=tmp_path, **kwargs)["messages"]

    messages = page()
    assert messages == [
        {"step_index": 0, "role": "user", "created_at": None, "content": "plain text"},
        {"step_index": 1, "role": "user", "created_at": None, "content": "first\nline"},
        {"step_index": 8, "role": "assistant", "created_at": None, "content": "Answer"},
        {
            "step_index": 11,
            "role": "user",
            "created_at": "time",
            "content": "Second\nline",
        },
    ]
    assert page(limit=2) == messages[2:]
    assert page(after_step_index=0, limit=2) == messages[1:3]
    assert page(limit=0) == page(after_step_index=0, limit=0) == []


@pytest.fixture
def summaries(tmp_path: Path) -> Path:
    """Antigravity's record of conversations, with the columns that are read."""
    path = tmp_path / "conversation summaries.db"
    with closing(sqlite3.connect(path)) as record, record:
        record.execute(
            "CREATE TABLE conversation_summaries (conversation_id text PRIMARY KEY, "
            "parent_conversation_id text NOT NULL DEFAULT '')"
        )
        record.execute(
            "INSERT INTO conversation_summaries VALUES ('mine', ''), ('its', 'mine')"
        )
    return path


def test_the_parent_of_a_conversation(summaries: Path) -> None:
    found = [parent_of(each, summaries=summaries) for each in ("its", "mine", "none")]
    assert found == ["mine", "", None]


def test_a_record_that_cannot_be_read_says_nothing_of_a_parent(
    summaries: Path, tmp_path: Path
) -> None:
    missing = tmp_path / "missing.db"
    assert parent_of("its", summaries=missing) is None
    assert not missing.exists()
    other = tmp_path / "other.db"
    with closing(sqlite3.connect(other)) as record, record:
        record.execute("CREATE TABLE conversation_summaries (id text)")
    assert parent_of("its", summaries=other) is None
    other.write_text("no database at all, but long enough to be read as a header" * 20)
    assert parent_of("its", summaries=other) is None
    # Antigravity holds the lock while it writes. The hook has no time to wait for it.
    with closing(sqlite3.connect(summaries)) as antigravity:
        antigravity.execute("BEGIN EXCLUSIVE")
        asked = time.monotonic()
        assert parent_of("its", summaries=summaries) is None
        assert time.monotonic() - asked < 1
        antigravity.rollback()
    assert parent_of("its", summaries=summaries) == "mine"
