"""The lint report blocks only on findings in the files being committed.

Sample outputs are lines the locked tool versions printed on this tree
(ruff 0.16.9 and ty 0.0.84 with ``--output-format concise``, complexipy 8.0.1
with ``--failed --plain``, vulture 2.16).
"""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "lint_report.py"

_spec = importlib.util.spec_from_file_location("lint_report", SCRIPT)
assert _spec is not None
assert _spec.loader is not None
lint_report = importlib.util.module_from_spec(_spec)
# dataclasses resolves deferred annotations through sys.modules[__module__].
sys.modules[_spec.name] = lint_report
_spec.loader.exec_module(lint_report)

REPORT = Path("/repo/.git/lint-report.txt")

RUFF_CHECK = (
    "plugins/denubis-academic/skills/using-bibliography/copy_item.py:274:5:"
    " PLC0415 `import` should be at the top-level of a file\n"
    "tests/test_project_notes_inventory.py:57:5:"
    " PLR0915 Too many statements (55 > 50)\n"
    "Found 2 errors.\n"
    "[*] 2 fixable with the `--fix` option.\n"
)
RUFF_FORMAT = """\
tests/test_update_codex_profile.py:53:12: unformatted: File would be reformatted
1 file would be reformatted, 669 files already formatted
"""
TY = (
    "tests/test_update_codex_profile.py:108:24:"
    " warning[possibly-missing-submodule]"
    " Submodule `exceptions` might not have been imported\n"
    "Found 1 diagnostic\n"
)
COMPLEXIPY = """\
plugins/denubis-token-estimator/scripts/verify.py codex_threads 91
plugins/denubis-hook-carry-on/hooks/carry_on/transport.py Proxy::collect_review 19
"""
VULTURE = (
    "plugins/denubis-academic/skills/using-bibliography/renderer.py:199:"
    " unused variable 'attrs' (100% confidence)\n"
)

FAILING = {
    "ruff check": (1, RUFF_CHECK),
    "ruff format": (1, RUFF_FORMAT),
    "ty": (1, TY),
    "complexipy": (1, COMPLEXIPY),
    "vulture": (3, VULTURE),
}
# One file per tool that the matching sample attributes a finding to.
FILE_PER_TOOL = {
    "ruff check": "tests/test_project_notes_inventory.py",
    "ruff format": "tests/test_update_codex_profile.py",
    "ty": "tests/test_update_codex_profile.py",
    "complexipy": "plugins/denubis-token-estimator/scripts/verify.py",
    "vulture": "plugins/denubis-academic/skills/using-bibliography/renderer.py",
}


def _runs(outputs: dict[str, tuple[int, str]]) -> list:
    by_name = {tool.name: tool for tool in lint_report.TOOLS}
    assert set(outputs) == set(by_name)
    return [
        lint_report.ToolRun(by_name[name], code, text)
        for name, (code, text) in outputs.items()
    ]


def _clean() -> dict[str, tuple[int, str]]:
    return {
        "ruff check": (0, "All checks passed!\n"),
        "ruff format": (0, "707 files already formatted\n"),
        "ty": (0, "All checks passed!\n"),
        "complexipy": (0, ""),
        "vulture": (0, ""),
    }


def _summarise(outputs, committing=(), *, strict=False):
    return lint_report.summarise(
        _runs(outputs), frozenset(committing), strict=strict, report=REPORT
    )


def test_finding_in_a_committed_file_blocks_and_is_printed():
    summary = _summarise(FAILING, ["tests/test_project_notes_inventory.py"])

    assert summary.exit_code == 1
    text = "\n".join(summary.lines)
    assert "tests/test_project_notes_inventory.py:57:5: PLR0915" in text
    # Findings in files outside the commit stay out of the terminal.
    assert "copy_item.py" not in text
    assert str(REPORT) in text


def test_findings_only_outside_the_commit_warn_with_counts():
    summary = _summarise(FAILING, ["README.md"])

    assert summary.exit_code == 0
    text = "\n".join(summary.lines)
    for path in FILE_PER_TOOL.values():
        assert path not in text
    assert "2 findings" in text  # ruff check, complexipy
    assert "1 finding" in text  # ruff format, ty, vulture
    assert str(REPORT) in text
    assert len(summary.lines) < 20


def test_hand_run_with_nothing_committed_warns_only():
    assert _summarise(FAILING).exit_code == 0


def test_no_findings_pass():
    summary = _summarise(_clean(), ["tests/test_lint_report.py"])

    assert summary.exit_code == 0
    assert len(summary.lines) < 20


def test_strict_fails_on_any_tool_failure():
    outputs = _clean() | {"vulture": FAILING["vulture"]}

    assert _summarise(outputs, ["README.md"], strict=True).exit_code == 1
    assert _summarise(outputs, ["README.md"], strict=False).exit_code == 0


def test_strict_passes_a_clean_tree():
    assert _summarise(_clean(), strict=True).exit_code == 0


@pytest.mark.parametrize("name", sorted(FILE_PER_TOOL))
def test_each_tool_attributes_findings_to_its_file(name):
    outputs = _clean() | {name: FAILING[name]}
    summary = _summarise(outputs, [FILE_PER_TOOL[name]])

    assert summary.exit_code == 1
    assert any(line.lstrip().startswith(FILE_PER_TOOL[name]) for line in summary.lines)


def test_tool_summary_lines_are_not_counted_as_findings():
    summary = _summarise(FAILING, ["Found 2 errors.", "1 file would be reformatted"])

    assert summary.exit_code == 0
    text = "\n".join(summary.lines)
    assert "4 findings" not in text
    assert "2 findings" in text


def test_a_crashed_tool_is_reported_as_failed_but_warns_only():
    outputs = _clean() | {"ty": (2, "ty failed\n  Cause: No such file or directory\n")}
    summary = _summarise(outputs, ["tests/test_lint_report.py"])

    assert summary.exit_code == 0
    ty_line = next(line for line in summary.lines if line.startswith("ty "))
    assert "exit 2" in ty_line
    assert _summarise(outputs, strict=True).exit_code == 1


def test_staged_files_are_added_modified_and_renamed_paths(tmp_path):
    env = os.environ | {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=tmp_path, env=env, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-q")
    (tmp_path / "kept.py").write_text("a = 1\n")
    (tmp_path / "gone.py").write_text("b = 1\n")
    (tmp_path / "old name.py").write_text("c = 1\n" * 20)
    git("add", ".")
    # A base commit built with plumbing, so no commit hooks run.
    base = git("commit-tree", git("write-tree"), "-m", "base")
    git("update-ref", "HEAD", base)
    (tmp_path / "kept.py").write_text("a = 2\n")
    (tmp_path / "added.py").write_text("d = 1\n")
    git("rm", "-q", "gone.py")
    git("mv", "old name.py", "new name.py")
    git("add", "kept.py", "added.py")

    assert lint_report._staged_files(tmp_path) == {
        "kept.py",
        "added.py",
        "new name.py",
    }
