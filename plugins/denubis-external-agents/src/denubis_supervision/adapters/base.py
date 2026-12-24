"""Adapter protocol and capability negotiation primitives."""

from __future__ import annotations

import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.tmux import CommandRunner, TmuxError

if TYPE_CHECKING:
    from collections.abc import Iterable


def adapter_result_to_dict(result: Any) -> dict[str, Any]:
    if hasattr(result, "to_dict"):
        return dict(result.to_dict())
    if isinstance(result, Mapping):
        return dict(result)
    return {"ok": True, "status": "ok", "payload": {"result": result}}


def safe_adapter_query(
    fn: Any, presence: dict[str, Any], **kwargs: Any
) -> tuple[bool, dict[str, Any], str | None]:
    try:
        res = fn(presence, **kwargs)
    except Exception as exc:
        return False, {}, str(exc)
    raw_payload = getattr(res, "payload", None)
    payload = dict(raw_payload) if isinstance(raw_payload, Mapping) else {}
    if getattr(res, "ok", False):
        return True, payload, None
    msg = getattr(res, "message", None)
    startup = payload if payload.get("startup_blocker") else {}
    return False, startup, str(msg) if msg else "live query failed"


def reported_state(said: Mapping[str, Any]) -> str | None:
    """Say what a session is doing, from what `check_presence` reports of it."""
    if "waitingOnApproval" in said.get("active_flags", ()):
        return "waiting"
    return {"active": "running", "idle": "idle"}.get(
        said.get("thread_status"), said.get("state")
    )


def require_adapter(adapters: Mapping[str, Any], harness: str) -> Any:
    adapter = adapters.get(harness)
    if adapter is None:
        raise ProtocolError(
            ErrorCode.UNSUPPORTED_CAPABILITY,
            f"no live adapter registered for harness: {harness}",
        )
    return adapter


def is_within_cwd_root(target_path: str, cwd_root: str) -> bool:
    """A grant covers its root and temporary directories after symlink resolution."""
    temporary = (Path("/") / "tmp", Path("/") / "var" / "tmp", tempfile.gettempdir())
    try:
        target = Path(target_path).expanduser().resolve()
        return any(
            target.is_relative_to(Path(root).expanduser().resolve())
            for root in (cwd_root, *temporary)
        )
    except ValueError, OSError, RuntimeError:
        return False


class Capability(StrEnum):
    """Declared universal and optional capabilities for harness adapters."""

    PRESENCE = "presence"
    SEND = "send"
    WAKE = "wake"
    STATUS = "status"
    TAIL = "tail"
    NEW = "new"
    STEER = "steer"
    INTERRUPT = "interrupt"
    COMPACT = "compact"
    APPROVE = "approve"
    QUOTA = "quota"
    CONTEXT = "context"


UNIVERSAL_CAPABILITIES: frozenset[Capability] = frozenset(
    {
        Capability.PRESENCE,
        Capability.SEND,
        Capability.WAKE,
        Capability.STATUS,
        Capability.TAIL,
        Capability.NEW,
    }
)


@dataclass(frozen=True)
class AdapterResult:
    """Structured outcome returned by every adapter operation."""

    ok: bool
    status: str
    payload: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    message: str | None = None
    declared_capabilities: tuple[str, ...] = ()
    busy: bool = False

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "ok": self.ok,
            "status": self.status,
            "payload": self.payload,
        }
        if self.error_code is not None:
            result["error_code"] = self.error_code
        if self.message is not None:
            result["message"] = self.message
        if self.declared_capabilities:
            result["declared_capabilities"] = list(self.declared_capabilities)
        return result


def interrupt_pane(presence: Mapping[str, Any], runner: CommandRunner) -> AdapterResult:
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
        runner(("tmux", "send-keys", "-t", str(pane_id), "Escape"))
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


def refused_unsupported(
    capability: Capability,
    declared: Iterable[Capability],
) -> AdapterResult:
    """Return an explicit refused (unsupported_capability) result."""
    declared_names = tuple(sorted(cap.value for cap in declared))
    return AdapterResult(
        ok=False,
        status="refused",
        error_code=ErrorCode.UNSUPPORTED_CAPABILITY.value,
        message=f"adapter does not support capability '{capability.value}'",
        declared_capabilities=declared_names,
    )


def refused_compaction(declared: Iterable[Capability]) -> AdapterResult:
    """Refuse to compact, and say how to give the worker an empty context instead."""
    refused = refused_unsupported(Capability.COMPACT, declared)
    instead = "ask for a handover, wait until it is written, then use `new`"
    return replace(
        refused,
        message=f"{refused.message}; {instead}",
        payload={"context": "unknown", "guidance": instead},
    )


def still_compacting(limit: float, payload: dict[str, Any]) -> AdapterResult:
    """Return the result of a compaction that has outlasted the adapter's wait."""
    return AdapterResult(
        ok=True,
        status="running",
        payload=payload,
        message=(
            f"compaction is still running after {limit:g} seconds; "
            "inspect the worker before sending it work"
        ),
    )


@runtime_checkable
class Adapter(Protocol):
    """Contract implemented by Codex, Antigravity, and Claude harness adapters."""

    harness: str
    capabilities: frozenset[Capability]

    def check_presence(self, presence: dict[str, Any]) -> AdapterResult: ...

    def send(
        self,
        presence: dict[str, Any],
        *,
        dispatch_id: str,
        prompt_text: str,
        mandate: str,
    ) -> AdapterResult: ...

    def wake(self, presence: dict[str, Any], *, pointer: str) -> AdapterResult: ...

    def tail(self, presence: dict[str, Any], *, limit: int = 20) -> AdapterResult: ...

    def new(
        self,
        presence: dict[str, Any],
        *,
        cwd: str,
        model: str | None = None,
        effort: str | None = None,
    ) -> AdapterResult: ...

    def steer(self, presence: dict[str, Any], *, message: str) -> AdapterResult: ...

    def interrupt(self, presence: dict[str, Any]) -> AdapterResult: ...

    def compact(self, presence: dict[str, Any]) -> AdapterResult: ...

    def approve(
        self,
        presence: dict[str, Any],
        *,
        request_id: str,
        decision: str,
        vendor_request_id: str | None = None,
    ) -> AdapterResult: ...
