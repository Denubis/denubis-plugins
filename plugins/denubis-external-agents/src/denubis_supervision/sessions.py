"""Pane-backed sessions, supervisor instances and their lifetimes."""

from __future__ import annotations

import secrets
import threading
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from denubis_supervision import schema
from denubis_supervision.event_keys import Key
from denubis_supervision.process_owner import ProcessCleanupError
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.store import now_iso
from denubis_supervision.tmux import TmuxError, TmuxPaneGone

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from denubis_supervision.events import Events
    from denubis_supervision.process_owner import ProcessOwner
    from denubis_supervision.store import SupervisionStore
    from denubis_supervision.tmux import PaneMembership, TmuxController

_BASE32_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"

HARNESS_ENDPOINT_KIND: dict[str, str] = {
    "codex": "codex_rpc",
    "agy": "agy_agentapi",
    "claude": "claude_inbox",
}


def generate_address() -> str:
    """Generate a stable ag-<10 base32> participant address (ADR 0019)."""
    suffix = "".join(secrets.choice(_BASE32_ALPHABET) for _ in range(10))
    return f"ag-{suffix}"


def presence_status(presence: Mapping[str, Any], tmux: TmuxController) -> str:
    pane = str(presence["tmux_pane"])
    server = presence["tmux_server_pid"]
    try:
        membership = tmux.query_pane(pane)
    except TmuxPaneGone as exc:
        if exc.server_gone or (exc.server_pid is not None and exc.server_pid != server):
            return "dead-server"
        return "dead-pane"
    except (OSError, TmuxError) as exc:
        raise ProtocolError(
            ErrorCode.SERVICE_UNAVAILABLE,
            f"tmux could not observe pane {pane!r}: {exc}",
        ) from exc
    if membership.server_pid != server:
        return "dead-server"
    return "live" if membership.matches_presence(presence) else "identity-mismatch"


@dataclass
class PaneChanges:
    ended: dict[str, None] = field(default_factory=dict)
    retired: dict[str, None] = field(default_factory=dict)


# Edge retirement can expire other panes recursively on this request.
pane_changes: ContextVar[PaneChanges | None] = ContextVar("pane_changes", default=None)


@dataclass(kw_only=True, eq=False)
class Sessions:
    """Own pane identity and expire links after releasing the presence lock."""

    store: SupervisionStore
    tmux: TmuxController
    daemon_epoch: int
    get_events: Callable[[], Events]
    get_adapters: Callable[[], dict[str, Any]]
    get_process_owner: Callable[[], ProcessOwner]
    bound_review_lock: threading.RLock
    expire_bound_reviews: Callable[[str], list[str]]
    retire_edge: Callable[..., dict[str, Any]]
    record_edge_retirement: Callable[[str, str], None]
    _presence_lock: threading.Lock = field(init=False, default_factory=threading.Lock)

    @property
    def events(self) -> Events:
        return self.get_events()

    def advance_epoch(self, previous: int) -> None:
        self.daemon_epoch = previous + 1

    @staticmethod
    def observe_tmux_pane(pane: str, tmux: TmuxController) -> PaneMembership | None:
        try:
            return tmux.query_pane(pane)
        except TmuxPaneGone:
            return None
        except (OSError, TmuxError) as exc:
            raise ProtocolError(
                ErrorCode.SERVICE_UNAVAILABLE,
                f"tmux could not observe pane {pane!r}: {exc}",
            ) from exc

    def require_tmux_pane(self, pane: str) -> PaneMembership:
        membership = self.observe_tmux_pane(pane, self.tmux)
        if membership is None:
            raise ProtocolError(
                ErrorCode.SERVICE_UNAVAILABLE, f"tmux has no pane {pane!r}"
            )
        return membership

    def presence_confirmed(
        self, presence: Mapping[str, Any], tmux: TmuxController
    ) -> bool:
        return presence_status(presence, tmux) == "live"

    def live_presence(
        self, presence_id: str, *, allow_unverified: bool = False
    ) -> dict[str, Any] | None:
        presence = self.store.get_presence(presence_id)
        if presence is None or presence["ended_at"] is not None:
            return None
        try:
            confirmed = self.presence_confirmed(presence, self.tmux)
        except ProtocolError as exc:
            if not allow_unverified or exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return presence
        if confirmed:
            return presence
        self.expire_presence(presence, self.tmux)
        return None

    def require_live_presence(
        self, presence_id: str, *, allow_unverified: bool = False
    ) -> dict[str, Any]:
        presence = self.live_presence(presence_id, allow_unverified=allow_unverified)
        if presence is None:
            raise ProtocolError(ErrorCode.NOT_FOUND, f"no live presence: {presence_id}")
        return presence

    def register_presence(
        self,
        *,
        harness: str,
        project_realpath: str,
        tmux_server_pid: int | None = None,
        tmux_window: str | None = None,
        tmux_pane: str,
        pid: int | None = None,
        endpoint_kind: str = "none",
        endpoint_addr: str | None = None,
        vendor_session_id: str | None = None,
        address: str | None = None,
        capabilities: list[str] | None = None,
    ) -> dict[str, Any]:
        """Register or refresh a live pane-backed participant presence."""
        # Older clients also supplied window and pane PID. Always observe both.
        del tmux_window, pid
        return self.register_observed_presence(
            expected_server=tmux_server_pid,
            harness=harness,
            project_realpath=project_realpath,
            tmux_pane=tmux_pane,
            endpoint_kind=endpoint_kind,
            endpoint_addr=endpoint_addr,
            vendor_session_id=vendor_session_id,
            address=address,
            capabilities=capabilities,
        )

    def register_observed_presence(
        self,
        *,
        expected_server: int | None = None,
        harness: str,
        project_realpath: str,
        tmux_pane: str,
        endpoint_kind: str = "none",
        endpoint_addr: str | None = None,
        vendor_session_id: str | None = None,
        address: str | None = None,
        capabilities: list[str] | None = None,
    ) -> dict[str, Any]:
        if harness not in schema.HARNESSES:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid harness: {harness}"
            )
        if endpoint_kind not in schema.ENDPOINT_KINDS:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid endpoint_kind: {endpoint_kind}"
            )
        membership = self.require_tmux_pane(tmux_pane)
        if expected_server and membership.server_pid != expected_server:
            raise ProtocolError(ErrorCode.SERVICE_UNAVAILABLE, "tmux server mismatch")
        record = {
            "presence_id": str(uuid.uuid7()),
            "address": address,
            "harness": harness,
            "vendor_session_id": vendor_session_id,
            "project_realpath": project_realpath,
            "tmux_server_pid": membership.server_pid,
            "tmux_window": membership.window_id,
            "tmux_pane": membership.pane_id,
            "pid": membership.pane_pid,
            "endpoint_kind": endpoint_kind,
            "endpoint_addr": endpoint_addr,
            "capabilities": list(capabilities or []),
            "seen_at": now_iso(),
            "ended_at": None,
        }
        with self._presence_lock:
            registered, previous, route_changed = self._upsert_observed_presence(record)
        record_owner = getattr(
            self.get_adapters().get(harness), "record_presence_owner", None
        )
        if callable(record_owner) and registered["endpoint_addr"]:
            presence_id = str(registered["presence_id"])
            try:
                record_owner(registered["endpoint_addr"], presence_id)
            except OSError as exc:
                self.store.end_review_presence(presence_id, now_iso())
                raise ProtocolError(
                    ErrorCode.SERVICE_UNAVAILABLE,
                    f"could not record process owner: {exc}",
                ) from exc
        if previous is not None:
            self._retire_replaced_presence(previous)
        if endpoint_addr and route_changed:
            self.events.resume_wakes(registered["presence_id"])
        return registered

    def _upsert_observed_presence(
        self, record: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any] | None, bool]:
        existing = self.store.find_matching_presence_for_upsert(
            harness=record["harness"],
            tmux_server_pid=record["tmux_server_pid"],
            tmux_window=record["tmux_window"],
            tmux_pane=record["tmux_pane"],
            vendor_session_id=record["vendor_session_id"],
        )
        if existing is not None and existing["pid"] == record["pid"]:
            updated = self.store.update_presence(
                str(existing["presence_id"]),
                vendor_session_id=record["vendor_session_id"],
                endpoint_kind=record["endpoint_kind"],
                endpoint_addr=record["endpoint_addr"],
                capabilities=record["capabilities"],
                seen_at=record["seen_at"],
            )
            changed = any(
                existing.get(key) != updated.get(key)
                for key in ("endpoint_addr", "vendor_session_id")
            )
            return updated, None, changed
        previous = self.store.find_active_presence(
            tmux_server_pid=record["tmux_server_pid"], tmux_pane=record["tmux_pane"]
        )
        address = record["address"]
        if address is None:
            address = generate_address()
            record["address"] = address
        if self.store.get_participant(address) is None:
            self.store.create_participant(address, record["harness"])
        return self.store.create_presence(record), previous, False

    def _retire_replaced_presence(self, previous: Mapping[str, Any]) -> None:
        presence_id = str(previous["presence_id"])
        self._restart_supervisor(presence_id)
        for edge in self.store.list_active_edges_for_supervisee(presence_id):
            self.store.retire_edge(str(edge["edge_id"]), now_iso(), "pane_gone")
        self.events.notify_change()
        try:
            self.get_process_owner().stop_presence(presence_id)
        except ProcessCleanupError as exc:
            raise ProtocolError(ErrorCode.SERVICE_UNAVAILABLE, str(exc)) from exc

    def start_supervisor_instance(
        self, supervisor_presence_id: str, *, granted_by: str
    ) -> dict[str, Any]:
        """Create a per-instance supervisor authority record in current epoch."""
        presence = self.require_live_presence(supervisor_presence_id)
        if not granted_by.strip():
            raise ProtocolError(ErrorCode.INVALID_REQUEST, "granted_by is required")
        record = {
            "instance_id": str(uuid.uuid7()),
            "supervisor_presence_id": supervisor_presence_id,
            "supervisor_harness": presence["harness"],
            "tmux_server_pid": presence["tmux_server_pid"],
            "tmux_window": presence["tmux_window"],
            "daemon_epoch": self.daemon_epoch,
            "granted_by": granted_by,
            "started_at": now_iso(),
            "ended_at": None,
        }
        return self.store.create_supervisor_instance(record)

    def restart_supervisor(self, supervisor_presence_id: str) -> dict[str, Any]:
        """Retire ONLY this supervisor's instances and edges (AC-11)."""
        self.require_live_presence(supervisor_presence_id)
        return self._restart_supervisor(supervisor_presence_id)

    def _restart_supervisor(self, supervisor_presence_id: str) -> dict[str, Any]:
        with self.bound_review_lock:
            affected = {
                edge["supervisee_presence_id"]
                for edge in self.store.list_active_edges()
                if edge["supervisor_presence_id"] == supervisor_presence_id
                and edge["supervisee_harness"] == "codex"
            }
            reviewed = self.expire_bound_reviews(supervisor_presence_id)
            retired_instances, retired_edges = self.store.retire_supervisor_and_edges(
                supervisor_presence_id, now_iso(), "supervisor_restarted"
            )
        for pid in affected:
            worker = self.store.get_presence(pid)
            if worker:
                self.events.offer_pending(worker)
        self.events.notify_change()
        return {
            "supervisor_presence_id": supervisor_presence_id,
            "retired_instances": retired_instances,
            "retired_edges": len(reviewed) + retired_edges,
        }

    def require_active_instance(
        self, instance_id: str, *, allow_unverified: bool = False
    ) -> dict[str, Any]:
        inst = self.store.get_supervisor_instance(instance_id)
        if inst is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"supervisor instance not found: {instance_id}"
            )
        if inst["ended_at"] is not None or inst["daemon_epoch"] != self.daemon_epoch:
            raise ProtocolError(
                ErrorCode.EDGE_EXPIRED,
                f"supervisor instance expired: {instance_id}",
            )
        supervisor = self.live_presence(
            str(inst["supervisor_presence_id"]), allow_unverified=allow_unverified
        )
        if supervisor is None:
            raise ProtocolError(
                ErrorCode.EDGE_EXPIRED, f"supervisor pane gone: {instance_id}"
            )
        return inst

    def caller_presence(self, caller_presence_id: str | None) -> dict[str, Any] | None:
        if caller_presence_id is None:
            return None
        return self.require_live_presence(caller_presence_id)

    def ensure_supervisor_presence(
        self,
        *,
        caller_presence_id: str | None,
        params: Mapping[str, Any],
        default_cwd: str,
    ) -> dict[str, Any] | None:
        caller = self.caller_presence(caller_presence_id)
        if caller is not None:
            return caller
        tmux_pane = params.get("tmux_pane")
        if not tmux_pane:
            return None
        raw_harness = str(params.get("caller_harness") or "agy")
        harness = raw_harness if raw_harness in schema.HARNESSES else "agy"
        return self.register_observed_presence(
            harness=harness,
            project_realpath=default_cwd,
            tmux_pane=str(tmux_pane),
            vendor_session_id=(
                str(params["vendor_session_id"])
                if params.get("vendor_session_id")
                else None
            ),
            endpoint_kind=HARNESS_ENDPOINT_KIND.get(harness, "none"),
        )

    def ensure_supervisor_instance(self, supervisor_presence_id: str) -> dict[str, Any]:
        for inst in self.store.list_active_supervisor_instances():
            if (
                inst["supervisor_presence_id"] == supervisor_presence_id
                and int(inst["daemon_epoch"]) == self.daemon_epoch
            ):
                return inst
        return self.start_supervisor_instance(
            supervisor_presence_id, granted_by="human_command"
        )

    def scan_presences(
        self, ctrl: TmuxController, *, repair: bool, skip_unavailable: bool
    ) -> dict[str, list[dict[str, Any]]]:
        servers: dict[str, list[dict[str, Any]]] = {}
        for presence in self.store.list_active_presences():
            row = {
                key: presence[key]
                for key in ("presence_id", "harness", "tmux_pane", "tmux_window", "pid")
            }
            try:
                status = presence_status(presence, ctrl)
            except ProtocolError as exc:
                if not skip_unavailable or exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                    raise
                row.update(observed=False, error=exc.message)
            else:
                if repair and status != "live":
                    self.expire_presence(presence, ctrl)
                    continue
                row.update(observed=True, status=status)
            servers.setdefault(str(presence["tmux_server_pid"]), []).append(row)
        return servers

    def reconcile_live_panes(
        self, *, tmux: TmuxController | None = None, skip_unavailable: bool = False
    ) -> dict[str, Any]:
        """End presences with confirmed pane loss or identity mismatch."""
        changes = PaneChanges()
        with pane_changes.set(changes):
            self.scan_presences(
                tmux or self.tmux, repair=True, skip_unavailable=skip_unavailable
            )
        return {"retired_edges": list(changes.retired)}

    def expire_presence(
        self,
        presence: Mapping[str, Any],
        tmux: TmuxController,
        *,
        keep_edge: str | None = None,
    ) -> None:
        presence_id = str(presence["presence_id"])
        with self._presence_lock:
            current = self.store.get_presence(presence_id)
            if current is None or current["ended_at"] is not None:
                return
            self.store.end_review_presence(presence_id, now_iso())
            edges = [
                edge
                for edge in self.store.list_active_edges()
                if edge["edge_id"] != keep_edge
                and presence_id
                in (edge["supervisee_presence_id"], edge["supervisor_presence_id"])
            ]
        for edge in edges:
            self._retire_vanished_pane(edge, presence_id, tmux)
        if changes := pane_changes.get():
            changes.ended[presence_id] = None
            changes.retired.update(
                dict.fromkeys(str(edge["edge_id"]) for edge in edges)
            )

    def _retire_vanished_pane(
        self, edge: Mapping[str, Any], presence_id: str, tmux: TmuxController
    ) -> None:
        edge_id = str(edge["edge_id"])
        try:
            self.retire_edge(edge_id, kill_pane=False, reason="pane_gone")
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            # The binding is already stale even when the other pane is unobservable.
            self.record_edge_retirement(edge_id, "pane_gone")
        if (
            edge["supervisee_presence_id"] == presence_id
            and self.events.bound_review_start(edge_id) is None
        ):
            self._record_pane_gone_crash(edge, tmux)

    def _record_pane_gone_crash(
        self, edge: Mapping[str, Any], tmux: TmuxController
    ) -> None:
        supervisor = self.store.get_presence(str(edge["supervisor_presence_id"]))
        if supervisor is None or supervisor["ended_at"] is not None:
            return
        try:
            if not self.presence_confirmed(supervisor, tmux):
                return
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            # The delivery worker retries transient tmux failures.
        edge_id = str(edge["edge_id"])
        self.events.record_resolved_event(
            producer_key=Key.PANE_GONE.build(edge_id),
            resolved_presence=str(edge["supervisee_presence_id"]),
            edge_id=edge_id,
            kind="crash",
            payload_json={"reason": "pane_gone"},
        )
