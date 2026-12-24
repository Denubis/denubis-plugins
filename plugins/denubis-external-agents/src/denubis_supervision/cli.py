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
from denubis_supervision.requests import OPERATIONS, Command
from denubis_supervision.review_pass import parse_review_timeout
from denubis_supervision.tmux import (
    in_headless_claude,
    is_codex_child,
    registration_target,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


def _commands() -> dict[str, tuple[str, Command]]:
    return {
        row.command.name: (method, row.command)
        for method, row in OPERATIONS.items()
        if row.command is not None
    }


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
    types = {"int": int, "float": float, "duration": parse_review_timeout}
    for _, command in sorted(_commands().values(), key=lambda pair: pair[1].order):
        child = sub.add_parser(command.name, help=command.help)
        for flags, settings in command.options:
            kwargs = settings.copy()
            if "type" in kwargs:
                kwargs["type"] = types[kwargs["type"]]
            child.add_argument(*flags, **kwargs)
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
    method, command = _commands()[args.command]
    mode = command.parameters
    if mode == "registration":
        return method, _build_register_params(args, os.environ if env is None else env)
    if mode == "binding":
        return method, _build_bind_params(args)
    if mode == "return":
        return method, _build_return_params(args)

    names = dict(command.rename)
    params = {}
    for flags, settings in command.options:
        dest = settings.get("dest", flags[0].removeprefix("--").replace("-", "_"))
        params[names.get(dest, dest)] = getattr(args, dest, settings.get("default"))
    if mode == "inspection":
        if not params.pop("json"):
            params["readable"] = True
    elif mode == "approval":
        params.pop("json")
    elif mode == "wait":
        params.pop("once")
    elif mode == "retirement":
        params["kill_pane"] = not params.pop("no_kill_pane")
    elif mode == "review":
        params["mandate"] = "review"
    return method, params


def _validate_approval(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    if not args.event_id and not (
        args.request_id and args.tool_name and args.request_summary
    ):
        parser.error(
            "use --event-id or --request-id, --tool-name and --request-summary"
        )


def main(argv: Sequence[str] | None = None) -> int:
    """Run supervision-ctl and print the command result."""
    parser = build_parser()
    args = parser.parse_args(argv)
    method, command = _commands()[args.command]
    row = OPERATIONS[method]
    if row.approval:
        _validate_approval(parser, args)
    _, params = command_to_rpc(args, os.environ)
    if not args.no_auto_caller and command.parameters != "registration":
        discovered = _automatic_caller(os.environ)
        for key, value in discovered.items():
            params.setdefault(key, value)
    client = SupervisionClient(args.socket)
    response = client.call(
        method,
        params,
        caller_presence_id=args.caller_presence_id,
        io_timeout=row.timeout(params),
    )
    if response.ok and command.parameters == "inspection" and not args.json:
        sys.stdout.write(format_inspection(response.result or {}) + "\n")
        return 0
    sys.stdout.write(json.dumps(response.to_dict(), sort_keys=True) + "\n")
    if response.ok and row.health_check:
        return 0 if (response.result or {}).get("ok") else 1
    return 0 if response.ok else 1
