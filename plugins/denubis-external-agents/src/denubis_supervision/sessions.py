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
    from collections.abc import Callable, Mapping, Sequence

    from denubis_supervision.events import Events
    from denubis_supervision.process_owner import ProcessOwner
    from denubis_supervision.review_runs import ReviewResults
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


def _look(
    presence: Mapping[str, Any], tmux: TmuxController
) -> tuple[str, PaneMembership | None]:
    """Return what became of a registered pane, and the pane if there is one."""
    pane = str(presence["tmux_pane"])
    server = presence["tmux_server_pid"]
    try:
        membership = tmux.query_pane(pane)
    except TmuxPaneGone as exc:
        if exc.server_gone or (exc.server_pid is not None and exc.server_pid != server):
            return "dead-server", None
        return "dead-pane", None
    except (OSError, TmuxError) as exc:
        raise ProtocolError(
            ErrorCode.SERVICE_UNAVAILABLE,
            f"tmux could not observe pane {pane!r}: {exc}",
        ) from exc
    if membership.server_pid != server:
        return "dead-server", membership
    if membership.matches_presence(presence):
        return "live", membership
    in_its_window = {**presence, "tmux_window": membership.window_id}
    if membership.matches_presence(in_its_window):
        return "moved", membership
    return "identity-mismatch", membership


def presence_status(presence: Mapping[str, Any], tmux: TmuxController) -> str:
    return _look(presence, tmux)[0]


def _runs_on(previous: Mapping[str, Any] | None, record: Mapping[str, Any]) -> bool:
    """Whether a registration follows one of the same session, in another window."""
    if previous is None or any(
        previous[key] != record[key] for key in ("harness", "pid")
    ):
        return False
    before, now = previous["vendor_session_id"], record["vendor_session_id"]
    return not before or not now or before == now


@dataclass(frozen=True, kw_only=True)
class Registration:
    """What is told of the session in a pane. The rest is read from tmux."""

    harness: str
    project_realpath: str
    tmux_pane: str
    tmux_server_pid: int | None = None
    endpoint_kind: str = "none"
    endpoint_addr: str | None = None
    vendor_session_id: str | None = None
    capabilities: Sequence[str] = ()
    # The program has started, so the server that is recorded has ended.
    server_is_new: bool = False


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
    events: Events
    adapters: dict[str, Any]
    process_owner: ProcessOwner
    review_results: ReviewResults
    retire_vanished: Callable[[str], None]
    tell_of_mail: Callable[[Sequence[str]], None]
    _presence_lock: threading.Lock = field(init=False, default_factory=threading.Lock)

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
        now = self.registration_now(
            presence, self.tmux, allow_unverified=allow_unverified
        )
        # A session that was moved has another registration, without the old links.
        return now if now and now["presence_id"] == presence_id else None

    def require_live_presence(
        self, presence_id: str, *, allow_unverified: bool = False
    ) -> dict[str, Any]:
        presence = self.live_presence(presence_id, allow_unverified=allow_unverified)
        if presence is None:
            raise ProtocolError(ErrorCode.NOT_FOUND, f"no live presence: {presence_id}")
        return presence

    def require_agy_presence(
        self, presence_id: str, pane_id: str | None
    ) -> dict[str, Any]:
        presence = self.require_live_presence(presence_id)
        if presence["harness"] != "agy" or (
            pane_id and presence["tmux_pane"] != pane_id
        ):
            raise ProtocolError(ErrorCode.REFUSED, "agy approval presence changed")
        return presence

    def register_presence(
        self,
        told: Registration,
        *,
        cleared: str | None = None,
        answer: Callable[[Registration, dict[str, Any]], dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Register or refresh a live pane-backed participant presence.

        `cleared` is the registration whose conversation a clear has just ended.
        `answer` returns what the session is told in the result. It is asked before
        anything is pushed to the session, or that would be told twice.
        """
        if told.harness not in schema.HARNESSES:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid harness: {told.harness}"
            )
        if told.endpoint_kind not in schema.ENDPOINT_KINDS:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST,
                f"invalid endpoint_kind: {told.endpoint_kind}",
            )
        membership = self.require_tmux_pane(told.tmux_pane)
        if told.tmux_server_pid and membership.server_pid != told.tmux_server_pid:
            raise ProtocolError(ErrorCode.SERVICE_UNAVAILABLE, "tmux server mismatch")
        record = {
            "presence_id": str(uuid.uuid7()),
            "harness": told.harness,
            "vendor_session_id": told.vendor_session_id or None,
            "project_realpath": told.project_realpath,
            "tmux_server_pid": membership.server_pid,
            "tmux_window": membership.window_id,
            "tmux_pane": membership.pane_id,
            "pid": membership.pane_pid,
            "endpoint_kind": told.endpoint_kind,
            "endpoint_addr": told.endpoint_addr,
            "capabilities": list(told.capabilities),
            "seen_at": now_iso(),
            "ended_at": None,
        }
        with self._presence_lock:
            registered, previous, route_changed = self._upsert_observed_presence(
                record, cleared, server_is_new=told.server_is_new
            )
        self._record_server_owner(registered)
        said = {} if answer is None else answer(told, registered)
        if previous is not None:
            self._retire_replaced_presence(previous)
        if told.endpoint_addr and route_changed:
            self.events.resume_wakes(registered["presence_id"])
        return registered | said

    def _record_server_owner(self, registered: Mapping[str, Any]) -> None:
        adapter = self.adapters.get(str(registered["harness"]))
        record_owner = getattr(adapter, "record_presence_owner", None)
        if not callable(record_owner) or not registered["endpoint_addr"]:
            return
        presence_id = str(registered["presence_id"])
        try:
            record_owner(registered["endpoint_addr"], presence_id)
        except OSError as exc:
            self.store.end_review_presence(presence_id, now_iso())
            raise ProtocolError(
                ErrorCode.SERVICE_UNAVAILABLE,
                f"could not record process owner: {exc}",
            ) from exc

    def registration_now(
        self,
        presence: Mapping[str, Any],
        tmux: TmuxController,
        *,
        keep_edge: str | None = None,
        allow_unverified: bool = False,
    ) -> dict[str, Any] | None:
        """Look at the pane of an active registration, and bring the record up to date.

        Return the registration that the session has now. One whose pane was moved to
        another window gets a new one there, as when it registers there itself. None
        when the session has gone, and its registration is ended.

        The links end in both cases. `keep_edge` is left to the caller, who ends it.
        `allow_unverified` takes the record's word when tmux does not answer.
        """
        try:
            status, pane = _look(presence, tmux)
        except ProtocolError as exc:
            if not allow_unverified or exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return dict(presence)
        if status == "live":
            return dict(presence)
        presence_id = str(presence["presence_id"])
        if status == "moved" and pane and not self._is_bound_reviewer(presence_id):
            return self._follow_pane(presence, pane, keep_edge)
        self._expire_presence(presence, tmux, keep_edge=keep_edge)
        return None

    def _is_bound_reviewer(self, presence_id: str) -> bool:
        """Whether the service started this program for one review, whose link it is."""
        return any(
            self.events.bound_review_start(str(edge["edge_id"])) is not None
            for edge in self.store.list_active_edges_for_supervisee(presence_id)
        )

    def _follow_pane(
        self, seen: Mapping[str, Any], pane: PaneMembership, keep_edge: str | None
    ) -> dict[str, Any] | None:
        """Register a session in the window that its pane was moved to."""
        with self._presence_lock:
            moved = self.store.get_presence(str(seen["presence_id"]))
            if moved is None or moved["ended_at"] is not None:
                # The session itself or another look may have registered it meanwhile.
                now = self.store.find_active_presence(
                    tmux_server_pid=pane.server_pid, tmux_pane=pane.pane_id
                )
                return now if now and _runs_on(seen, now) else None
            registered = self.store.create_presence(
                moved
                | {
                    "presence_id": str(uuid.uuid7()),
                    "tmux_window": pane.window_id,
                    "seen_at": now_iso(),
                }
            )
            adapter = self.adapters.get(str(moved["harness"]))
            pass_on = getattr(adapter, "pass_on_server", None)
            if callable(pass_on):
                pass_on(str(moved["presence_id"]), str(registered["presence_id"]))
        self._record_server_owner(registered)
        self._retire_replaced_presence(moved, keep_edge=keep_edge)
        return registered

    def _upsert_observed_presence(
        self, record: dict[str, Any], cleared: str | None, *, server_is_new: bool
    ) -> tuple[dict[str, Any], dict[str, Any] | None, bool]:
        existing = self.store.find_matching_presence_for_upsert(
            harness=record["harness"],
            tmux_server_pid=record["tmux_server_pid"],
            tmux_window=record["tmux_window"],
            tmux_pane=record["tmux_pane"],
            vendor_session_id=record["vendor_session_id"],
        )
        if existing is not None and existing["pid"] == record["pid"]:
            address = self._address_of(record, existing)
            updated = self.store.update_presence(
                str(existing["presence_id"]),
                address=address,
                vendor_session_id=record["vendor_session_id"],
                endpoint_kind=record["endpoint_kind"],
                endpoint_addr=record["endpoint_addr"],
                capabilities=record["capabilities"],
                seen_at=record["seen_at"],
                forget=("endpoint_addr",) if server_is_new else (),
            )
            if server_is_new:
                self._forget_server(existing)
            self._leave_address(existing, address)
            changed = any(
                existing.get(key) != updated.get(key)
                for key in ("endpoint_addr", "vendor_session_id")
            )
            return updated, None, changed
        previous = self.store.find_active_presence(
            tmux_server_pid=record["tmux_server_pid"], tmux_pane=record["tmux_pane"]
        )
        moved = previous if _runs_on(previous, record) else None
        if moved is not None:
            record["vendor_session_id"] = (
                record["vendor_session_id"] or moved["vendor_session_id"]
            )
        record["address"] = self._address_of(record, moved)
        created = self.store.create_presence(record)
        if previous is not None and (moved or previous["presence_id"] == cleared):
            self._leave_address(previous, record["address"])
        return created, previous, False

    def _address_of(
        self, record: Mapping[str, Any], held: Mapping[str, Any] | None
    ) -> str:
        """Return the address of this conversation, or of a session that names none.

        `held` is the registration that the same program had in this pane until now.
        """
        conversation = record["vendor_session_id"]
        spare = None
        if held is not None:
            conversation = conversation or held["vendor_session_id"]
            if not held["vendor_session_id"]:
                spare = str(held["address"])
        if conversation:
            return self.store.addresses.of_conversation(
                record["harness"], conversation, spare or generate_address()
            )
        if spare is None:
            spare = generate_address()
            self.store.addresses.create(spare, record["harness"])
        return spare

    def _leave_address(self, left: Mapping[str, Any], address: str | None) -> None:
        """End the address that a registration had, unless it is still the same one.

        Whoever waited for an answer from it is told.
        """
        if left["address"] == address:
            return
        if askers := self.store.addresses.end(str(left["address"])):
            self.tell_of_mail(askers)

    def end_addresses(self, find: Callable[[], Sequence[str]]) -> None:
        """End the addresses that `find` returns, as a clear does.

        No session registers from the search to the last ending. One whose conversation
        is resumed meanwhile waits, and then takes its address back. Whoever waited for
        an answer from one of them is told, also when a later one cannot be ended.
        """
        askers: set[str] = set()
        try:
            with self._presence_lock:
                for address in find():
                    askers.update(self.store.addresses.end(address))
        finally:
            if askers:
                self.tell_of_mail(sorted(askers))

    def _forget_server(self, presence: Mapping[str, Any]) -> None:
        """Drop what an adapter keeps in memory of a server that has ended."""
        adapter = self.adapters.get(str(presence["harness"]))
        forget = getattr(adapter, "forget_server", None)
        if callable(forget):
            forget(str(presence["presence_id"]))

    def begin_conversation(
        self,
        presence_id: str,
        conversation: str | None,
        *,
        pid: int | None = None,
        project_realpath: str | None = None,
        endpoint_addr: str | None = None,
    ) -> None:
        """Record that a registered session began a conversation, and end its last one.

        `pid` says that the program was started again in the pane. Nothing of the ended
        run then stays: a conversation or a server that is None is still to be learnt,
        from the start hook.
        """
        with self._presence_lock:
            presence = self.store.get_presence(presence_id)
            if presence is None:
                raise ProtocolError(
                    ErrorCode.NOT_FOUND, f"presence not found: {presence_id}"
                )
            address = self._address_of(
                presence | {"vendor_session_id": conversation},
                presence if pid is None else None,
            )
            self.store.update_presence(
                presence_id,
                address=address,
                vendor_session_id=conversation,
                endpoint_addr=endpoint_addr,
                project_realpath=project_realpath,
                pid=pid,
                forget=() if pid is None else ("vendor_session_id", "endpoint_addr"),
            )
            if pid is not None:
                self._forget_server(presence)
            self._leave_address(presence, address)

    def _retire_replaced_presence(
        self, previous: Mapping[str, Any], *, keep_edge: str | None = None
    ) -> None:
        self._pass_on_mail(previous)
        presence_id = str(previous["presence_id"])
        links = self._links_of(presence_id, keep_edge)
        self._restart_supervisor(presence_id)
        for edge in links:
            if edge["supervisee_presence_id"] == presence_id:
                self.store.retire_edge(str(edge["edge_id"]), now_iso(), "pane_gone")
                self._tell_supervisor(edge, self.tmux, Key.LINK_ENDED, "error")
        self._note_ended(presence_id, links)
        self.events.notify_change()
        try:
            self.process_owner.stop_presence(presence_id)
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
        with self.review_results.lock:
            affected = {
                edge["supervisee_presence_id"]
                for edge in self.store.list_active_edges()
                if edge["supervisor_presence_id"] == supervisor_presence_id
                and edge["supervisee_harness"] == "codex"
            }
            reviewed = self.review_results.expire_bound_reviews(supervisor_presence_id)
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
                if repair:
                    now = self.registration_now(presence, ctrl)
                    if now is None:
                        continue
                    row |= {key: now[key] for key in row}
                    status = "live"
                else:
                    status = presence_status(presence, ctrl)
            except ProtocolError as exc:
                if not skip_unavailable or exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                    raise
                row.update(observed=False, error=exc.message)
            else:
                row.update(observed=True, status=status)
            servers.setdefault(str(presence["tmux_server_pid"]), []).append(row)
        return servers

    def reconcile_live_panes(
        self, *, tmux: TmuxController | None = None, skip_unavailable: bool = False
    ) -> dict[str, Any]:
        """End the registrations whose pane or process has gone, and the links of
        the sessions that were moved to another window."""
        changes = PaneChanges()
        with pane_changes.set(changes):
            self.scan_presences(
                tmux or self.tmux, repair=True, skip_unavailable=skip_unavailable
            )
        return {"retired_edges": list(changes.retired)}

    def _links_of(
        self, presence_id: str, keep_edge: str | None
    ) -> list[dict[str, Any]]:
        """Return the active links that a registration has at either end."""
        return [
            edge
            for edge in self.store.list_active_edges()
            if edge["edge_id"] != keep_edge
            and presence_id
            in (edge["supervisee_presence_id"], edge["supervisor_presence_id"])
        ]

    @staticmethod
    def _note_ended(presence_id: str, links: Sequence[Mapping[str, Any]]) -> None:
        if changes := pane_changes.get():
            changes.ended[presence_id] = None
            changes.retired.update(
                dict.fromkeys(str(edge["edge_id"]) for edge in links)
            )

    def _expire_presence(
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
            links = self._links_of(presence_id, keep_edge)
        self._pass_on_mail(current)
        for edge in links:
            self._retire_vanished_pane(edge, presence_id, tmux)
        self._note_ended(presence_id, links)

    def _pass_on_mail(self, ended: Mapping[str, Any]) -> None:
        """Have the mail that a registration was to be told of told to whoever has its
        conversation open now."""
        self.tell_of_mail([str(ended["address"])])

    def _retire_vanished_pane(
        self, edge: Mapping[str, Any], presence_id: str, tmux: TmuxController
    ) -> None:
        edge_id = str(edge["edge_id"])
        self.retire_vanished(edge_id)
        if edge["supervisee_presence_id"] == presence_id:
            self._tell_supervisor(edge, tmux, Key.PANE_GONE, "crash")

    def _tell_supervisor(
        self, edge: Mapping[str, Any], tmux: TmuxController, key: Key, kind: str
    ) -> None:
        """Tell a supervisor that is there of a worker's link that has ended.

        No later event would: it belongs to no link. A bound review has its own end.
        """
        edge_id = str(edge["edge_id"])
        if self.events.bound_review_start(edge_id) is not None:
            return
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
        self.events.record_resolved_event(
            producer_key=key.build(edge_id),
            resolved_presence=str(edge["supervisee_presence_id"]),
            edge_id=edge_id,
            kind=kind,
            payload_json={"reason": key.prefix[:-1]},
        )
