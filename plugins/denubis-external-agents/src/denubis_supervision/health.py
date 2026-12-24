"""Check the installation, pane inventory and owned processes."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import denubis_supervision
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.sessions import (
    PaneChanges,
    Sessions,
    pane_changes,
)

if TYPE_CHECKING:
    from denubis_supervision.events import Events
    from denubis_supervision.process_owner import ProcessOwner
    from denubis_supervision.store import SupervisionStore
    from denubis_supervision.tmux import TmuxController


def _login_shell_error(shell: str) -> str | None:
    if not shell:
        return "SHELL is unset"
    try:
        result = subprocess.run(
            [shell, "-l", "-c", "true"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    if result.returncode or result.stderr:
        return f"exit {result.returncode}, stderr={result.stderr!r}"
    return None


@dataclass(kw_only=True, eq=False)
class Health:
    store: SupervisionStore
    sessions: Sessions
    events: Events
    process_owner: ProcessOwner
    tmux: TmuxController

    def check_environment(self) -> dict[str, Any]:
        path = os.environ.get("PATH", "")
        tools = {
            name: shutil.which(name, path=path)
            for name in ("tmux", "codex", "claude", "agy", "uv")
        }
        failures = [
            f"{name} not found on PATH"
            for name, target in tools.items()
            if target is None
        ]
        shell = os.environ.get("SHELL", "")
        error = _login_shell_error(shell)
        if error:
            failures.append(f"login shell: {error}")
        role = None
        try:
            role = self.store.effective_role()
        except Exception as exc:
            failures.append(f"SELECT current_user: {exc}")
        return {
            "PATH": path,
            "executable": sys.executable,
            "role": role,
            "tools": tools,
            "shell": shell,
            "login_shell_ok": error is None,
            "failures": failures,
        }

    def _process_presence_active(self, presence_id: str) -> bool:
        # A bound reviewer can register during the inventory.
        row = self.store.get_presence(presence_id)
        return row is not None and row["ended_at"] is None

    def sweep_processes(self) -> list[str]:
        return self.process_owner.sweep(self._process_presence_active)

    def doctor(self, *, repair: bool = False) -> dict[str, Any]:
        if not isinstance(repair, bool):
            raise ProtocolError(ErrorCode.INVALID_REQUEST, "repair must be a boolean")
        environment = self.check_environment()
        changes = PaneChanges()
        with pane_changes.set(changes):
            servers = self.sessions.scan_presences(
                self.tmux, repair=repair, skip_unavailable=True
            )
        errors = self.sweep_processes() if repair else []
        processes = self.process_owner.diagnostics(self._process_presence_active)
        in_progress = processes.pop("in_progress")
        healthy = all(
            row.get("status") == "live" for rows in servers.values() for row in rows
        )
        failures = self.events.delivery.failures()
        return {
            "wake_failures": failures,
            "ok": healthy
            and not (
                failures or errors or environment["failures"] or any(processes.values())
            ),
            "daemon_epoch": self.sessions.daemon_epoch,
            "version": denubis_supervision.__version__,
            "database_versions": self.store.database_versions(),
            "package_path": str(Path(__file__).resolve().parent),
            "environment": environment,
            "servers": servers,
            "cleanup_errors": errors,
            "ended_presences": list(changes.ended),
            "retired_edges": list(changes.retired),
            "in_progress": in_progress,
            **processes,
        }
