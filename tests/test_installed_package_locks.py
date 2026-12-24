"""The packages that plugins run have a current lock of their own.

An installed plugin sits outside this workspace, so uv reads the lock beside the
package there and never the one at the repository root. No command run in the
workspace updates that lock. The suite runs a package with the root lock, so both
locks give a dependency of the package the same version.
"""

import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGES = (
    "plugins/denubis-crash-recovery/scripts/crash_recovery",
    "plugins/denubis-plan-and-execute/scripts/workflow_statusline",
)


@pytest.mark.parametrize("package", PACKAGES)
def test_the_lock_matches_the_package_without_user_settings(package, tmp_path):
    installed = tmp_path / "installed"
    installed.mkdir()
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copy(REPO_ROOT / package / name, installed)

    done = subprocess.run(
        ["uv", "lock", "--check", "--offline", "--project", str(installed)],
        env=os.environ | {"XDG_CONFIG_HOME": str(tmp_path)},
        capture_output=True,
        text=True,
    )

    assert done.returncode == 0, done.stderr


def _versions(lock: Path) -> dict[str, str]:
    packages = tomllib.loads(lock.read_text(encoding="utf-8"))["package"]
    return {package["name"]: package["version"] for package in packages}


@pytest.mark.parametrize("package", PACKAGES)
def test_an_installed_package_runs_the_versions_that_the_suite_tests(package):
    metadata = tomllib.loads((REPO_ROOT / package / "pyproject.toml").read_text())
    requirements = [
        *metadata["project"].get("dependencies", []),
        *metadata["dependency-groups"]["dev"],
    ]
    names = [re.split(r"[^\w.-]", requirement)[0] for requirement in requirements]
    installed = _versions(REPO_ROOT / package / "uv.lock")
    tested = _versions(REPO_ROOT / "uv.lock")

    assert names
    assert {name: installed[name] for name in names} == {
        name: tested[name] for name in names
    }
