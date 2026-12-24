"""Run the lint, format, type, complexity and dead-code checks and summarise them.

Each tool's full output goes to one report file inside the Git directory; the
terminal gets one line per tool and the report path. Findings in the files being
committed (``--staged``, or files named on the command line, relative to the
repository root) are printed and make the exit status 1. Other findings are
counted and warn only, unless ``LINT_STRICT=1`` makes any tool failure exit 1.
A tool that exits as it does for findings, with no finding that this script can
read, always makes the exit status 1: its output format has changed.

``--other`` runs the checks for the other languages instead: the TypeScript plugins'
own tests, shellcheck and bats. In bats files shellcheck looks only for assertions
that can never fail. Any failure exits 1, and so does a missing tool. With
``--staged`` it runs only the checks that the staged files need.

Run through ``scripts/lint.sh``, which is the documented entry point.
"""

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

# ruff (concise), ty (concise) and vulture: "path:line[:column]: message".
_LOCATED = re.compile(r"^(?P<path>[^\s:][^:]*):\d+:")
# complexipy --plain: "path:line function complexity".
_COMPLEXIPY = re.compile(r"^(?P<path>\S+\.py):\d+ \S+ \d+$")
# Failed tests, which these runners name without a path on the same line. bats
# prints TAP when its output is captured.
_PLUGIN_TEST = re.compile(r"^\(fail\) ")
_BATS = re.compile(r"^not ok ")
_SHELL_SHEBANG = re.compile(rb"^#!.*\b(?:ba|da|k)?sh\b")
# Inside the Git directory: outside the working tree, and per worktree.
REPORT = "lint-report.txt"
OTHER_REPORT = "lint-report-other.txt"
# What shellcheck reports, as an error, for a negated command or test whose failure
# bats ignores: that assertion can never fail.
_BATS_NEGATIONS = ("--severity=error", "--include=SC2314,SC2315")
# What a shell returns for a command it cannot find.
NOT_FOUND = 127


@dataclass(frozen=True)
class Tool:
    name: str
    command: tuple[str, ...]
    finding: re.Pattern[str]
    # The exit status that means the tool ran and found something.
    found_exit: int = 1


@dataclass(frozen=True)
class ToolRun:
    tool: Tool
    exit_code: int
    output: str


@dataclass(frozen=True)
class Summary:
    lines: list[str]
    exit_code: int


# The Python checks. Each runs through the uv-locked dev group, so its version
# matches uv.lock. ty resolves the workspace members and their dependencies only
# when they are installed; --all-packages installs them.
TOOLS = (
    Tool(
        "ruff check",
        ("uv", "run", "--frozen", "ruff", "check", "--output-format", "concise", "."),
        _LOCATED,
    ),
    Tool(
        "ruff format",
        (
            *("uv", "run", "--frozen", "ruff", "format", "--check"),
            *("--output-format", "concise", "."),
        ),
        _LOCATED,
    ),
    Tool(
        "ty",
        (
            *("uv", "run", "--frozen", "--all-packages", "ty", "check"),
            *("--output-format", "concise"),
        ),
        _LOCATED,
    ),
    Tool(
        "complexipy",
        ("uv", "run", "--frozen", "complexipy", "--failed", "--plain", "."),
        _COMPLEXIPY,
    ),
    Tool("vulture", ("uv", "run", "--frozen", "vulture"), _LOCATED, found_exit=3),
)


def _is_shell_script(path: Path) -> bool:
    if path.suffix == ".sh":
        return True
    if path.suffix or not path.is_file():
        return False
    with path.open("rb") as script:
        return _SHELL_SHEBANG.match(script.readline()) is not None


def names_path(text: str, name: str) -> bool:
    """Report whether text names a repository file, or a folder that holds it.

    A top-level folder does not count, because its name is also an ordinary word. Nor
    does a path that is only the start of a longer one.
    """
    folders = [str(folder) for folder in Path(name).parents if len(folder.parts) > 1]
    paths = "|".join(re.escape(path) for path in (name, *folders))
    return re.search(rf"(?<![\w.-])(?:{paths})(?![\w-]|[./]+\w)", text) is not None


def _plugin_folder(name: str) -> str:
    return "/".join(name.split("/")[:2])


@dataclass(frozen=True)
class OtherFiles:
    """The files that the checks for the other languages take."""

    plugins: frozenset[str]
    scripts: tuple[str, ...]
    suites: tuple[str, ...]
    # The suites to run. A changed script adds suites that shellcheck need not read.
    run_suites: tuple[str, ...]


def _other_files(root: Path) -> OtherFiles:
    tracked = [name for name in _git(root, "ls-files", "-z").split("\0") if name]
    suites = tuple(name for name in tracked if name.endswith(".bats"))
    return OtherFiles(
        plugins=frozenset(
            _plugin_folder(name)
            for name in tracked
            if name.startswith("plugins/") and name.endswith((".test.ts", ".test.tsx"))
        ),
        scripts=tuple(name for name in tracked if _is_shell_script(root / name)),
        suites=suites,
        run_suites=suites,
    )


def _needed_by(staged: set[str], files: OtherFiles, root: Path) -> OtherFiles:
    """Narrow the checks to those the staged files, deleted ones included, need.

    A TypeScript file needs its plugin's tests. A shell script needs shellcheck and
    every bats suite that names it or its folder; the suite's own text is the only
    record of what it covers. A suite needs itself.
    """

    def is_shell(name: str) -> bool:
        # shellcheck does not read fish. A deleted script has no first line to show
        # its language, so any deleted file without a suffix counts.
        path = root / name
        deleted = not path.suffix and not path.exists()
        return deleted or path.suffix == ".fish" or _is_shell_script(path)

    shell = [name for name in staged if is_shell(name)]

    def must_run(suite: str) -> bool:
        text = (root / suite).read_text(encoding="utf-8")
        return suite in staged or any(names_path(text, name) for name in shell)

    return OtherFiles(
        plugins=files.plugins
        & {_plugin_folder(name) for name in staged if name.endswith((".ts", ".tsx"))},
        scripts=tuple(name for name in files.scripts if name in staged),
        suites=tuple(suite for suite in files.suites if suite in staged),
        run_suites=tuple(suite for suite in files.suites if must_run(suite)),
    )


def _other_tools(files: OtherFiles) -> list[Tool]:
    """Return the checks that have files to read."""
    checks = (
        ("shellcheck", ("shellcheck", "--format=gcc"), files.scripts, _LOCATED),
        (
            "bats-negations",
            ("shellcheck", "--format=gcc", *_BATS_NEGATIONS),
            files.suites,
            _LOCATED,
        ),
        ("bats", ("bats",), files.run_suites, _BATS),
    )
    return [
        *(
            Tool(
                plugin.removeprefix("plugins/"),
                ("claude", "plugin", "test", plugin),
                _PLUGIN_TEST,
            )
            for plugin in sorted(files.plugins)
        ),
        *(
            Tool(name, (*command, *paths), finding)
            for name, command, paths, finding in checks
            if paths
        ),
    ]


def _findings(run: ToolRun) -> list[tuple[str, str]]:
    """Return (path, line) for each finding line; the path is empty if not given."""
    found = []
    for line in run.output.splitlines():
        match = run.tool.finding.match(line)
        if match:
            found.append((match.groupdict().get("path", ""), line))
    return found


def _is_unreadable(run: ToolRun) -> bool:
    """Report whether the tool found something but no finding could be read."""
    return run.exit_code == run.tool.found_exit and not _findings(run)


def _plural(count: int) -> str:
    return f"{count} finding" if count == 1 else f"{count} findings"


def _status(run: ToolRun) -> str:
    if run.exit_code == 0:
        return "ok"
    if run.exit_code == NOT_FOUND:
        return "FAIL (not found)"
    return f"FAIL (exit {run.exit_code})"


def _tool_lines(
    run: ToolRun, committing: frozenset[str], width: int
) -> tuple[list[str], int]:
    """Return the tool's summary line and its findings in committed files."""
    found = _findings(run)
    mine = [line for path, line in found if path in committing]
    detail = f", {len(mine)} in files being committed" if mine else ""
    header = (
        f"{run.tool.name:<{width}} {_status(run):<16} {_plural(len(found))}{detail}"
    )
    return [header, *(f"  {line}" for line in mine)], len(mine)


def summarise(
    runs: Sequence[ToolRun], committing: frozenset[str], *, strict: bool, report: Path
) -> Summary:
    """Build the terminal summary and exit status from completed tool runs."""
    lines = []
    blocking = 0
    width = max(len(run.tool.name) for run in runs)
    for run in runs:
        tool_lines, mine = _tool_lines(run, committing, width)
        lines.extend(tool_lines)
        blocking += mine
    failed = [run.tool.name for run in runs if run.exit_code != 0]
    lines.append(f"full report: {report}")
    unreadable = [run.tool.name for run in runs if _is_unreadable(run)]
    if unreadable:
        lines.append(
            f"unreadable: {', '.join(unreadable)} found something, but no finding"
            " in the output could be read"
        )
    if blocking:
        lines.append(f"blocked: {_plural(blocking)} in files being committed")
    if blocking or unreadable:
        return Summary(lines, 1)
    if failed and strict:
        lines.append(f"failed: {', '.join(failed)}")
        return Summary(lines, 1)
    if failed:
        lines.append("warn-only (LINT_STRICT=1 to fail)")
    return Summary(lines, 0)


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=True
    ).stdout


def _staged_files(root: Path, *, deleted: bool = False) -> set[str]:
    """Return the staged paths, with deleted and renamed-away ones if asked."""
    choice = "--no-renames" if deleted else "--diff-filter=ACMR"
    names = _git(root, "diff", "--cached", "--name-only", choice, "-z")
    return {name for name in names.split("\0") if name}


def _tool_environment(root: Path) -> dict[str, str]:
    """Return the environment without the variables that name a Git repository.

    A commit hook runs with them set, and the scratch repositories that bats suites
    build would then write to the repository being committed to.
    """
    bound = _git(root, "rev-parse", "--local-env-vars").split()
    return {name: value for name, value in os.environ.items() if name not in bound}


def _run(tool: Tool, root: Path, env: dict[str, str]) -> ToolRun:
    try:
        done = subprocess.run(
            tool.command,
            cwd=root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
    except FileNotFoundError as error:
        return ToolRun(tool, NOT_FOUND, f"{error}\n")
    return ToolRun(tool, done.returncode, done.stdout)


def _write_report(report: Path, runs: Sequence[ToolRun]) -> None:
    sections = [
        f"== {run.tool.name} (exit {run.exit_code})\n$ {' '.join(run.tool.command)}\n"
        f"{run.output}"
        for run in runs
    ]
    report.write_text("\n".join(sections), encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--staged",
        action="store_true",
        help="treat the staged files as committed; with --other, check only those",
    )
    parser.add_argument(
        "--other",
        action="store_true",
        help="run the TypeScript, shell and bats checks instead",
    )
    parser.add_argument(
        "files", nargs="*", help="files to treat as committed (repository-relative)"
    )
    args = parser.parse_args(argv)
    if args.other and args.files:
        parser.error("--other takes no files; add --staged to check the staged ones")
    root = Path(__file__).resolve().parent.parent
    committing = set(args.files)
    if args.staged:
        committing |= _staged_files(root, deleted=args.other)
    tools: Sequence[Tool] = TOOLS
    if args.other:
        files = _other_files(root)
        tools = _other_tools(
            _needed_by(committing, files, root) if args.staged else files
        )
    if not tools:
        print("skipped: the staged files need no TypeScript, shell or bats check")
        return 0
    env = _tool_environment(root)
    runs = [_run(tool, root, env) for tool in tools]
    name = OTHER_REPORT if args.other else REPORT
    git_path = _git(root, "rev-parse", "--path-format=absolute", "--git-path", name)
    report = Path(git_path.strip())
    _write_report(report, runs)
    summary = summarise(
        runs,
        frozenset(committing),
        strict=args.other or os.environ.get("LINT_STRICT", "0") == "1",
        report=report,
    )
    print("\n".join(summary.lines))
    return summary.exit_code


if __name__ == "__main__":
    sys.exit(main())
