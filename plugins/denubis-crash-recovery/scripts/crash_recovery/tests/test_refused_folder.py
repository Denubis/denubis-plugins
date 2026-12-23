"""The refusal of a network folder names the setting that the folder came from.

Each case runs the real command line with a stand-in ``findmnt`` first on ``PATH``,
which reports every path under ``remote/`` as NFS and any other path as ext4.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from fixtures.jsonl_builder import make_db_with_sessions

if TYPE_CHECKING:
    from pathlib import Path

FINDMNT = """#!/bin/sh
case "$*" in
*/remote/*) echo nfs4 ;;
*) echo ext4 ;;
esac
"""


@pytest.mark.parametrize("route", ["option", "variable"])
@pytest.mark.parametrize(
    ("command", "option", "variable"),
    [
        ("scan", "--run-dir", "CRASH_RECOVERY_RUN_DIR"),
        ("triage", "--run-dir", "CRASH_RECOVERY_RUN_DIR"),
        ("render", "--output", "CRASH_RECOVERY_RESUME_PATH"),
        ("regenerate", "--output", "CRASH_RECOVERY_RESUME_PATH"),
    ],
)
def test_refusal_names_the_setting_that_the_folder_came_from(
    tmp_path: Path, command: str, option: str, variable: str, route: str
) -> None:
    """The option wins over the variable, so it is the one named when both are set."""
    findmnt = tmp_path / "bin" / "findmnt"
    findmnt.parent.mkdir()
    findmnt.write_text(FINDMNT)
    findmnt.chmod(0o755)
    refused = tmp_path / "remote" / "folder" / "target"
    settings = {
        "CRASH_RECOVERY_DB": str(make_db_with_sessions(tmp_path, [])),
        "CRASH_RECOVERY_RUN_DIR": str(tmp_path / "run"),
        "CRASH_RECOVERY_PROJECTS_ROOT": str(tmp_path / "projects"),
        "CRASH_RECOVERY_RESURRECT_DIR": str(tmp_path / "resurrect"),
        "CRASH_RECOVERY_RESUME_PATH": str(tmp_path / "resume.md"),
    }
    argv = [sys.executable, "-m", "crash_recovery", command]
    if route == "option":
        argv += [option, str(refused)]
    else:
        settings[variable] = str(refused)
    path = f"{findmnt.parent}{os.pathsep}{os.environ['PATH']}"
    result = subprocess.run(
        argv,
        env={**os.environ, **settings, "PATH": path},
        capture_output=True,
        text=True,
        timeout=30,
    )
    named, other = (option, variable) if route == "option" else (variable, option)
    assert result.returncode == 2, (result.stdout, result.stderr)
    assert "'nfs4'" in result.stderr
    assert f"Set {named} to a path" in result.stderr
    assert other not in result.stderr
    assert not refused.exists()
