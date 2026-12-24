"""In-memory supervision store."""

from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from denubis_supervision.event_keys import Key, wake_owner
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.store import (
    WAIT_EVENT_KINDS,
    Sibling,
    SupervisionStore,
    now_iso,
    parse_dt,
    stop_key,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from denubis_supervision.store import RunField


class InMemoryAddresses:
    """`Addresses` in memory, where there is no mail."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.rows: dict[str, dict[str, Any]] = {}

    def create(self, address: str, harness: str) -> None:
        with self._lock:
            self._add(address, harness)

    def of_conversation(self, harness: str, conversation: str, spare: str) -> str:
        named = {"harness": harness, "conversation_id": conversation}
        with self._lock:
            for row in self.rows.values():
                if named.items() <= row.items():
                    row["ended_at"] = None
                    return row["address"]
            row = self.rows.get(spare) or self._add(spare, harness)
            if row["conversation_id"] is not None:
                raise ValueError(f"{spare} is another conversation's address")
            row |= {"conversation_id": conversation, "ended_at": None}
            return spare

    def end(self, address: str) -> list[str]:
        with self._lock:
            row = self.rows[address]
            row["ended_at"] = row["ended_at"] or now_iso()
        return []

    def has_ended(self, harness: str, conversation: str) -> bool:
        with self._lock:
            return any(
                (row["harness"], row["conversation_id"]) == (harness, conversation)
                and row["ended_at"] is not None
                for row in self.rows.values()
            )

    def _add(self, address: str, harness: str) -> dict[str, Any]:
        row = {
            "address": address,
            "harness": harness,
            "conversation_id": None,
            "ended_at": None,
        }
        self.rows[address] = row
        return row


class InMemoryStore(SupervisionStore):
    """Thread-safe in-memory SupervisionStore for tests and ephemeral runs."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.read_errors: tuple[type[Exception], ...] = (OSError,)
        self.addresses = InMemoryAddresses()
        self.presences: dict[str, dict[str, Any]] = {}
        self.instances: dict[str, dict[str, Any]] = {}
        self.edges: dict[str, dict[str, Any]] = {}
        self.mandates: dict[str, dict[str, Any]] = {}
        self.audits: dict[str, dict[str, Any]] = {}
        self.dispatches: dict[str, dict[str, Any]] = {}
        self.returns: dict[str, dict[str, Any]] = {}
        self.events: dict[str, dict[str, Any]] = {}
        self._silent_events: set[str] = set()
        self._stop_owners: dict[tuple[str, str, str], str] = {}
        self._events_by_key: dict[str, str] = {}

    def database_versions(self) -> None:
        return None

    def effective_role(self) -> None:
        return None

    def create_presence(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            for old in self.presences.values():
                if (
                    old["ended_at"] is None
                    and old["tmux_server_pid"] == record["tmux_server_pid"]
                    and old["tmux_pane"] == record["tmux_pane"]
                ):
                    old["ended_at"] = record["seen_at"]
            self.presences[record["presence_id"]] = dict(record)
            return dict(record)

    def get_presence(self, presence_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.presences.get(presence_id)
            return dict(rec) if rec is not None else None

    def find_active_presence(
        self,
        *,
        presence_id: str | None = None,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
        tmux_server_pid: int | None = None,
    ) -> dict[str, Any] | None:
        active = self.list_active_presences()
        if presence_id:
            exact = next(
                (row for row in active if row["presence_id"] == presence_id), None
            )
            if exact is not None:
                return exact
        if vendor_session_id:
            exact = next(
                (
                    row
                    for row in active
                    if row["vendor_session_id"] == vendor_session_id
                ),
                None,
            )
            if exact is not None:
                return exact
        return next(
            (
                row
                for row in active
                if (row["tmux_pane"], row["tmux_server_pid"])
                == (tmux_pane, tmux_server_pid)
            ),
            None,
        )

    def list_active_presences(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted(
                (
                    dict(rec)
                    for rec in self.presences.values()
                    if rec.get("ended_at") is None
                ),
                key=lambda rec: (
                    datetime.fromisoformat(rec["seen_at"]),
                    rec["presence_id"],
                ),
                reverse=True,
            )

    def find_matching_presence_for_upsert(
        self,
        *,
        harness: str,
        tmux_server_pid: int,
        tmux_window: str,
        tmux_pane: str,
        vendor_session_id: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            for rec in reversed(list(self.presences.values())):
                if rec.get("ended_at") is not None:
                    continue
                if (
                    rec.get("harness") != harness
                    or rec.get("tmux_server_pid") != tmux_server_pid
                    or rec.get("tmux_window") != tmux_window
                    or rec.get("tmux_pane") != tmux_pane
                ):
                    continue
                existing_vid = rec.get("vendor_session_id")
                if (
                    vendor_session_id
                    and existing_vid
                    and existing_vid != vendor_session_id
                ):
                    continue
                return dict(rec)
            return None

    def update_presence(
        self,
        presence_id: str,
        *,
        address: str | None = None,
        vendor_session_id: str | None = None,
        endpoint_kind: str | None = None,
        endpoint_addr: str | None = None,
        project_realpath: str | None = None,
        pid: int | None = None,
        capabilities: list[str] | None = None,
        seen_at: str | None = None,
        forget: Collection[RunField] = (),
    ) -> dict[str, Any]:
        with self._lock:
            rec = self.presences.get(presence_id)
            if rec is None:
                raise ProtocolError(
                    ErrorCode.NOT_FOUND, f"presence not found: {presence_id}"
                )
            given = {
                "address": address,
                "vendor_session_id": vendor_session_id,
                "endpoint_kind": endpoint_kind if endpoint_kind != "none" else None,
                "endpoint_addr": endpoint_addr,
                "project_realpath": project_realpath,
                "pid": pid if pid and pid > 0 else None,
                "capabilities": list(capabilities or ()),
                "seen_at": seen_at or now_iso(),
            }
            rec |= dict.fromkeys(forget)
            rec |= {column: value for column, value in given.items() if value}
            return dict(rec)

    def create_supervisor_instance(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.instances[record["instance_id"]] = dict(record)
            return dict(record)

    def get_supervisor_instance(self, instance_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.instances.get(instance_id)
            return dict(rec) if rec is not None else None

    def list_active_supervisor_instances(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted(
                (
                    dict(rec)
                    for rec in self.instances.values()
                    if rec.get("ended_at") is None
                ),
                key=lambda rec: (
                    datetime.fromisoformat(rec["started_at"]),
                    rec["instance_id"],
                ),
                reverse=True,
            )

    def get_max_daemon_epoch(self) -> int:
        with self._lock:
            return max(
                (int(inst["daemon_epoch"]) for inst in self.instances.values()),
                default=0,
            )

    def retire_supervisor_and_edges(
        self, supervisor_presence_id: str, ended_at: str, reason: str
    ) -> tuple[int, int]:
        with self._lock:
            retired_instances = 0
            for inst in self.instances.values():
                if (
                    inst["supervisor_presence_id"] == supervisor_presence_id
                    and inst["ended_at"] is None
                ):
                    inst["ended_at"] = ended_at
                    retired_instances += 1
            retired_edges = 0
            for edge in self.edges.values():
                if (
                    edge["supervisor_presence_id"] == supervisor_presence_id
                    and edge["retired_at"] is None
                ):
                    edge["retired_at"] = ended_at
                    edge["retire_reason"] = reason
                    retired_edges += 1
            return retired_instances, retired_edges

    def retire_all_instances_and_edges(self, ended_at: str, reason: str) -> None:
        with self._lock:
            for inst in self.instances.values():
                if inst["ended_at"] is None:
                    inst["ended_at"] = ended_at
            for edge in self.edges.values():
                if edge["retired_at"] is None:
                    edge["retired_at"] = ended_at
                    edge["retire_reason"] = reason

    def create_edge(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            window = record["supervisee_tmux_window"]
            if (
                record["allow_cross_window"] is not True
                and window != record["tmux_window"]
            ):
                raise ValueError("cross-window supervision requires explicit consent")
            self.edges[record["edge_id"]] = dict(record)
            return dict(record)

    def get_edge(self, edge_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.edges.get(edge_id)
            return dict(rec) if rec is not None else None

    def retire_edge(
        self, edge_id: str, retired_at: str, reason: str
    ) -> dict[str, Any] | None:
        with self._lock:
            rec = self.edges.get(edge_id)
            if rec is None:
                return None
            if rec.get("retired_at") is None:
                rec["retired_at"] = retired_at
                rec["retire_reason"] = reason
            return dict(rec)

    def sibling_workers(self, edge_id: str) -> list[Sibling]:
        with self._lock:
            source = self.edges.get(edge_id)
            if not source:
                return []
            pending = {
                event["edge_id"]
                for event in self.events.values()
                if event["kind"] == "permission_request"
                and event["delivered_to_supervisor_at"] is None
                and self._owns_wake(event)
            }
            return [
                Sibling(sibling["edge_id"], dict(worker), sibling["edge_id"] in pending)
                for sibling in self.edges.values()
                if sibling["instance_id"] == source["instance_id"]
                and sibling["edge_id"] != edge_id
                and sibling["retired_at"] is None
                and (worker := self.presences[sibling["supervisee_presence_id"]])[
                    "ended_at"
                ]
                is None
            ]

    def linked_panes(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                self.presences[e["supervisee_presence_id"]]
                | e
                | {
                    "supervisor_pane": self.presences[e["supervisor_presence_id"]][
                        "tmux_pane"
                    ]
                }
                for e in self.edges.values()
            ]

    def list_active_edges(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted(
                (
                    dict(edge)
                    for edge in self.edges.values()
                    if edge.get("retired_at") is None
                ),
                key=lambda edge: (
                    datetime.fromisoformat(edge["created_at"]),
                    edge["edge_id"],
                ),
                reverse=True,
            )

    def list_active_edges_for_supervisee(
        self, supervisee_presence_id: str
    ) -> list[dict[str, Any]]:
        with self._lock:
            active = [
                dict(edge)
                for edge in self.edges.values()
                if edge["supervisee_presence_id"] == supervisee_presence_id
                and edge["retired_at"] is None
            ]
        active.sort(
            key=lambda edge: (str(edge.get("created_at") or ""), str(edge["edge_id"])),
            reverse=True,
        )
        return active

    def create_approval_mandate(
        self, record: dict[str, Any], *, replace: bool = False
    ) -> dict[str, Any]:
        with self._lock:
            if replace:
                for old in self.mandates.values():
                    if old["edge_id"] == record["edge_id"] and not old.get(
                        "revoked_at"
                    ):
                        old["revoked_at"] = now_iso()
            self.mandates[record["mandate_id"]] = dict(record)
            return dict(record)

    def get_approval_mandate(self, mandate_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.mandates.get(mandate_id)
            return dict(rec) if rec is not None else None

    def list_active_approval_mandates_for_edge(
        self, edge_id: str, *, include_revoked: bool = False
    ) -> list[dict[str, Any]]:
        with self._lock:
            return [
                dict(rec)
                for rec in self.mandates.values()
                if rec.get("edge_id") == edge_id
                and (include_revoked or rec.get("revoked_at") is None)
            ]

    def prior_decision(
        self, edge: str, rid: str, vendor: str | None, since: str, until: str
    ) -> str | None:
        with self._lock:
            for row in reversed(self.audits.values()):
                key = row["edge_id"], row["request_id"], row["vendor_request_id"]
                if key == (edge, rid, vendor) and since <= row["created_at"] < until:
                    return row["decision"]
        return None

    def create_approval_audit(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.audits[record["audit_id"]] = dict(record)
            return dict(record)

    def create_dispatch(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.dispatches[record["dispatch_id"]] = dict(record)
            return dict(record)

    def get_dispatch(self, dispatch_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.dispatches.get(dispatch_id)
            return dict(rec) if rec is not None else None

    def update_dispatch_state(
        self,
        dispatch_id: str,
        delivery_state: str,
        settled_at: str,
        vendor_turn_id: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self.dispatches.get(dispatch_id)
            if rec is None:
                raise ProtocolError(
                    ErrorCode.NOT_FOUND, f"dispatch not found: {dispatch_id}"
                )
            rec["delivery_state"] = delivery_state
            rec["settled_at"] = settled_at
            if vendor_turn_id is not None:
                rec["vendor_turn_id"] = vendor_turn_id
            return dict(rec)

    def count_returns_for_dispatch(self, dispatch_id: str) -> int:
        with self._lock:
            return sum(
                1 for ret in self.returns.values() if ret["dispatch_id"] == dispatch_id
            )

    def count_lineage_rejections(self, dispatch_id: str) -> int:
        with self._lock:
            lineage: set[str] = set()
            cur: str | None = dispatch_id
            while cur and cur not in lineage:
                lineage.add(cur)
                disp = self.dispatches.get(cur)
                cur = disp.get("predecessor_dispatch_id") if disp is not None else None
            return sum(
                1
                for ret in self.returns.values()
                if ret["dispatch_id"] in lineage
                and ret.get("review_disposition") == "changes_requested"
            )

    def has_pending_return(self, edge_id: str) -> bool:
        with self._lock:
            for ret in self.returns.values():
                if ret.get("review_disposition") != "pending":
                    continue
                disp = self.dispatches.get(ret["dispatch_id"])
                if disp is not None and disp.get("edge_id") == edge_id:
                    return True
            return False

    def create_return(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.returns[record["return_id"]] = dict(record)
            return dict(record)

    def get_return(self, return_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.returns.get(return_id)
            return dict(rec) if rec is not None else None

    def finish_review_event(
        self, event: dict[str, Any], returned: dict[str, Any] | None
    ) -> bool:
        with self._lock:
            _, created = self.create_event_or_get(event)
            if created and returned is not None:
                self.create_return(returned)
            return created

    def end_review_presence(self, presence_id: str, ended_at: str) -> None:
        with self._lock:
            record = self.presences.get(presence_id)
            if record is not None and record.get("ended_at") is None:
                record["ended_at"] = ended_at

    def update_return_review(
        self,
        return_id: str,
        disposition: str,
        demonstrated_gap: str | None,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self.returns.get(return_id)
            if rec is None:
                raise ProtocolError(
                    ErrorCode.NOT_FOUND, f"return not found: {return_id}"
                )
            rec["review_disposition"] = disposition
            rec["demonstrated_gap"] = demonstrated_gap
            return dict(rec)

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        with self._lock:
            event = self.events.get(event_id)
            return dict(event) if event else None

    def get_event_by_producer_key(self, producer_key: str) -> dict[str, Any] | None:
        with self._lock:
            event_id = self._events_by_key.get(producer_key)
            if event_id is None:
                return None
            return dict(self.events[event_id])

    def _helper_stop(self, producer: str, key: tuple[str, str, str]) -> bool:
        presence, edge, turn = key
        if (
            not Key.ADAPTER.matches(producer)
            or self.presences.get(presence, {}).get("harness") != "codex"
        ):
            return False
        rows = [row for row in self.dispatches.values() if row["edge_id"] == edge]
        return bool(rows) and all(
            row.get("settled_at")
            and row.get("vendor_turn_id")
            and row["vendor_turn_id"] != turn
            for row in rows
        )

    def create_event_or_get(
        self, record: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        with self._lock:
            existing_id = self._events_by_key.get(record["producer_key"])
            if existing_id is not None:
                return dict(self.events[existing_id]), False
            if (key := stop_key(record)) and not self._helper_stop(
                record["producer_key"], key
            ):
                self._stop_owners.setdefault(key, record["event_id"])
            record = dict(record)
            if record.pop("wake_suppressed", False):
                self._silent_events.add(record["event_id"])
            self.events[record["event_id"]] = dict(record)
            self._events_by_key[record["producer_key"]] = record["event_id"]
            return dict(record), True

    def list_events_for_edge(
        self,
        edge_id: str,
        *,
        limit: int | None = 20,
        wake_only: bool = False,
        permission_turn: str | None = None,
        permission_id: str | int | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            matched = [
                dict(ev)
                for ev in self.events.values()
                if ev.get("edge_id") == edge_id
                and (
                    permission_turn is None
                    or (
                        ev["kind"] == "permission_request"
                        and (
                            ev.get("vendor_turn_id")
                            or ev["payload_json"].get("turn_id")
                        )
                        == permission_turn
                    )
                )
                and (
                    permission_id is None
                    or (
                        ev["kind"] == "permission_request"
                        and ev["payload_json"].get("request_id") == permission_id
                    )
                )
                and (not wake_only or self._owns_wake(ev))
            ]
            matched.sort(
                key=lambda row: (row["received_at"], row["event_id"]), reverse=True
            )
            return matched[:limit]

    def list_events_for_presence(
        self,
        presence_id: str,
        *,
        kinds: Sequence[str] | None = None,
        after_event_id: str | None = None,
        wake_only: bool = True,
        limit: int = 50,
        oldest_first: bool = False,
    ) -> list[dict[str, Any]]:
        def order_key(event: Mapping[str, Any]) -> tuple[datetime, str]:
            return parse_dt(event["received_at"]), event["event_id"]

        with self._lock:
            boundary = None
            if after_event_id is not None:
                cursor = self.events.get(after_event_id)
                if cursor is None or cursor["presence_id"] != presence_id:
                    raise ProtocolError(
                        ErrorCode.NOT_FOUND, "event cursor not found for presence"
                    )
                boundary = order_key(cursor)
            matched = [
                event
                for event in self.events.values()
                if event["presence_id"] == presence_id
                and (kinds is None or event["kind"] in kinds)
                and (not wake_only or self._owns_wake(event))
                and (boundary is None or order_key(event) > boundary)
            ]
            matched.sort(key=order_key, reverse=boundary is None and not oldest_first)
            return [dict(event) for event in matched[:limit]]

    def pending_wakes(self, owner: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = [
                dict(event)
                for event in self.events.values()
                if self.wake_pending(event["event_id"])
                and event["kind"] in WAIT_EVENT_KINDS
                and wake_owner(event, self.edges.get(event.get("edge_id", ""))) == owner
            ]
        return sorted(rows, key=lambda row: (row["received_at"], row["event_id"]))

    def _owns_wake(self, event: Mapping[str, Any]) -> bool:
        if event["event_id"] in self._silent_events:
            return False
        key = stop_key(event)
        return key is None or self._stop_owners.get(key) == event["event_id"]

    def wake_pending(self, event_id: str) -> bool:
        with self._lock:
            ev = self.events.get(event_id)
            return (
                ev is not None
                and self._owns_wake(ev)
                and ev.get("delivered_to_supervisor_at") is None
            )

    def claim_stop_batch(
        self, owner: str, event_ids: list[str], delivered_at: str, *, deadline: float
    ) -> set[str]:
        with self._lock:
            if time.monotonic() >= deadline:
                return set()
            return {
                eid
                for eid in event_ids
                if (row := self.events.get(eid))
                and wake_owner(row, self.edges.get(row.get("edge_id", ""))) == owner
                and self.claim_event_for_supervisor(eid, delivered_at)
            }

    def claim_event_for_supervisor(self, event_id: str, delivered_at: str) -> bool:
        with self._lock:
            ev = self.events.get(event_id)
            if (
                ev is None
                or not self._owns_wake(ev)
                or ev.get("delivered_to_supervisor_at") is not None
            ):
                return False
            ev["delivered_to_supervisor_at"] = delivered_at
            return True

    def delete_events_ended_before(self, moment: datetime) -> int:
        def ended(record: Mapping[str, Any] | None, key: str) -> bool:
            when = record.get(key) if record else None
            return when is not None and parse_dt(when) < moment

        with self._lock:
            old = [
                event
                for event in self.events.values()
                if not Key.REVIEW.matches(event["producer_key"])
                and (
                    ended(self.edges.get(event.get("edge_id") or ""), "retired_at")
                    or ended(self.presences.get(event["presence_id"]), "ended_at")
                )
            ]
            for event in old:
                del self.events[event["event_id"]]
                del self._events_by_key[event["producer_key"]]
                self._silent_events.discard(event["event_id"])
                if key := stop_key(event):
                    self._stop_owners.pop(key, None)
            return len(old)
