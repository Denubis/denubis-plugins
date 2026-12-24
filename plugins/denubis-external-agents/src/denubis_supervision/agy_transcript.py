"""Read what Antigravity records of its conversations."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from operator import itemgetter
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.protocol import ErrorCode, ProtocolError

if TYPE_CHECKING:
    from typing import BinaryIO


def parent_of(conversation: str, *, summaries: Path) -> str | None:
    """Return the conversation that began this one as its sub-agent's, "" for none.

    None when Antigravity's record does not say, or cannot be read at once.
    """
    try:
        with closing(
            sqlite3.connect(f"{summaries.as_uri()}?mode=ro", uri=True, timeout=0)
        ) as record:
            row = record.execute(
                "SELECT parent_conversation_id FROM conversation_summaries "
                "WHERE conversation_id = ?",
                (conversation,),
            ).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def validate_conversation_id(conversation_id: str) -> None:
    """Require a conversation ID that is a single directory name."""
    if (
        not isinstance(conversation_id, str)
        or not conversation_id
        or conversation_id == "."
        or any(part in conversation_id for part in ("/", "\\", "..", "\0"))
    ):
        raise ProtocolError(ErrorCode.INVALID_REQUEST, "invalid agy conversation ID")


def _contained_path(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise ProtocolError(
            ErrorCode.INVALID_REQUEST, "agy transcript escapes its registered directory"
        )
    return resolved


def _incomplete_record(error: json.JSONDecodeError | UnicodeDecodeError) -> bool:
    """Defer an unfinished token at EOF, but surface a malformed record."""
    if isinstance(error, UnicodeDecodeError):
        return error.reason == "unexpected end of data"
    tail = error.doc[error.pos :]
    if not tail or error.msg.startswith("Unterminated string"):
        return True
    if error.msg == "Expecting value":
        return any(token.startswith(tail) for token in ("true", "false", "null", "-"))
    if error.msg.startswith("Invalid \\u"):
        return re.fullmatch(r"u[0-9a-fA-F]{0,4}", tail) is not None
    # A number split after its decimal point or exponent still parses up to
    # the preceding digit. The decoder expects a delimiter at that position.
    return (
        error.msg == "Expecting ',' delimiter"
        and error.pos > 0
        and error.doc[error.pos - 1].isdigit()
        and re.fullmatch(r"\.|[eE][+-]?", tail) is not None
    )


def _read_steps(transcript: BinaryIO, filename: str) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for line_number, line in enumerate(transcript, start=1):
        try:
            step: object = json.loads(line.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            if not line.endswith(b"\n") and _incomplete_record(exc):
                break
            raise ProtocolError(
                ErrorCode.INTERNAL_ERROR,
                f"invalid agy transcript {filename} at line {line_number}",
            ) from exc
        if isinstance(step, dict) and type(step.get("step_index")) is int:
            steps.append(step)
    steps.sort(key=itemgetter("step_index"))
    return steps


def _scan_transcript(
    root: Path, conversation_id: str
) -> tuple[list[dict[str, Any]], bool]:
    filename = "brain root"
    try:
        root = root.resolve()
        conversation = root / conversation_id
        if _contained_path(conversation, root) != conversation:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST,
                "agy conversation ID resolves to another directory",
            )
        generated = _contained_path(conversation / ".system_generated", conversation)
        logs = _contained_path(generated / "logs", conversation)
        for filename, truncated in (
            ("transcript_full.jsonl", False),
            ("transcript.jsonl", True),
        ):
            path = _contained_path(logs / filename, logs)
            try:
                transcript = path.open("rb")
            except FileNotFoundError:
                continue
            with transcript:
                return _read_steps(transcript, filename), truncated
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
        raise ProtocolError(
            ErrorCode.INTERNAL_ERROR, f"could not read agy {filename}: {reason}"
        ) from exc
    return [], False


def _message(step: dict[str, Any]) -> dict[str, Any] | None:
    content = step.get("content")
    if not isinstance(content, str) or not content.strip():
        return None
    role = "user"
    match step.get("type"):
        case "PLANNER_RESPONSE" if step.get("source") == "MODEL":
            role = "assistant"
        case "USER_INPUT":
            _, tag, body = content.partition("<USER_REQUEST>")
            content = (body.partition("</USER_REQUEST>")[0] if tag else content).strip()
        case _:
            return None
    if not content:
        return None
    return {
        "step_index": step["step_index"],
        "created_at": step.get("created_at"),
        "role": role,
        "content": content,
    }


def _conversation_pages(
    steps: list[dict[str, Any]], after_step_index: int | None, limit: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if limit == 0:
        return [], []
    messages = [
        message
        for step in steps
        if (after_step_index is None or step["step_index"] > after_step_index)
        and (message := _message(step)) is not None
    ]
    page = slice(-limit, None) if after_step_index is None else slice(limit)
    replies = [row for row in messages if row["role"] == "assistant"]
    return messages[page], [
        {k: v for k, v in row.items() if k != "role"} for row in replies[page]
    ]


def _questions_from_call(tool_call: Any) -> list[Any]:
    if not isinstance(tool_call, dict) or tool_call.get("name") != "ask_question":
        return []
    args = tool_call.get("args")
    questions = args.get("questions") if isinstance(args, dict) else None
    if isinstance(questions, str):
        try:
            questions = json.loads(questions)
        except json.JSONDecodeError as exc:
            raise ProtocolError(
                ErrorCode.INTERNAL_ERROR, "invalid agy transcript ask_question payload"
            ) from exc
    return questions if isinstance(questions, list) else []


def _pending_questions(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Any subsequent turn settles the older one, so only the latest turn can be pending.
    completed_tools = 0
    for step in reversed(steps):
        step_type = step.get("type")
        if step_type in ("PLANNER_RESPONSE", "USER_INPUT", "SYSTEM_MESSAGE"):
            break
        if step_type == "GENERIC" and step.get("source") == "MODEL":
            completed_tools += 1
    else:
        return []
    if step_type != "PLANNER_RESPONSE" or step.get("source") != "MODEL":
        return []
    tool_calls = step.get("tool_calls")
    if not isinstance(tool_calls, list) or completed_tools >= len(tool_calls):
        return []
    questions = [
        question
        for tool_call in tool_calls
        for question in _questions_from_call(tool_call)
    ]
    return (
        [{"step_index": step["step_index"], "questions": questions}]
        if questions
        else []
    )


def read_transcript(
    conversation_id: str,
    *,
    brain_root: Path | None = None,
    after_step_index: int | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Read reply pages and pending questions from one registered conversation."""
    if type(limit) is not int or limit < 0:
        raise ProtocolError(
            ErrorCode.INVALID_REQUEST, "limit must be a non-negative integer"
        )
    if after_step_index is not None and type(after_step_index) is not int:
        raise ProtocolError(
            ErrorCode.INVALID_REQUEST, "after_step_index must be an integer"
        )
    validate_conversation_id(conversation_id)
    if brain_root is None:
        brain_root = Path.home() / ".gemini" / "antigravity-cli" / "brain"
    steps, truncated = _scan_transcript(brain_root, conversation_id)
    messages, replies = _conversation_pages(steps, after_step_index, limit)
    return {
        "latest_step_index": steps[-1]["step_index"] if steps else -1,
        "truncated": truncated,
        "replies": replies,
        "messages": messages,
        "pending_questions": _pending_questions(steps),
    }
