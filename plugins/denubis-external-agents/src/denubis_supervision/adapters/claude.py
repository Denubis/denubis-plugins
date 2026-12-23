"""Claude Code harness adapter over $CLAUDE_CODE_MESSAGING_SOCKET (stdlib-only)."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.adapters.base import (
    UNIVERSAL_CAPABILITIES,
    AdapterResult,
    Capability,
    is_within_cwd_root,
    refused_unsupported,
)
from denubis_supervision.protocol import ErrorCode
from denubis_supervision.tmux import (
    CommandRunner,
    SpawnPolicyError,
    TmuxController,
    TmuxError,
    scrub_antigravity_env,
    validate_spawn_args,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

CLAUDE_CAPABILITIES: frozenset[Capability] = UNIVERSAL_CAPABILITIES | frozenset(
    {
        Capability.STEER,
        Capability.INTERRUPT,
        Capability.APPROVE,
    }
)

_SINGLE_ACTION_DECISIONS: dict[str, str] = {
    "allow": "allow",
    "accept": "allow",
    "deny": "deny",
    "decline": "deny",
}
_DISALLOWED_ASK_TOOL = "AskUserQuestion"
_SOCKET_TIMEOUT = 1.0


def _default_tmux_runner(cmd: tuple[str, ...]) -> str:
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        msg = completed.stderr.strip() or f"tmux exited {completed.returncode}"
        raise TmuxError(msg)
    return completed.stdout


def _parse_iso_dt(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _append_ask_tool(raw: str) -> str:
    tools = [item.strip() for item in raw.split(",") if item.strip()]
    if _DISALLOWED_ASK_TOOL not in tools:
        tools.append(_DISALLOWED_ASK_TOOL)
    return ",".join(tools)


def _merge_disallowed_tools(extra_args: Sequence[str]) -> tuple[str, ...]:
    """Ensure AskUserQuestion is always present in --disallowed-tools (ADR 0041)."""
    args = list(extra_args)
    for idx, arg in enumerate(args):
        if arg == "--disallowed-tools" and idx + 1 < len(args):
            args[idx + 1] = _append_ask_tool(args[idx + 1])
            return tuple(args)
        if arg.startswith("--disallowed-tools="):
            args[idx] = f"--disallowed-tools={_append_ask_tool(arg.split('=', 1)[1])}"
            return tuple(args)
    return ("--disallowed-tools", _DISALLOWED_ASK_TOOL, *args)


def _build_claude_launch_argv(
    *,
    model: str | None = None,
    effort: str | None = None,
    extra_args: Sequence[str] = (),
) -> tuple[str, ...]:
    argv: list[str] = ["claude", "--permission-mode", "acceptEdits"]
    if model:
        argv.extend(["--model", model])
    if effort:
        argv.extend(["--effort", effort])
    argv.extend(_merge_disallowed_tools(extra_args))
    return tuple(argv)


def _build_hook_specific_output(
    decision: str, *, reason: str | None = None
) -> dict[str, Any]:
    decision_body: dict[str, Any] = {"behavior": decision}
    if decision == "deny" and reason:
        decision_body["message"] = reason
    return {
        "hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": decision_body,
        }
    }


def _validate_approval_mandate(
    mandate: Mapping[str, Any] | None,
    *,
    target_path: str | None,
    now: datetime,
    edge_id: str,
) -> AdapterResult | None:
    """Validate cross-family, active, unexpired, cwd-bounded approval_mandate."""
    if mandate and mandate.get("edge_id") != edge_id:
        return _mandate_error("approval request belongs to another edge")
    reason = _approval_mandate_error_reason(mandate, target_path=target_path, now=now)
    return _mandate_error(reason) if reason is not None else None


def _approval_mandate_error_reason(
    mandate: Mapping[str, Any] | None,
    *,
    target_path: str | None,
    now: datetime,
) -> str | None:
    reason: str | None = None
    if mandate is None:
        reason = "missing approval_mandate for remote approval"
    elif mandate.get("revoked_at") is not None:
        reason = "approval_mandate has been revoked"
    elif (
        not isinstance(mandate.get("task_statement"), str)
        or not str(mandate.get("task_statement")).strip()
    ):
        reason = "approval_mandate requires a non-empty task_statement"
    elif (
        not mandate.get("supervisor_harness")
        or not mandate.get("supervisee_harness")
        or mandate.get("supervisor_harness") == mandate.get("supervisee_harness")
    ):
        reason = "same-family approval_mandate is prohibited"
    else:
        expires_raw = mandate.get("expires_at")
        cwd_root = mandate.get("cwd_root")
        if (
            not isinstance(expires_raw, datetime | str)
            or _parse_iso_dt(expires_raw) <= now
        ):
            reason = "approval_mandate is expired"
        elif target_path and (
            not isinstance(cwd_root, str)
            or not is_within_cwd_root(target_path, cwd_root)
        ):
            reason = "requested path is outside approval_mandate cwd_root"
    return reason


def _mandate_error(message: str) -> AdapterResult:
    return AdapterResult(
        ok=False,
        status="refused",
        error_code=ErrorCode.MANDATE_VIOLATION.value,
        message=message,
    )


@dataclass
class HeldPermissionRequest:
    """In-flight held PermissionRequest awaiting a single-action decision."""

    request_id: str
    presence_id: str
    edge_id: str
    tool_name: str
    target_path: str | None = None
    vendor_request_id: str | None = None
    # A digest, absent when the session's hook is too old to send one.
    call: str | None = None
    state: str = "pending"
    decision: str | None = None
    reason: str | None = None
    tool_args: dict[str, Any] = field(default_factory=dict)
    opened: float = field(default_factory=time.monotonic)
    resolved: threading.Event = field(default_factory=threading.Event)


class HeldPermissionCoordinator:
    """Thread-safe coordinator for held Claude PermissionRequest hooks."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: dict[str, HeldPermissionRequest] = {}
        self._order: list[str] = []

        self._on_change: Callable[[], None] | None = None

    def set_approval_change_callback(self, callback: Callable[[], None]) -> None:
        self._on_change = callback

    def _changed(self) -> None:
        if self._on_change is not None:
            self._on_change()

    def register_pending(
        self,
        request_id: str,
        *,
        presence_id: str,
        edge_id: str,
        tool_name: str,
        target_path: str | None = None,
        vendor_request_id: str | None = None,
        tool_args: dict[str, Any] | None = None,
        call: str | None = None,
    ) -> HeldPermissionRequest:
        """Register a new held PermissionRequest."""
        with self._lock:
            entry = HeldPermissionRequest(
                request_id=request_id,
                presence_id=presence_id,
                edge_id=edge_id,
                tool_name=tool_name,
                target_path=target_path,
                vendor_request_id=vendor_request_id,
                tool_args=dict(tool_args or {}),
                call=call,
            )
            self._requests[request_id] = entry
            self._order.append(request_id)
        self._changed()
        return entry

    def get(self, request_id: str) -> HeldPermissionRequest | None:
        with self._lock:
            return self._requests.get(request_id)

    def list_pending(
        self, *, presence_id: str | None = None, edge_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Return currently pending held permission requests."""
        with self._lock:
            out: list[dict[str, Any]] = []
            for req_id in self._order:
                entry = self._requests[req_id]
                if entry.state != "pending":
                    continue
                if presence_id is not None and entry.presence_id != presence_id:
                    continue
                if edge_id is not None and entry.edge_id != edge_id:
                    continue
                out.append(
                    {
                        "request_id": entry.request_id,
                        "age_seconds": time.monotonic() - entry.opened,
                        "presence_id": entry.presence_id,
                        "edge_id": entry.edge_id,
                        "tool_name": entry.tool_name,
                        "target_path": entry.target_path,
                        "tool_args": dict(entry.tool_args),
                        "vendor_request_id": entry.vendor_request_id,
                        "state": entry.state,
                    }
                )
            return out

    def resolve(
        self,
        request_id: str,
        *,
        decision: str,
        reason: str | None = None,
        vendor_request_id: str | None = None,
        presence_id: str | None = None,
        edge_id: str | None = None,
    ) -> HeldPermissionRequest | None:
        """Atomically resolve a pending request with allow or deny."""
        with self._lock:
            entry = self._requests.get(request_id)
            if entry is None or entry.state != "pending":
                return None
            if presence_id is not None and entry.presence_id != presence_id:
                return None
            if edge_id is not None and entry.edge_id != edge_id:
                return None
            if (
                vendor_request_id is not None
                and entry.vendor_request_id is not None
                and entry.vendor_request_id != vendor_request_id
            ):
                return None
            entry.state = "decided"
            entry.decision = decision
            entry.reason = reason
            entry.resolved.set()
        self._changed()
        return entry

    def _end(
        self,
        matches: Callable[[HeldPermissionRequest], bool],
        *,
        state: str = "retired",
        oldest: bool = False,
    ) -> list[str]:
        """End the waiting requests that match, or only the oldest of them."""
        with self._lock:
            ended = [
                entry
                for entry in self._requests.values()
                if entry.state == "pending" and matches(entry)
            ]
            if oldest:
                del ended[1:]
            for entry in ended:
                entry.state = state
                entry.resolved.set()
        if ended:
            self._changed()
        return [entry.request_id for entry in ended]

    def expire(self, request_id: str) -> bool:
        """Only the caller ending a still-pending hold may publish a reminder."""
        return bool(
            self._end(lambda entry: entry.request_id == request_id, state="expired")
        )

    def retire_on_native_answer(
        self,
        claude_state: str | Mapping[str, Any],
        *,
        presence_id: str | None = None,
        request_id: str | None = None,
    ) -> list[str]:
        """Retire a held request immediately when claude_state != 'blocked'.

        Leaves any second concurrent or subsequent pending request answerable
        (AC-07, AC-09).
        """
        state_val, req_id, pres_id = self._parse_state_signal(
            claude_state, presence_id=presence_id, request_id=request_id
        )
        if state_val == "blocked":
            return []
        if req_id is not None:
            return self._end(lambda entry: entry.request_id == req_id)
        return self._end(
            lambda entry: pres_id in (None, entry.presence_id), oldest=True
        )

    def call_finished(self, presence_id: str, call: str) -> list[str]:
        """End the oldest waiting request for a finished call.

        Claude gives a permission request no id of its call, so a finish is matched on
        the agent, tool and input. It shows prompts in order, so of identical calls the
        oldest was answered.
        """
        return self._end(
            lambda entry: (entry.presence_id, entry.call) == (presence_id, call),
            oldest=True,
        )

    def withdraw(self, request_id: str) -> list[str]:
        """End a request whose hook Claude stopped, as it does on a No in the pane."""
        return self._end(lambda entry: entry.request_id == request_id)

    def _parse_state_signal(
        self,
        claude_state: str | Mapping[str, Any],
        *,
        presence_id: str | None,
        request_id: str | None,
    ) -> tuple[str, str | None, str | None]:
        if isinstance(claude_state, Mapping):
            state_val = str(claude_state.get("state", ""))
            req_id = request_id or _opt_str(claude_state.get("request_id"))
            pres_id = presence_id or _opt_str(claude_state.get("presence_id"))
            return state_val, req_id, pres_id
        return str(claude_state), request_id, presence_id


def _opt_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _post_unix_json_line(
    socket_path: str, payload: Mapping[str, Any], *, timeout: float = _SOCKET_TIMEOUT
) -> None:
    line = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(socket_path)
        sock.sendall(line)
        sock.shutdown(socket.SHUT_WR)


class ClaudeAdapter:
    """Harness adapter for Claude Code using $CLAUDE_CODE_MESSAGING_SOCKET."""

    harness: str = "claude"
    capabilities: frozenset[Capability] = CLAUDE_CAPABILITIES

    def __init__(
        self,
        *,
        tmux: TmuxController | None = None,
        tmux_runner: CommandRunner | None = None,
        permission_coordinator: HeldPermissionCoordinator | None = None,
        socket_timeout: float = _SOCKET_TIMEOUT,
        state_checker: Callable[[Mapping[str, Any]], str | None] | None = None,
    ) -> None:
        self._state_checker = state_checker
        self._tmux_runner = tmux_runner or _default_tmux_runner
        self._tmux = tmux or TmuxController(runner=self._tmux_runner)
        self._permissions = permission_coordinator or HeldPermissionCoordinator()
        self._socket_timeout = socket_timeout

    @property
    def permission_coordinator(self) -> HeldPermissionCoordinator:
        return self._permissions

    def _resolve_socket_path(self, presence: dict[str, Any]) -> str | AdapterResult:
        addr = presence.get("endpoint_addr") or os.environ.get(
            "CLAUDE_CODE_MESSAGING_SOCKET"
        )
        if not isinstance(addr, str) or not addr:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message="missing CLAUDE_CODE_MESSAGING_SOCKET endpoint_addr",
            )
        return addr

    def _post_message(
        self,
        presence: dict[str, Any],
        *,
        content: str,
        priority: str | None = None,
    ) -> AdapterResult:
        sock_path = self._resolve_socket_path(presence)
        if isinstance(sock_path, AdapterResult):
            return sock_path
        frame: dict[str, Any] = {
            "type": "user",
            "message": {"role": "user", "content": content},
        }
        if priority is not None:
            frame["priority"] = priority
        try:
            _post_unix_json_line(sock_path, frame, timeout=self._socket_timeout)
        except OSError as exc:
            return AdapterResult(
                ok=False,
                status="error",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=f"failed to post to Claude messaging socket: {exc}",
            )
        return AdapterResult(
            ok=True,
            status="confirmed",
            payload={"socket_path": sock_path, "priority": priority or "default"},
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
    ) -> AdapterResult:
        """Launch a new Claude Code worker pane with AskUserQuestion disabled."""
        try:
            if any(arg.partition("=")[0] == "--permission-mode" for arg in extra_args):
                raise SpawnPolicyError(
                    "Claude worker permission mode is fixed to acceptEdits"
                )
            argv = _build_claude_launch_argv(
                model=model, effort=effort, extra_args=extra_args
            )
            validate_spawn_args("claude", argv)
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
                harness="claude",
                env=scrubbed_env,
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
        """Check the messaging socket and ask what the session is doing now."""
        sock_path = self._resolve_socket_path(presence)
        if isinstance(sock_path, AdapterResult):
            return sock_path
        exists = Path(sock_path).exists()
        if not exists:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=f"messaging socket does not exist: {sock_path}",
                payload={"context": "unknown"},
            )
        payload = {
            "socket_path": sock_path,
            "session_id": presence.get("vendor_session_id"),
            "context": "unknown",
        }
        state = self._state_checker(presence) if self._state_checker else None
        if state:
            # Claude calls it blocked when only an answer in its pane will do.
            payload["state"] = "waiting" if state == "blocked" else state
        return AdapterResult(ok=True, status="ok", payload=payload)

    def send(
        self,
        presence: dict[str, Any],
        *,
        dispatch_id: str,
        prompt_text: str,
        mandate: str,
    ) -> AdapterResult:
        """Post a queued user message with unique [dispatch=<id>] prefix."""
        _ = mandate
        content = f"[dispatch={dispatch_id}] {prompt_text}"
        return self._post_message(presence, content=content, priority="later")

    def wake(self, presence: dict[str, Any], *, pointer: str) -> AdapterResult:
        """Post a queued wake pointer with unique [dispatch=<uuid>] prefix."""
        dispatch_id = str(uuid.uuid7())
        content = f"[dispatch={dispatch_id}] {pointer}"
        return self._post_message(presence, content=content, priority="later")

    def tail(self, presence: dict[str, Any], *, limit: int = 20) -> AdapterResult:
        """Return structured presence summary without terminal scraping."""
        res = self.check_presence(presence)
        if not res.ok:
            return res
        payload = dict(res.payload)
        payload["limit"] = limit
        payload["context"] = "unknown"
        return AdapterResult(ok=True, status="ok", payload=payload)

    def new(
        self,
        presence: dict[str, Any],
        *,
        cwd: str,
        model: str | None = None,
        effort: str | None = None,
    ) -> AdapterResult:
        """Respawn an existing worker pane with a clean Claude session."""
        pane_id = presence.get("tmux_pane")
        if not pane_id:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.INVALID_REQUEST.value,
                message="presence missing tmux_pane",
            )
        argv = _build_claude_launch_argv(model=model, effort=effort)
        try:
            self._tmux.respawn_pane(str(pane_id), cwd, argv, harness="claude")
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
        """Post an in-flight steering message with default priority (no 'later')."""
        dispatch_id = str(uuid.uuid7())
        content = f"[dispatch={dispatch_id}] {message}"
        return self._post_message(presence, content=content, priority=None)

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
        """Refuse direct compact; direct supervisor to send a handover prompt."""
        _ = presence
        base = refused_unsupported(Capability.COMPACT, self.capabilities)
        return AdapterResult(
            ok=False,
            status=base.status,
            error_code=base.error_code,
            message=(
                f"{base.message}; send a handover prompt instead "
                "(context='unknown' per ADR 0041)"
            ),
            declared_capabilities=base.declared_capabilities,
            payload={"context": "unknown", "guidance": "send a handover prompt"},
        )

    def recorded_requests(self, presence: dict[str, Any]) -> list[dict[str, Any]]:
        return self._permissions.list_pending(presence_id=presence["presence_id"])

    def pending_approvals(self, presence: dict[str, Any]) -> AdapterResult:
        """List currently held pending PermissionRequest entries for this presence."""
        presence_id = _opt_str(presence.get("presence_id"))
        pending = self._permissions.list_pending(presence_id=presence_id)
        return AdapterResult(ok=True, status="ok", payload={"pending": pending})

    def retire_on_native_answer(
        self,
        claude_state: str | Mapping[str, Any],
        *,
        presence_id: str | None = None,
        request_id: str | None = None,
    ) -> list[str]:
        """Retire a held request when claude_state reports state != 'blocked'."""
        return self._permissions.retire_on_native_answer(
            claude_state, presence_id=presence_id, request_id=request_id
        )

    def approve(
        self,
        presence: dict[str, Any],
        *,
        request_id: str,
        decision: str,
        vendor_request_id: str | None = None,
        approval_mandate: Mapping[str, Any] | None = None,
        target_path: str | None = None,
        reason: str | None = None,
        now: datetime | None = None,
    ) -> AdapterResult:
        """Single-action allow/deny via held PermissionRequest coordinator."""
        normalized = _SINGLE_ACTION_DECISIONS.get(decision)
        if normalized is None:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=(
                    f"standing or unsupported approval decision {decision!r} refused; "
                    "only single-action allow/deny is permitted"
                ),
            )
        pending = self._permissions.get(request_id)
        if pending is None or pending.state != "pending":
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=f"stale or retired request_id: {request_id}",
            )
        mandate = (
            approval_mandate
            if approval_mandate is not None
            else presence.get("approval_mandate")
        )
        effective_path = (
            (target_path or pending.target_path) if normalized == "allow" else None
        )
        violation = _validate_approval_mandate(
            mandate if isinstance(mandate, Mapping) else None,
            target_path=effective_path,
            edge_id=pending.edge_id,
            now=now or datetime.now(UTC),
        )
        if violation is not None:
            return violation
        resolved = self._permissions.resolve(
            request_id,
            decision=normalized,
            reason=reason,
            vendor_request_id=vendor_request_id,
        )
        if resolved is None:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=f"failed to resolve request_id: {request_id}",
            )
        return AdapterResult(
            ok=True,
            status="approved" if normalized == "allow" else "denied",
            payload={
                "request_id": request_id,
                "decision": normalized,
                "hookSpecificOutput": _build_hook_specific_output(
                    normalized, reason=reason
                )["hookSpecificOutput"],
            },
        )
