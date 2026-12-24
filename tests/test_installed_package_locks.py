"""The packages that plugins run have a current lock of their own.

An installed plugin sits outside this workspace, so uv reads the lock beside the
package there and never the one at the repository root. No command run in the
workspace updates that lock.
"""

import os
import shutil
import subprocess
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
