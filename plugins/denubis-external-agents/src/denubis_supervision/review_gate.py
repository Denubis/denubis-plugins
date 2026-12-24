"""On-disk artifact manifest verification and AC-13 open-questions escalation."""

from __future__ import annotations

import hashlib
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

_MIN_GAP_LENGTH = 10


_MIN_GAP_WORDS = 2


@dataclass(frozen=True, kw_only=True)
class ReviewHalt:
    edge_id: str
    dispatch_id: str
    return_id: str
    rejection_count: int
    demonstrated_gap: str


def compute_artifact_manifest_sha256(
    artifact_refs: Sequence[str],
    root: Path | str | None = None,
) -> str | None:
    """Compute a deterministic SHA-256 over existing on-disk artifact files.

    Returns None when artifact_refs is empty or any referenced path does not
    exist on disk as a regular file.
    """
    if not artifact_refs:
        return None
    base = Path(root).expanduser().resolve() if root is not None else None
    resolved_files: list[tuple[str, Path]] = []
    for raw in sorted(set(artifact_refs)):
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            if base is None:
                return None
            candidate = (base / candidate).resolve()
        else:
            candidate = candidate.resolve()
        if not candidate.is_file():
            return None
        resolved_files.append((raw, candidate))
    digest = hashlib.sha256()
    for label, file_path in resolved_files:
        digest.update(label.encode("utf-8"))
        digest.update(b"\0")
        digest.update(file_path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def is_concrete_demonstrated_gap(gap_text: str | None) -> bool:
    """Return True iff demonstrated_gap contains concrete mismatch evidence."""
    if not isinstance(gap_text, str):
        return False
    stripped = gap_text.strip()
    if len(stripped) < _MIN_GAP_LENGTH:
        return False
    words = [w for w in stripped.split() if len(w) > 1]
    return len(words) >= _MIN_GAP_WORDS


def resolve_open_questions_path(project_root: Path | str) -> Path | None:
    """Resolve .notes/project_open-questions.md via git --git-common-dir (ADR 0005)."""
    root = Path(project_root).expanduser()
    if not root.is_dir():
        return None
    proc = subprocess.run(
        ["git", "rev-parse", "--git-common-dir"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        raw_common = Path(proc.stdout.strip())
        common_dir = (
            raw_common.resolve()
            if raw_common.is_absolute()
            else (root / raw_common).resolve()
        )
        repo_root = common_dir.parent if common_dir.name == ".git" else root.resolve()
    else:
        repo_root = root.resolve()
    return repo_root / ".notes" / "project_open-questions.md"


def append_ac13_open_question(
    project_root: Path | str, *, halt: ReviewHalt
) -> Path | None:
    """Append one actionable AC-13 ticket to .notes/project_open-questions.md."""
    notes_file = resolve_open_questions_path(project_root)
    if notes_file is None:
        return None
    notes_file.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    ticket = (
        f"\n## AC-13 Supervision Review Cap Halted ({ts})\n\n"
        f"- **Edge:** `{halt.edge_id}`\n"
        f"- **Dispatch:** `{halt.dispatch_id}` (return `{halt.return_id}`)\n"
        f"- **Consecutive valid rejections:** {halt.rejection_count}\n"
        f"- **Latest demonstrated gap:** {halt.demonstrated_gap.strip()}\n"
        "- **Decision needed:** Confirm whether to narrow/revise the specification, "
        "accept the current revision, or reset the worker before further retries. "
        "Record the settled ruling in an ADR before closing this ticket.\n"
    )
    with notes_file.open("a", encoding="utf-8") as handle:
        handle.write(ticket)
    return notes_file
