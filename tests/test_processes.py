"""One process as `/proc` shows it."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from denubis_supervision.processes import read_process

pytestmark = pytest.mark.skipif(
    not Path("/proc/self/stat").is_file(), reason="this platform has no /proc"
)


def test_a_running_process(tmp_path: Path) -> None:
    """The name stands in brackets, and may itself hold brackets and spaces."""
    named = tmp_path / "a) S 1 (b"
    named.symlink_to("/bin/sh")
    arguments = (str(named), "-c", "echo ready; read -r line; exit", "two words", "")
    with subprocess.Popen(
        arguments,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        start_new_session=True,
    ) as child:
        assert child.stdout is not None
        # The system gives a program its name some time after it starts.
        assert child.stdout.readline() == b"ready\n"
        try:
            process = read_process(child.pid, with_command=True)
            again = read_process(child.pid)
        finally:
            child.kill()
    assert process is not None and again is not None
    assert process.name == "a) S 1 (b"
    assert process.command == arguments
    assert process.parent == os.getpid()
    assert (process.group, process.session) == (child.pid, child.pid)
    assert not process.exited
    assert not process.has_terminal
    assert process.start_time > 0
    assert (again.start_time, again.command) == (process.start_time, ())


def test_an_exited_process_is_reported_until_it_is_collected() -> None:
    child = subprocess.Popen(["true"], start_new_session=True)
    os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)
    process = read_process(child.pid, with_command=True)
    assert process is not None
    assert process.exited
    assert process.group == child.pid
    child.wait()
    assert read_process(child.pid) is None


def test_a_process_that_cannot_be_read_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(path: Path, **_kwargs: object) -> str:
        raise PermissionError(path)

    monkeypatch.setattr(Path, "read_text", refuse)
    with pytest.raises(PermissionError):
        read_process(os.getpid())
