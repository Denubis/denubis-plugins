"""Check that every citation in docs/ resolves in this repository."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CITATION = re.compile(r"\[((?:data|exports)/[^\]]+|commit:[0-9a-f]{7,40})\]")


def git_accepts(*arguments: str) -> bool:
    command = ["git", *arguments]
    done = subprocess.run(command, cwd=ROOT, capture_output=True, check=False)
    return done.returncode == 0


def resolves(citation: str) -> bool:
    if citation.startswith("commit:"):
        commit = citation.removeprefix("commit:")
        return git_accepts("cat-file", "-e", f"{commit}^{{commit}}")
    kept = not git_accepts("check-ignore", "-q", citation)
    return kept and (ROOT / citation).is_file()


def main() -> int:
    failures = 0
    for document in sorted((ROOT / "docs").glob("*.md")):
        for number, line in enumerate(document.read_text().splitlines(), start=1):
            for citation in CITATION.findall(line):
                if not resolves(citation):
                    failures += 1
                    name = document.relative_to(ROOT)
                    print(f"{name}:{number}: {citation} does not resolve")
                    print("  cite a file in this repository, or commit:<hash>")
    print(f"{failures} unresolved citation(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
