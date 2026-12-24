"""Keep every supervision module within the line limit."""

from pathlib import Path

import denubis_supervision

PACKAGE = Path(denubis_supervision.__file__).parent
LIMIT = 1000


def test_module_sizes():
    for path in PACKAGE.rglob("*.py"):
        name = path.relative_to(PACKAGE).as_posix()
        lines = len(path.read_text().splitlines())
        assert lines <= LIMIT, f"{name} has {lines} lines, limit {LIMIT}"
