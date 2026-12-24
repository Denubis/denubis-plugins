"""Explicit tmux membership for tests that exercise supervision without tmux."""

from __future__ import annotations

import contextlib
import os
import shlex
import signal
import subprocess
import threading
from typing import TYPE_CHECKING

from denubis_supervision.tmux import PaneMembership, TmuxController, TmuxPaneGone

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


class FakeTmux(TmuxController):
    def __init__(self, server_pid: int, panes: Mapping[str, tuple[str, int]]) -> None:
        super().__init__(self._answer)
        self.server_pid = server_pid
        self.panes = dict(panes)
        # What a person sees of a pane: `<session>:<index>`, and its title.
        self.seen: dict[str, tuple[str, str]] = {}

    def _answer(self, cmd: tuple[str, ...]) -> str:
        if "list-panes" not in cmd:
            return ""
        return "".join(
            f"{self.server_pid}\t{pane}\t{window}\t{title}\n"
            for pane, (window, title) in self.seen.items()
        )

    def query_pane(self, pane_id: str) -> PaneMembership:
        try:
            window, pid = self.panes[pane_id]
        except KeyError as exc:
            raise TmuxPaneGone(f"can't find pane: {pane_id}") from exc
        return PaneMembership(self.server_pid, "$1", window, pane_id, pid)

    def pane_exited(self, pane_id: str) -> bool:
        return pane_id not in self.panes

    def kill_pane(self, pane_id: str) -> None:
        self.query_pane(pane_id)
        del self.panes[pane_id]


class ReviewPane(TmuxController):
    """Run the generated tmux pane command in a disposable local session."""

    def __init__(self, output: Path) -> None:
        super().__init__(self._run_pane_command)
        self.output = output
        self.process: subprocess.Popen[bytes] | None = None
        self.reaper: threading.Thread | None = None

    def _run_pane_command(self, argv: tuple[str, ...]) -> str:
        if argv[1] == "split-window":
            cwd = argv.index("-c") + 1
            command = argv[cwd + 1 :]
            if len(command) == 1:
                command = ("bash", "-c", command[0])
            with self.output.open("wb") as output:
                self.process = subprocess.Popen(
                    command,
                    cwd=argv[cwd],
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            self.reaper = threading.Thread(target=self.process.wait)
            self.reaper.start()
            return "%2"
        return self._pane_status(argv)

    def _pane_status(self, argv: tuple[str, ...]) -> str:
        pane = argv[argv.index("-t") + 1]
        if pane == "%1":
            return f"123\t$0\t@1\t{pane}\t201\n"
        assert self.process is not None and pane == "%2"
        if self.process.returncode is not None:
            return "123\t\t\t\t\n"
        if argv[1] == "kill-pane":
            self.close(signum=signal.SIGHUP)
            return ""
        return f"123\t$0\t@1\t{pane}\t{self.process.pid}\n"

    def close(self, *, signum: int = signal.SIGKILL) -> None:
        if self.process is not None and self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.process.pid, signum)
        if self.reaper is not None:
            self.reaper.join(timeout=2)
            assert not self.reaper.is_alive()


def fake_tmux_path(directory: Path, pane: PaneMembership) -> str:
    """Prepend a tmux executable for a hook test using an independent process."""
    reply = (
        f"{pane.server_pid}\t{pane.session_id}\t{pane.window_id}\t"
        f"{pane.pane_id}\t{pane.pane_pid}"
    )
    command = directory / "tmux"
    fake_tmux_script(command, f"printf '%s\\n' {shlex.quote(reply)}")
    return f"{directory}{os.pathsep}{os.environ['PATH']}"


def fake_tmux_script(path: Path, body: str) -> None:
    """Install a fake tmux command with the supplied shell response."""
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o700)
