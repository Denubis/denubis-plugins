"""Approval grants and their directory limits (ADRs 0011, 0013 and 0022)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from enum import Enum, auto
from typing import Any

from denubis_supervision.adapters.base import AdapterResult, is_within_cwd_root
from denubis_supervision.protocol import ErrorCode
from denubis_supervision.store import parse_dt


class Refusal(Enum):
    MISSING = auto()
    REVOKED = auto()
    FAMILY = auto()
    TASK = auto()
    ROOT = auto()
    EXPIRY = auto()
    EXPIRED = auto()
    OUTSIDE = auto()


def _blank(value: object) -> bool:
    return not isinstance(value, str) or not value.strip()


def _revocation_or_scope_error(grant: Mapping[str, Any]) -> Refusal | None:
    if grant.get("revoked_at") is not None:
        return Refusal.REVOKED
    supervisor = grant.get("supervisor_harness")
    worker = grant.get("supervisee_harness")
    if not supervisor or not worker or supervisor == worker:
        return Refusal.FAMILY
    if _blank(grant.get("task_statement")):
        return Refusal.TASK
    if _blank(grant.get("cwd_root")):
        return Refusal.ROOT
    return None


def check_grant(
    grant: Mapping[str, Any] | None, *, now: datetime, target_path: str | None = None
) -> datetime | Refusal:
    """Return the parsed expiry of a covering grant or the reason it fails."""
    if not isinstance(grant, Mapping):
        return Refusal.MISSING
    if refusal := _revocation_or_scope_error(grant):
        return refusal
    raw = grant.get("expires_at")
    if not isinstance(raw, datetime | str):
        return Refusal.EXPIRY
    expiry = parse_dt(raw)
    if expiry <= now:
        return Refusal.EXPIRED
    if target_path is not None and not is_within_cwd_root(
        target_path, grant["cwd_root"]
    ):
        return Refusal.OUTSIDE
    return expiry


HELD_ERRORS = {
    Refusal.MISSING: "missing approval_mandate for remote approval",
    Refusal.REVOKED: "approval_mandate has been revoked",
    Refusal.TASK: "approval_mandate requires a non-empty task_statement",
    Refusal.FAMILY: "same-family approval_mandate is prohibited",
    Refusal.EXPIRY: "approval_mandate is expired",
    Refusal.EXPIRED: "approval_mandate is expired",
    Refusal.ROOT: "requested path is outside approval_mandate cwd_root",
    Refusal.OUTSIDE: "requested path is outside approval_mandate cwd_root",
}


def inactive_reason(mandate: Mapping[str, Any]) -> str | None:
    """Return the listing state for an inactive grant, or None for a live one.

    The database stores no grants invalid for reasons other than revocation
    or expiry. Treat any other refusal in memory as expired for display.
    """
    result = check_grant(mandate, now=datetime.now(UTC))
    if isinstance(result, datetime):
        return None
    return "revoked" if result is Refusal.REVOKED else "expired"


def validate_held_grant(
    mandate: Mapping[str, Any] | None,
    *,
    target_path: str | None,
    now: datetime,
    edge_id: str,
) -> AdapterResult | None:
    """Validate cross-family, active, unexpired, cwd-bounded approval_mandate."""
    if mandate and mandate.get("edge_id") != edge_id:
        return _mandate_error("approval request belongs to another edge")
    result = check_grant(mandate, target_path=target_path, now=now)
    return _mandate_error(HELD_ERRORS[result]) if isinstance(result, Refusal) else None


def _mandate_error(message: str) -> AdapterResult:
    return AdapterResult(
        ok=False,
        status="refused",
        error_code=ErrorCode.MANDATE_VIOLATION.value,
        message=message,
    )
