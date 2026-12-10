"""ADR 0040 item 4 legacy Codex classifier and /proc rollout discovery exports."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

PROMPT_MARKER = "\N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK}"
PROC_ROOT = Path("/proc")
BUSY_SPINNERS = frozenset(
    "\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2807\u280f"
)

_UUID_PATTERN = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_LOCK_FILE = re.compile(rf"/thread-writer-locks/({_UUID_PATTERN})\.lock$")
_ROLLOUT_FILE = re.compile(
    rf"/sessions/.+/rollout-[^/]*-({_UUID_PATTERN})\.jsonl(?: \(deleted\))?$"
)
_BULLET = re.compile(r"^\s*•(?:\s|$)")
_DIALOG_CHROME = re.compile(
    r"^(?:would you like to|press enter to confirm|environment:|reason:|esc to cancel)",
    re.IGNORECASE,
)
_QUEUED_QUESTIONS = re.compile(r"^\s*\?\s+(\d+)\s+questions?\b", re.MULTILINE)
_OPTION_START = re.compile(rf"^[\s>{PROMPT_MARKER}]*(\d+)\.")


class ObservationKind(StrEnum):
    """States understood by the legacy monitor policy core."""

    BUSY = "busy"
    APPROVAL = "approval"
    QUESTION = "question"
    DONE = "done"
    CRASH = "crash"


@dataclass(frozen=True)
class Observation:
    """A privacy-safe classified Codex state."""

    kind: ObservationKind
    key: str | None = None
    detail: str | None = None
    correlation_key: str | None = None
    scoped: bool = False


@dataclass(frozen=True)
class HeldSessions:
    """Codex sessions a process group holds open, by lock and by rollout file."""

    ids: frozenset[str]
    rollouts: Mapping[str, Path]
    lock_paths: Mapping[str, Path] = field(default_factory=dict)


def _normalized(text: str) -> str:
    return " ".join(text.split())


def _digest(*parts: object) -> str:
    encoded = json.dumps(
        parts,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _action_key(kind: ObservationKind, material: str) -> str:
    return _digest(kind.value, _normalized(material))


def _action_observation(kind: ObservationKind, material: str) -> Observation:
    key = _action_key(kind, material)
    return Observation(kind, key, correlation_key=key)


def _crash(detail: str) -> Observation:
    return Observation(
        ObservationKind.CRASH,
        _action_key(ObservationKind.CRASH, detail),
        detail,
    )


def _is_option_line(line: str) -> bool:
    return _OPTION_START.match(line) is not None


def _command_line(lines: list[str]) -> str | None:
    for index in range(len(lines) - 1, -1, -1):
        stripped = lines[index].strip()
        if not (stripped.startswith("$ ") and len(stripped) > 2):
            continue
        parts = [stripped[2:]]
        for line in lines[index + 1 :]:
            following = line.strip()
            if (
                not following
                or _is_option_line(line)
                or _DIALOG_CHROME.match(following)
            ):
                break
            parts.append(following)
        return " ".join(parts)
    return None


def _approval_material(content: str) -> str:
    lines = content.splitlines()
    openers = [
        index
        for index, line in enumerate(lines)
        if re.search(r"would you like to", line, re.IGNORECASE)
    ] or [
        index
        for index, line in enumerate(lines)
        if re.search(r"press enter to confirm", line, re.IGNORECASE)
    ]
    if not openers:
        return _command_line(lines) or _normalized(content)

    opener = openers[-1]
    start = 0
    for index in range(opener - 1, -1, -1):
        if _BULLET.match(lines[index]) or lines[index].strip().startswith("─"):
            start = index + 1
            break
    end = next(
        (index for index in range(opener, len(lines)) if _is_option_line(lines[index])),
        len(lines),
    )
    return _command_line(lines[start:end]) or _normalized(lines[opener].strip())


def _message_block(lines: list[str], start: int) -> str:
    message_lines = [_BULLET.sub("", lines[start])]
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if _BULLET.match(line):
            break
        if stripped.startswith((PROMPT_MARKER, "─")) or stripped.endswith(
            "context left"
        ):
            break
        if stripped and stripped != "? for shortcuts":
            message_lines.append(stripped)
    return _normalized("\n".join(message_lines))


def _assistant_message(content: str) -> str:
    lines = content.splitlines()
    bullet_indexes = [index for index, line in enumerate(lines) if _BULLET.match(line)]
    if bullet_indexes:
        return _message_block(lines, bullet_indexes[-1])
    return _normalized(content)


def _fatal_observation(text: str) -> Observation | None:
    fatal_match = re.search(
        (
            r"stream disconnected before completion|"
            r"codex process (?:exited|terminated)|"
            r"thread ['\"].*['\"] panicked|"
            r"fatal (?:codex )?error|"
            r"(?:usage|rate) limit (?:has been )?reached"
        ),
        text,
        re.IGNORECASE,
    )
    if fatal_match is None:
        return None
    return _crash(_normalized(fatal_match.group(0)))


def _approval_is_pending(recent_content: str) -> bool:
    prompts = list(
        re.finditer(
            r"would\s+you\s+like\s+to\s+run|press\s+enter\s+to\s+confirm",
            recent_content,
            re.IGNORECASE,
        )
    )
    if not prompts:
        return False
    after_last = recent_content[prompts[-1].end() :]
    return not re.search(r"^\s*•(?:\s|$)", after_last, re.MULTILINE)


def _queued_questions(title: str, recent_content: str) -> int | None:
    if re.search(r"action required", title, re.IGNORECASE) is None:
        return None
    found = _QUEUED_QUESTIONS.search(recent_content)
    return int(found[1]) if found else None


def _action_required_observation(title: str, content: str) -> Observation:
    queued = _queued_questions(title, content)
    if queued is not None and not _approval_is_pending(content):
        material = f"{queued} queued follow-up question(s)"
        key = _action_key(ObservationKind.QUESTION, material)
        return Observation(
            ObservationKind.QUESTION,
            key,
            f"{queued} queued in Codex's own input widget, which no verb answers; "
            "answer it in the pane with alt + , before it expires",
            correlation_key=key,
        )
    return _action_observation(ObservationKind.APPROVAL, _approval_material(content))


def _ready_observation(title: str, content: str) -> Observation:
    message = _assistant_message(content)
    if fatal := _fatal_observation(f"{title}\n{message}"):
        return fatal
    kind = (
        ObservationKind.QUESTION
        if message.rstrip().endswith("?")
        else ObservationKind.DONE
    )
    return _action_observation(kind, message)


def classify_snapshot(title: str, content: str) -> Observation:
    """Classify a bounded TUI snapshot, defaulting unknown states to busy."""
    recent_content = "\n".join(content.splitlines()[-12:])
    if re.search(r"action required", title, re.IGNORECASE):
        return _action_required_observation(title, content)
    if any(spinner in title for spinner in BUSY_SPINNERS) or re.search(
        r"\bworking\b|\bwaiting\b", title, re.IGNORECASE
    ):
        return Observation(ObservationKind.BUSY)
    if _approval_is_pending(content):
        return _action_observation(
            ObservationKind.APPROVAL, _approval_material(content)
        )
    if re.search(r"\bready\b", title, re.IGNORECASE):
        return _ready_observation(title, content)
    if fatal := _fatal_observation(f"{title}\n{recent_content}"):
        return fatal
    return Observation(ObservationKind.BUSY)


def _process_group(stat_text: str) -> int | None:
    fields = stat_text[stat_text.rfind(")") + 1 :].split()
    return int(fields[2]) if len(fields) > 2 and fields[2].isdigit() else None


def _open_files(pid_dir: Path) -> list[str] | None:
    targets: list[str] = []
    try:
        descriptors = list((pid_dir / "fd").iterdir())
    except OSError:
        return None
    for descriptor in descriptors:
        try:
            targets.append(str(descriptor.readlink()))
        except OSError:
            return None
    return targets


def _scan_process_files(
    pid_dir: Path,
    process_group_id: int,
    ids: set[str],
    rollouts: dict[str, Path],
    locks: dict[str, Path],
) -> bool:
    try:
        stat_text = (pid_dir / "stat").read_text()
    except OSError:
        return True
    if _process_group(stat_text) != process_group_id:
        return True
    files = _open_files(pid_dir)
    if files is None:
        return False
    for target in files:
        if (lock := _LOCK_FILE.search(target)) is not None:
            ids.add(lock[1])
            locks[lock[1]] = Path(target)
        elif (rollout := _ROLLOUT_FILE.search(target)) is not None:
            rollouts[rollout[1]] = Path(target)
    return True


def held_sessions(process_group_id: int) -> HeldSessions | None:
    """Return Codex sessions held by process_group_id, read from /proc."""
    if not PROC_ROOT.is_dir():
        return None
    try:
        processes = list(PROC_ROOT.iterdir())
    except OSError:
        return None
    ids: set[str] = set()
    rollouts: dict[str, Path] = {}
    locks: dict[str, Path] = {}
    for pid_dir in processes:
        if pid_dir.name.isdigit() and not _scan_process_files(
            pid_dir, process_group_id, ids, rollouts, locks
        ):
            return None
    return HeldSessions(frozenset(ids), rollouts, locks)


def _thread_parent(rollout: Path) -> tuple[str, str] | None:
    try:
        with rollout.open(encoding="utf-8", errors="replace") as handle:
            first = handle.readline()
    except OSError:
        return None
    try:
        record = json.loads(first)
    except json.JSONDecodeError:
        return None
    payload = record.get("payload") if isinstance(record, dict) else None
    if not isinstance(payload, dict) or record.get("type") != "session_meta":
        return None
    own, parent = payload.get("id"), payload.get("session_id")
    if not isinstance(own, str) or not isinstance(parent, str):
        return None
    return own, parent


def _main_rollout(held: HeldSessions) -> Path | None:
    """Return the pane's main-thread rollout, or None when ambiguous."""
    if not held.ids or not held.ids <= held.rollouts.keys():
        return None
    mains: list[str] = []
    for session, rollout in held.rollouts.items():
        identity = _thread_parent(rollout)
        if identity is None or identity[0] != session:
            return None
        if identity[1] == session:
            mains.append(session)
    if len(mains) != 1 or mains[0] not in held.ids:
        return None
    return held.rollouts[mains[0]]
