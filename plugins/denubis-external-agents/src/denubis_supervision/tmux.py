"""Bounded tmux pane/window operations, membership checks, and spawn guards."""

from __future__ import annotations

import os
import shlex
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

type CommandRunner = Callable[[tuple[str, ...]], str]


class TmuxError(RuntimeError):
    """Operational error invoking tmux."""


class SpawnPolicyError(ValueError):
    """Raised when a spawn command contains a forbidden bypass flag."""


_UNIVERSAL_FORBIDDEN_FLAGS = frozenset(
    {
        "--dangerously-skip-permissions",
        "--dangerously-bypass-approvals-and-sandbox",
    }
)


@dataclass(frozen=True)
class PaneMembership:
    """Tmux server, session, window, and pane identity for a live pane."""

    server_pid: int
    session_id: str
    window_id: str
    pane_id: str
    pane_pid: int


def same_window_and_server(left: PaneMembership, right: PaneMembership) -> bool:
    """Return True iff both panes live in the same tmux server and window."""
    return left.server_pid == right.server_pid and left.window_id == right.window_id


def scrub_antigravity_env(env: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of env with all ANTIGRAVITY_* variables removed."""
    return {
        key: value for key, value in env.items() if not key.startswith("ANTIGRAVITY_")
    }


def _flag_value_pairs(argv: Sequence[str]) -> list[tuple[str, str | None]]:
    pairs: list[tuple[str, str | None]] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if "=" in token and token.startswith("-"):
            flag, value = token.split("=", 1)
            pairs.append((flag, value))
            index += 1
        else:
            next_val = argv[index + 1] if index + 1 < len(argv) else None
            pairs.append((token, next_val))
            index += 1
    return pairs


def validate_spawn_args(
    harness: str,
    argv: Sequence[str],
    *,
    allow_agy_auto: bool = False,
) -> None:
    """Refuse permission/sandbox bypass flags across all three harnesses."""
    for token in argv:
        if token in _UNIVERSAL_FORBIDDEN_FLAGS:
            raise SpawnPolicyError(f"forbidden bypass flag: {token}")
    for flag, value in _flag_value_pairs(argv):
        if flag in {"-a", "--ask-for-approval"} and value == "never":
            raise SpawnPolicyError("forbidden bypass flag: -a never")
        if flag in {"-s", "--sandbox"} and value == "danger-full-access":
            raise SpawnPolicyError("forbidden bypass flag: -s danger-full-access")
        if (
            harness == "agy"
            and not allow_agy_auto
            and flag == "--mode"
            and value == "auto"
        ):
            raise SpawnPolicyError("unauthorised bypass flag: agy --mode auto")


def _default_runner(cmd: tuple[str, ...]) -> str:
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        msg = completed.stderr.strip() or f"tmux exited {completed.returncode}"
        raise TmuxError(msg)
    return completed.stdout


_CANONICAL_ANTIGRAVITY_VARS: tuple[str, ...] = (
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_LS_ADDRESS",
    "ANTIGRAVITY_CSRF_TOKEN",
    "ANTIGRAVITY_PROJECT_ID",
    "ANTIGRAVITY_AGENTAPI_EXE",
)


def _build_env_command(
    command: Sequence[str],
    env: Mapping[str, str] | None,
) -> str:
    parts: list[str] = ["env"]
    scrubbed = scrub_antigravity_env(env if env is not None else os.environ)
    # Always unset canonical + any inherited ANTIGRAVITY_* vars inside the spawned pane.
    unset_keys = sorted(
        set(_CANONICAL_ANTIGRAVITY_VARS)
        | {key for key in os.environ if key.startswith("ANTIGRAVITY_")}
    )
    for key in unset_keys:
        parts.extend(["-u", key])
    if env is not None:
        for key, value in sorted(scrubbed.items()):
            parts.append(f"{key}={value}")
    parts.extend(command)
    return " ".join(shlex.quote(part) for part in parts)


class TmuxController:
    """Bounded tmux lifecycle wrapper without any screen scraping."""

    def __init__(self, runner: CommandRunner | None = None) -> None:
        self._run = runner or _default_runner

    def query_pane(self, pane_id: str) -> PaneMembership:
        """Query server PID, session, window, pane ID, and pane PID."""
        fmt = "#{pid}\t#{session_id}\t#{window_id}\t#{pane_id}\t#{pane_pid}"
        raw = self._run(("tmux", "display-message", "-p", "-t", pane_id, fmt)).strip()
        fields = raw.split("\t")
        if len(fields) != 5:
            raise TmuxError(f"unexpected tmux membership response: {raw!r}")
        return PaneMembership(
            server_pid=int(fields[0]),
            session_id=fields[1],
            window_id=fields[2],
            pane_id=fields[3],
            pane_pid=int(fields[4]),
        )

    def pane_exited(self, pane_id: str) -> bool:
        """Report retained dead panes and panes tmux no longer has."""
        fmt = "#{pane_id}\t#{pane_dead}"
        try:
            raw = self._run(("tmux", "display-message", "-p", "-t", pane_id, fmt))
        except TmuxError as exc:
            if str(exc) == f"can't find pane: {pane_id}":
                return True
            raise
        # tmux 3.8 renders both fields empty for an absent pane.
        return raw.rstrip("\n") in {"\t", f"{pane_id}\t1"}

    def split_window(
        self,
        target_window: str,
        cwd: str,
        command: Sequence[str],
        *,
        harness: str,
        env: Mapping[str, str] | None = None,
        allow_agy_auto: bool = False,
    ) -> str:
        """Split a new pane in target_window after enforcing spawn policy."""
        validate_spawn_args(harness, command, allow_agy_auto=allow_agy_auto)
        shell_cmd = _build_env_command(command, env)
        return self._run(
            (
                "tmux",
                "split-window",
                "-h",
                "-P",
                "-F",
                "#{pane_id}",
                "-t",
                target_window,
                "-c",
                cwd,
                shell_cmd,
            )
        ).strip()

    def respawn_pane(
        self,
        pane_id: str,
        cwd: str,
        command: Sequence[str],
        *,
        harness: str,
        env: Mapping[str, str] | None = None,
        allow_agy_auto: bool = False,
    ) -> None:
        """Respawn an existing pane with a fresh session after spawn policy check."""
        validate_spawn_args(harness, command, allow_agy_auto=allow_agy_auto)
        shell_cmd = _build_env_command(command, env)
        self._run(("tmux", "respawn-pane", "-k", "-t", pane_id, "-c", cwd, shell_cmd))

    def kill_pane(self, pane_id: str) -> None:
        """Terminate an ephemeral worker pane."""
        self._run(("tmux", "kill-pane", "-t", pane_id))
