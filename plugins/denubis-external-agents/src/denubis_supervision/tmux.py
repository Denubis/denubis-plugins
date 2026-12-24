"""Bounded tmux pane/window operations, membership checks, and spawn guards."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

type CommandRunner = Callable[[tuple[str, ...]], str]


PANE_TIMEOUT = 2.0
HOOK_PANE_TIMEOUT = 0.4
pane_timeout: ContextVar[float] = ContextVar("pane_timeout", default=PANE_TIMEOUT)


_TMUX_FIELDS = 3


@dataclass(frozen=True, kw_only=True)
class RespawnOptions:
    env: Mapping[str, str] | None = None
    allow_agy_auto: bool = False


class TmuxError(RuntimeError):
    """Operational error invoking tmux."""


class TmuxPaneGone(TmuxError):
    """Tmux confirmed that a pane or its server is absent."""

    def __init__(
        self, message: str, *, server_pid: int | None = None, server_gone: bool = False
    ):
        super().__init__(message)
        self.server_pid = server_pid
        self.server_gone = server_gone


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

    def matches_presence(self, presence: Mapping[str, object]) -> bool:
        """Compare the identity fields persisted for a participant."""
        return (self.server_pid, self.window_id, self.pane_id, self.pane_pid) == (
            presence["tmux_server_pid"],
            presence["tmux_window"],
            presence["tmux_pane"],
            presence["pid"],
        )


@dataclass(frozen=True)
class PanePlace:
    """What a person sees of a pane: its window as tmux names it, and its title."""

    # `<session>:<index>`.
    window: str
    title: str


def in_headless_claude(env: Mapping[str, str]) -> bool:
    """Whether a `claude -p` run set this environment, so its pane is another's.

    Neither value is enough alone. An interactive session keeps an entrypoint it
    inherited, and a teammate in its own pane is unattended.
    """
    return (
        env.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk-")
        and env.get("CLAUDE_CODE_SESSION_ATTENDED") == "0"
    )


def codex_session(
    transcript: str | Path | None,
) -> Literal["pane", "other", "unknown"]:
    """Whether a Codex conversation is that of its pane, or a run inside another's.

    Codex writes who began a conversation on the first line of its transcript. A run
    of `codex exec`, a Codex that serves another program as a tool, a sub-agent and a
    helper thread all stand in the pane of the session that began them.
    """
    try:
        with Path(transcript or "").open(encoding="utf-8") as lines:
            began = json.loads(lines.readline())["payload"]
            source, thread = began["source"], began.get("thread_source")
            nested = source in ("exec", "mcp") or "subagent" in source
    except KeyError, TypeError, AttributeError, OSError, ValueError:
        return "unknown"
    return "other" if nested or thread not in (None, "user") else "pane"


def registration_target(
    env: Mapping[str, str], pane: str | None = None
) -> dict[str, str | int]:
    """Identify the pane for daemon observation without invoking tmux locally."""
    own = "" if in_headless_claude(env) else env.get("TMUX_PANE", "").strip()
    target: dict[str, str | int] = {"tmux_pane": pane or own}
    # TMUX is socket path, server PID and session number. Paths can contain commas.
    tmux = env.get("TMUX", "").rsplit(",", 2)
    if len(tmux) == _TMUX_FIELDS and tmux[1].isdecimal():
        target["tmux_server_pid"] = int(tmux[1])
    return target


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


def default_runner(cmd: tuple[str, ...], *, timeout: float | None = None) -> str:
    completed = subprocess.run(
        cmd, capture_output=True, text=True, check=False, timeout=timeout
    )
    if completed.returncode != 0:
        msg = completed.stderr.strip() or f"tmux exited {completed.returncode}"
        raise TmuxError(msg)
    return completed.stdout


def adapter_runner(cmd: tuple[str, ...]) -> str:
    """Keep adapter calls independent of the daemon's pane query deadline."""
    return default_runner(cmd)


def query_pane(pane_id: str, *, runner: CommandRunner | None = None) -> PaneMembership:
    """Observe a pane, report confirmed absence, or raise an observation error."""
    if not pane_id:
        raise TmuxError("tmux pane is required")
    run = (
        runner
        if runner is not None
        else partial(default_runner, timeout=pane_timeout.get())
    )
    fmt = "#{pid}\t#{session_id}\t#{window_id}\t#{pane_id}\t#{pane_pid}"
    try:
        raw = run(("tmux", "display-message", "-p", "-t", pane_id, fmt)).rstrip("\n")
    except TmuxError as exc:
        message = str(exc)
        if message == f"can't find pane: {pane_id}":
            raise TmuxPaneGone(message) from exc
        if message.startswith("no server running on ") or (
            message.startswith("error connecting to ")
            and message.endswith(" (No such file or directory)")
        ):
            raise TmuxPaneGone(message, server_gone=True) from exc
        raise TmuxError(f"tmux could not observe pane {pane_id}: {message}") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise TmuxError(f"tmux could not observe pane {pane_id}: {exc}") from exc
    try:
        server, session, window, pane, pid = raw.split("\t")
        server_pid = int(server)
        # tmux 3.8 reports its own PID with empty target fields for a missing pane.
        if server_pid > 0 and not any((session, window, pane, pid)):
            raise TmuxPaneGone(
                f"tmux server {server_pid} has no pane {pane_id}", server_pid=server_pid
            )
        membership = PaneMembership(server_pid, session, window, pane, int(pid))
    except ValueError as exc:
        raise TmuxError(f"unexpected tmux membership response: {raw!r}") from exc
    if (
        not all((session, window, pane))
        or min(membership.server_pid, membership.pane_pid) <= 0
    ):
        raise TmuxError(f"incomplete tmux membership response: {raw!r}")
    return membership


_CANONICAL_ANTIGRAVITY_VARS: tuple[str, ...] = (
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_LS_ADDRESS",
    "ANTIGRAVITY_CSRF_TOKEN",
    "ANTIGRAVITY_PROJECT_ID",
    "ANTIGRAVITY_AGENTAPI_EXE",
)


def _env_command(
    command: Sequence[str],
    env: Mapping[str, str] | None,
) -> tuple[str, ...]:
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
    return tuple(parts)


class TmuxController:
    """Bounded tmux lifecycle wrapper without any screen scraping."""

    def __init__(self, runner: CommandRunner | None = None) -> None:
        self.run = runner or default_runner

    def query_pane(self, pane_id: str) -> PaneMembership:
        """Query server PID, session, window, pane ID, and pane PID."""
        return query_pane(
            pane_id, runner=None if self.run is default_runner else self.run
        )

    def places(self) -> dict[tuple[int, str], PanePlace]:
        """Look up all panes at once, by the server's PID and the pane's ID.

        A pane that stands in two sessions gets the first. Without an answer in time
        there is none for any pane.
        """
        run = self.run
        if run is default_runner:
            run = partial(default_runner, timeout=pane_timeout.get())
        fmt = "#{pid}\t#{pane_id}\t#{session_name}:#{window_index}\t#{pane_title}"
        found: dict[tuple[int, str], PanePlace] = {}
        try:
            # Outside UTF-8, tmux would write `_` for most characters of a title.
            raw = run(("tmux", "-u", "list-panes", "-a", "-F", fmt))
            # A title can hold a separator at which `splitlines` breaks.
            for line in raw.removesuffix("\n").split("\n") if raw else ():
                server, pane, window, title = line.split("\t", 3)
                found.setdefault((int(server), pane), PanePlace(window, title))
        except TmuxError, OSError, subprocess.SubprocessError, ValueError:
            return {}
        return found

    def pane_exited(self, pane_id: str) -> bool:
        """Report retained dead panes and panes tmux no longer has."""
        fmt = "#{pane_id}\t#{pane_dead}"
        try:
            raw = self.run(("tmux", "display-message", "-p", "-t", pane_id, fmt))
        except TmuxError as exc:
            if str(exc) == f"can't find pane: {pane_id}":
                return True
            raise
        # tmux 3.8 renders both fields empty for an absent pane.
        return raw.rstrip("\n") in {"\t", f"{pane_id}\t1"}

    def layout_workers(self, window: str, supervisor: str, worker: str) -> None:
        panes = self.run(
            ("tmux", "list-panes", "-t", window, "-F", "#{pane_id}")
        ).splitlines()
        if supervisor not in panes or worker not in panes or worker == supervisor:
            return
        if panes[0] != supervisor:
            self.run(("tmux", "swap-pane", "-d", "-s", supervisor, "-t", panes[0]))
        self.run(("tmux", "select-layout", "-t", window, "main-vertical"))
        self.run(("tmux", "resize-pane", "-t", supervisor, "-x", "60%"))

    def split_window(
        self,
        target_window: str,
        cwd: str,
        command: Sequence[str],
        *,
        harness: str,
        env: Mapping[str, str] | None = None,
        allow_agy_auto: bool = False,
        exec_in_pane: bool = False,
    ) -> str:
        """Split a new pane in target_window after enforcing spawn policy."""
        validate_spawn_args(harness, command, allow_agy_auto=allow_agy_auto)
        argv = _env_command(command, env)
        # Multiple command arguments make tmux exec directly, bypassing the login shell.
        pane_command = argv if exec_in_pane else (shlex.join(argv),)
        return self.run(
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
                *pane_command,
            )
        ).strip()

    def respawn_pane(
        self,
        pane_id: str,
        cwd: str,
        command: Sequence[str],
        *,
        harness: str,
        options: RespawnOptions = RespawnOptions(),
    ) -> None:
        """Respawn an existing pane with a fresh session after spawn policy check."""
        validate_spawn_args(harness, command, allow_agy_auto=options.allow_agy_auto)
        shell_cmd = shlex.join(_env_command(command, options.env))
        self.run(("tmux", "respawn-pane", "-k", "-t", pane_id, "-c", cwd, shell_cmd))

    def kill_pane(self, pane_id: str) -> None:
        """Terminate an ephemeral worker pane."""
        self.run(("tmux", "kill-pane", "-t", pane_id))
