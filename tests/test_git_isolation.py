"""Tests never inherit the repository or session of what launched pytest."""

import os
import runpy
import subprocess
from pathlib import Path

import pytest


def test_scratch_repository_commands_stay_in_the_scratch_repository(
    tmp_path: Path,
) -> None:
    leaked = sorted(
        name
        for name in subprocess.run(
            ["git", "rev-parse", "--local-env-vars"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        if name in os.environ
    )
    assert leaked == []

    scratch = tmp_path / "scratch"
    subprocess.run(["git", "init", "-q", str(scratch)], check=True)
    top = subprocess.run(
        ["git", "-C", str(scratch), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert Path(top).resolve() == scratch.resolve()


@pytest.mark.parametrize(
    "name",
    ["TMUX", "TMUX_PANE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ATTENDED"],
)
def test_the_launching_session_does_not_reach_a_test(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    assert name not in os.environ
    monkeypatch.setenv(name, "inherited")
    configuration = runpy.run_path(str(Path(__file__).parents[1] / "conftest.py"))
    configuration["pytest_configure"]()
    assert name not in os.environ
