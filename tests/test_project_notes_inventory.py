"""Executable contract for the project-notes frontmatter inventory."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
INVENTORY = (
    REPO_ROOT
    / "plugins"
    / "denubis-project-notes"
    / "skills"
    / "scanning-project-notes"
    / "scripts"
    / "inventory.py"
)


def _git_clean_env() -> dict[str, str]:
    """The environment without git's own state.

    A pre-commit hook inherits `GIT_INDEX_FILE=.git/index` and friends from
    the commit that runs it. Inside the fixture's freshly added worktree
    `.git` is a file, so that relative path fails with "Not a directory" and
    the suite goes red only when run from a hook (2026-09-12).
    """
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _run(command: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env=_git_clean_env(),
    )


def _inventory(cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(INVENTORY), "--cwd", str(cwd)],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=_git_clean_env(),
    )


def _payload(result: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    """The inventory a successful run printed."""
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@dataclass(frozen=True)
class _Note:
    """One note file and the frontmatter entry the inventory owes it."""

    path: str
    content: bytes
    status: str
    frontmatter: str | None = None


# Every body holds `MUST_NOT`, which no frontmatter does.
_NOTES = (
    _Note(
        ".notes/feedback_commit-messages.md",
        b"---\n"
        b"name: commit-messages\n"
        b"description: Historical feedback about commit subjects\n"
        b"type: feedback\n"
        b"---\n\n"
        b"COMMIT_BODY_MUST_NOT_APPEAR\n"
        b"---\n"
        b"BODY_AFTER_DELIMITER_MUST_NOT_APPEAR\n",
        "present",
        "name: commit-messages\n"
        "description: Historical feedback about commit subjects\n"
        "type: feedback",
    ),
    _Note(
        ".notes/nested/invalid-frontmatter.md",
        b"---\nnot-a-flat-mapping\n---\nINVALID_BODY_MUST_NOT_APPEAR\n",
        "malformed",
    ),
    _Note(
        ".notes/nested/missing-frontmatter.md",
        b"MISSING_FRONTMATTER_BODY_MUST_NOT_APPEAR\n",
        "missing",
    ),
    _Note(
        ".notes/nested/unterminated-frontmatter.md",
        b"---\nname: broken\nMALFORMED_BODY_MUST_NOT_APPEAR\n",
        "malformed",
    ),
    _Note(
        ".notes/reference_binary-body.md",
        b"---\n"
        b"name: binary-body\n"
        b"description: Valid metadata before a non-text body\n"
        b"type: reference\n"
        b"---\n"
        b"\xffBODY_MUST_NOT_BE_READ\n",
        "present",
        "name: binary-body\n"
        "description: Valid metadata before a non-text body\n"
        "type: reference",
    ),
    _Note(
        ".notes/reference_teaching-pace.md",
        b"---\n"
        b"name: teaching-pace\n"
        b"description: Teaching feedback that may change revision work\n"
        b"type: reference\n"
        b"---\n\n"
        b"TEACHING_BODY_MUST_NOT_APPEAR\n",
        "present",
        "name: teaching-pace\n"
        "description: Teaching feedback that may change revision work\n"
        "type: reference",
    ),
)
_SYMLINKED_NOTE = ".notes/reference_external.md"


@dataclass(frozen=True)
class _SharedNotes:
    """One inventory run from a linked worktree and one from its main checkout."""

    repository: Path
    from_worktree: subprocess.CompletedProcess[str]
    from_main: subprocess.CompletedProcess[str]


def _commit_fixture_repository(repository: Path) -> None:
    repository.mkdir()
    _run(["git", "init", "-b", "main"], cwd=repository)
    _run(["git", "config", "user.name", "Inventory Test"], cwd=repository)
    _run(
        ["git", "config", "user.email", "inventory@example.invalid"],
        cwd=repository,
    )
    (repository / ".gitignore").write_text(".notes/\n", encoding="utf-8")
    (repository / "tracked.txt").write_text("fixture\n", encoding="utf-8")
    _run(["git", "add", "."], cwd=repository)
    _run(["git", "commit", "-m", "fixture"], cwd=repository)


def _write_notes(repository: Path, *, outside_note: Path) -> None:
    (repository / ".notes" / "nested").mkdir(parents=True)
    for note in _NOTES:
        (repository / note.path).write_bytes(note.content)
    outside_note.write_text(
        "---\n"
        "name: outside\n"
        "description: This metadata is not project-owned\n"
        "type: reference\n"
        "---\n",
        encoding="utf-8",
    )
    (repository / _SYMLINKED_NOTE).symlink_to(outside_note)
    local_mail = repository / ".notes" / "local-mail" / "messages"
    local_mail.mkdir(parents=True)
    (local_mail / "message.md").write_text(
        '<!-- local-mail\n{"subject": "operational"}\n-->\n'
        "LOCAL_MAIL_BODY_MUST_NOT_APPEAR\n",
        encoding="utf-8",
    )


@pytest.fixture(scope="module")
def shared_notes(tmp_path_factory: pytest.TempPathFactory) -> _SharedNotes:
    """Notes in a main checkout, inventoried from there and from a linked worktree.

    Shared by the module because the tests only read the two results.
    """
    root = tmp_path_factory.mktemp("shared-notes")
    repository = root / "repository"
    worktree = root / "task-worktree"
    _commit_fixture_repository(repository)
    _write_notes(repository, outside_note=root / "outside.md")
    _run(["git", "worktree", "add", "-b", "task", str(worktree)], cwd=repository)

    results: list[subprocess.CompletedProcess[str]] = []
    for checkout in (worktree, repository):
        cwd = checkout / "nested" / "directory"
        cwd.mkdir(parents=True)
        results.append(_inventory(cwd))
    return _SharedNotes(repository, *results)


def test_a_worktree_inventories_the_main_checkouts_notes(
    shared_notes: _SharedNotes,
) -> None:
    payload = _payload(shared_notes.from_worktree)

    assert payload["repository_root"] == str(shared_notes.repository.resolve())
    assert payload["notes_root"] == str((shared_notes.repository / ".notes").resolve())
    assert payload["notes_root_exists"] is True
    assert payload["notes_root_status"] == "directory"


def test_the_main_checkout_and_its_worktree_report_the_same_notes(
    shared_notes: _SharedNotes,
) -> None:
    payload = _payload(shared_notes.from_worktree)
    main_payload = _payload(shared_notes.from_main)

    assert main_payload["repository_root"] == payload["repository_root"]
    assert main_payload["notes"] == payload["notes"]


def test_every_note_has_one_entry_in_path_order(shared_notes: _SharedNotes) -> None:
    payload = _payload(shared_notes.from_worktree)

    assert payload["markdown_count"] == 7
    assert [note["path"] for note in payload["notes"]] == [
        ".notes/feedback_commit-messages.md",
        ".notes/nested/invalid-frontmatter.md",
        ".notes/nested/missing-frontmatter.md",
        ".notes/nested/unterminated-frontmatter.md",
        ".notes/reference_binary-body.md",
        ".notes/reference_external.md",
        ".notes/reference_teaching-pace.md",
    ]


def test_operational_mail_is_excluded_and_counted(shared_notes: _SharedNotes) -> None:
    payload = _payload(shared_notes.from_worktree)

    assert payload["excluded_markdown_count"] == 1
    assert payload["excluded"] == [
        {"path": ".notes/local-mail", "reason": "operational-state"}
    ]


@pytest.mark.parametrize(
    ("path", "status", "frontmatter"),
    [
        *((note.path, note.status, note.frontmatter) for note in _NOTES),
        (_SYMLINKED_NOTE, "symlink", None),
    ],
    ids=[*(note.path for note in _NOTES), _SYMLINKED_NOTE],
)
def test_a_note_reports_its_frontmatter_and_status(
    shared_notes: _SharedNotes, path: str, status: str, frontmatter: str | None
) -> None:
    entries = _payload(shared_notes.from_worktree)["notes"]

    assert [entry for entry in entries if entry["path"] == path] == [
        {"path": path, "frontmatter_status": status, "frontmatter": frontmatter}
    ]


def test_no_note_body_is_printed(shared_notes: _SharedNotes) -> None:
    assert "MUST_NOT" not in shared_notes.from_worktree.stdout


def test_inventory_reports_an_absent_notes_directory(tmp_path: Path) -> None:
    project = tmp_path / "plain-project"
    project.mkdir()

    result = _inventory(project)

    assert _payload(result) == {
        "repository_root": str(project.resolve()),
        "notes_root": str((project / ".notes").resolve()),
        "notes_root_exists": False,
        "notes_root_status": "absent",
        "markdown_count": 0,
        "excluded_markdown_count": 0,
        "excluded": [],
        "notes": [],
    }


def test_inventory_does_not_follow_a_symlinked_notes_root(tmp_path: Path) -> None:
    project = tmp_path / "project"
    outside = tmp_path / "outside-notes"
    project.mkdir()
    outside.mkdir()
    (outside / "reference_external.md").write_text(
        "---\nname: external\ndescription: Outside metadata\ntype: reference\n---\n",
        encoding="utf-8",
    )
    (project / ".notes").symlink_to(outside, target_is_directory=True)

    result = _inventory(project)

    payload = _payload(result)
    assert payload["notes_root_status"] == "symlink"
    assert payload["markdown_count"] == 0
    assert payload["excluded_markdown_count"] == 0
    assert payload["notes"] == []


def test_inventory_distinguishes_an_invalid_root_and_cwd(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / ".notes").write_text("not a directory\n", encoding="utf-8")

    result = _inventory(project)

    payload = _payload(result)
    assert payload["notes_root_exists"] is True
    assert payload["notes_root_status"] == "not-directory"
    assert payload["markdown_count"] == 0

    missing_cwd = _inventory(tmp_path / "missing")
    assert missing_cwd.returncode == 2
    assert missing_cwd.stdout == ""
    assert "not a directory" in missing_cwd.stderr
