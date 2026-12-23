"""A commit that adds a leftover conflict marker is refused; quoting one is not."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "check_conflict_markers.py"

# Built here so that no line of this file is itself a marker.
MARKERS = {
    "ours": "<" * 7 + " HEAD",
    "base": "|" * 7 + " 7af35a7b",
    "separator": "=" * 7,
    "theirs": ">" * 7 + " other",
}
CONFLICT = "\n".join([MARKERS["ours"], "a", MARKERS["separator"], "b"])


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, root / "scripts")
    _git(root, "init", "-q")
    return root


def _check(root: Path, name: str, text: str) -> subprocess.CompletedProcess[str]:
    (root / name).write_text(text)
    _git(root, "add", name)
    return subprocess.run(
        [sys.executable, str(root / "scripts" / SCRIPT.name)],
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize("name", ["notes.md", "script.sh", "with space.py"])
@pytest.mark.parametrize("marker", MARKERS.values(), ids=MARKERS.keys())
def test_each_marker_alone_is_refused_outside_a_merge(repo, name, marker):
    done = _check(repo, name, f"before\n\n{marker}\nafter\n")

    assert done.returncode == 1
    assert f"{name}:3: " in done.stdout


def test_a_marker_that_was_already_committed_does_not_block(repo):
    _check(repo, "notes.md", f"{MARKERS['base']}\n")
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    # Built with plumbing, so no commit hooks run.
    base = _git(repo, *identity, "commit-tree", _git(repo, "write-tree"), "-m", "base")
    _git(repo, "update-ref", "HEAD", base)

    done = _check(repo, "notes.md", f"{MARKERS['base']}\nmore\n")

    assert (done.returncode, done.stdout) == (0, "")


@pytest.mark.parametrize(
    "text",
    [
        f"```\n{CONFLICT}\n```\n",
        f"~~~~ diff\n~~~\n{CONFLICT}\n~~~~\n",
        f"Look for `{MARKERS['base']}` in the file.\n",
        "\n".join(f"    {marker}" for marker in MARKERS.values()) + "\n",
        "trailing space \n",
        "A longer heading\n" + "=" * 16 + "\n",
    ],
    ids=["fence", "long fence", "inline", "indented", "space", "heading"],
)
def test_a_document_may_quote_the_markers(repo, text):
    done = _check(repo, "notes.md", text)

    assert (done.returncode, done.stdout) == (0, "")


@pytest.mark.parametrize(
    "text",
    [
        f"```\nquoted\n```\n{MARKERS['base']}\n",
        f"```\nnever closed\n{MARKERS['base']}\n",
    ],
    ids=["after a fence", "in an unclosed fence"],
)
def test_a_marker_that_no_fence_encloses_is_refused(repo, text):
    assert _check(repo, "notes.md", text).returncode == 1


def test_a_fence_means_nothing_outside_markdown(repo):
    assert _check(repo, "a.py", f'"""\n```\n{CONFLICT}\n```\n"""\n').returncode == 1


def test_a_file_that_quotes_markers_can_declare_a_longer_marker(repo):
    (repo / ".gitattributes").write_text("quotes.py conflict-marker-size=32\n")

    assert _check(repo, "quotes.py", f"{CONFLICT}\n").returncode == 0
    # Git now writes its own markers there at that length, and they are still found.
    assert _check(repo, "quotes.py", "<" * 32 + " HEAD\n").returncode == 1
