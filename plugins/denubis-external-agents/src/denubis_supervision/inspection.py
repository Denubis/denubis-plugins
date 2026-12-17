"""Plain supervision-ctl inspection. Only the renderer creates physical lines."""

import json
import shlex
from typing import Any

from denubis_supervision.wake import event_approval_command


def _display(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=True)
    if isinstance(value, str):
        text = text[1:-1]
    return text.replace("supervision-ctl", r"supervision\u002dctl")


def _approval(edge: str, pane: str, req: dict[str, Any]) -> str:
    if not req.get("can_answer"):
        reason = _display(req.get("reason", "unavailable"))
        return f"  Can answer: no ({reason}) | pane {pane}"
    ids = {
        "edge-id": edge,
        "mandate-id": req["mandate_id"],
        "request-id": req["request_id"],
    }
    for key in ("event_id", "vendor_request_id"):
        if key in req:
            ids[key.replace("_", "-")] = req[key]
    if any(not str(value).isprintable() for value in ids.values()):
        return f"  Cannot print approval command: non-printable id | pane {pane}"
    if "event_id" in req:
        return event_approval_command(edge, req["mandate_id"], req["event_id"])
    tool = _display(req["worker"]["tool_name"])
    args = " ".join(
        f"--{key}={shlex.quote(str(value))}"
        for key, value in {**ids, "tool-name": tool, "request-summary": tool}.items()
    )
    return f"supervision-ctl approve {args} --decision='' --reason=''"


def _fields(label: str, value: Any) -> list[str]:
    if isinstance(value, dict) and value:
        return [
            line
            for key, item in value.items()
            for line in _fields(f"{label}.{_display(key)}", item)
        ]
    if isinstance(value, list) and value:
        return [line for item in value for line in _fields(label, item)]
    return [f"  {label}: {_display(value)}"]


def _request_lines(req: dict[str, Any]) -> list[str]:
    worker = req["worker"]
    lines = [f"Request {_display(req['request_id'])}"]
    for key, label in (
        ("tool_name", "Tool"),
        ("command", "Command"),
        ("questions", "Questions"),
        ("cwd", "Directory"),
        ("description", "Description"),
        ("tool_input", "Input"),
        ("rewritten_args", "Rewritten"),
        ("patch", "Patch"),
        ("reason", "Worker reason"),
    ):
        if key in worker:
            lines.extend(_fields(label, worker[key]))
    for change in worker.get("changes", []):
        lines.extend(_fields("File", change["path"]))
        lines.extend(_fields("Change", change["kind"]["type"]))
        if move := change["kind"].get("move_path"):
            lines.extend(_fields("Move to", move))
        lines.extend(_fields("Diff", change["diff"]))
    for key, label in (
        ("target_path", "Target"),
        ("target_paths", "Target"),
        ("outside_paths", "Outside paths"),
        ("thread_id", "Thread"),
        ("lineage", "Lineage"),
        ("change_source", "Change source"),
        ("approver_output", "Approver"),
    ):
        if req.get(key) is not None:
            lines.extend(_fields(label, req[key]))
    if req.get("can_answer"):
        lines.append("  Can answer: yes")
    return lines


def _state(result: dict[str, Any]) -> str:
    if (result.get("edge") or {}).get("retired_at"):
        return "retired"
    if result.get("lost_sight"):
        return "lost sight"
    if result.get("pending_approvals"):
        return "waiting"
    live = result.get("live_status") or {}
    metadata = live.get("metadata")
    if isinstance(metadata, dict):
        live = metadata | live
    for key in ("startup_blocker", "thread_status", "state", "status", "context"):
        if live.get(key):
            return _display(live[key])
    return "unknown"


def _event(event: dict[str, Any]) -> str:
    payload = event.get("payload_json") or {}
    fields = (
        event.get("received_at"),
        event.get("kind"),
        payload.get("hook_event")
        or payload.get("hook_event_name")
        or payload.get("hookEventName"),
        payload.get("tool_name") or payload.get("method"),
    )
    return "  " + " ".join(_display(x or "-") for x in fields)


def format_inspection(result: dict[str, Any]) -> str:
    edge = result.get("edge") or {}
    worker = _display(result.get("worker") or edge.get("supervisee_presence_id") or "-")
    harness = _display(edge.get("supervisee_harness") or "-")
    pane = _display(result.get("pane") or "unknown")
    lines = [f"Worker {worker} | {harness} | pane {pane} | {_state(result)}"]
    if result.get("live_error"):
        lines.append(f"Live error {_display(result['live_error'])}")
    if not result.get("grants"):
        lines.append("Grant none")
    for grant in result.get("grants", []):
        lines.append(
            f"Grant {_display(grant['mandate_id'])} ({_display(grant['state'])})"
            f" | root {_display(grant['cwd_root'])}"
            f" | expires {_display(grant['expires_at'])}"
        )
    pending = result.get("pending_approvals")
    if pending is None or result.get("lost_sight"):
        lines.append("Waiting requests unavailable")
    elif not pending:
        lines.append("No waiting requests")
    for req in pending or []:
        lines.extend(_request_lines(req))
        lines.append(_approval(edge["edge_id"], pane, req))
    lines.append("Recent events")
    lines.extend(_event(event) for event in result.get("events", [])[:3])
    return "\n".join(lines)
