"""supervision-ctl CLI entry point (stdlib-only)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.client import SupervisionClient, default_socket_path
from denubis_supervision.inspection import format_inspection
from denubis_supervision.protocol import COMPACT_IO_TIMEOUT
from denubis_supervision.review_pass import DEFAULT_REVIEW_TIMEOUT, parse_review_timeout
from denubis_supervision.tmux import (
    in_headless_claude,
    is_codex_child,
    registration_target,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


def _add_session_parsers(sub: Any) -> None:
    sub.add_parser("ping", help="Check daemon liveness and epoch")
    doctor = sub.add_parser(
        "doctor", help="Check daemon environment, presences and owned processes"
    )
    doctor.add_argument(
        "--repair", action="store_true", help="Sweep dead presences and orphaned groups"
    )
    sub.add_parser("workers", help="List workers and waiting approvals")
    sub.add_parser("status", help="Return daemon status")

    reg_p = sub.add_parser("register", help="Register or upsert live caller presence")
    reg_p.add_argument("--harness", choices=("agy", "claude", "codex"), default=None)
    reg_p.add_argument("--cwd", default=None)
    reg_p.add_argument("--pane", default=None)
    reg_p.add_argument("--endpoint-kind", default=None)
    reg_p.add_argument("--endpoint-addr", default=None)
    reg_p.add_argument("--vendor-session-id", default=None)

    spawn_p = sub.add_parser("spawn", help="Spawn a worker pane in current window")
    spawn_p.add_argument("--harness", required=True, choices=("agy", "claude", "codex"))
    spawn_p.add_argument("--cwd", required=True)
    spawn_p.add_argument("--model", default=None)
    spawn_p.add_argument("--effort", default=None)
    spawn_p.add_argument("--sandbox", default=None)
    spawn_p.add_argument("--target-window", default=None)
    spawn_p.add_argument("--extra-arg", action="append", default=[])
    spawn_p.add_argument("--allow-agy-auto", action="store_true", default=False)

    bind_p = sub.add_parser("bind", help="Bind a supervisee pane to a supervisor")
    bind_p.add_argument("--instance-id", default=None)
    bind_p.add_argument("--supervisee-presence-id", default=None)
    bind_p.add_argument("--supervisee-pane", default=None)
    bind_p.add_argument("--mandate", required=True)
    bind_p.add_argument("--allowed-scope", default=None)
    bind_p.add_argument("--approval-task-statement", default=None)
    bind_p.add_argument("--approval-cwd-root", default=None)
    bind_p.add_argument("--approval-expires-at", default=None)
    bind_p.add_argument("--approval-granted-by", default=None)


def _add_control_parsers(sub: Any) -> None:
    send_p = sub.add_parser("send", help="Create a bounded dispatch on an edge")
    send_p.add_argument("--edge-id", required=True)
    send_p.add_argument("--mandate", required=True)
    send_p.add_argument("--subject", required=True)
    send_p.add_argument("--prompt", required=True)

    steer_p = sub.add_parser("steer", help="Send a mid-turn steering message")
    steer_p.add_argument("--edge-id", required=True)
    steer_p.add_argument("--message", required=True)

    int_p = sub.add_parser("interrupt", help="Interrupt the active supervisee turn")
    int_p.add_argument("--edge-id", required=True)

    cmp_p = sub.add_parser("compact", help="Compact supervisee context if supported")
    cmp_p.add_argument("--edge-id", required=True)

    new_p = sub.add_parser("new", help="Start a fresh worker session in the same pane")
    new_p.add_argument("--edge-id", required=True)
    new_p.add_argument("--cwd", required=True)
    new_p.add_argument("--model", default=None)
    new_p.add_argument("--effort", default=None)

    app_p = sub.add_parser("approve", help="Execute a single-action approval decision")
    app_p.add_argument("--mandate-id", required=True)
    app_p.add_argument("--edge-id", required=True)
    app_p.add_argument(
        "--event-id", help="Resolve the request from its permission wake"
    )
    app_p.add_argument("--request-id")
    app_p.add_argument("--tool-name")
    app_p.add_argument("--request-summary")
    app_p.add_argument(
        "--decision", required=True, choices=("accept", "decline", "escalate")
    )
    app_p.add_argument("--reason", required=True)
    app_p.add_argument("--vendor-request-id", default=None)
    app_p.add_argument(
        "--json", action="store_true", help="Return the full JSON response (default)"
    )

    retire_p = sub.add_parser(
        "retire", help="Retire an active supervision edge and clean up its worker"
    )
    retire_p.add_argument("--edge-id", required=True)
    retire_p.add_argument("--no-kill-pane", action="store_true", default=False)
    retire_p.add_argument("--reason", default="human_retired")

    wait_p = sub.add_parser(
        "wait", help="Block one-shot until the next wake-worthy event on an edge"
    )
    wait_p.add_argument("--edge-id", required=True)
    wait_p.add_argument("--once", action="store_true", default=True)
    wait_p.add_argument("--timeout", type=float, default=300.0)
    wait_p.add_argument("--after-event-id", default=None)


def _add_review_parsers(sub: Any) -> None:
    ret_p = sub.add_parser("return", help="Record a structured worker return")
    ret_p.add_argument("--dispatch-id", required=True)
    ret_p.add_argument("--summary", required=True)
    ret_p.add_argument("--artifact-manifest-sha256", required=True)
    ret_p.add_argument("--artifact-ref", action="append", default=[])
    ret_p.add_argument(
        "--findings-json",
        default=None,
        help="Optional JSON list of {path, line, quote, ...} review findings",
    )

    rev_p = sub.add_parser("review", help="Record a supervisor review disposition")
    rev_p.add_argument("--return-id", required=True)
    rev_p.add_argument("--artifact-manifest-sha256", required=True)
    rev_p.add_argument("--disposition", required=True)
    rev_p.add_argument("--demonstrated-gap", default=None)

    insp_p = sub.add_parser("inspect", help="Inspect an edge and recent events")
    insp_p.add_argument("--edge-id", required=True)
    insp_p.add_argument(
        "--json", action="store_true", help="Return the full RPC response"
    )
    insp_p.add_argument("--limit", type=int, default=20)

    tail_p = sub.add_parser("tail", help="Tail recent events for an edge")
    tail_p.add_argument("--edge-id", required=True)
    tail_p.add_argument("--limit", type=int, default=20)

    rp_p = sub.add_parser(
        "review-pass", help="Start an ephemeral cross-model review pass"
    )
    rp_p.add_argument("--target-harness", required=True)
    rp_p.add_argument("--target-model", default=None)
    rp_p.add_argument(
        "--effort",
        choices=("low", "medium", "high", "xhigh"),
        default=None,
    )
    rp_p.add_argument("--prompt", required=True)
    rp_p.add_argument("--cwd", default=None)
    rp_p.add_argument("--path", "--include", dest="path", action="append", default=[])
    rp_p.add_argument("--include-confirmed", action="store_true", default=False)
    rp_p.add_argument("--wait", action="store_true", default=False)
    rp_p.add_argument(
        "--timeout",
        type=parse_review_timeout,
        default=DEFAULT_REVIEW_TIMEOUT,
        help="Reviewer timeout in seconds (default: %(default)s)",
    )

    rr_p = sub.add_parser(
        "review-result", help="Read durable review-pass result (even after teardown)"
    )
    rr_p.add_argument("--dispatch-id", default=None)
    rr_p.add_argument("--edge-id", default=None)
    rr_p.add_argument("--pass-id", default=None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="supervision-ctl",
        description="One-shot client for supervision-daemon",
    )
    parser.add_argument(
        "--socket",
        type=Path,
        default=default_socket_path(),
        help="Path to supervision-daemon Unix socket",
    )
    parser.add_argument(
        "--caller-presence-id",
        default=None,
        help="Caller presence UUID for role-scoped authorization",
    )
    parser.add_argument(
        "--no-auto-caller",
        action="store_true",
        default=False,
        help="Disable automatic caller presence discovery from environment",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    _add_session_parsers(sub)
    _add_control_parsers(sub)
    _add_review_parsers(sub)
    return parser


def _discover_agy_env(env: Mapping[str, str]) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "caller_harness": "agy",
        "caller_endpoint_kind": "agy_agentapi",
    }
    for env_key, param_key in (
        ("ANTIGRAVITY_CONVERSATION_ID", "caller_vendor_session_id"),
        ("ANTIGRAVITY_LS_ADDRESS", "caller_endpoint_addr"),
        ("ANTIGRAVITY_CSRF_TOKEN", "antigravity_csrf_token"),
        ("ANTIGRAVITY_PROJECT_ID", "antigravity_project_id"),
    ):
        val = env.get(env_key)
        if val:
            meta[param_key] = val
    return meta


def _discover_codex_env(env: Mapping[str, str]) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "caller_harness": "codex",
        "caller_endpoint_kind": "codex_rpc",
    }
    if env.get("CODEX_THREAD_ID"):
        meta["caller_vendor_session_id"] = env["CODEX_THREAD_ID"]
    if env.get("DENUBIS_CODEX_SOCKET"):
        meta["caller_endpoint_addr"] = env["DENUBIS_CODEX_SOCKET"]
    return meta


def _discover_claude_env(env: Mapping[str, str]) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "caller_harness": "claude",
        "caller_endpoint_kind": "claude_inbox",
    }
    if env.get("CLAUDE_CODE_MESSAGING_SOCKET"):
        meta["caller_endpoint_addr"] = env["CLAUDE_CODE_MESSAGING_SOCKET"]
    return meta


def _discover_caller_env(env: Mapping[str, str]) -> dict[str, Any]:
    """Extract caller harness, session, endpoint, and RAM-only tokens from env."""
    meta: dict[str, Any] = {}
    pane = env.get("TMUX_PANE", "").strip()
    if pane:
        meta["caller_tmux_pane"] = pane
    if env.get("ANTIGRAVITY_CONVERSATION_ID") or env.get("ANTIGRAVITY_LS_ADDRESS"):
        meta.update(_discover_agy_env(env))
    elif env.get("CODEX_THREAD_ID") or env.get("DENUBIS_CODEX_SOCKET"):
        meta.update(_discover_codex_env(env))
    elif env.get("CLAUDE_CODE_MESSAGING_SOCKET") or env.get("CLAUDECODE"):
        meta.update(_discover_claude_env(env))
    if "caller_harness" in meta:
        meta["caller_cwd"] = os.path.realpath(str(Path.cwd()))
    return meta


def _codex_transcript(env: Mapping[str, str]) -> Path | None:
    thread = env.get("CODEX_THREAD_ID")
    if not thread:
        return None
    home = Path(env.get("CODEX_HOME") or Path.home() / ".codex")
    return next(home.glob(f"sessions/*/*/*/rollout-*-{thread}.jsonl"), None)


def _automatic_caller(env: Mapping[str, str]) -> dict[str, Any]:
    """Name the caller, or the pane's session when the caller is a run inside it."""
    found = _discover_caller_env(env)
    pane = found.get("caller_tmux_pane")
    if pane and (in_headless_claude(env) or is_codex_child(_codex_transcript(env))):
        # Act for the pane's session, as the MCP server does, without replacing it.
        return {"caller_harness": found.get("caller_harness"), "tmux_pane": pane}
    return found


def _build_register_params(
    args: argparse.Namespace,
    env: Mapping[str, str],
) -> dict[str, Any]:
    discovered = _discover_caller_env(env)
    harness = args.harness or discovered.get("caller_harness") or "agy"
    cwd = os.path.realpath(args.cwd or str(Path.cwd()))
    default_kind = {
        "agy": "agy_agentapi",
        "claude": "claude_inbox",
        "codex": "codex_rpc",
    }.get(harness, "none")
    params: dict[str, Any] = {
        "harness": harness,
        "project_realpath": cwd,
        **registration_target(env, args.pane),
        "endpoint_kind": args.endpoint_kind
        or discovered.get("caller_endpoint_kind")
        or default_kind,
        "endpoint_addr": args.endpoint_addr or discovered.get("caller_endpoint_addr"),
        "vendor_session_id": args.vendor_session_id
        or discovered.get("caller_vendor_session_id"),
    }
    if discovered.get("antigravity_csrf_token"):
        params["antigravity_csrf_token"] = discovered["antigravity_csrf_token"]
    if discovered.get("antigravity_project_id"):
        params["antigravity_project_id"] = discovered["antigravity_project_id"]
    return params


def _build_bind_params(args: argparse.Namespace) -> dict[str, Any]:
    params: dict[str, Any] = {
        "instance_id": args.instance_id,
        "supervisee_presence_id": args.supervisee_presence_id,
        "supervisee_pane": args.supervisee_pane,
        "mandate": args.mandate,
        "allowed_scope": args.allowed_scope,
    }
    for key in (
        "approval_task_statement",
        "approval_cwd_root",
        "approval_expires_at",
        "approval_granted_by",
    ):
        val = getattr(args, key, None)
        if val is not None:
            params[key] = val
    return params


def _build_return_params(args: argparse.Namespace) -> dict[str, Any]:
    params: dict[str, Any] = {
        "dispatch_id": args.dispatch_id,
        "summary": args.summary,
        "artifact_manifest_sha256": args.artifact_manifest_sha256,
        "artifact_refs": list(args.artifact_ref or []),
    }
    if args.findings_json is not None:
        params["findings"] = json.loads(args.findings_json)
    return params


def command_to_rpc(
    args: argparse.Namespace,
    env: Mapping[str, str] | None = None,
) -> tuple[str, dict[str, Any]]:
    resolved_env = os.environ if env is None else env
    cmd = args.command
    if cmd == "register":
        return "register_presence", _build_register_params(args, resolved_env)
    if cmd == "bind":
        return "bind_edge", _build_bind_params(args)
    if cmd == "return":
        return "record_return", _build_return_params(args)
    mapping: dict[str, tuple[str, dict[str, Any]]] = {
        "ping": ("ping", {}),
        "doctor": ("doctor", {"repair": getattr(args, "repair", False)}),
        "workers": ("list_workers", {}),
        "status": ("status", {}),
        "spawn": (
            "spawn_worker",
            {
                "harness": getattr(args, "harness", None),
                "cwd": getattr(args, "cwd", None),
                "model": getattr(args, "model", None),
                "effort": getattr(args, "effort", None),
                "sandbox": getattr(args, "sandbox", None),
                "target_window": getattr(args, "target_window", None),
                "extra_args": getattr(args, "extra_arg", []),
                "allow_agy_auto": getattr(args, "allow_agy_auto", False),
            },
        ),
        "send": (
            "create_dispatch",
            {
                "edge_id": getattr(args, "edge_id", None),
                "mandate": getattr(args, "mandate", None),
                "subject": getattr(args, "subject", None),
                "prompt_text": getattr(args, "prompt", None),
            },
        ),
        "steer": (
            "steer_edge",
            {
                "edge_id": getattr(args, "edge_id", None),
                "message": getattr(args, "message", None),
            },
        ),
        "interrupt": ("interrupt_edge", {"edge_id": getattr(args, "edge_id", None)}),
        "compact": ("compact_edge", {"edge_id": getattr(args, "edge_id", None)}),
        "new": (
            "new_session",
            {
                "edge_id": getattr(args, "edge_id", None),
                "cwd": getattr(args, "cwd", None),
                "model": getattr(args, "model", None),
                "effort": getattr(args, "effort", None),
            },
        ),
        "approve": (
            "record_approval",
            {
                "event_id": getattr(args, "event_id", None),
                "mandate_id": getattr(args, "mandate_id", None),
                "edge_id": getattr(args, "edge_id", None),
                "request_id": getattr(args, "request_id", None),
                "tool_name": getattr(args, "tool_name", None),
                "request_summary": getattr(args, "request_summary", None),
                "decision": getattr(args, "decision", None),
                "one_line_reason": getattr(args, "reason", None),
                "vendor_request_id": getattr(args, "vendor_request_id", None),
            },
        ),
        "review": (
            "review_return",
            {
                "return_id": getattr(args, "return_id", None),
                "artifact_manifest_sha256": getattr(
                    args, "artifact_manifest_sha256", None
                ),
                "disposition": getattr(args, "disposition", None),
                "demonstrated_gap": getattr(args, "demonstrated_gap", None),
            },
        ),
        "inspect": (
            "inspect_edge",
            {
                **({} if getattr(args, "json", False) else {"readable": True}),
                "edge_id": getattr(args, "edge_id", None),
                "limit": getattr(args, "limit", 20),
            },
        ),
        "tail": (
            "tail_edge",
            {
                "edge_id": getattr(args, "edge_id", None),
                "limit": getattr(args, "limit", 20),
            },
        ),
        "review-pass": (
            "review_pass",
            {
                "target_harness": getattr(args, "target_harness", None),
                "target_model": getattr(args, "target_model", None),
                "effort": getattr(args, "effort", None),
                "prompt": getattr(args, "prompt", None),
                "cwd": getattr(args, "cwd", None),
                "paths": getattr(args, "path", []),
                "include_confirmed": getattr(args, "include_confirmed", False),
                "wait": getattr(args, "wait", False),
                "timeout": getattr(args, "timeout", DEFAULT_REVIEW_TIMEOUT),
                "mandate": "review",
            },
        ),
        "review-result": (
            "review_result",
            {
                "dispatch_id": getattr(args, "dispatch_id", None),
                "edge_id": getattr(args, "edge_id", None),
                "pass_id": getattr(args, "pass_id", None),
            },
        ),
        "retire": (
            "retire_edge",
            {
                "edge_id": getattr(args, "edge_id", None),
                "kill_pane": not getattr(args, "no_kill_pane", False),
                "reason": getattr(args, "reason", "human_retired"),
            },
        ),
        "wait": (
            "wait_event",
            {
                "edge_id": getattr(args, "edge_id", None),
                "timeout": getattr(args, "timeout", 300.0),
                "after_event_id": getattr(args, "after_event_id", None),
            },
        ),
    }
    return mapping[cmd]


def _io_timeout_for_method(method: str, params: dict[str, Any]) -> float | None:
    if method in {"record_approval", "tail_edge"}:
        return 25.0
    if method == "wait_event":
        return float(params["timeout"]) + 10.0
    if method == "review_pass":
        return float(params["timeout"]) + 60.0 if params.get("wait") else 60.0
    if method in {
        "doctor",
        "spawn_worker",
        "new_session",
        "create_dispatch",
    }:
        return 30.0
    if method == "compact_edge":
        return COMPACT_IO_TIMEOUT
    return None


def _validate_approval(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    if (
        args.command == "approve"
        and not args.event_id
        and not (args.request_id and args.tool_name and args.request_summary)
    ):
        parser.error(
            "use --event-id or --request-id, --tool-name and --request-summary"
        )


def main(argv: Sequence[str] | None = None) -> int:
    """Run supervision-ctl and print the command result."""
    parser = build_parser()
    args = parser.parse_args(argv)
    _validate_approval(parser, args)
    method, params = command_to_rpc(args, os.environ)
    if not args.no_auto_caller and method != "register_presence":
        discovered = _automatic_caller(os.environ)
        for key, value in discovered.items():
            params.setdefault(key, value)
    client = SupervisionClient(args.socket)
    response = client.call(
        method,
        params,
        caller_presence_id=args.caller_presence_id,
        io_timeout=_io_timeout_for_method(method, params),
    )
    if response.ok and method == "inspect_edge" and not args.json:
        sys.stdout.write(format_inspection(response.result or {}) + "\n")
        return 0
    sys.stdout.write(json.dumps(response.to_dict(), sort_keys=True) + "\n")
    if response.ok and method == "doctor":
        return 0 if (response.result or {}).get("ok") else 1
    return 0 if response.ok else 1
