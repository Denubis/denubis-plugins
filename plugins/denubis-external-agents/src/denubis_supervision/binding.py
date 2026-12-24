"""Supervisor links, daemon restarts and approval mandates."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from weakref import WeakValueDictionary

from denubis_supervision import schema
from denubis_supervision.event_keys import Key, offer_key
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.store import now_iso, parse_dt

if TYPE_CHECKING:
    from collections.abc import Callable

    from denubis_supervision.callers import Callers
    from denubis_supervision.events import Events
    from denubis_supervision.sessions import Sessions
    from denubis_supervision.store import SupervisionStore


def inactive_reason(mandate: Mapping[str, Any]) -> str | None:
    if mandate["revoked_at"] is not None:
        return "revoked"
    if parse_dt(mandate["expires_at"]) <= datetime.now(UTC):
        return "expired"
    return None


def _extract_approval_mandate_spec(
    params: Mapping[str, Any],
) -> dict[str, Any] | None:
    raw = params.get("approval_mandate")
    if raw is not None:
        if not isinstance(raw, Mapping):
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, "approval_mandate must be an object"
            )
        return {
            "task_statement": str(raw.get("task_statement") or ""),
            "cwd_root": str(raw.get("cwd_root") or ""),
            "expires_at": raw.get("expires_at"),
            "granted_by": str(raw.get("granted_by") or "human_command"),
        }
    flat_keys = (
        "approval_task_statement",
        "approval_cwd_root",
        "approval_expires_at",
    )
    if any(params.get(key) is not None for key in flat_keys):
        return {
            "task_statement": str(params.get("approval_task_statement") or ""),
            "cwd_root": str(params.get("approval_cwd_root") or ""),
            "expires_at": params.get("approval_expires_at"),
            "granted_by": str(params.get("approval_granted_by") or "human_command"),
        }
    return None


def _validate_approval_mandate_fields(
    *,
    supervisor_harness: str,
    supervisee_harness: str,
    task_statement: str,
    cwd_root: str,
    expires_at: datetime | str | None,
) -> datetime:
    if supervisor_harness == supervisee_harness:
        raise ProtocolError(
            ErrorCode.MANDATE_VIOLATION,
            "same-family approval mandates are prohibited (ADR 0011)",
        )
    if not task_statement.strip():
        raise ProtocolError(ErrorCode.MANDATE_VIOLATION, "task_statement is required")
    if not cwd_root.strip():
        raise ProtocolError(ErrorCode.MANDATE_VIOLATION, "cwd_root is required")
    if expires_at is None:
        raise ProtocolError(ErrorCode.MANDATE_VIOLATION, "expires_at is required")
    exp_dt = parse_dt(expires_at)
    if exp_dt <= datetime.now(UTC):
        raise ProtocolError(
            ErrorCode.MANDATE_VIOLATION, "expires_at must be in the future"
        )
    return exp_dt


@dataclass(kw_only=True, eq=False)
class Binding:
    """Serialise changes to a worker's links, grants and approval decisions."""

    store: SupervisionStore
    sessions: Sessions
    callers: Callers
    get_events: Callable[[], Events]
    get_adapters: Callable[[], dict[str, Any]]
    bound_review_lock: threading.RLock
    expire_bound_reviews: Callable[[], list[str]]
    get_review_result: Callable[..., dict[str, Any]]
    _binding_guard: threading.Lock = field(init=False, default_factory=threading.Lock)
    _binding_locks: WeakValueDictionary[str, threading.RLock] = field(
        init=False, default_factory=WeakValueDictionary
    )

    @property
    def events(self) -> Events:
        return self.get_events()

    def start_daemon_epoch(self) -> int:
        """Advance daemon_epoch past stored max and expire pre-restart edges."""
        with self.bound_review_lock:
            self.sessions.advance_epoch(self.store.get_max_daemon_epoch())
            groups: dict[str, list[dict[str, Any]]] = {}
            for edge in self.store.list_active_edges():
                groups.setdefault(edge["supervisor_presence_id"], []).append(edge)
            reviews = set(self.expire_bound_reviews())
            self.store.retire_all_instances_and_edges(now_iso(), "daemon_restart")
        self.sessions.reconcile_live_panes(skip_unavailable=True)
        for supervisor, links in groups.items():
            if self.sessions.live_presence(supervisor, allow_unverified=True) is None:
                continue
            anchor = min(links, key=lambda link: link["edge_id"])
            self.events.record_resolved_event(
                producer_key=Key.RESTART.build(anchor["edge_id"]),
                kind="error",
                resolved_presence=anchor["supervisee_presence_id"],
                edge_id=anchor["edge_id"],
                payload_json={
                    "links": [self._restart_link(link, reviews) for link in links]
                },
            )
        for presence in self.store.list_active_presences():
            if presence["presence_id"] not in groups:
                self.events.resume_wakes(presence["presence_id"])
        return self.sessions.daemon_epoch

    def _restart_link(self, edge: dict[str, Any], reviews: set[str]) -> str:
        eid = edge["edge_id"]
        worker = self.store.get_presence(edge["supervisee_presence_id"]) or {}
        pane = worker.get("tmux_pane") or "unknown"
        harness = edge["supervisee_harness"]
        action = "bind again"
        if eid in reviews:
            review = self.get_review_result(edge_id=eid)
            action = f"review failed ({review['dispatch_id']}) — rerun review"
        elif worker.get("ended_at"):
            action = self._ended_registration_advice(pane, worker)
        elif harness == "codex" and (endpoint := worker.get("endpoint_addr")):
            try:
                Path(endpoint).stat()
            except FileNotFoundError:
                action = "server is gone — bind then new in this pane"
            except OSError:
                action = "bind again"
        return f"{eid} {harness} pane {pane} — {action}"

    def _ended_registration_advice(self, pane: str, worker: dict[str, Any]) -> str:
        try:
            live = self.sessions.observe_tmux_pane(pane, self.sessions.tmux)
        except ProtocolError:
            return "registration ended — check pane and worker before binding"
        if live and live.server_pid == worker["tmux_server_pid"]:
            return (
                "pane is open but registration ended — verify the worker, "
                "have it run supervision-ctl register, then bind again"
            )
        return "pane is gone — spawn a replacement"

    def restart_daemon(self) -> int:
        """Increment daemon_epoch and expire ALL active instances and edges (AC-11)."""
        with self.bound_review_lock:
            self.sessions.advance_epoch(
                max(self.sessions.daemon_epoch, self.store.get_max_daemon_epoch())
            )
            self.expire_bound_reviews()
            self.store.retire_all_instances_and_edges(now_iso(), "daemon_restarted")
        self.events.notify_change()
        return self.sessions.daemon_epoch

    def require_active_edge(
        self, edge_id: str, *, allow_unverified: bool = False
    ) -> dict[str, Any]:
        edge = self.store.get_edge(edge_id)
        if edge is None:
            raise ProtocolError(ErrorCode.NOT_FOUND, f"edge not found: {edge_id}")
        if edge["retired_at"] is not None:
            reason = edge["retire_reason"]
            message = f"edge expired: {edge_id} ({reason})"
            if reason in {"daemon_restart", "daemon_restarted"}:
                message += ". Daemon restarted. Run bind again for this worker."
            raise ProtocolError(ErrorCode.EDGE_EXPIRED, message)
        self.sessions.require_active_instance(
            edge["instance_id"], allow_unverified=allow_unverified
        )
        worker = self.sessions.live_presence(
            str(edge["supervisee_presence_id"]), allow_unverified=allow_unverified
        )
        if worker is None:
            raise ProtocolError(ErrorCode.EDGE_EXPIRED, f"worker pane gone: {edge_id}")
        return edge

    def binding_lock(self, worker_id: str) -> threading.RLock:
        """Order grant changes and live decisions for one worker only."""
        with self._binding_guard:
            return self._binding_locks.setdefault(worker_id, threading.RLock())

    def bind_edge(
        self,
        instance_id: str,
        supervisee_presence_id: str,
        *,
        mandate: str,
        allowed_scope: str | None = None,
        allow_cross_window: bool = False,
    ) -> dict[str, Any]:
        with self.binding_lock(supervisee_presence_id):
            edge, _ = self._bind_or_reuse(
                instance_id,
                supervisee_presence_id,
                mandate,
                allowed_scope,
                allow_cross_window=allow_cross_window,
            )
        self.watch_binding(edge)
        return edge

    def watch_binding(self, edge: dict[str, Any]) -> None:
        if edge["supervisee_harness"] != "codex":
            return
        watch = getattr(self.get_adapters().get("codex"), "watch_bound_worker", None)
        worker = self.store.get_presence(edge["supervisee_presence_id"])
        if watch and worker and worker["endpoint_kind"] == "codex_rpc":
            pid = worker["presence_id"]
            if pid in self.events.outages or pid in self.events.unwatched_outages:
                self.get_adapters()["codex"].retry_permission_watch(
                    worker, lambda ready: self.events.watch_result(worker, ready)
                )
            else:
                watch(worker)
            self.events.offer_pending(worker)

    def _bind_or_reuse(
        self,
        instance_id: str,
        supervisee_presence_id: str,
        mandate: str,
        allowed_scope: str | None,
        *,
        allow_cross_window: bool,
    ) -> tuple[dict[str, Any], bool]:
        """Return the active binding and whether this call created it."""
        inst = self.sessions.require_active_instance(instance_id)
        if mandate not in schema.MANDATES:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid mandate: {mandate}"
            )
        worker = self.sessions.require_live_presence(supervisee_presence_id)
        if inst["supervisor_presence_id"] == supervisee_presence_id:
            raise ProtocolError(ErrorCode.REFUSED, "self-supervision is prohibited")
        if inst["tmux_server_pid"] != worker["tmux_server_pid"]:
            raise ProtocolError(
                ErrorCode.REFUSED, "cross-server supervision is prohibited"
            )
        if not isinstance(allow_cross_window, bool):
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, "allow_cross_window must be a boolean"
            )
        if inst["tmux_window"] != worker["tmux_window"] and not allow_cross_window:
            raise ProtocolError(
                ErrorCode.REFUSED,
                "cross-window supervision requires explicit allow_cross_window opt-in",
            )
        for existing in self.store.list_active_edges_for_supervisee(
            supervisee_presence_id
        ):
            if (
                existing["instance_id"],
                existing["mandate"],
                existing["allowed_scope"],
            ) == (instance_id, mandate, allowed_scope):
                return existing, False
        record = {
            "edge_id": str(uuid.uuid7()),
            "instance_id": instance_id,
            "supervisor_presence_id": inst["supervisor_presence_id"],
            "supervisor_harness": inst["supervisor_harness"],
            "supervisee_presence_id": supervisee_presence_id,
            "supervisee_harness": worker["harness"],
            "tmux_server_pid": inst["tmux_server_pid"],
            "tmux_window": inst["tmux_window"],
            "supervisee_tmux_window": worker["tmux_window"],
            "allow_cross_window": allow_cross_window,
            "mandate": mandate,
            "allowed_scope": allowed_scope,
            "created_at": now_iso(),
            "retired_at": None,
            "retire_reason": None,
        }
        edge = self.store.create_edge(record)
        self.events.notify_change()
        return edge, True

    def grant_approval_mandate(
        self,
        edge_id: str,
        *,
        task_statement: str,
        cwd_root: str,
        expires_at: datetime | str,
        granted_by: str,
    ) -> dict[str, Any]:
        edge = self.require_active_edge(edge_id)
        with self.binding_lock(edge["supervisee_presence_id"]):
            return self._grant(
                edge_id,
                task_statement=task_statement,
                cwd_root=cwd_root,
                expires_at=expires_at,
                granted_by=granted_by,
                replace=False,
            )

    def _grant(
        self,
        edge_id: str,
        *,
        task_statement: str,
        cwd_root: str,
        expires_at: datetime | str,
        granted_by: str,
        replace: bool,
    ) -> dict[str, Any]:
        """Validate and persist a cross-family grant (ADR 0011/0013/0022)."""
        edge = self.require_active_edge(edge_id)
        exp_dt = _validate_approval_mandate_fields(
            supervisor_harness=str(edge["supervisor_harness"]),
            supervisee_harness=str(edge["supervisee_harness"]),
            task_statement=task_statement,
            cwd_root=cwd_root,
            expires_at=expires_at,
        )
        record = {
            "mandate_id": str(uuid.uuid7()),
            "edge_id": edge_id,
            "supervisor_harness": edge["supervisor_harness"],
            "supervisee_harness": edge["supervisee_harness"],
            "task_statement": task_statement.strip(),
            "cwd_root": cwd_root.strip(),
            "expires_at": exp_dt.isoformat(),
            "granted_by": granted_by,
            "revoked_at": None,
        }
        grant = self.store.create_approval_mandate(record, replace=replace)
        # Binding with replacement also revokes the edge's previous mandates.
        self.events.notify_change()
        return grant

    def codex_permission_edge(
        self, worker: Mapping[str, Any], req: Mapping[str, Any]
    ) -> str | None:
        active = self.store.list_active_edges_for_supervisee(worker["presence_id"])
        for binding in active:
            edge = str(binding["edge_id"])
            if self.store.get_event_by_producer_key(offer_key(worker, req, edge)):
                return edge
        return str(active[0]["edge_id"]) if active else None

    def active_binding_ids(self, presence_id: str) -> set[str]:
        return {
            edge["edge_id"]
            for edge in self.store.list_active_edges_for_supervisee(presence_id)
        }

    def resolve_active_edge_for_supervisee(self, presence_id: str) -> str | None:
        active_edges = self.store.list_active_edges_for_supervisee(presence_id)
        if not active_edges:
            return None
        return str(active_edges[0]["edge_id"])

    def _prevalidate_bind_approval_mandate(
        self,
        instance_id: str,
        supervisee_id: str,
        mandate_spec: Mapping[str, Any],
    ) -> None:
        inst = self.sessions.require_active_instance(instance_id)
        worker = self.sessions.require_live_presence(supervisee_id)
        _validate_approval_mandate_fields(
            supervisor_harness=str(inst["supervisor_harness"]),
            supervisee_harness=str(worker["harness"]),
            task_statement=str(mandate_spec["task_statement"]),
            cwd_root=str(mandate_spec["cwd_root"]),
            expires_at=mandate_spec["expires_at"],
        )

    def handle_bind_edge(
        self,
        params: dict[str, Any],
        *,
        caller_presence_id: str | None = None,
    ) -> dict[str, Any]:
        supervisee_id = params.get("supervisee_presence_id")
        pane = params.get("supervisee_pane")
        if not supervisee_id and not pane:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST,
                "supervisee_presence_id or supervisee_pane is required",
            )
        instance_id = params.get("instance_id")
        if not instance_id:
            caller = self.callers.ensure_supervisor_presence(
                caller_presence_id=caller_presence_id, params=params, default_cwd="."
            )
            if caller is None:
                raise ProtocolError(
                    ErrorCode.INVALID_REQUEST,
                    "instance_id is required when supervisor presence is unknown",
                )
            inst = self.sessions.ensure_supervisor_instance(str(caller["presence_id"]))
            instance_id = str(inst["instance_id"])
        if not supervisee_id:
            instance = self.sessions.require_active_instance(str(instance_id))
            found = self.store.find_active_presence(
                tmux_pane=str(pane), tmux_server_pid=instance["tmux_server_pid"]
            )
            if found is None:
                raise ProtocolError(
                    ErrorCode.NOT_FOUND, f"no active presence found for pane: {pane}"
                )
            supervisee_id = str(found["presence_id"])
        mandate_spec = _extract_approval_mandate_spec(params)
        if mandate_spec is not None:
            self._prevalidate_bind_approval_mandate(
                str(instance_id), str(supervisee_id), mandate_spec
            )
        with self.binding_lock(str(supervisee_id)):
            edge, created = self._bind_or_reuse(
                str(instance_id),
                str(supervisee_id),
                str(params["mandate"]),
                params.get("allowed_scope"),
                allow_cross_window=params.get("allow_cross_window", False),
            )
            if mandate_spec is not None:
                self._attach_grant(edge, created, mandate_spec)
        self.watch_binding(edge)
        return edge

    def _attach_grant(
        self, edge: dict[str, Any], created: bool, spec: dict[str, Any]
    ) -> None:
        edge_id = edge["edge_id"]
        try:
            old = self.store.list_active_approval_mandates_for_edge(edge_id)
            edge["replaced_live_mandate"] = any(inactive_reason(g) is None for g in old)
            edge["approval_mandate"] = self._grant(edge_id, replace=True, **spec)
        except Exception:
            if created:
                self.store.retire_edge(edge_id, now_iso(), "bind_mandate_failed")
            raise
