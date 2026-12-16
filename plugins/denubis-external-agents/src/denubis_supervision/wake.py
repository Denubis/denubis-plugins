"""Supervisor-facing permission data and single-line wake messages."""

import json
import re
from datetime import datetime
from typing import Any

from denubis_supervision import schema

# Claude Code delivered Stop block reasons through 40,000 characters intact
# (live transcript and trailing word check, 2026-12-17). Count escaped ASCII
# bytes below that and agy's single Linux argument limit of 128 KiB.
MAX_STOP_BLOCK_BYTES = 32_000
ERROR_WAKE_KINDS = frozenset({"lost_sight", "hold_ended"})
PERMISSION_KINDS = frozenset({"permission_request", "hold_ended"})
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:@%-]+$")


def format_wake_pointer(
    *,
    event_id: str,
    edge_id: str,
    kind: str,
    turn_id: str | None = None,
    siblings_waiting: int = 0,
    request: dict[str, Any] | None = None,
) -> str:
    """Keep the fixed header separate from permission data."""
    for name, value in (
        ("event_id", event_id),
        ("edge_id", edge_id),
        ("kind", kind),
    ):
        if not value or not _SAFE_TOKEN_RE.fullmatch(value):
            raise ValueError(f"unsafe wake pointer token for {name}: {value!r}")
    if kind not in ERROR_WAKE_KINDS and kind not in schema.EVENT_KINDS:
        raise ValueError(f"unknown event kind: {kind!r}")
    parts = [
        "[supervision]",
        f"event={event_id}",
        f"edge={edge_id}",
        f"kind={kind}",
    ]
    if turn_id is not None and not (kind == "stop" and turn_id == ""):
        if not _SAFE_TOKEN_RE.fullmatch(turn_id):
            raise ValueError(f"unsafe wake pointer token for turn_id: {turn_id!r}")
        parts.append(f"turn={turn_id}")
    if siblings_waiting:
        parts.append(f"siblings_waiting={siblings_waiting:d}")
    header = " ".join(parts)
    if kind not in PERMISSION_KINDS:
        return header
    if request is None:
        return (
            header + ' request={"can_answer":false,"reason":"request unavailable",'
            '"action":"inspect"}'
        )
    return _permission_message(header, request)


def _permission_message(header: str, request: dict[str, Any]) -> str:
    def render(body: dict[str, Any]) -> str:
        value = (
            json.dumps(body, separators=(",", ":"))
            .replace("=", r"\u003d")
            .replace("[supervision]", r"\u005bsupervision]")
        )
        return f"{header} request={value}"

    def fits(message: str) -> bool:
        return (
            len(json.dumps({"decision": "block", "reason": message}))
            <= MAX_STOP_BLOCK_BYTES
        )

    full = render(request)
    if fits(full):
        return full

    # The largest common cap that fits shortens the longest strings first.
    low, high = 0, MAX_STOP_BLOCK_BYTES
    while low < high:
        mid = (low + high + 1) // 2
        if fits(render(_cap_worker(request, mid))):
            low = mid
        else:
            high = mid - 1
    return render(_cap_worker(request, low))


def _cap_worker(request: dict[str, Any], limit: int) -> dict[str, Any]:
    omitted = 0

    def shorten(value: Any) -> Any:
        nonlocal omitted
        if isinstance(value, str):
            omitted += max(0, len(value) - limit)
            return value[:limit]
        if isinstance(value, dict):
            return {key: shorten(item) for key, item in value.items()}
        if isinstance(value, list):
            return [shorten(item) for item in value]
        return value

    worker = shorten(request.get("worker", {}))
    return {
        "action": "inspect",
        "cut_characters": omitted,
        **request,
        "worker": worker,
    }


def grant_fields(grant: dict[str, Any]) -> dict[str, Any]:
    expiry = grant["expires_at"]
    return {
        "mandate_id": grant["mandate_id"],
        "task_statement": grant["task_statement"],
        "expires_at": expiry.isoformat() if isinstance(expiry, datetime) else expiry,
    }


def permission_details(req: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
    """Project only public request fields. Never merge worker keys into the answer."""
    worker = {
        k: req[k]
        for k in ("command", "cwd", "reason", "description", "rewritten_args")
        if req.get(k) is not None
    }
    if req.get("change_source") == "watcher":
        worker["changes"] = req["changes"]
    if req.get("change_source") == "apply_patch":
        worker["patch"] = req["patch"]
    worker["tool_name"] = req.get("tool_name") or req.get("method")
    if "tool_args" in req or "tool_input" in req:
        worker["tool_input"] = req.get("tool_args", req.get("tool_input"))
    facts = {
        k: req[k]
        for k in (
            "thread_id",
            "lineage",
            "target_paths",
            "target_path",
            "approver_output",
            "change_source",
        )
        if k in req
    }
    if req.get("change_source") == "unavailable":
        facts["action"] = "inspect"
    rid = req.get("request_id")
    if rid is not None:
        facts["request_id"] = str(rid)
        if "method" in req:
            facts["vendor_request_id"] = json.dumps(rid)
    return facts | answer | {"worker": worker}


def listing_request(
    req: dict[str, Any], answer: dict[str, Any], harness: str
) -> dict[str, Any]:
    """Keep the compact workers summary and native request id."""
    summary = (
        {
            k: req[k]
            for k in ("tool_name", "tool_args", "rewritten_args", "target_path")
            if k in req
        }
        if harness in {"claude", "agy"}
        else req.get("command") or req.get("tool_name") or req.get("method")
    )
    result = {
        "request_id": req["request_id"],
        "age_seconds": req.get("age_seconds"),
        "summary": summary,
        **answer,
    }
    if harness == "codex":
        shown = ("description", "thread_id", "lineage", "target_paths")
        result.update({key: req[key] for key in shown if key in req})
    if harness == "agy" and "approver_output" in req:
        result["approver_output"] = req["approver_output"]
    return result
