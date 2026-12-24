"""supervision-ctl CLI entry point (stdlib-only)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision import mail_text, mail_view
from denubis_supervision.client import SupervisionClient, default_socket_path
from denubis_supervision.inspection import format_inspection
from denubis_supervision.requests import COMMAND_GROUPS, OPERATIONS
from denubis_supervision.review_pass import parse_review_timeout
from denubis_supervision.tmux import (
    codex_session,
    in_headless_claude,
    registration_target,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from denubis_supervision.operation import Command
    from denubis_supervision.protocol import Response


def _commands() -> dict[str, tuple[str, Command]]:
    return {
        row.command.name: (method, row.command)
        for method, row in OPERATIONS.items()
        if row.command is not None
    }


def _text_file(name: str) -> str:
    """Read an option's text from a file, or from standard input for `-`."""
    try:
        raw = sys.stdin.buffer.read() if name == "-" else Path(name).read_bytes()
        return raw.decode("utf-8")
    except FileNotFoundError:
        raise argparse.ArgumentTypeError(f"There is no file {name}.") from None
    except OSError as exc:
        raise argparse.ArgumentTypeError(
            f"{name} cannot be read: {exc.strerror}."
        ) from None
    except UnicodeDecodeError:
        source = "Standard input" if name == "-" else name
        raise argparse.ArgumentTypeError(f"{source} is not UTF-8 text.") from None


_OPTION_TYPES = {
    "int": int,
    "float": float,
    "duration": parse_review_timeout,
    "text file": _text_file,
}


def _add_options(parser: argparse.ArgumentParser, command: Command) -> None:
    either: dict[str, Any] = {}
    for flags in command.one_of:
        group = parser.add_mutually_exclusive_group(required=True)
        either |= dict.fromkeys(flags, group)
    for flags, settings in command.options:
        kwargs = settings.copy()
        if "type" in kwargs:
            kwargs["type"] = _OPTION_TYPES[kwargs["type"]]
        either.get(flags[0], parser).add_argument(*flags, **kwargs)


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
    parser.set_defaults(json=False)
    sub = parser.add_subparsers(dest="command", required=True)
    commands = {command.name: command for _, command in _commands().values()}
    groups = {}
    for name, text in COMMAND_GROUPS.items():
        # The word may be a command of its own. A later word then replaces it.
        own = commands.pop(name, None)
        begins = sub.add_parser(name, help=text, description=own.help if own else None)
        if own is not None:
            begins.set_defaults(command=name)
            _add_options(begins, own)
        groups[name] = begins.add_subparsers(metavar="COMMAND", required=own is None)
    for command in commands.values():
        group, _, word = command.name.rpartition(" ")
        child = groups.get(group, sub).add_parser(word, help=command.help)
        child.set_defaults(command=command.name)
        _add_options(child, command)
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
    if env.get("CLAUDE_CODE_SESSION_ID"):
        meta["caller_vendor_session_id"] = env["CLAUDE_CODE_SESSION_ID"]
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
    if pane and (
        in_headless_claude(env) or codex_session(_codex_transcript(env)) == "other"
    ):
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
    if args.allow_cross_window:
        params["allow_cross_window"] = True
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
    mode = command.builder
    if mode == "registration":
        return method, _build_register_params(args, os.environ if env is None else env)
    if mode == "binding":
        return method, _build_bind_params(args)
    if mode == "return":
        return method, _build_return_params(args)

    names = dict(command.rename)
    params: dict[str, Any] = dict(OPERATIONS[method].defaults)
    for flags, settings in command.options:
        dest = settings.get("dest", flags[0].removeprefix("--").replace("-", "_"))
        if dest in command.local:
            continue
        value = getattr(args, dest, settings.get("default"))
        params[names.get(dest, dest)] = value
    if command.inspection and not args.json:
        params["readable"] = True
    return method, params


def _check_options(
    parser: argparse.ArgumentParser, args: argparse.Namespace, *, approval: bool
) -> None:
    """Refuse options that are each allowed, but not together."""
    if approval and not (
        args.event_id or (args.request_id and args.tool_name and args.request_summary)
    ):
        parser.error(
            "use --event-id or --request-id, --tool-name and --request-summary"
        )
    # In `mail --all read` the later word has replaced the command that takes it.
    if args.command != "mail" and getattr(args, "closed_too", False):
        parser.error(f"--all is not an option of `{args.command}`")


def _shown(response: Response, command: Command, args: argparse.Namespace) -> str:
    if response.ok and command.inspection and not args.json:
        return format_inspection(response.result or {})
    if command.as_tool:
        return json.dumps(response.tool_payload(), ensure_ascii=False, sort_keys=True)
    return json.dumps(response.to_dict(), sort_keys=True)


def _reads_as_human(response: Response, args: argparse.Namespace) -> bool:
    """Whether the service, which finds out who calls, says that the human reads."""
    error, result = response.error, response.result or {}
    reader = (result if error is None else error.details).get("reader")
    return reader == mail_text.HUMAN.address and not args.json


def _show_human(response: Response, command: Command, params: dict[str, Any]) -> None:
    size = shutil.get_terminal_size()
    if response.error is not None:
        refusal = mail_view.refusal(response.error.message, width=size.columns)
        sys.stderr.write(refusal + "\n")
        return
    now = datetime.now(UTC)
    text = mail_view.shown(
        command.name, params, response.result or {}, size=size, now=now
    )
    sys.stdout.write(text + "\n")


def main(argv: Sequence[str] | None = None) -> int:
    """Run supervision-ctl and print the command result."""
    parser = build_parser()
    args = parser.parse_args(argv)
    method, command = _commands()[args.command]
    row = OPERATIONS[method]
    _check_options(parser, args, approval=row.approval)
    _, params = command_to_rpc(args, os.environ)
    if not args.no_auto_caller and command.builder != "registration":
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
    if command.as_tool and _reads_as_human(response, args):
        _show_human(response, command, params)
    else:
        sys.stdout.write(_shown(response, command, args) + "\n")
    if response.ok and row.health_check:
        return 0 if (response.result or {}).get("ok") else 1
    return 0 if response.ok else 1
