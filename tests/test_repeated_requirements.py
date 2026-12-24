"""A version bound that is written in several places is the same in all of them.

A script with a PEP 723 header names its own dependencies, and uv installs those
without reading `pyproject.toml` or `uv.lock`. The suite runs the script with the
project's versions, so a bound that differs there is one that nothing tests.
"""

import re
import subprocess
import tomllib
from collections import defaultdict
from itertools import chain
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADER = re.compile(r"(?ms)^# /// script$\n(.*?)^# ///$")
REQUIREMENT = re.compile(r"([\w.-]+)\s*(?:\[.*?\])?\s*([<>=!~].*)")


def _script_requirements(source: str) -> list[str]:
    header = HEADER.search(source)
    if header is None:
        return []
    lines = [line.removeprefix("#")[1:] for line in header[1].splitlines()]
    return tomllib.loads("\n".join(lines)).get("dependencies", [])


def _project_requirements(source: str) -> list[str]:
    metadata = tomllib.loads(source)
    project = metadata["project"]
    return [
        *project.get("dependencies", []),
        *chain.from_iterable(project.get("optional-dependencies", {}).values()),
        *chain.from_iterable(metadata.get("dependency-groups", {}).values()),
    ]


def _bounds(root: Path, files: list[str]) -> dict[str, dict[str, list[str]]]:
    """For each package, the bounds that are written and the files that write them."""
    found: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for name in files:
        read = _script_requirements if name.endswith(".py") else _project_requirements
        for text in read((root / name).read_text(encoding="utf-8")):
            if requirement := REQUIREMENT.fullmatch(text):
                package = re.sub(r"[-_.]+", "-", requirement[1]).lower()
                found[package][requirement[2]].append(name)
    return found


def _conflicts(bounds: dict[str, dict[str, list[str]]]) -> dict[str, dict]:
    return {name: dict(seen) for name, seen in bounds.items() if len(seen) > 1}


def test_every_place_that_bounds_a_package_agrees() -> None:
    listed = subprocess.run(
        ["git", "ls-files", "*.py", "pyproject.toml", "*/pyproject.toml"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    bounds = _bounds(ROOT, [name for name in listed if (ROOT / name).is_file()])

    assert _conflicts(bounds) == {}
    # The hooks repeat this one, so a search that misses them does not pass.
    assert sum(len(files) for files in bounds["websockets"].values()) > 1


def test_a_script_that_was_left_behind_is_named(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["Some_Lib[fast]==2.0", "other>=1"]\n'
    )
    (tmp_path / "old.py").write_text(
        '# /// script\n# dependencies = [\n#   "some-lib==1.0",\n#   "other",\n'
        "# ]\n#\n# [tool.uv]\n# ///\n"
    )

    conflicts = _conflicts(_bounds(tmp_path, ["pyproject.toml", "old.py"]))

    assert conflicts == {"some-lib": {"==2.0": ["pyproject.toml"], "==1.0": ["old.py"]}}
