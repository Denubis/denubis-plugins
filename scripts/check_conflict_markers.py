"""Refuse a commit whose added lines hold a leftover merge-conflict marker.

``git diff --check`` finds all four forms (``<<<<<<<``, ``|||||||``, ``=======`` and
``>>>>>>>``) at the start of a staged line of text, whether or not a merge is in
progress.

A document may quote them in a closed Markdown code fence. Another file that quotes
them sets a longer ``conflict-marker-size`` in ``.gitattributes``: Git then writes its
own markers there at that length, and this check looks for those. A Markdown heading
underlined by exactly seven ``=`` looks the same as a marker and is refused: write it
with ``#``, or make the line longer.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# This check is not for whitespace, which `git diff --check` also reports.
_NO_WHITESPACE = "core.whitespace=-trailing-space,-space-before-tab"
_LEFTOVER = re.compile(r"^(?P<path>.+):(?P<line>\d+): leftover conflict marker$")
_FENCE = re.compile(r"^\s*(?P<fence>`{3,}|~{3,})(?P<info>[^`]*)$")


def _git(*args: str) -> str:
    # --check exits 2 when it finds something, so its exit status is not an error.
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=False)
    if done.returncode not in {0, 2}:
        sys.exit(done.stderr.decode(errors="replace"))
    return done.stdout.decode(errors="replace")


def fenced_lines(text: str) -> set[int]:
    """Return the numbers of the lines inside closed Markdown code fences."""
    fenced: set[int] = set()
    opening, start = "", 0
    for number, line in enumerate(text.split("\n"), start=1):
        match = _FENCE.match(line)
        if match is None:
            continue
        if not opening:
            opening, start = match["fence"], number
        elif match["fence"].startswith(opening) and not match["info"].strip():
            fenced.update(range(start + 1, number))
            opening = ""
    return fenced


def main() -> int:
    report = _git(
        *("-c", _NO_WHITESPACE, "diff", "--cached", "--check"),
        *("--no-color", "--no-ext-diff"),
    )
    found: dict[str, list[int]] = {}
    for match in map(_LEFTOVER.match, report.splitlines()):
        if match:
            found.setdefault(match["path"], []).append(int(match["line"]))
    leftover = []
    for path, numbers in found.items():
        quoted = fenced_lines(_git("show", f":{path}")) if path.endswith(".md") else ()
        leftover += [f"{path}:{number}" for number in numbers if number not in quoted]
    for place in leftover:
        print(f"{place}: leftover conflict marker")
    if leftover:
        print(
            "If a file quotes them, see the top of scripts/check_conflict_markers.py."
        )
    return 1 if leftover else 0


if __name__ == "__main__":
    sys.exit(main())
