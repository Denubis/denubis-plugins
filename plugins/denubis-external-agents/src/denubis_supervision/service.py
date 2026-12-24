"""Supervision domain service."""

from __future__ import annotations

import inspect
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping
from concurrent.futures import Future, wait
from operator import attrgetter
from pathlib import Path
from typing import TYPE_CHECKING, Any

import denubis_supervision
from denubis_supervision.adapters.base import (
    adapter_result_to_dict,
    require_adapter,
    safe_adapter_query,
)
from denubis_supervision.agy_dialogs import AgyDialogs
from denubis_supervision.approvals import Approvals, normalize_audit_request_ids
from denubis_supervision.binding import Binding, inactive_reason
from denubis_supervision.callers import CallerContext, Callers
from denubis_supervision.delivery import stop_deadline
from denubis_supervision.dispatches import Dispatches
from denubis_supervision.events import EventContext, Events, hook_deadline
from denubis_supervision.pending_requests import (
    PendingRequests,
    request_answer,
)
from denubis_supervision.permission_holds import PermissionHolds
from denubis_supervision.process_owner import ProcessOwner
from denubis_supervision.protocol import ErrorCode, ProtocolError, Request, Response
from denubis_supervision.requests import OPERATIONS, UNKNOWN, Caller, reviewer_allowed
from denubis_supervision.review_pass import (
    BoundReviewer,
    spawn_bound_reviewer,
)
from denubis_supervision.review_runs import ReviewResults, ReviewRuns
from denubis_supervision.session_messages import SessionMessages
from denubis_supervision.sessions import (
    HARNESS_ENDPOINT_KIND,
    PaneChanges,
    Sessions,
    generate_address,
    pane_changes,
    presence_status,
)
from denubis_supervision.store import Sibling, SupervisionStore, now_iso
from denubis_supervision.store_memory import InMemoryStore
from denubis_supervision.store_postgres import PostgresStore
from denubis_supervision.tmux import TmuxController, TmuxError, pane_timeout
from denubis_supervision.wake import grant_fields, listing_request

if TYPE_CHECKING:
    from collections.abc import Callable


__all__ = [
    "InMemoryStore",
    "PostgresStore",
    "SupervisionService",
    "SupervisionStore",
    "generate_address",
]

_LOGGER = logging.getLogger(__name__)
_AUTO_CALLER_KEYS = frozenset(
    {
        "caller_tmux_pane",
        "caller_vendor_session_id",
        "caller_endpoint_kind",
        "caller_endpoint_addr",
        "caller_cwd",
        "caller_pid",
    }
)
_CALLER_METADATA_KEYS = _AUTO_CALLER_KEYS | {
    "vendor_session_id",
    "tmux_pane",
    "caller_harness",
}


def _requires_keyword_param(fn: Any, name: str) -> bool:
    try:
        param = inspect.signature(fn).parameters.get(name)
    except TypeError, ValueError:
        return False
    return param is not None and param.default is inspect.Parameter.empty


def _grant_status(grants: list[dict[str, Any]]) -> dict[str, Any]:
    if not grants:
        return {"state": "none"}
    for grant in grants:
        if inactive_reason(grant) is None:
            return {
                "state": "live",
                "expires_at": grant["expires_at"],
                "cwd_root": grant["cwd_root"],
            }
    return {
        "state": "expired"
        if any(g["revoked_at"] is None for g in grants)
        else "revoked"
    }


def _login_shell_error(shell: str) -> str | None:
    if not shell:
        return "SHELL is unset"
    try:
        result = subprocess.run(
            [shell, "-l", "-c", "true"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    if result.returncode or result.stderr:
        return f"exit {result.returncode}, stderr={result.stderr!r}"
    return None


class SupervisionService:
    """Domain service governing presence, edges, mandates, dispatches, and reviews."""

    def __init__(
        self,
        store: SupervisionStore,
        *,
        events: Events | None = None,
        process_owner: ProcessOwner | None = None,
        socket_path: Path | None = None,
        daemon_epoch: int = 1,
        default_review_cap: int = 2,
        adapters: Mapping[str, Any] | None = None,
        review_pass_runner: Callable[..., Any] | None = None,
        permission_coordinator: Any | None = None,
        claude_state_checker: Callable[[Mapping[str, Any]], str | None] | None = None,
        sync_push_wake: bool = False,
        tmux: TmuxController | None = None,
        bound_reviewer_spawner: Callable[..., BoundReviewer] = spawn_bound_reviewer,
        review_staging_root: Path | None = None,
        brain_root: Path | None = None,
    ) -> None:
        self.store = store
        self.adapters: dict[str, Any] = dict(adapters) if adapters is not None else {}
        self.permission_coordinator = permission_coordinator
        self.claude_state_checker = claude_state_checker
        self._tmux = tmux if tmux is not None else TmuxController()
        self.process_owner = process_owner or ProcessOwner()
        self.socket_path = socket_path
        self._sibling_slots = threading.BoundedSemaphore(8)

        self.events = events or Events(store=store, sync_push_wake=sync_push_wake)

        self.review_results = ReviewResults(
            store=store,
            events=self.events,
            tmux=self._tmux,
            process_owner=self.process_owner,
        )
        self.get_review_result = self.review_results.get_review_result
        self.sessions = Sessions(
            store=store,
            tmux=self._tmux,
            daemon_epoch=daemon_epoch,
            events=self.events,
            adapters=self.adapters,
            process_owner=self.process_owner,
            bound_review_lock=self.review_results.lock,
            expire_bound_reviews=self.review_results.expire_bound_reviews,
            retire_edge=self.retire_edge,
            record_edge_retirement=self._record_edge_retirement,
        )
        self.register_presence = self.sessions.register_presence
        self.start_supervisor_instance = self.sessions.start_supervisor_instance
        self.restart_supervisor = self.sessions.restart_supervisor
        self.reconcile_live_panes = self.sessions.reconcile_live_panes
        self.callers = Callers(self.sessions)
        self.binding = Binding(
            callers=self.callers,
            store=store,
            sessions=self.sessions,
            events=self.events,
            adapters=self.adapters,
            bound_review_lock=self.review_results.lock,
            expire_bound_reviews=self.review_results.expire_bound_reviews,
            get_review_result=self.get_review_result,
        )
        self.start_daemon_epoch = self.binding.start_daemon_epoch
        self.restart_daemon = self.binding.restart_daemon
        self.bind_edge = self.binding.bind_edge
        self.grant_approval_mandate = self.binding.grant_approval_mandate
        self.session_messages = SessionMessages(
            store=store,
            sessions=self.sessions,
            adapters=self.adapters,
            brain_root=brain_root,
        )
        self.dispatches = Dispatches(
            store=store,
            binding=self.binding,
            sessions=self.sessions,
            events=self.events,
            adapters=self.adapters,
            default_review_cap=default_review_cap,
        )
        self.create_dispatch = self.dispatches.create_dispatch
        self.settle_dispatch = self.dispatches.settle_dispatch
        self.replay_dispatch = self.dispatches.replay_dispatch
        self.record_return = self.dispatches.record_return
        self.review_return = self.dispatches.review_return
        self.review_runs = ReviewRuns(
            store=store,
            results=self.review_results,
            sessions=self.sessions,
            callers=self.callers,
            binding=self.binding,
            dispatches=self.dispatches,
            adapters=self.adapters,
            review_pass_runner=review_pass_runner,
            spawner=bound_reviewer_spawner,
            staging_root=review_staging_root,
        )
        self.pending = PendingRequests(
            store=store,
            adapters=self.adapters,
            binding=self.binding,
            outages=self.events.outages,
            watch_result=self.events.watch_result,
            get_coordinator=lambda: self.permission_coordinator,
        )
        self.permission_holds = PermissionHolds(
            callers=self.callers,
            binding=self.binding,
            sessions=self.sessions,
            events=self.events,
        )
        self.hold_permission_request = self.permission_holds.hold_permission_request
        self.agy_dialogs = AgyDialogs(
            callers=self.callers,
            binding=self.binding,
            sessions=self.sessions,
            events=self.events,
            adapters=self.adapters,
            pending=self.pending,
        )
        self.report_agy_pre_tool_use = self.agy_dialogs.report_agy_pre_tool_use
        self.report_agy_post_tool_use = self.agy_dialogs.report_agy_post_tool_use
        self.approvals = Approvals(
            store=store,
            binding=self.binding,
            sessions=self.sessions,
            events=self.events,
            adapters=self.adapters,
            pending=self.pending,
            answer_agy=self.agy_dialogs.answer_occurrence,
        )
        self.record_approval_decision = self.approvals.record_approval_decision
        self.list_human_approvals = self.approvals.list_human_approvals
        self.human_answer_approval = self.approvals.human_answer_approval
        self.events.connect(
            EventContext(
                adapters=self.adapters,
                get_coordinator=self.pending.get_coordinator,
                approvals=lambda pid: self.list_human_approvals(presence_id=pid),
                audit_ids=normalize_audit_request_ids,
                pending=self.pending,
                callers=self.callers,
                siblings_waiting=self._siblings_waiting,
                sessions=self.sessions,
                binding=self.binding,
                event_decision=self.approvals.event_decision,
                validate_presence_filter=self.approvals.validate_presence_filter,
            )
        )
        self.record_event = self.events.record_event
        self.wait_event = self.events.wait_event
        self.wait_presence_event = self.events.wait_presence_event
        self.resume_wakes = self.events.resume_wakes

    @property
    def daemon_epoch(self) -> int:
        return self.sessions.daemon_epoch

    def check_environment(self) -> dict[str, Any]:
        path = os.environ.get("PATH", "")
        tools = {
            name: shutil.which(name, path=path)
            for name in ("tmux", "codex", "claude", "agy", "uv")
        }
        failures = [
            f"{name} not found on PATH"
            for name, target in tools.items()
            if target is None
        ]
        shell = os.environ.get("SHELL", "")
        error = _login_shell_error(shell)
        if error:
            failures.append(f"login shell: {error}")
        role = None
        try:
            role = self.store.effective_role()
        except Exception as exc:
            failures.append(f"SELECT current_user: {exc}")
        return {
            "PATH": path,
            "executable": sys.executable,
            "role": role,
            "tools": tools,
            "shell": shell,
            "login_shell_ok": error is None,
            "failures": failures,
        }

    def _process_presence_active(self, presence_id: str) -> bool:
        # A bound reviewer can register during the inventory.
        row = self.store.get_presence(presence_id)
        return row is not None and row["ended_at"] is None

    def sweep_processes(self) -> list[str]:
        return self.process_owner.sweep(self._process_presence_active)

    def doctor(self, *, repair: bool = False) -> dict[str, Any]:
        if not isinstance(repair, bool):
            raise ProtocolError(ErrorCode.INVALID_REQUEST, "repair must be a boolean")
        environment = self.check_environment()
        changes = PaneChanges()
        with pane_changes.set(changes):
            servers = self.sessions.scan_presences(
                self._tmux, repair=repair, skip_unavailable=True
            )
        errors = self.sweep_processes() if repair else []
        processes = self.process_owner.diagnostics(self._process_presence_active)
        in_progress = processes.pop("in_progress")
        healthy = all(
            row.get("status") == "live" for rows in servers.values() for row in rows
        )
        failures = self.events.delivery.failures()
        return {
            "wake_failures": failures,
            "ok": healthy
            and not (
                failures or errors or environment["failures"] or any(processes.values())
            ),
            "daemon_epoch": self.daemon_epoch,
            "version": denubis_supervision.__version__,
            "database_versions": self.store.database_versions(),
            "package_path": str(Path(__file__).resolve().parent),
            "environment": environment,
            "servers": servers,
            "cleanup_errors": errors,
            "ended_presences": list(changes.ended),
            "retired_edges": list(changes.retired),
            "in_progress": in_progress,
            **processes,
        }

    def check_mcp_permission(
        self, caller_presence_id: str | None, tool_name: str
    ) -> None:
        """Restrict mandate=review workers to supervision_return only."""
        if caller_presence_id is None:
            return
        active_edges = self.store.list_active_edges_for_supervisee(caller_presence_id)
        if any(edge["mandate"] == "review" for edge in active_edges) and (
            not reviewer_allowed(tool_name)
        ):
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION,
                f"review-mandate worker may call only supervision_return, "
                f"not {tool_name}",
            )

    def _require_edge_and_supervisee(
        self, edge_id: str
    ) -> tuple[dict[str, Any], dict[str, Any], Any]:
        edge = self.binding.require_active_edge(edge_id)
        presence = self.sessions.require_live_presence(
            str(edge["supervisee_presence_id"])
        )
        adapter = require_adapter(self.adapters, str(presence["harness"]))
        return edge, presence, adapter

    def _register_spawned_worker(
        self,
        *,
        harness: str,
        cwd: str,
        pane_id: str,
        socket_path: Path | str | None,
        adapter: Any = None,
        vendor_session_id: str | None = None,
    ) -> dict[str, Any]:
        endpoint_addr = (
            str(socket_path) if harness == "codex" and socket_path is not None else None
        )
        raw_caps = getattr(adapter, "capabilities", ())
        capabilities = sorted(
            c.value if hasattr(c, "value") else str(c) for c in raw_caps
        )
        return self.sessions.register_observed_presence(
            harness=harness,
            project_realpath=cwd,
            tmux_pane=pane_id,
            endpoint_kind=HARNESS_ENDPOINT_KIND.get(harness, "none"),
            endpoint_addr=endpoint_addr,
            vendor_session_id=vendor_session_id,
            capabilities=capabilities,
        )

    def _build_spawn_kwargs(
        self,
        params: Mapping[str, Any],
        *,
        harness: str,
        cwd: str,
        allow_agy_auto: bool,
        adapter: Any,
    ) -> dict[str, Any]:
        spawn_kwargs: dict[str, Any] = {
            "cwd": cwd,
            "model": params.get("model"),
            "effort": params.get("effort"),
        }
        for opt_key in ("env", "sandbox", "socket_path"):
            if opt_key in params and params[opt_key] is not None:
                spawn_kwargs[opt_key] = params[opt_key]
        if allow_agy_auto and harness == "agy":
            spawn_kwargs["allow_agy_auto"] = True
        if "socket_path" not in spawn_kwargs and _requires_keyword_param(
            adapter.spawn, "socket_path"
        ):
            spawn_kwargs["socket_path"] = (
                Path(tempfile.gettempdir())
                / "denubis-codex-sockets"
                / f"codex-{uuid.uuid7()}.sock"
            )
        return spawn_kwargs

    def _handle_spawn_worker(
        self,
        params: dict[str, Any],
        *,
        caller_presence_id: str | None = None,
    ) -> dict[str, Any]:
        harness = str(params["harness"])
        cwd = str(params["cwd"])
        allow_agy_auto = bool(params.get("allow_agy_auto", False))
        adapter = require_adapter(self.adapters, harness)
        caller = self.callers.ensure_supervisor_presence(
            caller_presence_id=caller_presence_id, params=params, default_cwd=cwd
        )
        instance = (
            self.sessions.ensure_supervisor_instance(str(caller["presence_id"]))
            if caller is not None
            else None
        )
        target_window = str(
            params.get("target_window")
            or (caller["tmux_window"] if caller is not None else "")
        )
        spawn_kwargs = self._build_spawn_kwargs(
            params,
            harness=harness,
            cwd=cwd,
            allow_agy_auto=allow_agy_auto,
            adapter=adapter,
        )
        result_dict = adapter_result_to_dict(
            adapter.spawn(target_window, **spawn_kwargs)
        )
        if result_dict.get("ok"):
            self._attach_spawn_presence(
                result_dict,
                harness=harness,
                cwd=cwd,
                params=params,
                spawn_kwargs=spawn_kwargs,
                caller=caller,
                instance=instance,
                adapter=adapter,
            )
            if (
                caller
                and result_dict.get("pane_id")
                and target_window == caller["tmux_window"]
            ):
                try:
                    if self.sessions.presence_confirmed(caller, self._tmux):
                        self._tmux.layout_workers(
                            target_window, caller["tmux_pane"], result_dict["pane_id"]
                        )
                except (ProtocolError, TmuxError, OSError) as exc:
                    _LOGGER.warning("worker layout failed: %s", exc)
        return result_dict

    def _attach_spawn_presence(
        self,
        result_dict: dict[str, Any],
        *,
        harness: str,
        cwd: str,
        params: Mapping[str, Any],
        spawn_kwargs: Mapping[str, Any],
        caller: Mapping[str, Any] | None,
        instance: Mapping[str, Any] | None,
        adapter: Any = None,
    ) -> None:
        raw_payload = result_dict.get("payload")
        payload = raw_payload if isinstance(raw_payload, Mapping) else {}
        pane_id = payload.get("pane_id") or result_dict.get("pane_id")
        socket_path = payload.get("socket_path") or spawn_kwargs.get("socket_path")
        raw_thread_id = payload.get("thread_id")
        vendor_session_id = str(raw_thread_id) if raw_thread_id else None
        if pane_id:
            try:
                worker = self._register_spawned_worker(
                    harness=harness,
                    cwd=cwd,
                    pane_id=str(pane_id),
                    socket_path=socket_path,
                    adapter=adapter,
                    vendor_session_id=vendor_session_id,
                )
            except ProtocolError as exc:
                cleanup_errors = self._retire_supervisee_runtime(
                    {
                        "harness": harness,
                        "tmux_pane": str(pane_id),
                        "endpoint_addr": socket_path,
                    },
                    kill_pane=True,
                )
                if cleanup_errors:
                    exc.details["cleanup_errors"] = cleanup_errors
                raise
            result_dict["pane_id"] = str(pane_id)
            result_dict["supervisee_presence_id"] = str(worker["presence_id"])
        if socket_path is not None:
            result_dict["socket_path"] = str(socket_path)
        result_dict["cwd"] = cwd
        if params.get("model") is not None:
            result_dict["model"] = params.get("model")
        if params.get("effort") is not None:
            result_dict["effort"] = params.get("effort")
        if caller is not None:
            result_dict["supervisor_presence_id"] = str(caller["presence_id"])
        if instance is not None:
            result_dict["instance_id"] = str(instance["instance_id"])

    def _handle_new_session(self, params: dict[str, Any]) -> dict[str, Any]:
        _edge, presence, adapter = self._require_edge_and_supervisee(params["edge_id"])
        result = adapter.new(
            presence,
            cwd=str(params["cwd"]),
            model=params.get("model"),
            effort=params.get("effort"),
        )
        res_dict = adapter_result_to_dict(result)
        payload = res_dict.get("payload")
        if res_dict.get("ok") and isinstance(payload, Mapping):
            new_tid = payload.get("thread_id") or payload.get("vendor_session_id")
            if isinstance(new_tid, str) and new_tid:
                pid = None
                if presence["harness"] == "codex":
                    pane = self.sessions.require_tmux_pane(presence["tmux_pane"])
                    if not pane.matches_presence(presence | {"pid": pane.pane_pid}):
                        raise ProtocolError(
                            ErrorCode.EDGE_EXPIRED, "worker pane changed"
                        )
                    pid = pane.pane_pid
                self.store.update_presence(
                    presence["presence_id"], vendor_session_id=new_tid, pid=pid
                )
        return res_dict

    def _handle_steer_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        _edge, presence, adapter = self._require_edge_and_supervisee(params["edge_id"])
        result = adapter.steer(presence, message=str(params["message"]))
        return adapter_result_to_dict(result)

    def _retire_via_adapter(
        self, retire_fn: Any, presence: dict[str, Any], *, kill_pane: bool
    ) -> list[str]:
        try:
            sig = inspect.signature(retire_fn)
            accepts_kill = "kill_pane" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            )
        except TypeError, ValueError:
            accepts_kill = False
        try:
            res = (
                retire_fn(presence, kill_pane=kill_pane)
                if accepts_kill
                else retire_fn(presence)
            )
        except Exception as exc:
            return [str(exc)]
        payload = getattr(res, "payload", None)
        if isinstance(payload, Mapping) and isinstance(
            payload.get("cleanup_errors"), list
        ):
            return [str(e) for e in payload["cleanup_errors"]]
        if not getattr(res, "ok", True):
            return [str(getattr(res, "message", None) or "retire cleanup failed")]
        return []

    def _retire_supervisee_runtime(
        self, presence: dict[str, Any] | None, *, kill_pane: bool
    ) -> list[str]:
        if presence is None:
            return []
        adapter = self.adapters.get(str(presence["harness"]))
        retire_fn = getattr(adapter, "retire", None)
        if callable(retire_fn):
            return self._retire_via_adapter(retire_fn, presence, kill_pane=kill_pane)
        pane_id = presence.get("tmux_pane")
        if kill_pane and isinstance(pane_id, str) and pane_id:
            try:
                self._tmux.kill_pane(pane_id)
            except (TmuxError, OSError) as exc:
                return [f"kill_pane {pane_id} failed: {exc}"]
        return []

    def _confirm_retiring_pane(
        self, presence: Mapping[str, Any] | None, edge_id: str
    ) -> bool:
        if presence is None or presence["ended_at"] is not None:
            return False
        if self.sessions.presence_confirmed(presence, self._tmux):
            return True
        self.sessions.expire_presence(presence, self._tmux, keep_edge=edge_id)
        return False

    def _end_presence_after_pane_close(self, presence: Mapping[str, Any]) -> list[str]:
        try:
            status = presence_status(presence, self._tmux)
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return [exc.message]
        if status in {"live", "identity-mismatch"}:
            return [f"pane {presence['tmux_pane']} is still open"]
        if not presence["ended_at"]:
            self.store.end_review_presence(str(presence["presence_id"]), now_iso())
        return []

    def _record_edge_retirement(self, edge_id: str, reason: str) -> None:
        self.store.retire_edge(edge_id, now_iso(), reason)
        self.events.notify_change()

    def retire_edge(
        self,
        edge_id: str,
        *,
        kill_pane: bool = True,
        reason: str = "human_retired",
    ) -> dict[str, Any]:
        """Retire an edge, stop its watcher/server, and optionally kill its pane."""
        edge = self.store.get_edge(edge_id)
        if edge is None:
            raise ProtocolError(ErrorCode.NOT_FOUND, f"edge not found: {edge_id}")
        start = (
            self.events.bound_review_start(edge_id)
            if edge["mandate"] == "review"
            else None
        )
        if start is not None:
            cleanup_errors = self.review_results.finish_bound_review(
                start,
                self.review_results.failed_bound_review(
                    "crash" if reason == "pane_gone" else "refused", reason
                ),
            )
            result = {
                "ok": not cleanup_errors,
                "edge_id": edge_id,
                "retired": True,
                "pane_id": start["payload_json"]["review"]["pane_id"],
            }
            if cleanup_errors:
                result["cleanup_errors"] = cleanup_errors
            return result
        presence = self.store.get_presence(str(edge["supervisee_presence_id"]))
        confirmed = self._confirm_retiring_pane(presence, edge_id)
        with self.binding.binding_lock(edge["supervisee_presence_id"]):
            self._record_edge_retirement(edge_id, reason)
        pane_id = (
            str(presence["tmux_pane"])
            if presence is not None and presence.get("tmux_pane")
            else None
        )
        remaining = self.store.list_active_edges_for_supervisee(
            str(edge["supervisee_presence_id"])
        )
        if remaining:
            self.binding.watch_binding(remaining[0])
            return {
                "ok": True,
                "edge_id": edge_id,
                "retired": True,
                "pane_id": pane_id,
                "runtime_retained": True,
            }
        closing_pane = kill_pane and confirmed
        cleanup_errors = self._retire_supervisee_runtime(
            presence, kill_pane=closing_pane
        )
        if kill_pane and presence is not None and not cleanup_errors:
            cleanup_errors.extend(self._end_presence_after_pane_close(presence))
        result: dict[str, Any] = {
            "ok": len(cleanup_errors) == 0,
            "edge_id": edge_id,
            "retired": True,
            "pane_id": pane_id,
        }
        if cleanup_errors:
            result["cleanup_errors"] = cleanup_errors
        return result

    def _handle_retire_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.retire_edge(
            str(params["edge_id"]),
            kill_pane=bool(params.get("kill_pane", True)),
            reason=str(params.get("reason") or "human_retired"),
        )

    def _handle_interrupt_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        _edge, presence, adapter = self._require_edge_and_supervisee(params["edge_id"])
        result = adapter.interrupt(presence)
        return adapter_result_to_dict(result)

    def _handle_compact_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        _edge, presence, adapter = self._require_edge_and_supervisee(params["edge_id"])
        compact_fn = getattr(adapter, "compact", None)
        if not callable(compact_fn):
            raise ProtocolError(
                ErrorCode.UNSUPPORTED_CAPABILITY,
                f"compact not supported for harness: {presence['harness']}",
            )
        return adapter_result_to_dict(compact_fn(presence))

    @property
    def rpc_verbs(self) -> tuple[str, ...]:
        """Return the verbs accepted by the request dispatcher."""
        return tuple(OPERATIONS)

    def _handle_ping(self) -> dict[str, Any]:
        return {"daemon_epoch": self.daemon_epoch, "status": "ok"}

    def _handle_status(self) -> dict[str, Any]:
        return {
            "daemon_epoch": self.daemon_epoch,
            "presences": self.store.list_active_presences(),
            "supervisor_instances": self.store.list_active_supervisor_instances(),
            "active_edges": self.store.list_active_edges(),
            "wake_failures": self.events.delivery.failures(),
        }

    def _handle_restart_daemon(self) -> dict[str, Any]:
        return {"daemon_epoch": self.restart_daemon()}

    def _dispatch_rpc(
        self,
        method: str,
        params: dict[str, Any],
        *,
        caller_presence_id: str | None = None,
    ) -> dict[str, Any]:
        row = OPERATIONS.get(method)
        if row is None:
            raise ProtocolError(ErrorCode.INVALID_REQUEST, f"unknown method: {method}")
        handler = attrgetter(row.handler)(self)
        if row.arguments == "none":
            return handler()
        if row.arguments == "caller":
            return handler(caller_presence_id)
        if row.arguments == "mapping":
            if row.pass_caller:
                return handler(params, caller_presence_id=caller_presence_id)
            return handler(params)
        if row.pass_caller:
            return handler(**params, caller_presence_id=caller_presence_id)
        return handler(**params)

    def _live_supervisee(
        self,
        edge: Mapping[str, Any],
        *,
        include_agy_startup: bool = False,
        include_holds: bool = False,
    ) -> tuple[Any, dict[str, Any]] | None:
        harness = str(edge["supervisee_harness"])
        adapter = self.adapters.get(harness)
        if adapter is None:
            return None
        try:
            presence = self.sessions.live_presence(str(edge["supervisee_presence_id"]))
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return None
        if presence is None:
            return None
        if (
            (include_holds and harness == "claude")
            or str(presence.get("endpoint_addr") or "").strip()
            or (include_agy_startup and harness == "agy" and presence.get("tmux_pane"))
        ):
            return adapter, presence
        return None

    def _query_live_supervisee(
        self, edge: Mapping[str, Any], *, readable: bool = False
    ) -> dict[str, Any]:
        live = self._live_supervisee(
            edge, include_agy_startup=True, include_holds=readable
        )
        if live is None:
            return {}
        adapter, presence = live
        extra: dict[str, Any] = {}
        errors: list[str] = []
        extra.update(
            self.pending.pending_details(adapter, presence, edge, readable=readable)
        )
        if "live_error" in extra:
            errors.append(extra["live_error"])
        check_fn = getattr(adapter, "check_presence", None)
        if callable(check_fn):
            ok, payload, err = safe_adapter_query(check_fn, presence)
            if ok:
                extra["live_status"] = payload
            elif payload.get("startup_blocker") and not readable:
                return {"live_status": payload, "live_error": err}
            elif err:
                if payload:
                    extra["live_status"] = payload
                errors.append(err)
        if errors:
            extra["live_error"] = "; ".join(errors)
        return extra

    def _worker_pending(
        self, worker: dict[str, Any], adapter: Any
    ) -> tuple[list[dict[str, Any]], str | None]:
        try:
            if not self.sessions.presence_confirmed(worker, self._tmux):
                return [], "worker pane missing or replaced"
        except ProtocolError as exc:
            return [], str(exc)
        query = getattr(adapter, "pending_for_listing", None) or getattr(
            adapter, "pending_approvals", None
        )
        if query is None:
            return [], "pending approvals unavailable"
        _, payload, error = safe_adapter_query(query, worker)
        return payload.get("pending", []), error

    def _worker_row(self, edge: dict[str, Any]) -> dict[str, Any]:
        worker = self.store.get_presence(edge["supervisee_presence_id"]) or {}
        harness = edge["supervisee_harness"]
        edge_id = edge["edge_id"]
        grants = self.store.list_active_approval_mandates_for_edge(
            edge_id, include_revoked=True
        )
        row: dict[str, Any] = {
            "approval_mandate": _grant_status(grants),
            "edge_id": edge_id,
            "instance_id": edge["instance_id"],
            "pane": worker.get("tmux_pane"),
            "window": edge["supervisee_tmux_window"],
            "harness": harness,
            "thread_id": worker.get("vendor_session_id"),
            "requests": [],
            "state": "unknown",
        }
        if not worker or worker["ended_at"]:
            return dict(row, error="worker presence unavailable")
        events = self.store.list_events_for_edge(edge_id, limit=20)
        row["last_stop"] = next(
            (
                e["payload_json"]
                for e in events
                if e["kind"] == "stop"
                and e["payload_json"].get("thread_id")
                and e["payload_json"].get("lineage") != "helper"
            ),
            None,
        )
        adapter = self.adapters.get(harness)
        if worker["presence_id"] in self.events.outages:
            return dict(row, state="lost_sight")
        pending, error = self._worker_pending(worker, adapter)
        if error:
            return dict(row, error=error)
        if pending and harness == "codex":
            row["state"] = "waiting"
        pending = [
            req for req in pending if self.pending.request_on_edge(req, worker, edge_id)
        ]
        if pending:
            pending = self.pending.with_request_evidence(edge, worker, pending)
            return dict(
                row,
                state="waiting",
                requests=[
                    listing_request(req, request_answer(req, grants, harness), harness)
                    for req in pending
                ],
            )
        if row["state"] == "waiting":
            return row
        return self._worker_status(row, adapter, worker)

    @staticmethod
    def _worker_status(
        row: dict[str, Any], adapter: Any, worker: dict[str, Any]
    ) -> dict[str, Any]:
        _, info, error = safe_adapter_query(
            getattr(adapter, "check_presence", None), worker
        )
        if error:
            return dict(row, error=error)
        if "waitingOnApproval" in info.get("active_flags", []):
            return dict(row, state="waiting", error="approval details unavailable")
        state = {"active": "running", "idle": "idle"}.get(
            info.get("thread_status"), info.get("state")
        )
        if state:
            return dict(row, state=state)
        return dict(row, error="adapter did not report running or idle")

    def _unlinked_panes(self, caller: str) -> list[dict[str, Any]]:
        supervisor = self.store.get_presence(caller)
        if not supervisor:
            return []
        owner = supervisor["tmux_server_pid"], supervisor["tmux_pane"]
        rows = sorted(
            self.store.linked_panes(), key=lambda r: r["retired_at"] or "infinity"
        )
        latest = {(r["tmux_server_pid"], r["tmux_pane"]): r for r in rows}
        result = []
        active = {
            (p["tmux_server_pid"], p["tmux_pane"]): p
            for p in self.store.list_active_presences()
        }
        for (server, pane), row in latest.items():
            if (server, row["supervisor_pane"]) != owner or not row["retired_at"]:
                continue
            current = active.get((server, pane))
            if current and current["presence_id"] != row["supervisee_presence_id"]:
                continue
            live = self.sessions.observe_tmux_pane(pane, self._tmux)
            worker = row | {"tmux_window": row["supervisee_tmux_window"]}
            if live and live.matches_presence(worker | {"pid": live.pane_pid}):
                result.append(
                    {
                        "pane_id": pane,
                        "harness": row["supervisee_harness"],
                        "reason": row["retire_reason"],
                    }
                )
        return result

    def list_workers(self, caller: str | None) -> dict[str, Any]:
        if not caller:
            raise ProtocolError(ErrorCode.REFUSED, "registered supervisor required")
        instances = {
            i["instance_id"]
            for i in self.store.list_active_supervisor_instances()
            if i["supervisor_presence_id"] == caller
            and int(i["daemon_epoch"]) == self.daemon_epoch
        }
        return {
            "unlinked_panes": self._unlinked_panes(caller),
            "instance_id": next(iter(instances)) if len(instances) == 1 else None,
            "workers": [
                self._worker_row(edge)
                for edge in self.store.list_active_edges()
                if edge["instance_id"] in instances
            ],
        }

    def _siblings_waiting(self, edge_id: str) -> int:
        deadline = time.monotonic() + 0.2
        unknown = []
        recorded = 0
        for sibling in self.store.sibling_workers(edge_id):
            worker = sibling.worker
            adapter = self.adapters.get(worker["harness"])
            pending = getattr(adapter, "recorded_requests", None)
            if sibling.pending_wake or (
                pending
                and any(
                    self.pending.request_on_edge(req, worker, sibling.edge_id)
                    for req in pending(worker)
                )
            ):
                recorded += 1
            else:
                unknown.append(sibling)
        return recorded + self._probe_unknown_siblings(unknown, deadline)

    def _probe_unknown_siblings(self, workers: list[Sibling], deadline: float) -> int:
        probes: list[Future[bool]] = []
        for sibling in workers:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not self._sibling_slots.acquire(timeout=remaining):
                break
            probe: Future[bool] = Future()
            try:
                threading.Thread(
                    target=self._probe_sibling, args=(sibling, probe), daemon=True
                ).start()
            except RuntimeError:
                self._sibling_slots.release()
                break
            probes.append(probe)
        done, _ = wait(probes, timeout=max(0, deadline - time.monotonic()))
        return sum(f.result() for f in done)

    def _probe_sibling(self, sibling: Sibling, result: Future[bool]) -> None:
        try:
            result.set_result(self._sibling_waiting(sibling))
        except Exception:
            _LOGGER.exception("Sibling state unknown for edge %s", sibling.edge_id)
            result.set_result(False)
        finally:
            self._sibling_slots.release()

    def _sibling_waiting(self, sibling: Sibling) -> bool:
        worker = sibling.worker
        harness = worker["harness"]
        adapter = self.adapters.get(harness)
        pending, error = self._worker_pending(worker, adapter)
        if error or pending or harness != "codex":
            return not error and any(
                self.pending.request_on_edge(req, worker, sibling.edge_id)
                for req in pending
            )
        # A status flag alone cannot identify one of several bindings.
        bindings = self.store.list_active_edges_for_supervisee(worker["presence_id"])
        return (
            len(bindings) == 1
            and bindings[0]["edge_id"] == sibling.edge_id
            and self._worker_status({"state": "unknown"}, adapter, worker)["state"]
            == "waiting"
        )

    def _readable_inspection(self, edge: dict[str, Any]) -> dict[str, Any]:
        worker = self.store.get_presence(edge["supervisee_presence_id"]) or {}
        grants = self.store.list_active_approval_mandates_for_edge(
            edge["edge_id"], include_revoked=True
        )
        result = {
            "worker": worker.get("vendor_session_id") or edge["supervisee_presence_id"],
            "pane": worker.get("tmux_pane"),
            "grants": [
                {
                    **grant_fields(g),
                    "cwd_root": g["cwd_root"],
                    "state": inactive_reason(g) or "live",
                }
                for g in grants
            ],
        }
        if edge.get("retired_at"):
            return result
        live = self._query_live_supervisee(edge, readable=True)
        if "pending_approvals" in live:
            live["pending_approvals"] = [
                self.pending.inspection_request(edge["edge_id"], worker, req, grants)
                for req in live["pending_approvals"]
            ]
        return result | live

    def _handle_inspect_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        edge_id = params["edge_id"]
        edge = self.store.get_edge(edge_id)
        stored_review = self.review_results.for_inspection(edge_id, edge)
        if edge is None:
            if stored_review is not None:
                return {
                    "edge": None,
                    "events": [],
                    "review_result": dict(stored_review),
                }
            raise ProtocolError(ErrorCode.NOT_FOUND, f"edge not found: {edge_id}")
        result: dict[str, Any] = {
            "edge": edge,
            "events": self.store.list_events_for_edge(
                edge_id, limit=int(params.get("limit", 20))
            ),
        }
        if stored_review is not None:
            result["review_result"] = dict(stored_review)
        if params.get("readable", False):
            result.update(self._readable_inspection(edge))
        elif edge.get("retired_at") is None:
            result.update(self._query_live_supervisee(edge))
            grants = self.store.list_active_approval_mandates_for_edge(edge_id)
            if grants:
                result["approval_mandates"] = [grant_fields(g) for g in grants]
        return result

    def _handle_tail_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        edge_id = params["edge_id"]
        limit = int(params.get("limit", 20))
        edge = self.binding.require_active_edge(edge_id, allow_unverified=True)
        result: dict[str, Any] = {
            "events": self.store.list_events_for_edge(edge_id, limit=limit)
        }
        if edge["supervisee_harness"] == "agy":
            result["pending_approvals"] = self.agy_dialogs.list_pending_agy_approvals(
                {"edge_id": edge_id}
            )["pending"]
        live = self._live_supervisee(edge)
        if live is not None:
            adapter, presence = live
            if edge["supervisee_harness"] == "codex":
                result.update(self.pending.pending_details(adapter, presence, edge))
            tail = getattr(adapter, "tail", None)
            if callable(tail):
                ok, payload, error = safe_adapter_query(tail, presence, limit=limit)
                items = payload.get("items")
                if ok and isinstance(items, list):
                    result["items"] = items
                elif error:
                    result["live_error"] = error
        return result

    def handle_request_with_context(
        self, request: Request
    ) -> tuple[Response, str | None]:
        """Handle one decoded Request and return (Response, resolved_presence_id)."""
        context = CallerContext()
        token = hook_deadline.set(stop_deadline())
        row = OPERATIONS.get(request.method, UNKNOWN)
        budget = pane_timeout.set(row.pane_timeout)
        try:
            caller_id = self.callers.resolve(
                request.caller_presence_id, request.params, row, context
            )
            self.check_mcp_permission(caller_id, request.method)
            excluded = (
                _AUTO_CALLER_KEYS if row.forward_identity else _CALLER_METADATA_KEYS
            )
            dispatch_params = {
                key: value
                for key, value in request.params.items()
                if key not in excluded
            }
            pane = request.params.get("caller_tmux_pane")
            if pane and caller_id is None and row.fallback_pane:
                dispatch_params.setdefault("tmux_pane", pane)
            result = self._dispatch_rpc(
                request.method, dispatch_params, caller_presence_id=caller_id
            )
            resolved_out = (
                str(result["presence_id"])
                if row.caller is not Caller.EXISTING_TARGET
                and isinstance(result, Mapping)
                and isinstance(result.get("presence_id"), str)
                else caller_id
            )
            return Response.success(request.request_id, result), resolved_out
        except ProtocolError as exc:
            return (
                Response.failure(
                    request.request_id, exc.code, exc.message, details=exc.details
                ),
                context.presence_id,
            )
        except (KeyError, ValueError, TypeError) as exc:
            return (
                Response.failure(
                    request.request_id,
                    ErrorCode.INVALID_REQUEST,
                    f"invalid parameters for {request.method}: {exc}",
                ),
                context.presence_id,
            )
        except Exception as exc:
            return (
                Response.failure(
                    request.request_id,
                    ErrorCode.INTERNAL_ERROR,
                    f"internal error handling {request.method}: {exc}",
                ),
                context.presence_id,
            )
        finally:
            pane_timeout.reset(budget)
            hook_deadline.reset(token)

    def handle_request(self, request: Request) -> Response:
        """Handle one decoded protocol Request and return a Response."""
        return self.handle_request_with_context(request)[0]
