"""Which files reach a review tree, and what happens when copying fails."""

import os
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest
from denubis_supervision.review_staging import (
    ReviewPassError,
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


def _assert_refusal(source: Path, detail: str, include: tuple[str, ...] = ()) -> None:
    with pytest.raises(ReviewPassError) as error:
        stage_review_tree_with_map(
            source, include=include, staging_parent=source.parent
        )
    message = str(error.value)
    assert str(source) in message
    assert detail in message
    assert "\n" not in message
    if detail.startswith("fatal:"):
        assert f'"{detail}"' in message
    assert "nothing was sent to the reviewer" in message.lower()
    assert list(source.parent.iterdir()) == [source]


def test_failed_git_listing_refuses_review(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=source, check=True)
    (source / ".git/index").write_text("broken")
    (source / ".gitignore").write_text(".env\n")
    (source / ".env").write_text("private")
    _assert_refusal(source, "fatal: .git/index: index file smaller than expected")


def test_empty_git_directory_in_parent_allows_plain_walk(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (tmp_path / ".git").mkdir()
    (source / "visible").write_text("plain")
    staged, _ = stage_review_tree_with_map(source, staging_parent=tmp_path)
    assert (staged / "visible").read_text() == "plain"


def test_unlistable_git_directory_refuses_review(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    marker = source / ".git"
    marker.mkdir()
    marker.chmod(0o100)
    try:
        if os.access(marker, os.R_OK):
            pytest.skip("this user can list directories without read permission")
        with pytest.raises(PermissionError):
            list(marker.iterdir())
        _assert_refusal(source, str(marker))
    finally:
        marker.chmod(0o700)


def test_link_to_empty_git_directory_refuses_review(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    target = source / "empty"
    target.mkdir()
    marker = source / ".git"
    marker.symlink_to(target)
    _assert_refusal(source, str(marker))


@pytest.mark.parametrize("relative", [".", "subdir"])
def test_empty_head_refuses_review_below_git_marker(
    tmp_path: Path, relative: str
) -> None:
    repo = tmp_path / "repo"
    source = repo / relative
    source.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".gitignore").write_text(".env\n")
    (source / ".env").write_text("private")
    (repo / ".git/HEAD").write_text("")
    probe = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=source,
        env={**os.environ, "LC_ALL": "C"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode != 0
    assert probe.stderr.startswith("fatal: not a git repository")

    with pytest.raises(ReviewPassError) as error:
        stage_review_tree_with_map(source, staging_parent=tmp_path)
    message = str(error.value)
    assert str(source) in message
    assert str(repo / ".git") in message
    assert f'"{probe.stderr.splitlines()[0]}"' in message
    assert "nothing was sent to the reviewer" in message.lower()
    assert list(tmp_path.iterdir()) == [repo]


def test_damaged_gitfile_refuses_review(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / ".git").write_text("broken")
    _assert_refusal(source, f"fatal: invalid gitfile format: {source}/.git")


def test_untrusted_owner_refuses_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=source, check=True)
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    _assert_refusal(
        source, f"fatal: detected dubious ownership in repository at '{source}'"
    )


def test_missing_git_refuses_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.setenv("PATH", str(tmp_path))
    _assert_refusal(source, "No such file or directory")


def test_plain_folder_is_known_where_git_speaks_another_language(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git = tmp_path / "bin/git"
    git.parent.mkdir()
    git.write_text(
        "#!/bin/sh\n"
        '[ "$LC_ALL" = C ] || { echo "fatal: Kein Git-Repository" >&2; exit 128; }\n'
        f'exec {shutil.which("git")} "$@"\n'
    )
    git.chmod(0o755)
    monkeypatch.setenv("PATH", str(git.parent), prepend=os.pathsep)
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    source = tmp_path / "source"
    source.mkdir()
    (source / "visible").write_text("plain")
    staged, _ = stage_review_tree_with_map(source, staging_parent=tmp_path)
    assert (staged / "visible").read_text() == "plain"


def test_bare_repository_is_not_a_plain_folder(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", "--bare", "-q"], cwd=source, check=True)
    _assert_refusal(source, "false")


def test_git_check_ignore_error_refuses_review(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=source, check=True)
    name = ":(glob)bad"
    (source / name).touch()
    _assert_refusal(
        source,
        "fatal: :(glob)bad: pathspec magic not supported by this command: 'glob'",
        (name,),
    )


def test_git_accepts_visible_include_and_omits_ignored_file(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=source, check=True)
    (source / ".gitignore").write_text(".env\n")
    (source / ".env").touch()
    (source / "visible").touch()
    staged, _ = stage_review_tree_with_map(
        source, include=["visible"], staging_parent=tmp_path
    )
    assert (staged / "visible").exists()
    assert not (staged / ".env").exists()


def test_plain_folder_without_a_filesystem_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "visible").touch()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    staged, _ = stage_review_tree_with_map(source, staging_parent=tmp_path)
    assert (staged / "visible").exists()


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
