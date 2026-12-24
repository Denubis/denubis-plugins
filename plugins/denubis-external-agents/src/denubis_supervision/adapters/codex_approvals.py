"""Codex permission decisions, offers and approval replies."""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from denubis_supervision.adapters.base import AdapterResult, is_within_cwd_root
from denubis_supervision.adapters.codex_connection import (
    CodexAdapterError,
    CodexRpcClient,
    CodexRpcError,
    connect,
    endpoint_address,
    endpoint_and_thread,
    extract_item_text,
    id_key,
    is_empty_thread,
    recv_until_deadline,
    resolve_thread_id,
)
from denubis_supervision.adapters.codex_paths import (
    check_file_change_paths,
    command_paths_outside,
    file_change_events,
    file_change_identity,
    file_change_targets,
)
from denubis_supervision.adapters.codex_threads import (
    ThreadLineage,
    belongs_on_connection,
)
from denubis_supervision.protocol import ErrorCode

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from denubis_supervision.adapters.codex_watcher import (
        CodexSocketWatcher,
    )

_ALLOWED_APPROVAL_DECISIONS = frozenset({"accept", "decline"})
_APPROVAL_METHODS = frozenset(
    {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
    }
)
_USER_INPUT_METHOD = "item/tool/requestUserInput"
_COMMAND_METHOD = "item/commandExecution/requestApproval"
FILE_CHANGE_METHOD = "item/fileChange/requestApproval"
NOT_VISIBLE = (
    "not visible to the daemon since its connection to the worker was restored; "
    "it may already be answered. Pass it to the human in the worker's pane"
)


def parse_vendor_request_id(raw: str | int) -> int | str:
    if not isinstance(raw, str):
        return raw
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    if type(parsed) in (int, str):
        return parsed
    return raw


def _validate_approval_mandate(
    mandate: Mapping[str, Any] | None,
) -> tuple[bool, str | None]:
    error: str | None = None
    if not isinstance(mandate, Mapping):
        error = "missing active cross-family approval_mandate"
    elif mandate.get("revoked_at") is not None:
        error = "approval_mandate has been revoked"
    elif (
        not mandate.get("supervisor_harness")
        or not mandate.get("supervisee_harness")
        or mandate.get("supervisor_harness") == mandate.get("supervisee_harness")
    ):
        error = "approval_mandate must be cross-family"
    elif (
        not isinstance(mandate.get("task_statement"), str)
        or not str(mandate["task_statement"]).strip()
    ):
        error = "approval_mandate missing task_statement"
    elif (
        not isinstance(mandate.get("cwd_root"), str)
        or not str(mandate["cwd_root"]).strip()
    ):
        error = "approval_mandate missing cwd_root"
    elif not isinstance(mandate.get("expires_at"), str):
        error = "approval_mandate missing expires_at"
    else:
        exp = datetime.fromisoformat(mandate["expires_at"])
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        if exp <= datetime.now(UTC):
            error = "approval_mandate has expired"
    return (error is None), error


def _listing_request(req: Mapping[str, Any], changes: Sequence[Any]) -> dict[str, Any]:
    return {
        **format_pending_approval(req),
        "params": req["params"],
        "changes": changes,
        "age_seconds": time.monotonic() - req["observed"],
    }


def format_pending_approval(request: Mapping[str, Any]) -> dict[str, Any]:
    params = request.get("params", {})
    if not isinstance(params, Mapping):
        params = {}
    command = (
        params.get("command")
        if params.get("command") is not None
        else (params.get("parsedCmd") or params.get("parsed_cmd"))
    )
    return {
        **({"turn_id": params["turnId"]} if params.get("turnId") else {}),
        "thread_id": params.get("threadId"),
        "request_id": request.get("id"),
        **({"item_id": params["itemId"]} if "itemId" in params else {}),
        "method": request.get("method"),
        "command": command,
        "cwd": params.get("cwd"),
        "reason": params.get("reason"),
    }


def command_outside_paths(request: Mapping[str, Any], cwd_root: str) -> str | None:
    """Name a command's paths outside the folder and temporary directories.

    The supervisor judges them. None when the command names none.
    """
    params = request.get("params")
    if request.get("method") != _COMMAND_METHOD or not isinstance(params, Mapping):
        return None
    command, cwd = params.get("command"), params.get("cwd")
    if not isinstance(command, str) or not isinstance(cwd, str):
        return None
    try:
        outside, unreadable = command_paths_outside(command, cwd, cwd_root)
    except RuntimeError, ValueError, OSError:
        return "The paths in the command could not be read."
    parts = ["Some paths in the command could not be read."] if unreadable else []
    if outside:
        parts.append(
            "Outside the folder and temporary directories: " + ", ".join(outside)
        )
    return " ".join(parts) or None


def _check_command_cwd(params: Mapping[str, Any], cwd_root: str) -> str | None:
    """A command's own directory bounds it; paths in its text are the supervisor's."""
    req_cwd = params.get("cwd")
    if not isinstance(req_cwd, str) or not req_cwd.strip():
        return "approval request missing cwd; refusing fail-closed"
    if not is_within_cwd_root(req_cwd, cwd_root):
        return f"approval cwd {req_cwd!r} is outside mandate cwd_root {cwd_root!r}"
    return None


def check_affirmable(
    request: Mapping[str, Any], cwd_root: str, *, changes: Sequence[Any] = ()
) -> str | None:
    method = request.get("method")
    params = request.get("params", {})
    reason: str | None = None
    if method not in _APPROVAL_METHODS:
        reason = "request is not a plain command or file approval"
    elif method == "item/commandExecution/requestApproval" and (
        params.get("kind", "command") != "command"
    ):
        reason = "non-command approval requires human handling"
    elif method == "item/commandExecution/requestApproval" and (
        not isinstance(params.get("command"), str) or not params["command"]
    ):
        reason = "command approval has no command text"
    elif any(
        params.get(key) is not None
        for key in ("networkApprovalContext", "additionalPermissions", "grantRoot")
    ):
        reason = "network or broader permission approval requires human handling"
    elif not _offers_single_accept(method, params):
        reason = "single-action accept is not offered by server"
    else:
        try:
            if method == FILE_CHANGE_METHOD:
                reason = check_file_change_paths(params, cwd_root, changes)
            else:
                reason = _check_command_cwd(params, cwd_root)
        except RuntimeError, ValueError, OSError:
            reason = "unresolvable path outside mandate cwd_root"
    return reason


def _offers_single_accept(method: Any, params: Mapping[str, Any]) -> bool:
    if method == FILE_CHANGE_METHOD and "availableDecisions" not in params:
        # The native file-change RPC defines accept in its response enum.
        return file_change_identity(params) is not None
    offered = params.get("availableDecisions")
    return isinstance(offered, list) and "accept" in offered


def inspect_post_approval_event(
    event: Mapping[str, Any], thread_id: str
) -> tuple[str, str | None]:
    params = event.get("params", {})
    if params.get("threadId") != thread_id:
        return "continue", None
    method = event.get("method")
    if method == "item/completed":
        item = params.get("item", {})
        if isinstance(item, Mapping) and item.get("type") == "agentMessage":
            text = extract_item_text(item)
            if text:
                return "message", text
    if method == "turn/completed":
        return "done", None
    return "continue", None


def _scan_post_approval_events(
    events: Sequence[Mapping[str, Any]], thread_id: str
) -> tuple[str, str | None]:
    for event in events:
        state, text = inspect_post_approval_event(event, thread_id)
        if state != "continue":
            return state, text
    return "continue", None


def request_thread(request: Mapping[str, Any]) -> Any:
    params = request.get("params")
    return params.get("threadId") if isinstance(params, Mapping) else None


type PendingView = Literal["offer", "inspect", "details", "human"]


def pending_entry(
    request: Mapping[str, Any],
    *,
    belongs: bool,
    bound: str,
    changes: Sequence[Any],
    view: PendingView,
    visible: bool = True,
) -> dict[str, Any]:
    """Show one held request as the supervisor sees it."""
    entry = (
        _listing_request(request, changes)
        if view in ("details", "human")
        else format_pending_approval(request)
    )
    thread = request_thread(request)
    entry["lineage"] = (
        "worker" if thread == bound else "helper" if belongs else "unverified"
    )
    if not belongs:
        entry["escalate_to_human"] = True
    if request.get("method") == FILE_CHANGE_METHOD:
        params = request.get("params", {})
        targets = file_change_targets(params, changes)
        entry["target_paths"] = targets or "unavailable"
        if view == "inspect":
            entry["changes"] = changes
    if view == "human":
        entry["occurrence"] = request["occurrence"]
        entry["can_answer"] = (
            visible
            and belongs
            and not request["uncertain"]
            and request.get("method") in _APPROVAL_METHODS
        )
    if not visible:
        entry["not_visible"] = NOT_VISIBLE
    return entry


def _not_shown_refusal(request_id: str) -> AdapterResult:
    return AdapterResult(
        ok=False,
        status="escalated",
        error_code=ErrorCode.REFUSED.value,
        message=(
            "Codex's thread records do not show that this request's thread "
            "descends from the supervised worker; pass it to the human"
        ),
        payload={"escalate_to_human": True, "request_id": request_id},
    )


def permission_event(
    msg: Mapping[str, Any], socket_path: str, thread_id: str
) -> dict[str, Any]:
    return {
        "socket_path": socket_path,
        "thread_id": thread_id,
        "kind": "permission_request",
        "vendor_request_id": str(msg["id"]),
        "payload": format_pending_approval(msg),
    }


def offer_identity(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        row.get("thread_id"),
        row["request_id"],
        row.get("item_id"),
        row.get("turn_id"),
    )


def _supervisor_can_approve(
    row: Mapping[str, Any], mandates: Sequence[Mapping[str, Any]]
) -> bool:
    return row["can_answer"] and any(
        _validate_approval_mandate(mandate)[0]
        and check_affirmable(row, mandate["cwd_root"], changes=row["changes"]) is None
        for mandate in mandates
    )


def _human_approval_entry(
    presence_id: str, edge_id: str, row: Mapping[str, Any]
) -> dict[str, Any]:
    method = row["method"]
    summary = {
        _COMMAND_METHOD: "Command execution",
        FILE_CHANGE_METHOD: "File change",
        _USER_INPUT_METHOD: "User input",
    }.get(method)
    target = row.get("command")
    if method == FILE_CHANGE_METHOD:
        paths = row.get("target_paths")
        target = ", ".join(paths) if isinstance(paths, list) else None
    return {
        "request_id": json.dumps(
            [presence_id, edge_id, row["request_id"], row["occurrence"]],
            separators=(",", ":"),
        ),
        "edge_id": edge_id,
        "tool_name": method,
        "summary": summary,
        "command_or_path": target,
        "approver_reason": row.get("reason"),
        "age_seconds": row["age_seconds"],
        "can_answer": row["can_answer"],
    }


def _watched_approval_error(
    exc: CodexRpcError | OSError, *, human_override: bool = True
) -> AdapterResult:
    if not human_override:
        return AdapterResult(
            ok=False,
            status="refused",
            error_code=ErrorCode.REFUSED.value,
            message=str(exc),
        )
    status = exc.status if isinstance(exc, CodexRpcError) else "disconnected"
    if status == "already_settled":
        return AdapterResult(ok=False, status=status, message=str(exc))
    transport = status not in {"refused", "escalated"}
    return AdapterResult(
        ok=False,
        status=status,
        error_code=(
            ErrorCode.SERVICE_UNAVAILABLE if transport else ErrorCode.REFUSED
        ).value,
        message=str(exc),
    )


@dataclass(kw_only=True, eq=False)
class CodexApprovals:
    """List and answer requests on the worker's reader or a fresh connection."""

    get_live_watcher: Callable[[str], CodexSocketWatcher | None]
    rpc_timeout: float
    settle_seconds: float
    post_approval_timeout: float

    def _watcher_approvals(
        self, endpoint: str, presence: dict[str, Any], *, details: bool
    ) -> AdapterResult | None:
        """Read listings without resubscribing or replaying callbacks."""
        watcher = self.get_live_watcher(endpoint)
        if watcher is not None and (
            not details or watcher.is_subscribed(presence.get("vendor_session_id"))
        ):
            raw_tid = presence.get("vendor_session_id")
            thread_id = (
                str(raw_tid)
                if isinstance(raw_tid, str) and raw_tid
                else watcher.thread_id
            )
            if not details:
                with contextlib.suppress(CodexRpcError, OSError):
                    watcher.ensure_subscribed(thread_id)
                if not watcher.is_subscribed(thread_id):
                    return None
            return AdapterResult(
                ok=True,
                status="ok",
                payload={
                    "thread_id": thread_id,
                    "pending": watcher.list_pending(
                        thread_id, view="details" if details else "inspect"
                    ),
                },
            )
        return None

    def pending_for_listing(self, presence: dict[str, Any]) -> AdapterResult:
        return self.pending_approvals(presence, details=True)

    def recorded_requests(
        self, presence: dict[str, Any], *, human: bool = False
    ) -> list[dict[str, Any]]:
        # The reader holds its transport lock during recv. Pending state has
        # its own lock and is retired by serverRequest/resolved or disconnect.
        endpoint = presence.get("endpoint_addr")
        watcher = self.get_live_watcher(endpoint) if endpoint else None
        return (
            watcher.list_pending(
                presence.get("vendor_session_id"), view="human" if human else "details"
            )
            if watcher
            else []
        )

    def human_approval_requests(
        self,
        presence: dict[str, Any],
        *,
        edge_id: str | Callable[[dict[str, Any]], str | None],
        mandates_for_edge: Callable[[str], list[dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        """Project the bound worker's recorded requests without using its socket."""
        if not presence.get("vendor_session_id"):
            return []
        projected = []
        grants: dict[str, list[dict[str, Any]]] = {}
        for row in self.recorded_requests(presence, human=True):
            owner = edge_id(row) if callable(edge_id) else edge_id
            if not isinstance(owner, str):
                continue
            if mandates_for_edge is not None and owner not in grants:
                grants[owner] = mandates_for_edge(owner)
            if not _supervisor_can_approve(row, grants.get(owner, [])):
                projected.append(
                    _human_approval_entry(presence["presence_id"], owner, row)
                )
        return projected

    def human_answer_approval(
        self,
        presence: dict[str, Any],
        *,
        edge_id: str | set[str],
        request_id: str,
        decision: str,
        resolve_edge: Callable[[dict[str, Any]], str | None] | None = None,
    ) -> AdapterResult:
        """Answer exactly the worker, binding and occurrence in a human handle."""
        try:
            handle = json.loads(request_id)
        except json.JSONDecodeError:
            handle = None
        edges = {edge_id} if isinstance(edge_id, str) else edge_id
        if (
            not isinstance(handle, list)
            or len(handle) != 4
            or handle[0] != presence["presence_id"]
            or not isinstance(handle[1], str)
            or handle[1] not in edges
            or type(handle[2]) not in (int, str)
            or not isinstance(handle[3], str)
            or not handle[3]
        ):
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="invalid approval handle for this worker and binding",
            )
        if resolve_edge is not None:
            row = next(
                (
                    row
                    for row in self.recorded_requests(presence, human=True)
                    if row["occurrence"] == handle[3]
                ),
                None,
            )
            if row is not None and resolve_edge(row) != handle[1]:
                return AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.REFUSED.value,
                    message="approval belongs to another binding",
                )
        return self.approve(
            presence,
            request_id=request_id,
            decision=decision,
            vendor_request_id=json.dumps(handle[2]),
            human_override=True,
            occurrence=handle[3],
        )

    def pending_approvals(
        self, presence: dict[str, Any], *, details: bool = False
    ) -> AdapterResult:
        """Query live pending serverRequest approvals for a Codex thread."""
        try:
            endpoint = endpoint_address(presence)
        except CodexAdapterError as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        cached = self._watcher_approvals(endpoint, presence, details=details)
        if cached is not None:
            return cached
        try:
            sock, client = connect(self.rpc_timeout, endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        try:
            thread_id = resolve_thread_id(presence, client)
            read_res = client.call("thread/read", {"threadId": thread_id})
            thread = read_res.get("thread", {})
            if not is_empty_thread(thread):
                client.call("thread/resume", {"threadId": thread_id})
            client.drain(self.settle_seconds)
            lineage = ThreadLineage()
            held = [
                req
                for req in client.pending.values()
                if isinstance(req.get("params"), Mapping)
            ]
            pending = [
                pending_entry(
                    req,
                    belongs=belongs_on_connection(
                        client, lineage, request_thread(req), thread_id
                    ),
                    bound=thread_id,
                    changes=file_change_events(client.events, req["params"]),
                    view="details" if details else "inspect",
                )
                for req in held
            ]
            return AdapterResult(
                ok=True,
                status="ok",
                payload={"thread_id": thread_id, "pending": pending},
            )
        except (CodexAdapterError, CodexRpcError) as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        finally:
            client.wire.close()
            sock.close()

    def approve(
        self,
        presence: dict[str, Any],
        *,
        request_id: str,
        decision: str,
        vendor_request_id: str | None = None,
        approval_mandate: Mapping[str, Any] | None = None,
        human_override: bool = False,
        occurrence: str | None = None,
    ) -> AdapterResult:
        """Answer one exact pending approval with single-action accept or decline."""
        if decision not in _ALLOWED_APPROVAL_DECISIONS:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=(
                    f"standing or unsupported approval decision refused: {decision!r}"
                ),
            )
        cwd_root = ""
        if not human_override:
            mandate = approval_mandate or presence.get("approval_mandate")
            valid, reason = _validate_approval_mandate(mandate)
            if not valid or not isinstance(mandate, Mapping):
                return AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.MANDATE_VIOLATION.value,
                    message=reason or "invalid approval_mandate",
                )
            cwd_root = str(mandate["cwd_root"])
        return self._execute_approval(
            presence,
            request_id=request_id,
            decision=decision,
            vendor_request_id=vendor_request_id,
            cwd_root=cwd_root,
            human_override=human_override,
            occurrence=occurrence,
        )

    def _validate_pending_approval(
        self,
        pending: Mapping[str, Any] | None,
        *,
        belongs: bool,
        request_id: str,
        decision: str,
        cwd_root: str,
        changes: Sequence[Any] = (),
        human_override: bool = False,
    ) -> AdapterResult | None:
        if pending is None:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="approval request_id is stale or belongs to another thread",
            )
        if not belongs:
            return _not_shown_refusal(request_id)
        if pending.get("method") == _USER_INPUT_METHOD:
            return AdapterResult(
                ok=False,
                status="escalated",
                error_code=ErrorCode.REFUSED.value,
                message="item/tool/requestUserInput must be escalated to human",
                payload={"escalate_to_human": True, "request_id": request_id},
            )
        if human_override and pending.get("method") not in _APPROVAL_METHODS:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="request is not a supported command or file approval",
            )
        if decision == "accept" and not human_override:
            refusal = check_affirmable(pending, cwd_root, changes=changes)
            if refusal is not None:
                return AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.MANDATE_VIOLATION.value,
                    message=refusal,
                )
        return None

    def _approve_via_watcher(
        self,
        watcher: CodexSocketWatcher,
        *,
        thread_id: str,
        request_id: str,
        target_id: int | str,
        decision: str,
        cwd_root: str,
        human_override: bool,
        occurrence: str | None,
    ) -> AdapterResult | None:
        try:
            pending = (
                watcher.answerable_request(id_key(target_id), thread_id, occurrence)
                if human_override
                else watcher.get_pending(target_id)
            )
        except CodexRpcError as exc:
            return _watched_approval_error(exc)
        if pending is None:
            if unavailable := watcher.unavailable_approval(target_id):
                return AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.REFUSED.value,
                    message=unavailable,
                    payload={"request_id": request_id},
                )
            return None
        changes = (
            watcher.file_change_context(pending["params"])
            if not human_override
            and decision == "accept"
            and pending.get("method") == FILE_CHANGE_METHOD
            else []
        )
        rejection = self._validate_pending_approval(
            pending,
            belongs=watcher.belongs(request_thread(pending), thread_id),
            request_id=request_id,
            decision=decision,
            cwd_root=cwd_root,
            changes=changes,
            human_override=human_override,
        )
        if rejection is not None:
            return rejection
        try:
            resolved = watcher.respond_approval(
                target_id,
                decision,
                timeout=self.post_approval_timeout,
                bound=thread_id,
                occurrence=pending["occurrence"],
                capture_followup=not human_override,
            )
        except (CodexRpcError, OSError) as exc:
            return _watched_approval_error(exc, human_override=human_override)
        return AdapterResult(
            ok=True,
            status="resolved",
            payload={
                "request_id": request_id,
                "vendor_request_id": resolved["vendor_request_id"],
                "thread_id": resolved["thread_id"],
                "decision": decision,
                "post_approval_message": resolved["post_approval_message"],
            },
        )

    def _execute_approval(
        self,
        presence: dict[str, Any],
        *,
        request_id: str,
        decision: str,
        vendor_request_id: str | None,
        cwd_root: str,
        human_override: bool,
        occurrence: str | None,
    ) -> AdapterResult:
        try:
            endpoint, thread_id = endpoint_and_thread(presence)
        except CodexAdapterError as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        target_id = parse_vendor_request_id(
            vendor_request_id if vendor_request_id is not None else request_id
        )
        watcher = self.get_live_watcher(endpoint)
        if watcher is not None:
            watcher_res = self._approve_via_watcher(
                watcher,
                thread_id=thread_id,
                request_id=request_id,
                target_id=target_id,
                decision=decision,
                cwd_root=cwd_root,
                human_override=human_override,
                occurrence=occurrence,
            )
            if watcher_res is not None:
                return watcher_res
        if human_override:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message="approval watcher is unavailable",
            )
        return self._approve_on_new_connection(
            endpoint,
            thread_id=thread_id,
            request_id=request_id,
            target_id=target_id,
            decision=decision,
            cwd_root=cwd_root,
        )

    def _approve_on_new_connection(
        self,
        endpoint: str,
        *,
        thread_id: str,
        request_id: str,
        target_id: str | int,
        decision: str,
        cwd_root: str,
    ) -> AdapterResult:
        try:
            sock, client = connect(self.rpc_timeout, endpoint)
        except (CodexAdapterError, CodexRpcError, OSError) as exc:
            return AdapterResult(
                ok=False,
                status="unavailable",
                error_code=ErrorCode.SERVICE_UNAVAILABLE.value,
                message=str(exc),
            )
        try:
            client.call("thread/resume", {"threadId": thread_id})
            client.drain(self.settle_seconds)
            key = id_key(target_id)
            pending = client.pending.get(key)
            changes = (
                file_change_events(client.events, pending["params"])
                if pending is not None
                and decision == "accept"
                and pending.get("method") == FILE_CHANGE_METHOD
                else []
            )
            rejection = self._validate_pending_approval(
                pending,
                belongs=pending is not None
                and belongs_on_connection(
                    client, ThreadLineage(), request_thread(pending), thread_id
                ),
                request_id=request_id,
                decision=decision,
                cwd_root=cwd_root,
                changes=changes,
            )
            if rejection is not None or pending is None:
                return rejection or AdapterResult(
                    ok=False,
                    status="refused",
                    error_code=ErrorCode.REFUSED.value,
                    message="approval request_id is stale or belongs to another thread",
                )
            return self._send_approval_and_capture(
                client,
                thread_id=thread_id,
                request_id=request_id,
                pending=pending,
                key=key,
                decision=decision,
            )
        except CodexRpcError as exc:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message=str(exc),
            )
        finally:
            client.wire.close()
            sock.close()

    def _send_approval_and_capture(
        self,
        client: CodexRpcClient,
        *,
        thread_id: str,
        request_id: str,
        pending: Mapping[str, Any],
        key: tuple[str, int | str],
        decision: str,
    ) -> AdapterResult:
        # Barrier read to confirm another client did not resolve the request first.
        client.call("thread/read", {"threadId": thread_id})
        if client.pending.get(key) != pending:
            return AdapterResult(
                ok=False,
                status="refused",
                error_code=ErrorCode.REFUSED.value,
                message="approval request was already resolved before response",
            )
        # Codex resolves the request, and the agent continues, on its own thread.
        raised_on = str(request_thread(pending))
        start_idx = len(client.events)
        client.wire.send_json({"id": pending["id"], "result": {"decision": decision}})
        resolved_idx = self._wait_request_resolved(client, raised_on, key, start_idx)
        post_msg = self._capture_post_approval_message(client, raised_on, resolved_idx)
        return AdapterResult(
            ok=True,
            status="resolved",
            payload={
                "request_id": request_id,
                "vendor_request_id": pending["id"],
                "thread_id": raised_on,
                "decision": decision,
                "post_approval_message": post_msg,
            },
        )

    def _wait_request_resolved(
        self,
        client: CodexRpcClient,
        thread_id: str,
        key: tuple[str, int | str],
        start_idx: int,
    ) -> int:
        idx = start_idx
        while True:
            for offset, event in enumerate(client.events[idx:], start=idx):
                params = event.get("params", {})
                req_id = params.get("requestId")
                if (
                    event.get("method") == "serverRequest/resolved"
                    and params.get("threadId") == thread_id
                    and type(req_id) in (int, str)
                    and id_key(req_id) == key
                ):
                    return offset + 1
            idx = len(client.events)
            client.ingest(client.wire.recv_json())

    def _capture_post_approval_message(
        self, client: CodexRpcClient, thread_id: str, after_idx: int
    ) -> str | None:
        deadline = min(
            client.wire.deadline, time.monotonic() + self.post_approval_timeout
        )
        idx = after_idx
        while True:
            state, text = _scan_post_approval_events(client.events[idx:], thread_id)
            if state != "continue":
                return text
            idx = len(client.events)
            msg = recv_until_deadline(client, deadline)
            if msg is None:
                return None
            client.ingest(msg)
