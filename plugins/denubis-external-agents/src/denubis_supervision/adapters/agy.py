"""Antigravity (agy 1.5.25) harness adapter using multi-LS agentapi isolation."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import threading
import time
import uuid
from concurrent.futures import Future, wait
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.adapters.agy_input_guard import (
    InputGuardError,
    check_agy_dialog_open,
    check_agy_sign_in_required,
    send_guarded_agy_decision,
)
from denubis_supervision.adapters.base import (
    UNIVERSAL_CAPABILITIES,
    AdapterResult,
    Capability,
    still_compacting,
)
from denubis_supervision.adapters.claude import _validate_approval_mandate
from denubis_supervision.client import default_socket_path
from denubis_supervision.event_keys import Key
from denubis_supervision.protocol import COMPACT_TIMEOUT, ErrorCode
from denubis_supervision.tmux import (
    CommandRunner,
    SpawnPolicyError,
    TmuxController,
    TmuxError,
    scrub_antigravity_env,
    validate_spawn_args,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from contextlib import AbstractContextManager

    from denubis_supervision.daemon import EphemeralSecretStore

type AgyRunner = Callable[[tuple[str, ...], Mapping[str, str]], str]

AGY_CAPABILITIES: frozenset[Capability] = UNIVERSAL_CAPABILITIES | frozenset(
    {
        Capability.STEER,
        Capability.INTERRUPT,
        Capability.COMPACT,
        Capability.APPROVE,
    }
)


class AgyCommandError(RuntimeError):
    """Operational error invoking the agy CLI."""


@dataclass
class AgyPendingToolCall:
    """In-flight PreToolUse call for an agy presence."""

    tool_call_id: str
    presence_id: str
    edge_id: str | None
    pane_id: str
    tool_name: str
    tool_args: dict[str, Any]
    effective_decision: str
    rewritten_args: dict[str, Any] | None = None
    target_path: str | None = None
    approver_output: dict[str, Any] | None = None
    state: str = "open"
    escalated_to_human: bool = False
    conversation_id: str | None = None
    producer_key: str = field(default_factory=lambda: Key.AGY_CALL.build(uuid.uuid7()))
    answered: bool = False
    awaiting_dialog: bool = False
    input_reserved: bool = False
    opened: float = field(default_factory=time.monotonic)
    cleared: threading.Event = field(default_factory=threading.Event)

    @property
    def forced(self) -> bool:
        return (self.approver_output or {}).get("decision") == "force_ask"

    def to_summary(self) -> dict[str, Any]:
        return {
            "request_id": self.tool_call_id,
            "age_seconds": time.monotonic() - self.opened,
            "tool_call_id": self.tool_call_id,
            "presence_id": self.presence_id,
            "edge_id": self.edge_id,
            "pane_id": self.pane_id,
            "tool_name": self.tool_name,
            "tool_args": dict(self.tool_args),
            "effective_decision": self.effective_decision,
            **(
                {"approver_output": self.approver_output}
                if self.approver_output is not None
                else {}
            ),
            "rewritten_args": (
                dict(self.rewritten_args) if self.rewritten_args is not None else None
            ),
            "target_path": self.target_path,
            "state": self.state,
            "escalated_to_human": self.escalated_to_human,
        }


class AgyApprovalCoordinator:
    """Thread-safe tracker for agy PreToolUse calls."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._calls: dict[str, AgyPendingToolCall] = {}
        self._native: dict[str, AgyPendingToolCall] = {}
        self._human_occurrences: dict[str, tuple[str, str]] = {}

    def moved_on(
        self,
        presence_id: str,
        conversation_id: str | None = None,
        next_id: str | None = None,
    ) -> bool:
        """Clear native calls on Stop or a later tool in their conversation."""
        changed = False
        with self._lock:
            for call in list(self._native.values()):
                if call.presence_id != presence_id:
                    continue
                if next_id is not None and (
                    call.conversation_id != conversation_id
                    or call.tool_call_id == next_id
                    # Legacy bound force-asks can coexist when intake omits
                    # their conversation. Only the worker's Stop relates them.
                    or (
                        conversation_id is None
                        and call.edge_id is not None
                        and call.forced
                    )
                ):
                    continue
                self._close_call(call, "cleared")
                changed = True
        return changed

    def open_call(
        self,
        *,
        tool_call_id: str,
        presence_id: str,
        edge_id: str | None,
        pane_id: str,
        tool_name: str,
        tool_args: Mapping[str, Any],
        effective_decision: str,
        conversation_id: str | None = None,
        covered: bool = False,
        awaiting_dialog: bool | None = None,
        escalated_to_human: bool = False,
        rewritten_args: Mapping[str, Any] | None = None,
        target_path: str | None = None,
        approver_output: dict[str, Any] | None = None,
    ) -> AgyPendingToolCall:
        entry = AgyPendingToolCall(
            tool_call_id=tool_call_id,
            presence_id=presence_id,
            edge_id=edge_id,
            pane_id=pane_id,
            tool_name=tool_name,
            tool_args=dict(tool_args),
            conversation_id=conversation_id,
            effective_decision=effective_decision,
            rewritten_args=dict(rewritten_args) if rewritten_args is not None else None,
            target_path=target_path,
            approver_output=approver_output,
        )
        with self._lock:
            previous = self._calls.get(tool_call_id)
            if (
                previous
                and previous.state == "open"
                and not previous.answered
                and previous.presence_id == presence_id
                and previous.edge_id == edge_id
                and previous.conversation_id == conversation_id
                and previous.tool_name == tool_name
                and previous.tool_args == entry.tool_args
                and previous.rewritten_args == entry.rewritten_args
                and previous.effective_decision == effective_decision
                and previous.approver_output == entry.approver_output
            ):
                return previous
            if previous is not None and previous.state == "open":
                self._close_call(previous, "cleared")
            if effective_decision == "ask" and (not entry.forced or escalated_to_human):
                self._native[entry.producer_key] = entry
            entry.awaiting_dialog = (
                covered and not entry.forced
                if awaiting_dialog is None
                else awaiting_dialog
            )
            self._calls[tool_call_id] = entry
            if escalated_to_human:
                self.mark_escalated(tool_call_id)
        return entry

    def get(self, tool_call_id: str) -> AgyPendingToolCall | None:
        with self._lock:
            return self._calls.get(tool_call_id)

    def human_occurrence(
        self, producer_key: str
    ) -> tuple[str, AgyPendingToolCall | None] | None:
        """Resolve an escalated occurrence without redirecting to a reused ID."""
        with self._lock:
            owner = self._human_occurrences.get(producer_key)
            if owner is None:
                return None
            presence_id, tool_call_id = owner
            call = self._calls[tool_call_id]
            return presence_id, call if call.producer_key == producer_key else None

    def clear_call(
        self,
        tool_call_id: str | None = None,
        *,
        presence_id: str | None = None,
    ) -> list[str]:
        cleared_ids: list[str] = []
        with self._lock:
            if tool_call_id is not None:
                entry = self._calls.get(tool_call_id)
                if (
                    entry is not None
                    and entry.state == "open"
                    and (presence_id is None or entry.presence_id == presence_id)
                ):
                    self._close_call(entry, "cleared")
                    cleared_ids.append(entry.tool_call_id)
                return cleared_ids
            for entry in self._calls.values():
                if entry.state != "open":
                    continue
                if presence_id is not None and entry.presence_id != presence_id:
                    continue
                self._close_call(entry, "cleared")
                cleared_ids.append(entry.tool_call_id)
        return cleared_ids

    def _close_call(self, call: AgyPendingToolCall, state: str) -> None:
        self._native.pop(call.producer_key, None)
        call.state = state
        call.cleared.set()

    def apply_to_current(
        self, call: AgyPendingToolCall, operation: Callable[[], None]
    ) -> bool:
        with self._lock:
            if self._calls.get(call.tool_call_id) is not call or call.state != "open":
                return False
            operation()
            return True

    def send_to_current(
        self, call: AgyPendingToolCall, send: Callable[[], None]
    ) -> str:
        """Claim input exactly once, keeping the occurrence current through send."""
        with self._lock:
            if self._calls.get(call.tool_call_id) is not call or call.state != "open":
                return "already_settled"
            if call.input_reserved:
                return "reserved"
            call.input_reserved = True
            try:
                send()
            except InputGuardError:
                call.input_reserved = False
                raise
            return "sent"

    def mark_settled(
        self, tool_call_id: str, expected: AgyPendingToolCall | None = None
    ) -> None:
        with self._lock:
            entry = self._calls.get(tool_call_id)
            if entry is not None and (expected is None or entry is expected):
                self._close_call(entry, "settled")

    def mark_escalated(self, tool_call_id: str) -> bool:
        with self._lock:
            entry = self._calls.get(tool_call_id)
            if entry is None or entry.state != "open":
                return False
            entry.escalated_to_human = True
            self._human_occurrences[entry.producer_key] = (
                entry.presence_id,
                tool_call_id,
            )
            return True

    def list_open(
        self,
        *,
        edge_id: str | None = None,
        presence_id: str | None = None,
        escalated_only: bool = False,
        include_key: bool = False,
        include_unbound: bool = True,
    ) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                entry.to_summary()
                | ({"agy_key": entry.producer_key} if include_key else {})
                | (
                    {"can_answer": not entry.input_reserved}
                    if include_key and escalated_only
                    else {}
                )
                for entry in self._calls.values()
                if entry.state == "open"
                and not entry.awaiting_dialog
                and (include_unbound or entry.edge_id is not None)
                and (edge_id is None or entry.edge_id == edge_id)
                and (presence_id is None or entry.presence_id == presence_id)
                and (not escalated_only or entry.escalated_to_human)
            ]
        return items


def _default_agy_runner(cmd: tuple[str, ...], env: Mapping[str, str]) -> str:
    completed = subprocess.run(
        cmd,
        env=dict(env),
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        msg = completed.stderr.strip() or f"agy exited {completed.returncode}"
        raise AgyCommandError(msg)
    return completed.stdout


def _default_tmux_runner(cmd: tuple[str, ...]) -> str:
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        msg = completed.stderr.strip() or f"tmux exited {completed.returncode}"
        raise TmuxError(msg)
    return completed.stdout


_MANDATORY_SCRUB_KEYS: tuple[str, ...] = (
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_LS_ADDRESS",
    "ANTIGRAVITY_CSRF_TOKEN",
    "ANTIGRAVITY_PROJECT_ID",
    "ANTIGRAVITY_AGENTAPI_EXE",
)


def _default_plugin_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _build_bootstrap_register_prompt(
    *, plugin_root: Path, socket_path: Path | None = None
) -> str:
    if shutil.which("supervision-ctl"):
        cmd = ["supervision-ctl"]
    else:
        cmd = [
            "uv",
            "run",
            "--script",
            "--python",
            ">=3.14",
            "--no-project",
            str(plugin_root / "scripts" / "supervision_ctl.py"),
        ]
    if socket_path is not None:
        cmd.extend(["--socket", str(socket_path)])
    cmd.append("register")
    joined = " ".join(shlex.quote(part) for part in cmd)
    return f"Run exactly once via run_command and then reply READY: {joined}"


def _has_flag(args: Sequence[str], flag: str) -> bool:
    return any(arg == flag or arg.startswith(f"{flag}=") for arg in args)


def _build_agy_launch_argv(
    *,
    cwd: str | None = None,
    model: str | None = None,
    extra_args: Sequence[str] = (),
    bootstrap_register: bool = True,
    plugin_root: Path | None = None,
    socket_path: Path | None = None,
) -> tuple[str, ...]:
    argv: list[str] = ["env"]
    for key in _MANDATORY_SCRUB_KEYS:
        argv.extend(["-u", key])
    argv.append("agy")
    if model:
        argv.extend(["--model", model])
    if cwd and not _has_flag(extra_args, "--add-dir"):
        argv.extend(["--add-dir", cwd])
    argv.extend(extra_args)
    if bootstrap_register and not _has_flag(extra_args, "--prompt-interactive"):
        prompt = _build_bootstrap_register_prompt(
            plugin_root=plugin_root or _default_plugin_root(),
            socket_path=socket_path,
        )
        argv.extend(["--prompt-interactive", prompt])
    return tuple(argv)


def _parse_json_output(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


class AgyAdapter:
    """Harness adapter for Antigravity CLI (agy 1.5.25).

    Enforces:
    - Workspace-bound side-by-side (-h) tmux spawn/new via tmux ``-c <cwd>``
      and ``agy --add-dir <cwd> --prompt-interactive`` bootstrap registration.
    - Scrubbed ``ANTIGRAVITY_*`` environment on spawn/new so each worker boots
      its own Language Server.
    - Multi-LS ``agentapi`` targeting using RAM-only ``ANTIGRAVITY_CSRF_TOKEN``
      and ``ANTIGRAVITY_PROJECT_ID``.
    - Server-only 6-field ``input_guard`` approval bridge gated on open
      ``PreToolUse`` ``tool_call_id``, dialog presence, and ``PostToolUse``
      settlement confirmation.
    """

    harness: str = "agy"
    capabilities: frozenset[Capability] = AGY_CAPABILITIES

    def __init__(
        self,
        *,
        secret_store: EphemeralSecretStore,
        tmux: TmuxController | None = None,
        tmux_runner: CommandRunner | None = None,
        agy_runner: AgyRunner | None = None,
        approval_coordinator: AgyApprovalCoordinator | None = None,
        plugin_root: Path | None = None,
        socket_path: Path | None = None,
        settlement_timeout: float = 2.0,
        compact_timeout: float = COMPACT_TIMEOUT,
        guarded_decision_sender: Callable[[str, str], None] | None = None,
    ) -> None:
        self._secret_store = secret_store
        self._tmux_runner = tmux_runner or _default_tmux_runner
        self._tmux = tmux or TmuxController(runner=self._tmux_runner)
        self._agy_runner = agy_runner or _default_agy_runner
        self._approvals = approval_coordinator or AgyApprovalCoordinator()
        self._plugin_root = plugin_root or _default_plugin_root()
        self._socket_path = socket_path
        self._settlement_timeout = settlement_timeout
        self._compact_timeout = compact_timeout
        self._send_guarded_decision = guarded_decision_sender or partial(
            send_guarded_agy_decision, runner=self._tmux_runner
        )

    @property
    def approval_coordinator(self) -> AgyApprovalCoordinator:
        return self._approvals

    def _target_ls_env(
        self, presence: dict[str, Any]
    ) -> tuple[dict[str, str], str] | AdapterResult:
        presence_id = str(presence.get("presence_id", ""))
        ls_addr = presence.get("endpoint_addr")
        conv_id = presence.get("vendor_session_id")
        csrf_token = self._secret_store.get(presence_id, "antigravity_csrf_token") or ""
        if not all(
            isinstance(value, str) and value.strip() and "\x00" not in value
            for value in (ls_addr, conv_id, csrf_token)
        ):
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=(
                    "missing target Antigravity LS metadata or RAM-only CSRF token"
                ),
            )
        env = scrub_antigravity_env(os.environ)
        env["ANTIGRAVITY_LS_ADDRESS"] = str(ls_addr)
        env["ANTIGRAVITY_CSRF_TOKEN"] = csrf_token
        env["ANTIGRAVITY_CONVERSATION_ID"] = str(conv_id)
        project_id = self._secret_store.get(presence_id, "antigravity_project_id")
        if project_id:
            env["ANTIGRAVITY_PROJECT_ID"] = project_id
        return env, str(conv_id)

    def _run_agy(
        self, cmd: tuple[str, ...], env: Mapping[str, str]
    ) -> str | AdapterResult:
        try:
            return self._agy_runner(cmd, env)
        except AgyCommandError as exc:
            return AdapterResult(
                ok=False,
                status="error",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )

    def _send_agentapi_message(
        self,
        presence: dict[str, Any],
        *,
        title: str,
        content: str,
    ) -> AdapterResult:
        resolved = self._target_ls_env(presence)
        if isinstance(resolved, AdapterResult):
            return resolved
        env, conv_id = resolved
        cmd = (
            "agy",
            "agentapi",
            "send-message",
            "--title",
            title,
            conv_id,
            content,
        )
        raw = self._run_agy(cmd, env)
        if isinstance(raw, AdapterResult):
            return raw
        return AdapterResult(
            ok=True,
            status="confirmed",
            payload={"conversation_id": conv_id, "response": _parse_json_output(raw)},
        )

    def spawn(
        self,
        target_window: str,
        *,
        cwd: str,
        model: str | None = None,
        effort: str | None = None,
        extra_args: Sequence[str] = (),
        env: Mapping[str, str] | None = None,
        allow_agy_auto: bool = False,
        bootstrap_register: bool = True,
    ) -> AdapterResult:
        """Launch a new agy worker pane in target_window bound to cwd."""
        _ = effort
        argv = _build_agy_launch_argv(
            cwd=cwd,
            model=model,
            extra_args=extra_args,
            bootstrap_register=bootstrap_register,
            plugin_root=self._plugin_root,
            socket_path=self._socket_path or default_socket_path(),
        )
        try:
            validate_spawn_args("agy", argv, allow_agy_auto=allow_agy_auto)
        except SpawnPolicyError as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        scrubbed_env = scrub_antigravity_env(env) if env is not None else None
        try:
            pane_id = self._tmux.split_window(
                target_window,
                cwd,
                argv,
                harness="agy",
                env=scrubbed_env,
                allow_agy_auto=allow_agy_auto,
            )
        except (SpawnPolicyError, TmuxError) as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        return AdapterResult(
            ok=True,
            status="spawned",
            payload={"pane_id": pane_id, "cwd": cwd, "harness": self.harness},
        )

    def check_presence(self, presence: dict[str, Any]) -> AdapterResult:
        """Read conversation metadata or identify the native startup sign-in menu."""
        resolved = self._target_ls_env(presence)
        if isinstance(resolved, AdapterResult):
            pane_id = presence.get("tmux_pane")
            if isinstance(pane_id, str) and check_agy_sign_in_required(
                pane_id, runner=self._tmux_runner
            ):
                return AdapterResult(
                    ok=False,
                    status="auth_required",
                    error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                    message="auth_required: sign in to Antigravity in the worker pane.",
                    payload={
                        "startup_blocker": "auth_required",
                        "sign_in_required": True,
                    },
                )
            return resolved
        env, conv_id = resolved
        cmd = ("agy", "agentapi", "get-conversation-metadata", conv_id)
        raw = self._run_agy(cmd, env)
        if isinstance(raw, AdapterResult):
            return raw
        return AdapterResult(
            ok=True,
            status="ok",
            payload={"conversation_id": conv_id, "metadata": _parse_json_output(raw)},
        )

    def recorded_requests(self, presence: dict[str, Any]) -> list[dict[str, Any]]:
        return self._approvals.list_open(
            presence_id=presence["presence_id"], include_key=True, include_unbound=False
        )

    def pending_approvals(self, presence: dict[str, Any]) -> AdapterResult:
        """Return currently open PreToolUse approval calls for this agy presence."""
        presence_id = str(presence.get("presence_id") or "")
        return AdapterResult(
            ok=True,
            status="ok",
            payload={
                "pending": self._approvals.list_open(
                    presence_id=presence_id, include_unbound=False
                )
            },
        )

    def send(
        self,
        presence: dict[str, Any],
        *,
        dispatch_id: str,
        prompt_text: str,
        mandate: str,
    ) -> AdapterResult:
        """Deliver a bounded dispatch via multi-LS agentapi send-message."""
        title = f"supervision:{mandate}:{dispatch_id}"
        return self._send_agentapi_message(presence, title=title, content=prompt_text)

    def send_voice_message(
        self, presence: dict[str, Any], *, content: str
    ) -> AdapterResult:
        """Send once. Neither CLI output nor exceptions may cross the socket."""
        failure = AdapterResult(
            ok=False,
            status="error",
            error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
            message="Antigravity voice message delivery could not be confirmed",
        )
        try:
            result = self._send_agentapi_message(
                presence, title="human:voice", content=content
            )
        except Exception:
            # The runner sees the target environment and may echo secrets.
            return failure
        if not result.ok:
            return failure
        output = result.payload["response"]
        response = output.get("response")
        if output.get("error") or not isinstance(response, dict):
            return failure
        receipt = response.get("sendMessage")
        if (
            not isinstance(receipt, dict)
            or receipt.get("recipientId") != result.payload["conversation_id"]
        ):
            return failure
        return AdapterResult(ok=True, status="confirmed")

    def wake(self, presence: dict[str, Any], *, pointer: str) -> AdapterResult:
        """Deliver a fixed wake pointer via multi-LS agentapi send-message."""
        return self._send_agentapi_message(
            presence, title="supervision:wake", content=pointer
        )

    def tail(self, presence: dict[str, Any], *, limit: int = 20) -> AdapterResult:
        """Return structured conversation metadata without terminal scraping."""
        res = self.check_presence(presence)
        if not res.ok:
            return res
        payload = dict(res.payload)
        payload["limit"] = limit
        return AdapterResult(ok=True, status="ok", payload=payload)

    def new(
        self,
        presence: dict[str, Any],
        *,
        cwd: str,
        model: str | None = None,
        effort: str | None = None,
        bootstrap_register: bool = True,
    ) -> AdapterResult:
        """Respawn an existing worker pane with a clean agy session in cwd."""
        _ = effort
        pane_id = presence.get("tmux_pane")
        if not pane_id:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.INVALID_REQUEST.value,
                message="presence missing tmux_pane",
            )
        argv = _build_agy_launch_argv(
            cwd=cwd,
            model=model,
            bootstrap_register=bootstrap_register,
            plugin_root=self._plugin_root,
            socket_path=self._socket_path or default_socket_path(),
        )
        try:
            self._tmux.respawn_pane(str(pane_id), cwd, argv, harness="agy")
        except (SpawnPolicyError, TmuxError) as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        return AdapterResult(
            ok=True,
            status="respawned",
            payload={"pane_id": str(pane_id), "cwd": cwd, "harness": self.harness},
        )

    def steer(self, presence: dict[str, Any], *, message: str) -> AdapterResult:
        """Send an in-flight steering message via multi-LS agentapi."""
        return self._send_agentapi_message(
            presence, title="supervision:steer", content=message
        )

    def interrupt(self, presence: dict[str, Any]) -> AdapterResult:
        """Send a non-scraping Escape keystroke to interrupt the target pane."""
        pane_id = presence.get("tmux_pane")
        if not pane_id:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.INVALID_REQUEST.value,
                message="presence missing tmux_pane",
            )
        try:
            self._tmux_runner(("tmux", "send-keys", "-t", str(pane_id), "Escape"))
        except TmuxError as exc:
            return AdapterResult(
                ok=False,
                status="error",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        return AdapterResult(
            ok=True,
            status="interrupted",
            payload={"pane_id": str(pane_id)},
        )

    def compact(self, presence: dict[str, Any]) -> AdapterResult:
        """Compact an idle Antigravity conversation via agy CLI."""
        resolved = self._target_ls_env(presence)
        if isinstance(resolved, AdapterResult):
            return resolved
        env, conv_id = resolved
        cmd = ("agy", "conversations", "compact", conv_id, "--yes")
        pending: Future[str | AdapterResult] = Future()

        def run() -> None:
            try:
                pending.set_result(self._run_agy(cmd, env))
            except Exception as exc:
                pending.set_exception(exc)

        # agy rewrites the conversation on disk, so a slow command is left to finish.
        threading.Thread(target=run, daemon=True).start()
        if not wait([pending], timeout=self._compact_timeout).done:
            return still_compacting(self._compact_timeout, {"conversation_id": conv_id})
        raw = pending.result()
        if isinstance(raw, AdapterResult):
            return raw
        return AdapterResult(
            ok=True,
            status="compacted",
            payload={"conversation_id": conv_id, "output": _parse_json_output(raw)},
        )

    def is_dialog_open(self, pane_id: str) -> bool:
        """Check whether agy's native permission dialog is currently open."""
        return check_agy_dialog_open(pane_id, runner=self._tmux_runner)

    def _confirm_settlement(self, call: AgyPendingToolCall, *, decision: str) -> bool:
        if decision == "accept" and call.cleared.wait(timeout=self._settlement_timeout):
            return True
        deadline = time.monotonic() + min(self._settlement_timeout, 1.0)
        while time.monotonic() < deadline:
            if call.cleared.is_set() or not check_agy_dialog_open(
                call.pane_id, runner=self._tmux_runner
            ):
                return True
            time.sleep(0.05)
        return not check_agy_dialog_open(call.pane_id, runner=self._tmux_runner)

    def auto_settle_allowed_call(
        self,
        call: AgyPendingToolCall,
        *,
        poll_timeout: float = 3.0,
        poll_interval: float = 0.1,
    ) -> bool:
        """Settle a native popup in Python when agy_approver already returned allow."""
        deadline = time.monotonic() + poll_timeout
        while time.monotonic() < deadline:
            if call.cleared.is_set() or call.state != "open":
                return True
            if check_agy_dialog_open(call.pane_id, runner=self._tmux_runner):
                try:
                    applied = self._approvals.apply_to_current(
                        call,
                        lambda: self._send_guarded_decision(call.pane_id, "accept"),
                    )
                except InputGuardError:
                    return False
                if not applied:
                    return False
                settled = self._confirm_settlement(call, decision="accept")
                if settled:
                    self._approvals.mark_settled(call.tool_call_id, call)
                return settled
            call.cleared.wait(timeout=poll_interval)
        return call.cleared.is_set()

    def _validate_open_call(
        self,
        presence: dict[str, Any],
        *,
        request_id: str,
        decision: str,
        vendor_request_id: str | None,
        approval_mandate: Mapping[str, Any] | None,
        human_override: bool,
    ) -> tuple[AgyPendingToolCall, str] | AdapterResult:
        if decision not in {"accept", "decline"}:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=f"standing or unsupported agy decision refused: {decision!r}",
            )
        lookup_id = vendor_request_id or request_id
        call = self._approvals.get(lookup_id) or self._approvals.get(request_id)
        if call is None or call.state != "open":
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=f"no open agy PreToolUse tool_call_id: {lookup_id}",
            )
        if call.presence_id != presence.get("presence_id") or (
            human_override and (not call.escalated_to_human or call.awaiting_dialog)
        ):
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="agy approval no longer matches its active presence",
            )
        if not human_override:
            mandate_err = self._validate_call_mandate(call, approval_mandate)
            if mandate_err is not None:
                return mandate_err
        pane_id = call.pane_id or str(presence.get("tmux_pane") or "")
        if not pane_id:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.INVALID_REQUEST.value,
                message="agy approval missing tmux_pane",
            )
        return call, pane_id

    @staticmethod
    def _validate_call_mandate(
        call: AgyPendingToolCall, approval_mandate: Mapping[str, Any] | None
    ) -> AdapterResult | None:
        if call.edge_id is None:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.MANDATE_VIOLATION.value,
                message="unbound agy approval requires a human answer",
            )
        return _validate_approval_mandate(
            approval_mandate,
            target_path=call.target_path,
            edge_id=call.edge_id,
            now=datetime.now(UTC),
        )

    def _send_approval(
        self, call: AgyPendingToolCall, pane_id: str, decision: str
    ) -> AdapterResult | None:
        try:
            status = self._approvals.send_to_current(
                call, lambda: self._send_guarded_decision(pane_id, decision)
            )
        except InputGuardError as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        except (OSError, TmuxError) as exc:
            return AdapterResult(
                ok=False,
                status="uncertain",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=f"cannot confirm agy input: {exc}",
            )
        if status == "already_settled":
            return self._closed_approval()
        if status == "reserved":
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="agy approval already has an input attempt",
            )
        return None

    @staticmethod
    def _closed_approval() -> AdapterResult:
        return AdapterResult(
            ok=False,
            status="already_settled",
            error_code=ErrorCode.REFUSED.value,
            message="agy approval occurrence was replaced or cleared",
        )

    def approve(
        self,
        presence: dict[str, Any],
        *,
        request_id: str,
        decision: str,
        vendor_request_id: str | None = None,
        approval_mandate: Mapping[str, Any] | None = None,
        human_override: bool = False,
        expected_call: AgyPendingToolCall | None = None,
        input_context: AbstractContextManager[None] | None = None,
        on_approval_change: Callable[[], None] | None = None,
    ) -> AdapterResult:
        """Execute single-action agy decision via atomic 6-field input_guard."""
        with input_context if input_context is not None else nullcontext():
            if expected_call is not None and (
                self._approvals.get(expected_call.tool_call_id) is not expected_call
                or expected_call.state != "open"
            ):
                return self._closed_approval()
            validated = self._validate_open_call(
                presence,
                request_id=request_id,
                decision=decision,
                vendor_request_id=vendor_request_id,
                approval_mandate=approval_mandate,
                human_override=human_override,
            )
            if isinstance(validated, AdapterResult):
                return validated
            call, pane_id = validated
            if expected_call is not None and call is not expected_call:
                return self._closed_approval()
            send_error = self._send_approval(call, pane_id, decision)
        if on_approval_change is not None and (
            send_error is None or send_error.status == "uncertain"
        ):
            on_approval_change()
        if send_error is not None:
            return send_error
        try:
            confirmed = self._confirm_settlement(call, decision=decision)
        except OSError, TmuxError:
            confirmed = False
        if not confirmed:
            return AdapterResult(
                ok=False,
                status="uncertain",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=(
                    f"agy dialog did not confirm settlement for {call.tool_call_id}"
                ),
            )
        self._approvals.mark_settled(call.tool_call_id, call)
        if on_approval_change is not None:
            on_approval_change()
        return AdapterResult(
            ok=True,
            status="confirmed",
            payload={
                "request_id": request_id,
                "tool_call_id": call.tool_call_id,
                "decision": decision,
                "pane_id": pane_id,
            },
        )

    def retire(
        self, presence: dict[str, Any], *, kill_pane: bool = True
    ) -> AdapterResult:
        """Clear pending tool calls and optionally close the worker pane."""
        presence_id = str(presence.get("presence_id") or "")
        if presence_id:
            self._approvals.clear_call(presence_id=presence_id)
        pane_id = presence.get("tmux_pane")
        if kill_pane and isinstance(pane_id, str) and pane_id:
            try:
                self._tmux.kill_pane(pane_id)
            except TmuxError as exc:
                return AdapterResult(
                    ok=False,
                    status="error",
                    error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                    message=str(exc),
                )
        return AdapterResult(ok=True, status="retired", payload={"pane_id": pane_id})
