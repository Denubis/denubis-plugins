"""Supervisor-facing permission data and single-line wake messages."""

import json
import re
import shlex
from datetime import datetime
from typing import Any

from denubis_supervision import schema

# Claude Code delivered Stop block reasons through 40,000 characters intact
# (live transcript and trailing word check, 2026-12-17). Count escaped ASCII
# bytes below that and agy's single Linux argument limit of 128 KiB.
MAX_STOP_BLOCK_BYTES = 32_000
ERROR_WAKE_KINDS = frozenset({"lost_sight", "hold_ended", "daemon_restart"})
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
    return _permission_message(
        header,
        bounded_request(request, header=header, event_id=event_id, edge_id=edge_id),
    )


def _permission_message(header: str, body: dict[str, Any]) -> str:
    value = (
        json.dumps(body, separators=(",", ":"))
        .replace("=", r"\u003d")
        .replace("[supervision]", r"\u005bsupervision]")
    )
    return f"{header} request={value}"


def event_approval_command(edge_id: str, mandate_id: str, event_id: str) -> str:
    return shlex.join(
        [
            "supervision-ctl",
            "approve",
            "--edge-id",
            edge_id,
            "--mandate-id",
            mandate_id,
            "--event-id",
            event_id,
            "--decision",
            "",
            "--reason",
            "",
        ]
    )


def bounded_request(
    request: dict[str, Any], *, header: str = "", event_id: str = "", edge_id: str = ""
) -> dict[str, Any]:
    """Fit one permission to the Stop envelope, keeping the command optional."""

    def fits(body: dict[str, Any]) -> bool:
        message = _permission_message(header, body)
        return (
            len(json.dumps({"decision": "block", "reason": message}))
            <= MAX_STOP_BLOCK_BYTES
        )

    mandate = request.get("mandate_id")
    if (
        event_id
        and request.get("can_answer")
        and not request.get("action")
        and mandate
        and _SAFE_TOKEN_RE.fullmatch(mandate)
    ):
        command = event_approval_command(edge_id, mandate, event_id)
        ready = request | {"approve_command": command}
        if header:
            guided = ready | {
                "after_approval": (
                    "Follow what_next in the approve result "
                    "instead of looking up the worker."
                )
            }
            if fits(guided):
                return guided
        if fits(ready):
            return ready
    if fits(request):
        return request

    # The largest common cap that fits shortens the longest strings first.
    low, high = 0, MAX_STOP_BLOCK_BYTES
    while low < high:
        mid = (low + high + 1) // 2
        if fits(_cap_worker(request, mid)):
            low = mid
        else:
            high = mid - 1
    return _cap_worker(request, low)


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
    named = (
        {"outside_paths": shorten(request["outside_paths"])}
        if "outside_paths" in request
        else {}
    )
    return {
        "action": "inspect",
        "cut_characters": omitted,
        **request,
        **named,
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
    if req.get("method") == "item/tool/requestUserInput":
        worker["questions"] = req.get("params", {}).get("questions", [])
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
