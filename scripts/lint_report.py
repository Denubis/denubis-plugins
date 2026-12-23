"""Run the lint, format, type, complexity and dead-code checks and summarise them.

Each tool's full output goes to one report file inside the Git directory; the
terminal gets one line per tool and the report path. Findings in the files being
committed (``--staged``, or files named on the command line, relative to the
repository root) are printed and make the exit status 1. Other findings are
counted and warn only, unless ``LINT_STRICT=1`` makes any tool failure exit 1.

``--other`` runs the checks for the other languages instead: the TypeScript plugins'
own tests, shellcheck and bats. In bats files shellcheck looks only for assertions
that can never fail. Any failure exits 1, and so does a missing tool.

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
# complexipy --plain: "path function complexity".
_COMPLEXIPY = re.compile(r"^(?P<path>\S+\.py) \S+ \d+$")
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
    Tool("vulture", ("uv", "run", "--frozen", "vulture"), _LOCATED),
)


def _is_shell_script(path: Path) -> bool:
    if path.suffix == ".sh":
        return True
    if path.suffix or not path.is_file():
        return False
    with path.open("rb") as script:
        return _SHELL_SHEBANG.match(script.readline()) is not None


def _other_tools(root: Path) -> list[Tool]:
    """Return the checks for the tracked TypeScript, shell and bats files."""
    tracked = [name for name in _git(root, "ls-files", "-z").split("\0") if name]
    plugins = {
        "/".join(name.split("/")[:2])
        for name in tracked
        if name.startswith("plugins/") and name.endswith((".test.ts", ".test.tsx"))
    }
    scripts = [name for name in tracked if _is_shell_script(root / name)]
    suites = [name for name in tracked if name.endswith(".bats")]
    return [
        *(
            Tool(
                plugin.removeprefix("plugins/"),
                ("claude", "plugin", "test", plugin),
                _PLUGIN_TEST,
            )
            for plugin in sorted(plugins)
        ),
        Tool("shellcheck", ("shellcheck", "--format=gcc", *scripts), _LOCATED),
        Tool(
            "bats-negations",
            ("shellcheck", "--format=gcc", *_BATS_NEGATIONS, *suites),
            _LOCATED,
        ),
        Tool("bats", ("bats", *suites), _BATS),
    ]


def _findings(run: ToolRun) -> list[tuple[str, str]]:
    """Return (path, line) for each finding line; the path is empty if not given."""
    found = []
    for line in run.output.splitlines():
        match = run.tool.finding.match(line)
        if match:
            found.append((match.groupdict().get("path", ""), line))
    return found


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
    if blocking:
        lines.append(f"blocked: {_plural(blocking)} in files being committed")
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


def _staged_files(root: Path) -> set[str]:
    names = _git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    return {name for name in names.split("\0") if name}


def _run(tool: Tool, root: Path) -> ToolRun:
    try:
        done = subprocess.run(
            tool.command,
            cwd=root,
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
        "--staged", action="store_true", help="treat the staged files as committed"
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
    if args.other and (args.staged or args.files):
        parser.error("--other checks every tracked file; it takes no files")
    root = Path(__file__).resolve().parent.parent
    committing = set(args.files)
    if args.staged:
        committing |= _staged_files(root)
    tools = _other_tools(root) if args.other else TOOLS
    runs = [_run(tool, root) for tool in tools]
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
