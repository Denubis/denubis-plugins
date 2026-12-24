"""Which files reach a review tree, and what happens when copying fails."""

import os
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest
from denubis_supervision.review_staging import (
    ReviewPassError,
    _expand_include_entry,
    stage_review_tree_with_map,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_source_must_be_a_directory(tmp_path: Path) -> None:
    source = tmp_path / "file"
    source.touch()
    with pytest.raises(ReviewPassError, match="source_root is not a directory"):
        stage_review_tree_with_map(source, staging_parent=tmp_path)


@pytest.mark.parametrize("include", ["missing", "../missing"])
def test_confirmation_cannot_supply_a_missing_path(
    tmp_path: Path, include: str
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    with pytest.raises(ReviewPassError, match="include path does not exist"):
        stage_review_tree_with_map(
            source, include=[include], include_confirmed=True, staging_parent=tmp_path
        )


@pytest.mark.parametrize("external", [True, False])
def test_named_pipes_are_omitted(tmp_path: Path, *, external: bool) -> None:
    source = tmp_path / "source"
    source.mkdir()
    pipe = (tmp_path if external else source) / "pipe"
    os.mkfifo(pipe)
    staged, locators = stage_review_tree_with_map(
        source, include=[str(pipe)], include_confirmed=True, staging_parent=tmp_path
    )
    assert not (staged / "pipe").exists()
    assert not (staged / "_external").exists()
    assert locators == {}


def test_git_metadata_is_skipped_before_include_validation(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    staged, _ = stage_review_tree_with_map(
        source, include=[".git/missing"], staging_parent=tmp_path
    )
    assert not (staged / ".git/missing").exists()


def test_expansion_itself_excludes_git_files(tmp_path: Path) -> None:
    # Normal intake filters this path before expansion.
    metadata = tmp_path / ".git"
    metadata.touch()
    assert _expand_include_entry(metadata, tmp_path) == []


@pytest.mark.parametrize("include", [(), ("folder",), ("folder/.git/private",)])
def test_plain_walk_and_includes_omit_nested_git_metadata(
    tmp_path: Path, include: tuple[str, ...]
) -> None:
    source = tmp_path / "source"
    folder = source / "folder"
    (folder / ".git").mkdir(parents=True)
    (folder / "empty").mkdir()
    (folder / ".git/private").write_text("private")
    (folder / "visible").write_text("public")
    staged, _ = stage_review_tree_with_map(
        source, include=include, include_confirmed=True, staging_parent=tmp_path
    )
    assert (staged / "folder/visible").read_text() == "public"
    assert not (staged / "folder/.git").exists()


def test_external_directory_omits_git_metadata_and_directories(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    external = tmp_path / "external"
    (external / ".git").mkdir(parents=True)
    (external / ".git/private").touch()
    (external / "empty").mkdir()
    visible = external / "visible"
    visible.touch()
    staged, locators = stage_review_tree_with_map(
        source, include=["../external"], include_confirmed=True, staging_parent=tmp_path
    )
    assert locators == {"_external/00_external/visible": str(visible.resolve())}
    assert list((staged / "_external/00_external").iterdir()) == [
        staged / "_external/00_external/visible"
    ]


def test_git_listing_omits_deleted_tracked_files(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=source, check=True)
    deleted = source / "deleted"
    deleted.touch()
    subprocess.run(["git", "add", "deleted"], cwd=source, check=True)
    deleted.unlink()
    (source / "visible").touch()
    staged, _ = stage_review_tree_with_map(source, staging_parent=tmp_path)
    assert (staged / "visible").is_file()
    assert not (staged / "deleted").exists()


def test_failed_git_listing_falls_back_to_plain_walk(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=source, check=True)
    (source / ".git/index").write_text("broken")
    (source / ".git/private").touch()
    (source / "visible").touch()
    staged, _ = stage_review_tree_with_map(source, staging_parent=tmp_path)
    assert (staged / "visible").is_file()
    assert not (staged / ".git/private").exists()


def test_copy_failure_removes_incomplete_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "file").touch()

    def fail_copy(src: Path, dst: Path) -> None:
        dst.write_text("partial")
        raise OSError(f"failed to copy {src}")

    monkeypatch.setattr(shutil, "copy2", fail_copy)
    with pytest.raises(OSError, match="failed to copy"):
        stage_review_tree_with_map(source, staging_parent=tmp_path)
    assert list(tmp_path.iterdir()) == [source]


def test_ignored_directory_requires_confirmation_even_when_empty(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=source, check=True)
    (source / ".gitignore").write_text("private/\n")
    (source / "private").mkdir()
    with pytest.raises(ReviewPassError, match="gitignored include path 'private'"):
        stage_review_tree_with_map(source, include=["private"], staging_parent=tmp_path)
