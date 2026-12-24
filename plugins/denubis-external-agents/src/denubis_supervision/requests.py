"""RPC dispatch, caller policy and client interfaces. Never import the daemon here."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import Any, Literal

from denubis_supervision.protocol import COMPACT_IO_TIMEOUT
from denubis_supervision.tmux import HOOK_PANE_TIMEOUT, PANE_TIMEOUT

DEFAULT_IO_TIMEOUT = 5.0
DEFAULT_REVIEW_TIMEOUT = 1800.0
APPROVAL_INPUT = "Supply either event_id or request_id, tool_name and request_summary."


class Caller(Enum):
    # Use when caller metadata may register or refresh the calling session.
    REGISTER_IF_KNOWN = auto()
    # Use when the request names another presence and must preserve the caller.
    EXISTING_TARGET = auto()
    # Use for listings that require a verified caller without changing session state.
    CONFIRMED = auto()
    # Use for diagnostics that must still run when tmux is unavailable.
    BEST_EFFORT = auto()
    # Use when the service must find the session itself. Nothing is registered.
    CALLING_PROCESS = auto()


type Option = tuple[tuple[str, ...], dict[str, Any]]


def option(*flags: str, **settings: Any) -> Option:
    return flags, settings


# What `--help` says of a word that begins several commands.
COMMAND_GROUPS = {"mail": "Write to other agent sessions, and read your mail"}


@dataclass(frozen=True)
class Command:
    # One word, or two with the first in `COMMAND_GROUPS`.
    name: str
    help: str
    options: tuple[Option, ...] = ()
    builder: Literal["registration", "binding", "return"] | None = None
    local: tuple[str, ...] = ()
    inspection: bool = False
    rename: tuple[tuple[str, str], ...] = ()
    # Of the flags in each group, exactly one is given.
    one_of: tuple[tuple[str, ...], ...] = ()
    # Print what the tool gives its model, without the envelope of the socket.
    as_tool: bool = False


@dataclass(frozen=True)
class Operation:
    handler: str
    arguments: Literal["keywords", "mapping", "none", "caller"] = "keywords"
    pass_caller: bool = False
    caller: Caller = Caller.REGISTER_IF_KNOWN
    read_only: bool = False
    forward_identity: bool = False
    fallback_pane: bool = False
    reviewer_allowed: bool = False
    large_reply: bool = False
    pane_timeout: float = PANE_TIMEOUT
    health_check: bool = False
    approval: bool = False
    harness_field: str | None = None
    # A default wait leaves the transport's configured timeout in force.
    wait: float = DEFAULT_IO_TIMEOUT
    timeout_margin: float | None = None
    review_timeout: bool = False
    # The client names the message, and sends it again when no answer comes.
    names_message: bool = False
    # The request by which the client confirms that it holds the messages it asked for.
    confirm_with: str | None = None
    command: Command | None = None
    tool: dict[str, Any] | None = None
    defaults: tuple[tuple[str, str], ...] = ()

    def timeout(self, params: dict[str, Any]) -> float | None:
        if self.timeout_margin is not None and (
            not self.review_timeout or params.get("wait")
        ):
            return float(params["timeout"]) + self.timeout_margin
        return None if self.wait == DEFAULT_IO_TIMEOUT else self.wait


# Unknown verbs still undergo caller resolution and permission checks before refusal.
UNKNOWN = Operation("")
OPERATIONS = {
    "ping": Operation(
        "_handle_ping",
        arguments="none",
        read_only=True,
        command=Command("ping", "Check daemon liveness and epoch"),
    ),
    "doctor": Operation(
        "doctor",
        caller=Caller.BEST_EFFORT,
        health_check=True,
        wait=30,
        command=Command(
            "doctor",
            "Check daemon environment, presences and owned processes",
            (
                option(
                    "--repair",
                    action="store_true",
                    help="Sweep dead presences and orphaned groups",
                ),
            ),
        ),
        tool={
            "name": "supervision_doctor",
            "description": "Check supervision health or run the startup sweep.",
            "inputSchema": {
                "type": "object",
                "properties": {"repair": {"type": "boolean", "default": False}},
            },
        },
    ),
    "list_workers": Operation(
        "list_workers",
        arguments="caller",
        caller=Caller.CONFIRMED,
        read_only=True,
        wait=30,
        command=Command("workers", "List workers and waiting approvals"),
        tool={
            "name": "supervision_workers",
            "annotations": {"readOnlyHint": True},
            "description": (
                "List active workers, requests and approval authority. "
                "unlinked_panes cannot distinguish panes you spawned from panes "
                "a human opened and you bound. Close only panes you spawned."
            ),
            "inputSchema": {"type": "object", "properties": {}},
        },
    ),
    "status": Operation(
        "_handle_status",
        arguments="none",
        read_only=True,
        command=Command("status", "Return daemon status"),
        tool={
            "name": "supervision_status",
            "annotations": {"readOnlyHint": True},
            "description": "Return supervision daemon epoch and status.",
            "inputSchema": {"type": "object", "properties": {}},
        },
    ),
    "register_presence": Operation(
        "register_presence",
        pane_timeout=HOOK_PANE_TIMEOUT,
        forward_identity=True,
        reviewer_allowed=True,
        command=Command(
            "register",
            "Register or upsert live caller presence",
            (
                option("--harness", choices=("agy", "claude", "codex"), default=None),
                option("--cwd", default=None),
                option("--pane", default=None),
                option("--endpoint-kind", default=None),
                option("--endpoint-addr", default=None),
                option("--vendor-session-id", default=None),
            ),
            builder="registration",
        ),
    ),
    "spawn_worker": Operation(
        "workers.handle_spawn_worker",
        arguments="mapping",
        pass_caller=True,
        forward_identity=True,
        fallback_pane=True,
        harness_field="caller_harness",
        wait=30,
        command=Command(
            "spawn",
            "Spawn a worker pane in current window",
            (
                option("--harness", required=True, choices=("agy", "claude", "codex")),
                option("--cwd", required=True),
                option("--model", default=None),
                option("--effort", default=None),
                option("--sandbox", default=None),
                option("--target-window", default=None),
                option("--allow-agy-auto", action="store_true", default=False),
            ),
        ),
        tool={
            "name": "supervision_spawn",
            "description": "Spawn a new worker pane in the current tmux window.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "harness": {"type": "string"},
                    "cwd": {"type": "string"},
                    "model": {"type": "string"},
                    "effort": {"type": "string"},
                },
                "required": ["harness", "cwd"],
            },
        },
    ),
    "bind_edge": Operation(
        "binding.handle_bind_edge",
        arguments="mapping",
        pass_caller=True,
        forward_identity=True,
        fallback_pane=True,
        harness_field="caller_harness",
        command=Command(
            "bind",
            "Bind a supervisee pane to a supervisor",
            (
                option("--instance-id", default=None),
                option("--supervisee-presence-id", default=None),
                option("--supervisee-pane", default=None),
                option("--mandate", required=True),
                option("--allowed-scope", default=None),
                option("--approval-task-statement", default=None),
                option("--approval-cwd-root", default=None),
                option("--approval-expires-at", default=None),
                option("--approval-granted-by", default=None),
                option(
                    "--allow-cross-window",
                    action="store_true",
                    default=False,
                    help=(
                        "Bind an existing pane in another window on this tmux server "
                        "only on explicit human request for meta-supervision"
                    ),
                ),
            ),
            builder="binding",
        ),
        tool={
            "name": "supervision_bind",
            "description": "Bind a live supervisee pane to a supervisor instance.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "instance_id": {"type": "string"},
                    "supervisee_presence_id": {"type": "string"},
                    "supervisee_pane": {"type": "string"},
                    "mandate": {"type": "string"},
                    "allowed_scope": {"type": "string"},
                    "allow_cross_window": {
                        "type": "boolean",
                        "description": (
                            "Explicit opt-in for human-requested cross-window "
                            "meta-supervision on the same tmux server (default false)."
                        ),
                    },
                    "approval_mandate": {
                        "type": "object",
                        "properties": {
                            "task_statement": {"type": "string"},
                            "cwd_root": {"type": "string"},
                            "expires_at": {"type": "string"},
                        },
                        "required": ["task_statement", "cwd_root", "expires_at"],
                    },
                },
                "required": ["mandate"],
            },
        },
    ),
    "create_dispatch": Operation(
        "dispatches.create_dispatch",
        wait=30,
        command=Command(
            "send",
            "Create a bounded dispatch on an edge",
            (
                option("--edge-id", required=True),
                option("--mandate", required=True),
                option("--subject", required=True),
                option("--prompt", required=True),
            ),
            rename=(("prompt", "prompt_text"),),
        ),
        tool={
            "name": "supervision_send",
            "description": "Send a bounded dispatch on an active supervision edge.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "edge_id": {"type": "string"},
                    "mandate": {"type": "string"},
                    "subject": {"type": "string"},
                    "prompt_text": {"type": "string"},
                },
                "required": ["edge_id", "mandate", "subject", "prompt_text"],
            },
        },
    ),
    "steer_edge": Operation(
        "workers.handle_steer_edge",
        arguments="mapping",
        command=Command(
            "steer",
            "Send a mid-turn steering message",
            (
                option("--edge-id", required=True),
                option("--message", required=True),
            ),
        ),
        tool={
            "name": "supervision_steer",
            "description": "Send a steering message to an active supervisee.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "edge_id": {"type": "string"},
                    "message": {"type": "string"},
                },
                "required": ["edge_id", "message"],
            },
        },
    ),
    "interrupt_edge": Operation(
        "workers.handle_interrupt_edge",
        arguments="mapping",
        command=Command(
            "interrupt",
            "Interrupt the active supervisee turn",
            (option("--edge-id", required=True),),
        ),
        tool={
            "name": "supervision_interrupt",
            "description": "Interrupt an active supervisee without scraping.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "edge_id": {"type": "string"},
                },
                "required": ["edge_id"],
            },
        },
    ),
    "compact_edge": Operation(
        "workers.handle_compact_edge",
        arguments="mapping",
        wait=COMPACT_IO_TIMEOUT,
        command=Command(
            "compact",
            "Compact supervisee context if supported",
            (option("--edge-id", required=True),),
        ),
        tool={
            "name": "supervision_compact",
            "description": "Compact supervisee context where supported (Codex/agy).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "edge_id": {"type": "string"},
                },
                "required": ["edge_id"],
            },
        },
    ),
    "new_session": Operation(
        "workers.handle_new_session",
        arguments="mapping",
        wait=30,
        command=Command(
            "new",
            "Start a fresh worker session in the same pane",
            (
                option("--edge-id", required=True),
                option("--cwd", required=True),
                option("--model", default=None),
                option("--effort", default=None),
            ),
        ),
        tool={
            "name": "supervision_new",
            "description": "Start a fresh session in an existing worker pane.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "edge_id": {"type": "string"},
                    "cwd": {"type": "string"},
                    "model": {"type": "string"},
                    "effort": {"type": "string"},
                },
                "required": ["edge_id", "cwd"],
            },
        },
    ),
    "record_approval": Operation(
        "record_approval_decision",
        large_reply=True,
        approval=True,
        wait=30,
        command=Command(
            "approve",
            "Execute a single-action approval decision",
            (
                option("--mandate-id", required=True),
                option("--edge-id", required=True),
                option(
                    "--event-id", help="Resolve the request from its permission wake"
                ),
                option("--request-id"),
                option("--tool-name"),
                option("--request-summary"),
                option(
                    "--decision",
                    required=True,
                    choices=("accept", "decline", "escalate"),
                ),
                option("--reason", required=True),
                option("--vendor-request-id", default=None),
                option(
                    "--json",
                    action="store_true",
                    help="Return the full JSON response (default)",
                ),
            ),
            local=("json",),
            rename=(("reason", "one_line_reason"),),
        ),
        tool={
            "name": "supervision_approve",
            "description": (
                f"Record a single-action approval decision. {APPROVAL_INPUT}"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "mandate_id": {"type": "string"},
                    "edge_id": {"type": "string"},
                    "event_id": {"type": "string"},
                    "request_id": {"type": "string"},
                    "tool_name": {"type": "string"},
                    "request_summary": {"type": "string"},
                    "decision": {"type": "string"},
                    "one_line_reason": {"type": "string"},
                    "vendor_request_id": {"type": "string"},
                    "post_approval_message": {"type": "string"},
                },
                "required": [
                    "mandate_id",
                    "edge_id",
                    "decision",
                    "one_line_reason",
                ],
            },
        },
    ),
    "retire_edge": Operation(
        "workers.handle_retire_edge",
        arguments="mapping",
        command=Command(
            "retire",
            "Retire an active supervision edge and clean up its worker",
            (
                option("--edge-id", required=True),
                option(
                    "--no-kill-pane",
                    dest="kill_pane",
                    action="store_false",
                    default=True,
                ),
                option("--reason", default="human_retired"),
            ),
        ),
        tool={
            "name": "supervision_retire",
            "description": (
                "Retire a supervision edge, stop its watcher, terminate its worker "
                "server, and optionally close its tmux pane."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "edge_id": {"type": "string"},
                    "kill_pane": {"type": "boolean", "default": True},
                    "reason": {"type": "string"},
                },
                "required": ["edge_id"],
            },
        },
    ),
    "wait_event": Operation(
        "wait_event",
        read_only=True,
        timeout_margin=10,
        command=Command(
            "wait",
            "Block one-shot until the next wake-worthy event on an edge",
            (
                option("--edge-id", required=True),
                option("--once", action="store_true", default=True),
                option("--timeout", type="float", default=300.0),
                option("--after-event-id", default=None),
            ),
            local=("once",),
        ),
    ),
    "record_return": Operation(
        "dispatches.record_return",
        pass_caller=True,
        reviewer_allowed=True,
        command=Command(
            "return",
            "Record a structured worker return",
            (
                option("--dispatch-id", required=True),
                option("--summary", required=True),
                option("--artifact-manifest-sha256", required=True),
                option("--artifact-ref", action="append", default=[]),
                option(
                    "--findings-json",
                    default=None,
                    help=(
                        "Optional JSON list of {path, line, quote, ...} review findings"
                    ),
                ),
            ),
            builder="return",
        ),
        tool={
            "name": "supervision_return",
            "description": "Record a structured worker return for a dispatch.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "dispatch_id": {"type": "string"},
                    "summary": {"type": "string"},
                    "artifact_manifest_sha256": {"type": "string"},
                    "artifact_refs": {"type": "array", "items": {"type": "string"}},
                    "vendor_turn_id": {"type": "string"},
                    "findings": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string"},
                                "line": {"type": "integer"},
                                "quote": {"type": "string"},
                            },
                            "required": ["path", "line", "quote"],
                        },
                    },
                },
                "required": ["dispatch_id", "summary", "artifact_manifest_sha256"],
            },
        },
    ),
    "review_return": Operation(
        "dispatches.review_return",
        command=Command(
            "review",
            "Record a supervisor review disposition",
            (
                option("--return-id", required=True),
                option("--artifact-manifest-sha256", required=True),
                option("--disposition", required=True),
                option("--demonstrated-gap", default=None),
            ),
        ),
        tool={
            "name": "supervision_review",
            "description": "Record a supervisor review disposition for a return.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "return_id": {"type": "string"},
                    "artifact_manifest_sha256": {"type": "string"},
                    "disposition": {"type": "string"},
                    "demonstrated_gap": {"type": "string"},
                },
                "required": ["return_id", "artifact_manifest_sha256", "disposition"],
            },
        },
    ),
    "inspect_edge": Operation(
        "listing.inspect_edge",
        arguments="mapping",
        read_only=True,
        large_reply=True,
        wait=30,
        command=Command(
            "inspect",
            "Inspect an edge and recent events",
            (
                option("--edge-id", required=True),
                option(
                    "--json", action="store_true", help="Return the full RPC response"
                ),
                option("--limit", type="int", default=20),
            ),
            local=("json",),
            inspection=True,
        ),
        tool={
            "name": "supervision_inspect",
            "description": "Inspect an active supervision edge and recent events.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "edge_id": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["edge_id"],
            },
        },
    ),
    "tail_edge": Operation(
        "listing.tail_edge",
        arguments="mapping",
        read_only=True,
        large_reply=True,
        wait=25,
        command=Command(
            "tail",
            "Tail recent events for an edge",
            (
                option("--edge-id", required=True),
                option("--limit", type="int", default=20),
            ),
        ),
        tool={
            "name": "supervision_tail",
            "description": "Tail recent structured events for a supervision edge.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "edge_id": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["edge_id"],
            },
        },
    ),
    "review_pass": Operation(
        "review_runs.review_pass",
        arguments="mapping",
        pass_caller=True,
        harness_field="supervisor_harness",
        wait=600,
        timeout_margin=60,
        review_timeout=True,
        defaults=(("mandate", "review"),),
        command=Command(
            "review-pass",
            "Start an ephemeral cross-model review pass",
            (
                option("--target-harness", required=True),
                option("--target-model", default=None),
                option(
                    "--effort", choices=("low", "medium", "high", "xhigh"), default=None
                ),
                option("--prompt", required=True),
                option("--cwd", default=None),
                option("--path", "--include", dest="path", action="append", default=[]),
                option("--include-confirmed", action="store_true", default=False),
                option("--wait", action="store_true", default=False),
                option(
                    "--timeout",
                    type="duration",
                    default=DEFAULT_REVIEW_TIMEOUT,
                    help="Reviewer timeout in seconds (default: %(default)s)",
                ),
            ),
            rename=(("path", "paths"),),
        ),
        tool={
            "name": "supervision_review_pass",
            "description": (
                "Spawn an ephemeral review-mandate worker pass, collect its return, "
                "and tear down the worker pane."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "target_harness": {"type": "string"},
                    "supervisor_harness": {
                        "type": "string",
                        "enum": ["claude", "codex", "agy"],
                    },
                    "target_model": {"type": "string"},
                    "effort": {
                        "type": "string",
                        "enum": ["low", "medium", "high", "xhigh"],
                    },
                    "prompt": {"type": "string"},
                    "paths": {"type": "array", "items": {"type": "string"}},
                    "include_confirmed": {"type": "boolean"},
                    "wait": {"type": "boolean"},
                    "timeout": {
                        "type": "number",
                        "default": DEFAULT_REVIEW_TIMEOUT,
                        "exclusiveMinimum": 0,
                    },
                    "cwd": {"type": "string"},
                    "mandate": {"type": "string", "default": "review"},
                },
                "required": ["target_harness", "prompt"],
            },
        },
    ),
    "review_result": Operation(
        "get_review_result",
        read_only=True,
        command=Command(
            "review-result",
            "Read durable review-pass result (even after teardown)",
            (
                option("--dispatch-id", default=None),
                option("--edge-id", default=None),
                option("--pass-id", default=None),
            ),
        ),
        tool={
            "name": "supervision_review_result",
            "annotations": {"readOnlyHint": True},
            "description": (
                "Read a durable review-pass result by dispatch_id, edge_id, or pass_id "
                "(remains readable after review pane teardown)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "dispatch_id": {"type": "string"},
                    "edge_id": {"type": "string"},
                    "pass_id": {"type": "string"},
                },
            },
        },
    ),
    "start_supervisor": Operation("start_supervisor_instance"),
    "restart_supervisor": Operation("restart_supervisor"),
    "restart_daemon": Operation("_handle_restart_daemon", arguments="none"),
    "grant_approval_mandate": Operation("grant_approval_mandate"),
    "settle_dispatch": Operation("dispatches.settle_dispatch"),
    "replay_dispatch": Operation("dispatches.replay_dispatch"),
    "reconcile_live_panes": Operation("reconcile_live_panes", arguments="none"),
    "record_event": Operation(
        "record_event",
        pane_timeout=HOOK_PANE_TIMEOUT,
        forward_identity=True,
        reviewer_allowed=True,
    ),
    "hold_permission_request": Operation(
        "hold_permission_request", forward_identity=True
    ),
    "retire_held_permission": Operation(
        "permission_holds.retire_held_permission", arguments="mapping"
    ),
    "report_agy_pre_tool_use": Operation(
        "report_agy_pre_tool_use", pane_timeout=HOOK_PANE_TIMEOUT, forward_identity=True
    ),
    "report_agy_post_tool_use": Operation(
        "report_agy_post_tool_use",
        pane_timeout=HOOK_PANE_TIMEOUT,
        forward_identity=True,
    ),
    "list_pending_agy_approvals": Operation(
        "agy_dialogs.list_pending_agy_approvals", arguments="mapping", read_only=True
    ),
    "human_answer_agy_approval": Operation(
        "agy_dialogs.answer_tool_call", arguments="mapping"
    ),
    "send_presence_message": Operation(
        "session_messages.send_presence_message", caller=Caller.EXISTING_TARGET
    ),
    "read_presence_replies": Operation(
        "session_messages.read_presence_replies",
        caller=Caller.EXISTING_TARGET,
        read_only=True,
        large_reply=True,
    ),
    "wait_presence_event": Operation(
        "events.wait_presence_event", caller=Caller.EXISTING_TARGET, read_only=True
    ),
    "list_human_approvals": Operation(
        "list_human_approvals", caller=Caller.EXISTING_TARGET, read_only=True
    ),
    "human_answer_approval": Operation(
        "human_answer_approval", caller=Caller.EXISTING_TARGET
    ),
    "mail_sessions": Operation(
        "mail.sessions",
        arguments="caller",
        caller=Caller.CALLING_PROCESS,
        wait=30,
        command=Command(
            "mail sessions",
            "List the running sessions and your own address",
            as_tool=True,
        ),
        tool={
            "name": "mail_sessions",
            "annotations": {"readOnlyHint": True},
            "description": (
                "List agent sessions running on this machine and your own address."
            ),
            "inputSchema": {"type": "object", "properties": {}},
        },
    ),
    "send_mail": Operation(
        "mail.send",
        arguments="mapping",
        pass_caller=True,
        caller=Caller.CALLING_PROCESS,
        names_message=True,
        command=Command(
            "mail send",
            "Write to another session, or answer its message",
            (
                option("--to", metavar="ADDRESS"),
                option("--reply-to", metavar="MESSAGE_ID"),
                option("--subject", required=True, help="At most 120 characters"),
                option("--body", metavar="TEXT", help="At most 16 KiB"),
                option(
                    "--body-file",
                    dest="body",
                    type="text file",
                    metavar="FILE",
                    help="Read the body from a file, or from standard input with -",
                ),
                option(
                    "--wants-answer",
                    action="store_true",
                    default=False,
                    help="For a question: its answer wakes you",
                ),
                option(
                    "--wake",
                    action="store_true",
                    default=None,
                    help="Start a turn in an idle recipient, also for a reply that "
                    "answers no question",
                ),
                option(
                    "--no-wake",
                    dest="wake",
                    action="store_false",
                    default=None,
                    help="Leave an idle recipient alone",
                ),
            ),
            one_of=(("--to", "--reply-to"), ("--body", "--body-file")),
            as_tool=True,
        ),
        tool={
            "name": "mail_send",
            "description": (
                "Write to another session. Not for agents you started inside your own "
                "session. Do not send thanks or acknowledgements."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "to": {"type": "string", "description": "Address"},
                    "reply_to": {
                        "type": "string",
                        "description": "Message id, instead of to",
                    },
                    "subject": {
                        "type": "string",
                        "description": "At most 120 characters",
                    },
                    "body": {"type": "string", "description": "At most 16 KiB"},
                    "wants_answer": {
                        "type": "boolean",
                        "description": "True for a question: its answer wakes you",
                    },
                    "wake": {
                        "type": "boolean",
                        "description": (
                            "Start a turn if the recipient is idle. Default: true, "
                            "except for a reply that answers no question"
                        ),
                    },
                },
                "required": ["subject", "body"],
            },
        },
    ),
    "read_mail": Operation(
        "mail.read",
        pass_caller=True,
        caller=Caller.CALLING_PROCESS,
        confirm_with="confirm_mail",
        command=Command(
            "mail read",
            "Read your unread mail, or one message",
            (option("--message-id", help="Read this one, sent or received"),),
            as_tool=True,
        ),
        tool={
            "name": "mail_read",
            "description": "Read your unread mail, or one message by id.",
            "inputSchema": {
                "type": "object",
                "properties": {"message_id": {"type": "string"}},
            },
        },
    ),
    "confirm_mail": Operation(
        "mail.confirm", pass_caller=True, caller=Caller.CALLING_PROCESS
    ),
    "withdraw_mail": Operation(
        "mail.withdraw",
        pass_caller=True,
        caller=Caller.CALLING_PROCESS,
        command=Command(
            "mail withdraw",
            "Withdraw a message you sent",
            (
                option("--message-id", required=True),
                option("--reason", required=True),
            ),
            as_tool=True,
        ),
        tool={
            "name": "mail_withdraw",
            "description": "Withdraw a message you sent.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "message_id": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["message_id", "reason"],
            },
        },
    ),
}


def tool_definitions() -> list[dict[str, Any]]:
    return [row.tool for row in OPERATIONS.values() if row.tool is not None]


def tool_methods() -> dict[str, str]:
    return {
        row.tool["name"]: method
        for method, row in OPERATIONS.items()
        if row.tool is not None
    }


def reviewer_allowed(name: str) -> bool:
    return OPERATIONS.get(tool_methods().get(name, name), UNKNOWN).reviewer_allowed
