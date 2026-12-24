"""Ratchet down the four exceptions as the package is split."""

from pathlib import Path

import denubis_supervision

PACKAGE = Path(denubis_supervision.__file__).parent
LIMIT = 1000
CEILINGS = {
    "service.py": 3207,
    "adapters/codex.py": 3729,
    "adapters/agy.py": 1058,
    "review_pass.py": 1048,
}


def test_module_sizes():
    oversized = {}
    for path in PACKAGE.rglob("*.py"):
        name = path.relative_to(PACKAGE).as_posix()
        lines = len(path.read_text().splitlines())
        ceiling = CEILINGS.get(name, LIMIT)
        assert lines <= ceiling, f"{name} has {lines} lines, limit {ceiling}"
        if lines > LIMIT:
            oversized[name] = lines
    assert oversized.keys() == CEILINGS.keys(), (
        f"Remove stale ceilings for {CEILINGS.keys() - oversized.keys()}"
    )
