"""Collect and copy review files and map external copies to their sources."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


class ReviewFolder(Enum):
    """Creation and recognition of directories beside the staged workspace."""

    STAGING = "denubis-review-"
    OUTPUT = "denubis-review-output-"

    def create(self, parent: Path) -> Path:
        return Path(tempfile.mkdtemp(prefix=self.value, dir=parent))

    def matches(self, path: Path, parent: Path) -> bool:
        return path.parent == parent and path.name.startswith(self.value)


class ReviewPassError(ValueError):
    """Raised when a review-pass violates cross-model or staging invariants."""


_GIT_FATAL = 128


def _git_failure(
    root: Path, detail: str, *, marker: Path | None = None
) -> ReviewPassError:
    first_line = detail.partition("\n")[0]
    unreadable = f" Git could not read {marker}." if marker is not None else ""
    return ReviewPassError(
        f'Git could not check {root}: "{first_line}".{unreadable} '
        "Nothing was sent to the reviewer."
    )


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=root,
            env={**os.environ, "LC_ALL": "C"},
            capture_output=True,
            check=False,
        )
    except OSError as exc:
        raise _git_failure(root, str(exc)) from exc


def _git_error(proc: subprocess.CompletedProcess[bytes]) -> str:
    return proc.stderr.decode(errors="replace") or f"git exited with {proc.returncode}"


def _is_git_repo(root: Path) -> bool:
    proc = _git(root, "rev-parse", "--is-inside-work-tree")
    if proc.returncode == 0:
        answer = proc.stdout.decode(errors="replace").strip()
        if answer == "true":
            return True
        raise _git_failure(root, f"expected a work tree, got {answer!r}")
    error = _git_error(proc)
    if proc.returncode != _GIT_FATAL or not error.startswith(
        (
            "fatal: not a git repository (or any of the parent directories): .git",
            "fatal: not a git repository (or any parent up to mount point ",
        )
    ):
        raise _git_failure(root, error)
    # Git can overlook a damaged repository. Only an empty, readable .git
    # directory is harmless. A link to one still counts as a marker.
    for directory in (root, *root.parents):
        marker = directory / ".git"
        try:
            if stat.S_ISDIR(marker.lstat().st_mode) and not any(marker.iterdir()):
                continue
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise _git_failure(root, error, marker=marker) from exc
        raise _git_failure(root, error, marker=marker)
    return False


def _git_is_ignored(root: Path, rel_path: str) -> bool:
    proc = _git(root, "check-ignore", "-q", "--no-index", "--", rel_path)
    if proc.returncode not in (0, 1):
        raise _git_failure(root, _git_error(proc))
    return proc.returncode == 0


def _list_non_ignored_files(root: Path, *, git_repo: bool) -> list[Path]:
    if git_repo:
        proc = _git(
            root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"
        )
        if proc.returncode:
            raise _git_failure(root, _git_error(proc))
        entries = [p.decode("utf-8") for p in proc.stdout.split(b"\0") if p]
        return [root / rel for rel in entries if (root / rel).is_file()]
    return [
        path
        for path in root.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(root).parts
    ]


def _copy_relative_file(src_root: Path, dst_root: Path, rel_path: Path) -> None:
    src = src_root / rel_path
    if not src.resolve().is_relative_to(src_root):
        return
    dst = dst_root / rel_path
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _expand_include_entry(candidate: Path, root: Path) -> list[Path]:
    if candidate.is_file():
        return [candidate.relative_to(root)]
    if candidate.is_dir():
        return [
            rel
            for child in candidate.rglob("*")
            if child.is_file() and ".git" not in (rel := child.relative_to(root)).parts
        ]
    return []


def _check_not_gitignored(
    root: Path, rel: Path, *, git_repo: bool, include_confirmed: bool
) -> None:
    if git_repo and _git_is_ignored(root, rel.as_posix()) and not include_confirmed:
        raise ReviewPassError(
            f"gitignored include path {rel.as_posix()!r} refused without "
            "include_confirmed=True"
        )


def _collect_external_files(candidate: Path, idx: int) -> list[tuple[Path, Path]]:
    base_name = candidate.name or f"external_{idx}"
    prefix = Path("_external") / f"{idx:02d}_{base_name}"
    if candidate.is_file():
        return [(candidate, prefix)]
    if candidate.is_dir():
        return [
            (resolved, prefix / child.relative_to(candidate))
            for child in sorted(candidate.rglob("*"))
            if child.is_file()
            and ".git" not in child.relative_to(candidate).parts
            and (resolved := child.resolve()).is_relative_to(candidate)
        ]
    return []


def _collect_one_include(
    root: Path,
    raw: str,
    idx: int,
    *,
    include_confirmed: bool,
    git_repo: bool,
) -> tuple[list[Path], list[tuple[Path, Path]]]:
    raw_path = Path(raw).expanduser()
    candidate = (
        raw_path.resolve() if raw_path.is_absolute() else (root / raw_path).resolve()
    )
    try:
        rel = candidate.relative_to(root)
    except ValueError as exc:
        if not include_confirmed:
            raise ReviewPassError(f"include path escapes source_root: {raw!r}") from exc
        if not candidate.exists():
            raise ReviewPassError(f"include path does not exist: {raw!r}") from exc
        return [], _collect_external_files(candidate, idx)
    if ".git" in rel.parts:
        return [], []
    if not candidate.exists():
        raise ReviewPassError(f"include path does not exist: {raw!r}")
    _check_not_gitignored(
        root, rel, git_repo=git_repo, include_confirmed=include_confirmed
    )
    children = _expand_include_entry(candidate, root)
    for child_rel in children:
        _check_not_gitignored(
            root, child_rel, git_repo=git_repo, include_confirmed=include_confirmed
        )
    return children, []


def _validate_and_collect_includes(
    root: Path,
    include: Sequence[str],
    *,
    include_confirmed: bool,
    git_repo: bool,
) -> tuple[list[Path], list[tuple[Path, Path]]]:
    extra_rel_paths: list[Path] = []
    external_files: list[tuple[Path, Path]] = []
    for idx, raw in enumerate(include):
        rels, externals = _collect_one_include(
            root, raw, idx, include_confirmed=include_confirmed, git_repo=git_repo
        )
        extra_rel_paths.extend(rels)
        external_files.extend(externals)
    return extra_rel_paths, external_files


def _init_self_contained_git_staging(staging_dir: Path) -> None:
    subprocess.run(
        ["git", "init", "-q"],
        cwd=staging_dir,
        capture_output=True,
        check=False,
    )


def stage_review_tree_with_map(
    source_root: Path | str,
    *,
    include: Sequence[str] = (),
    include_confirmed: bool = False,
    staging_parent: Path | str | None = None,
) -> tuple[Path, dict[str, str]]:
    """Stage a self-contained git-rooted /tmp review tree + external locator map."""
    root = Path(source_root).expanduser().resolve()
    if not root.is_dir():
        raise ReviewPassError(f"source_root is not a directory: {root}")
    git_repo = _is_git_repo(root)
    extra_rel_paths, external_files = _validate_and_collect_includes(
        root,
        include,
        include_confirmed=include_confirmed,
        git_repo=git_repo,
    )
    parent = (
        Path(staging_parent)
        if staging_parent is not None
        else Path(tempfile.gettempdir())
    )
    staging_dir = ReviewFolder.STAGING.create(parent)
    staging_dir.chmod(0o700)
    locator_map: dict[str, str] = {}
    try:
        for file_path in _list_non_ignored_files(root, git_repo=git_repo):
            _copy_relative_file(root, staging_dir, file_path.relative_to(root))
        for rel in extra_rel_paths:
            _copy_relative_file(root, staging_dir, rel)
        for src_abs, staged_rel in external_files:
            dst = staging_dir / staged_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_abs, dst)
            locator_map[staged_rel.as_posix()] = str(src_abs)
        _init_self_contained_git_staging(staging_dir)
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise
    return staging_dir, locator_map
