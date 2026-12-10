"""Server-only tmux guard for agy dialogs and sign-in detection.

Approval input checks dialog presence for an open PreToolUse call before
sending one keystroke under an atomic tmux and foreground process guard.
The sign-in probe reads the visible screen and returns only a boolean.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from denubis_supervision.tmux import TmuxError

if TYPE_CHECKING:
    from collections.abc import Callable

type TmuxRunner = Callable[[tuple[str, ...]], str]

_SAFE_COMMAND_RE = re.compile(r"^[A-Za-z0-9_.+-]+$")
_DIALOG_YES_RE = re.compile(r"(?m)^\s*[>\u203a*]?\s*1\.\s*Yes\b")
_DIALOG_NO_RE = re.compile(r"(?m)^\s*[>\u203a*]?\s*2\.\s*No\b")
_COMMAND_DIALOG_RE = re.compile(
    r"(?ms)^[ \t]*Run this command\?[ \t]*\n"
    r"[ \t]*[>\u203a*]?[ \t]*1\. Yes, run command\b.*?"
    r"^[ \t]*[>\u203a*]?[ \t]*4\. No, cancel[ \t]*$"
)

_SIGN_IN_RE = re.compile(
    r"(?m)^[ \t]*Welcome to the Antigravity CLI\. You are\s+"
    r"currently not signed in\.\s+"
    r"Select login method:\s+[>\u203a*]?\s*1\. Google OAuth[ \t]*$"
)


class InputGuardError(RuntimeError):
    """Raised when pane identity, dialog state, or tmux guard refuses input."""


@dataclass(frozen=True)
class PaneGuardSnapshot:
    """Six-field tmux + /proc foreground identity snapshot."""

    session_id: str
    window_id: str
    pane_id: str
    pane_pid: int
    pane_current_command: str
    pane_synchronized: str
    foreground_pid: int | None
    foreground_start_ticks: int | None


def _default_tmux_runner(cmd: tuple[str, ...]) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        msg = proc.stderr.strip() or f"tmux exited {proc.returncode}"
        raise InputGuardError(msg)
    return proc.stdout


def foreground_identity(
    pane_pid: int, *, proc_root: Path = Path("/proc")
) -> tuple[int, int] | None:
    """Return (foreground_pid, start_ticks) for a pane's foreground process group."""
    try:
        stat_fields = (
            (proc_root / str(pane_pid) / "stat").read_text().rsplit(")", 1)[1].split()
        )
        tpgid = int(stat_fields[5])
        if tpgid <= 0:
            return None
        fg_fields = (
            (proc_root / str(tpgid) / "stat").read_text().rsplit(")", 1)[1].split()
        )
        if fg_fields[0] in {"Z", "X"}:
            return None
        return tpgid, int(fg_fields[19])
    except OSError, ValueError, IndexError:
        return None


def is_agy_permission_dialog_visible(pane_text: str) -> bool:
    """Recognise native prompts that offer a one-time approval on key 1."""
    if not pane_text:
        return False
    tail = "\n".join(pane_text.rstrip().splitlines()[-24:])
    return bool(
        (_DIALOG_YES_RE.search(tail) and _DIALOG_NO_RE.search(tail))
        or _COMMAND_DIALOG_RE.search(tail)
    )


def capture_pane_guard_snapshot(
    pane_id: str,
    *,
    runner: TmuxRunner | None = None,
    proc_root: Path = Path("/proc"),
) -> PaneGuardSnapshot:
    """Query the 6 tmux guard fields and /proc foreground identity for pane_id."""
    run = runner or _default_tmux_runner
    fmt = (
        "#{session_id}\t#{window_id}\t#{pane_id}\t"
        "#{pane_pid}\t#{pane_current_command}\t#{pane_synchronized}"
    )
    raw = run(("tmux", "display-message", "-p", "-t", pane_id, fmt)).strip()
    parts = raw.split("\t")
    if len(parts) != 6:
        raise InputGuardError(f"unexpected tmux guard metadata for {pane_id}: {raw!r}")
    pane_pid = int(parts[3])
    fg = foreground_identity(pane_pid, proc_root=proc_root)
    return PaneGuardSnapshot(
        session_id=parts[0],
        window_id=parts[1],
        pane_id=parts[2],
        pane_pid=pane_pid,
        pane_current_command=parts[4],
        pane_synchronized=parts[5],
        foreground_pid=fg[0] if fg is not None else None,
        foreground_start_ticks=fg[1] if fg is not None else None,
    )


def check_agy_dialog_open(pane_id: str, *, runner: TmuxRunner | None = None) -> bool:
    """Narrow server-only check whether agy's native permission dialog is open."""
    run = runner or _default_tmux_runner
    try:
        text = run(("tmux", "capture-pane", "-p", "-t", pane_id))
    except InputGuardError:
        return False
    return is_agy_permission_dialog_visible(text)


def check_agy_sign_in_required(
    pane_id: str, *, runner: TmuxRunner | None = None
) -> bool:
    """Recognise the native sign-in menu in a live agy pane."""
    run = runner or _default_tmux_runner
    try:
        command = run(
            ("tmux", "display-message", "-p", "-t", pane_id, "#{pane_current_command}")
        )
        if command.strip() != "agy":
            return False
        screen = run(("tmux", "capture-pane", "-p", "-t", pane_id))
    except InputGuardError, TmuxError, OSError:
        return False
    return bool(_SIGN_IN_RE.search(screen))


def _build_six_field_guard(snapshot: PaneGuardSnapshot) -> tuple[str, str]:
    if not _SAFE_COMMAND_RE.fullmatch(snapshot.pane_current_command):
        raise InputGuardError("source command cannot be verified for input")
    if snapshot.pane_synchronized != "0":
        raise InputGuardError(
            "input refused while synchronize-panes is enabled or unknown"
        )
    target = f"{snapshot.session_id}:{snapshot.window_id}.{snapshot.pane_id}"
    comparisons = [
        ("session_id", snapshot.session_id),
        ("window_id", snapshot.window_id),
        ("pane_id", snapshot.pane_id),
        ("pane_pid", str(snapshot.pane_pid)),
        ("pane_current_command", snapshot.pane_current_command),
        ("pane_synchronized", "0"),
    ]
    guard = "1"
    for field, value in comparisons:
        guard = "#{&&:#{==:#{" + field + "}," + value + "}," + guard + "}"
    return target, guard


def send_guarded_agy_decision(
    pane_id: str,
    decision: str,
    *,
    expected_snapshot: PaneGuardSnapshot | None = None,
    runner: TmuxRunner | None = None,
    proc_root: Path = Path("/proc"),
) -> None:
    """Re-verify dialog + 6-field /proc identity and send single-action 1 or Escape."""
    if decision not in {"accept", "decline"}:
        raise InputGuardError(f"unsupported single-action agy decision: {decision!r}")
    run = runner or _default_tmux_runner
    if not check_agy_dialog_open(pane_id, runner=run):
        raise InputGuardError("agy permission dialog is no longer open; input refused")

    snapshot = capture_pane_guard_snapshot(pane_id, runner=run, proc_root=proc_root)
    if expected_snapshot is not None:
        if (
            snapshot.pane_pid != expected_snapshot.pane_pid
            or snapshot.pane_current_command != expected_snapshot.pane_current_command
            or snapshot.foreground_pid != expected_snapshot.foreground_pid
            or snapshot.foreground_start_ticks
            != expected_snapshot.foreground_start_ticks
        ):
            raise InputGuardError(
                "source foreground process changed before send; input refused"
            )
    elif os.name == "posix" and snapshot.foreground_pid is None:
        raise InputGuardError("source foreground process is unknown; input refused")

    target, guard = _build_six_field_guard(snapshot)
    key = "1" if decision == "accept" else "Escape"
    send_args = ["send-keys", "-t", target, key]
    refusal = "source process changed or synchronize-panes enabled; input refused"
    result = run(
        (
            "tmux",
            "if-shell",
            "-F",
            "-t",
            target,
            guard,
            shlex.join(send_args),
            shlex.join(["display-message", "-p", refusal]),
        )
    )
    if result.strip():
        raise InputGuardError(result.strip())
