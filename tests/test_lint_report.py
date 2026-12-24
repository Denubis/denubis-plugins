"""The lint report blocks only on findings in the files being committed.

Sample outputs are in the format that the locked tool versions print
(ruff 0.17.6 and ty 0.0.84 with ``--output-format concise``, complexipy 9.0.0
with ``--failed --plain``, vulture 2.16).
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from script_loader import load_script

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "lint_report.py"

lint_report = load_script("lint_report", SCRIPT)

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
plugins/denubis-token-estimator/scripts/verify.py:88 codex_threads 91
plugins/denubis-hook-carry-on/hooks/carry_on/transport.py:412 Proxy::collect_review 19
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


@pytest.mark.parametrize("name", sorted(FAILING))
def test_findings_in_a_format_the_reader_does_not_know_fail(name):
    """A new tool version that prints differently must not count as no findings."""
    code, _ = FAILING[name]
    outputs = _clean() | {name: (code, "a finding, printed in some new way\n")}
    summary = _summarise(outputs)

    assert summary.exit_code == 1
    assert f"unreadable: {name}" in "\n".join(summary.lines)


def _scratch_git(root: Path, *args: str) -> str:
    env = os.environ | {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }
    return subprocess.run(
        ["git", *args], cwd=root, env=env, capture_output=True, text=True, check=True
    ).stdout.strip()


def test_staged_files_are_added_modified_and_renamed_paths(tmp_path):
    def git(*args: str) -> str:
        return _scratch_git(tmp_path, *args)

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


# The other languages: `--other` runs the real script in a scratch repository, with
# stand-ins on PATH that fail, in each tool's own output, on a file holding FAULT.
# The bats files are checked twice: shellcheck looks there only for the codes it is
# asked for, which the stand-in finds as NEGATED.
PLUGIN_TEST = """\
#!/bin/sh
[ "$1 $2" = "plugin test" ] || exit 64
grep -qr FAULT "$3/tests" || { echo "(pass) it works [1.00ms]"; exit 0; }
echo "(fail) it works [1.00ms]"
exit 1
"""
SHELLCHECK = """\
#!/bin/sh
fault=FAULT
while [ "${1#--}" != "$1" ]; do
  [ "$1" != --include=SC2314,SC2315 ] || fault=NEGATED
  shift
done
grep -q "$fault" "$@" || exit 0
echo "$(grep -l "$fault" "$@"):2:6: error: The stand-in found $fault. [SC0000]"
exit 1
"""
BATS = """\
#!/bin/sh
echo 1..1
grep -q FAULT "$@" || { echo "ok 1 it works"; exit 0; }
echo "not ok 1 it works"
echo "# (in test file $1, line 2)"
exit 1
"""
STAND_INS = {"claude": PLUGIN_TEST, "shellcheck": SHELLCHECK, "bats": BATS}
PLUGIN = "denubis-hook-example"
OTHER_FILES = {
    f"plugins/{PLUGIN}/hooks/register.ts": "code\n",
    f"plugins/{PLUGIN}/tests/one.test.ts": "test\n",
    f"plugins/{PLUGIN}/tests/two.test.tsx": "test\n",
    "plugins/untested/hooks/register.ts": "code\n",
    "bin/with-suffix.sh": "echo\n",
    "bin/with-shebang": "#!/usr/bin/env bash\necho\n",
    "bin/python-script": "#!/usr/bin/env python3\nprint()\n",
    "docs/evidence.sh.txt": "#!/usr/bin/env bash\necho\n",
    "tests/example.bats": "test\n",
    # Suites that name what they cover: a file, and the folder that holds one.
    "tests/by-path.bats": 'SCRIPT="$ROOT/bin/with-shebang"\n',
    "tests/by-folder.bats": 'cd "$ROOT/lib/shell"; run ./"$name".sh\n',
    "lib/shell/tool.sh": "echo\n",
    "completions/tool.fish": "complete\n",
    "tests/completion.bats": 'source "$ROOT/completions/tool.fish"\n',
}


@pytest.fixture
def other_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for name, text in OTHER_FILES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    (root / "scripts").mkdir()
    shutil.copy(SCRIPT, root / "scripts")
    _scratch_git(root, "init", "-q")
    _scratch_git(root, "add", ".")
    # A base commit built with plumbing, so no commit hooks run.
    tree = _scratch_git(root, "write-tree")
    _scratch_git(
        root,
        "update-ref",
        "HEAD",
        _scratch_git(root, "commit-tree", tree, "-m", "base"),
    )
    return root


def _run_other(
    root: Path, *args: str, missing: str = "", env: dict[str, str] | None = None
) -> tuple[int, dict[str, str]]:
    """Run `--other`; return its exit status and the summary line of each check."""
    tools = root.parent / "bin"
    tools.mkdir(exist_ok=True)
    for name, text in STAND_INS.items():
        if name != missing:
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
    for name in ("git", "grep"):
        found = shutil.which(name)
        assert found is not None
        (tools / name).symlink_to(found)
    done = subprocess.run(
        [sys.executable, str(root / "scripts" / SCRIPT.name), "--other", *args],
        env=os.environ | {"PATH": str(tools)} | (env or {}),
        capture_output=True,
        text=True,
    )
    lines = {line.split()[0]: line for line in done.stdout.splitlines() if line}
    return done.returncode, lines


def test_other_languages_pass_when_every_check_passes(other_repo):
    code, lines = _run_other(other_repo)

    assert code == 0
    assert {name for name, line in lines.items() if " ok " in line} == {
        PLUGIN,
        "shellcheck",
        "bats-negations",
        "bats",
    }


@pytest.mark.parametrize(
    ("faulty", "fault", "check"),
    [
        (f"plugins/{PLUGIN}/tests/two.test.tsx", "FAULT", PLUGIN),
        ("bin/with-suffix.sh", "FAULT", "shellcheck"),
        ("bin/with-shebang", "FAULT", "shellcheck"),
        ("tests/example.bats", "NEGATED", "bats-negations"),
        ("tests/example.bats", "FAULT", "bats"),
    ],
)
def test_a_fault_in_another_language_fails_its_own_check(
    other_repo, faulty, fault, check
):
    with (other_repo / faulty).open("a") as file:
        file.write(f"{fault}\n")

    code, lines = _run_other(other_repo)

    assert code == 1
    assert {name for name, line in lines.items() if "FAIL" in line} == {check}
    assert "1 finding" in lines[check]


@pytest.mark.parametrize("name", ["bin/python-script", "docs/evidence.sh.txt"])
def test_shellcheck_is_given_only_shell_scripts(other_repo, name):
    with (other_repo / name).open("a") as file:
        file.write("FAULT\n")

    assert _run_other(other_repo)[0] == 0


@pytest.mark.parametrize(
    ("missing", "check"),
    [("claude", PLUGIN), ("shellcheck", "shellcheck"), ("bats", "bats")],
)
def test_a_missing_tool_is_a_failure(other_repo, missing, check):
    code, lines = _run_other(other_repo, missing=missing)

    assert code == 1
    assert "FAIL (not found)" in lines[check]


def test_other_languages_take_no_file_arguments(other_repo):
    assert _run_other(other_repo, "bin/with-suffix.sh")[0] == 2


# `--other --staged`, which the commit hook runs: only what the staged files need.
def _stage(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as file:
        file.write(text)
    _scratch_git(root, "add", name)


def _command_of(root: Path, check: str) -> str:
    """Return the command the report records for a check."""
    report = (root / ".git" / lint_report.OTHER_REPORT).read_text()
    return report.split(f"== {check} ")[1].splitlines()[1]


@pytest.mark.parametrize(
    ("staged", "needed"),
    [
        (f"plugins/{PLUGIN}/hooks/register.ts", {PLUGIN: f"plugins/{PLUGIN}"}),
        (f"plugins/{PLUGIN}/tests/two.test.tsx", {PLUGIN: f"plugins/{PLUGIN}"}),
        ("bin/with-suffix.sh", {"shellcheck": "bin/with-suffix.sh"}),
        (
            "bin/with-shebang",
            {"shellcheck": "bin/with-shebang", "bats": "tests/by-path.bats"},
        ),
        (
            "lib/shell/tool.sh",
            {"shellcheck": "lib/shell/tool.sh", "bats": "tests/by-folder.bats"},
        ),
        ("completions/tool.fish", {"bats": "tests/completion.bats"}),
        (
            "tests/example.bats",
            {"bats-negations": "tests/example.bats", "bats": "tests/example.bats"},
        ),
    ],
)
def test_a_staged_file_runs_only_the_checks_it_needs(other_repo, staged, needed):
    _stage(other_repo, staged, "more\n")

    code, lines = _run_other(other_repo, "--staged")

    assert code == 0
    assert {name for name, line in lines.items() if " ok " in line} == set(needed)
    for check, target in needed.items():
        files = [word for word in _command_of(other_repo, check).split() if "/" in word]
        assert files == [target]


@pytest.mark.parametrize(
    ("staged", "fault", "check"),
    [
        (f"plugins/{PLUGIN}/tests/one.test.ts", "FAULT", PLUGIN),
        ("bin/with-suffix.sh", "FAULT", "shellcheck"),
        ("tests/example.bats", "NEGATED", "bats-negations"),
        ("tests/example.bats", "FAULT", "bats"),
    ],
)
def test_a_staged_fault_in_another_language_blocks(other_repo, staged, fault, check):
    _stage(other_repo, staged, f"{fault}\n")

    code, lines = _run_other(other_repo, "--staged")

    assert code == 1
    assert {name for name, line in lines.items() if "FAIL" in line} == {check}


def test_a_fault_in_a_file_that_is_not_staged_does_not_block(other_repo):
    with (other_repo / "bin/with-shebang").open("a") as file:
        file.write("FAULT\n")
    _stage(other_repo, "bin/with-suffix.sh", "more\n")

    assert _run_other(other_repo, "--staged")[0] == 0


@pytest.mark.parametrize(
    ("deleted", "check"),
    [
        (f"plugins/{PLUGIN}/hooks/register.ts", PLUGIN),
        ("bin/with-shebang", "bats"),
        ("lib/shell/tool.sh", "bats"),
    ],
)
def test_deleting_a_file_runs_the_tests_that_cover_it(other_repo, deleted, check):
    _scratch_git(other_repo, "rm", "-q", deleted)

    code, lines = _run_other(other_repo, "--staged")

    assert code == 0
    assert {name for name, line in lines.items() if " ok " in line} == {check}


@pytest.mark.parametrize("name", ["bin/python-script", "bin/new.py", "README.md"])
def test_other_commits_run_none_of_these_checks(other_repo, name):
    _stage(other_repo, name, "FAULT\n")

    code, lines = _run_other(other_repo, "--staged")

    assert code == 0
    assert set(lines) == {"skipped:"}


def test_checks_never_inherit_the_committing_repository(other_repo):
    """Suites build scratch repositories; git's variables would redirect them."""
    _stage(other_repo, "tests/example.bats", "more\n")
    git_dir = str(other_repo / ".git")
    leaky = BATS.replace("echo 1..1\n", '[ -z "$GIT_DIR$GIT_INDEX_FILE" ] || exit 9\n')
    assert leaky != BATS
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(STAND_INS, "bats", leaky)
        code, _ = _run_other(
            other_repo,
            "--staged",
            env={"GIT_DIR": git_dir, "GIT_INDEX_FILE": f"{git_dir}/index"},
        )

    assert code == 0


def _bats_suites() -> list[str]:
    names = _scratch_git(REPO_ROOT, "ls-files", "*.bats").splitlines()
    assert names
    return names


@pytest.mark.parametrize("suite", _bats_suites())
def test_every_bats_suite_names_a_file_or_folder_it_covers(suite):
    """The commit hook finds a script's suites by the paths they name."""
    text = (REPO_ROOT / suite).read_text(encoding="utf-8")
    tracked = _scratch_git(REPO_ROOT, "ls-files").splitlines()

    assert any(lint_report.names_path(text, name) for name in tracked)
