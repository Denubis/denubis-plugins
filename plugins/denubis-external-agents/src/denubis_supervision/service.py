"""Pure domain service, in-memory store, and lazy-psycopg Postgres store."""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import inspect
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, LiteralString, Protocol

from denubis_supervision import schema
from denubis_supervision.adapters.base import Capability
from denubis_supervision.protocol import ErrorCode, ProtocolError, Request, Response
from denubis_supervision.review_gate import (
    append_ac13_open_question,
    compute_artifact_manifest_sha256,
    is_concrete_demonstrated_gap,
)
from denubis_supervision.review_pass import (
    DEFAULT_REVIEW_TIMEOUT,
    BoundReviewer,
    ReviewPassError,
    ReviewPassResult,
    _default_execute_review,
    _evaluate_review_output,
    parse_review_timeout,
    run_review_pass,
    spawn_bound_reviewer,
    stage_review_tree_with_map,
)
from denubis_supervision.tmux import (
    PaneMembership,
    SpawnPolicyError,
    TmuxController,
    TmuxError,
    validate_spawn_args,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

_BASE32_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:@%-]+$")
_REVIEW_ONLY_TOOLS = frozenset(
    {"supervision_return", "record_return", "record_event", "register_presence"}
)
_CALLER_METADATA_METHODS = frozenset(
    {
        "register_presence",
        "record_event",
        "spawn_worker",
        "bind_edge",
        "hold_permission_request",
        "report_agy_pre_tool_use",
        "report_agy_post_tool_use",
    }
)
_CALLER_METADATA_KEYS = frozenset(
    {
        "vendor_session_id",
        "tmux_pane",
        "caller_harness",
        "caller_tmux_pane",
        "caller_vendor_session_id",
        "caller_endpoint_kind",
        "caller_endpoint_addr",
        "caller_cwd",
        "caller_pid",
    }
)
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
_WAIT_EVENT_KINDS = frozenset(
    {"permission_request", "stop", "completion", "error", "crash"}
)
_HARNESS_ENDPOINT_KIND: dict[str, str] = {
    "codex": "codex_rpc",
    "agy": "agy_agentapi",
    "claude": "claude_inbox",
}


def _normalize_value(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _normalize_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize Postgres UUID and datetime columns to JSON-safe strings."""
    return {key: _normalize_value(value) for key, value in row.items()}


def _suppressed_stop(event: Mapping[str, Any]) -> bool:
    """A stop marked delivered at receipt stays in history even for cursor waits."""
    return (
        event["kind"] == "stop"
        and bool(event.get("vendor_turn_id"))
        and event.get("received_at") is not None
        and event.get("delivered_to_supervisor_at") == event["received_at"]
    )


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _parse_dt(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def generate_address() -> str:
    """Generate a stable ag-<10 base32> participant address (ADR 0019)."""
    suffix = "".join(secrets.choice(_BASE32_ALPHABET) for _ in range(10))
    return f"ag-{suffix}"


def format_wake_pointer(
    *,
    event_id: str,
    edge_id: str,
    kind: str,
    turn_id: str | None = None,
) -> str:
    """Format a fixed, prose-free wake pointer (AC-10)."""
    for name, value in (
        ("event_id", event_id),
        ("edge_id", edge_id),
        ("kind", kind),
    ):
        if not value or not _SAFE_TOKEN_RE.fullmatch(value):
            raise ValueError(f"unsafe wake pointer token for {name}: {value!r}")
    if kind not in schema.EVENT_KINDS:
        raise ValueError(f"unknown event kind: {kind!r}")
    parts = [
        "[supervision]",
        f"event={event_id}",
        f"edge={edge_id}",
        f"kind={kind}",
    ]
    if turn_id is not None:
        if not _SAFE_TOKEN_RE.fullmatch(turn_id):
            raise ValueError(f"unsafe wake pointer token for turn_id: {turn_id!r}")
        parts.append(f"turn={turn_id}")
    return " ".join(parts)


class SupervisionStore(Protocol):
    """Storage boundary implemented by InMemoryStore and PostgresStore."""

    def create_participant(self, address: str, harness: str) -> dict[str, Any]: ...
    def get_participant(self, address: str) -> dict[str, Any] | None: ...
    def create_presence(self, record: dict[str, Any]) -> dict[str, Any]: ...
    def get_presence(self, presence_id: str) -> dict[str, Any] | None: ...
    def find_active_presence(
        self,
        *,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
    ) -> dict[str, Any] | None: ...
    def list_active_presences(self) -> list[dict[str, Any]]: ...
    def update_presence_vendor_session_id(
        self, presence_id: str, vendor_session_id: str
    ) -> None: ...
    def find_matching_presence_for_upsert(
        self,
        *,
        harness: str,
        tmux_server_pid: int,
        tmux_window: str,
        tmux_pane: str,
        vendor_session_id: str | None = None,
    ) -> dict[str, Any] | None: ...
    def update_presence(
        self,
        presence_id: str,
        *,
        vendor_session_id: str | None = None,
        endpoint_kind: str | None = None,
        endpoint_addr: str | None = None,
        pid: int | None = None,
        capabilities: list[str] | None = None,
        seen_at: str | None = None,
    ) -> dict[str, Any]: ...
    def create_supervisor_instance(self, record: dict[str, Any]) -> dict[str, Any]: ...
    def get_supervisor_instance(self, instance_id: str) -> dict[str, Any] | None: ...
    def list_active_supervisor_instances(self) -> list[dict[str, Any]]: ...
    def get_max_daemon_epoch(self) -> int: ...
    def retire_supervisor_and_edges(
        self, supervisor_presence_id: str, ended_at: str, reason: str
    ) -> tuple[int, int]: ...
    def retire_all_instances_and_edges(self, ended_at: str, reason: str) -> None: ...
    def create_edge(self, record: dict[str, Any]) -> dict[str, Any]: ...
    def get_edge(self, edge_id: str) -> dict[str, Any] | None: ...
    def retire_edge(
        self, edge_id: str, retired_at: str, reason: str
    ) -> dict[str, Any] | None: ...
    def list_active_edges(self) -> list[dict[str, Any]]: ...
    def list_active_edges_for_supervisee(
        self, supervisee_presence_id: str
    ) -> list[dict[str, Any]]: ...
    def create_approval_mandate(self, record: dict[str, Any]) -> dict[str, Any]: ...
    def get_approval_mandate(self, mandate_id: str) -> dict[str, Any] | None: ...
    def list_active_approval_mandates_for_edge(
        self, edge_id: str
    ) -> list[dict[str, Any]]: ...
    def create_approval_audit(self, record: dict[str, Any]) -> dict[str, Any]: ...
    def create_dispatch(self, record: dict[str, Any]) -> dict[str, Any]: ...
    def get_dispatch(self, dispatch_id: str) -> dict[str, Any] | None: ...
    def update_dispatch_state(
        self,
        dispatch_id: str,
        delivery_state: str,
        settled_at: str,
        vendor_turn_id: str | None = None,
    ) -> dict[str, Any]: ...
    def count_returns_for_dispatch(self, dispatch_id: str) -> int: ...
    def count_lineage_rejections(self, dispatch_id: str) -> int: ...
    def has_pending_return(self, edge_id: str) -> bool: ...
    def create_return(self, record: dict[str, Any]) -> dict[str, Any]: ...
    def get_return(self, return_id: str) -> dict[str, Any] | None: ...
    def finish_review_event(
        self, event: dict[str, Any], returned: dict[str, Any] | None
    ) -> bool: ...
    def end_review_presence(self, presence_id: str, ended_at: str) -> None: ...
    def update_return_review(
        self,
        return_id: str,
        disposition: str,
        demonstrated_gap: str | None,
    ) -> dict[str, Any]: ...
    def get_event_by_producer_key(self, producer_key: str) -> dict[str, Any] | None: ...
    def suppress_stop_wake(
        self, presence_id: str, edge_id: str, turn: str, *, adapter: bool
    ) -> bool: ...
    def create_event_or_get(
        self, record: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]: ...
    def list_events_for_edge(
        self, edge_id: str, *, limit: int = 20
    ) -> list[dict[str, Any]]: ...
    def pop_undelivered_event_for_supervisor(
        self,
        supervisor_presence_id: str,
        delivered_at: str,
        *,
        exclude_event_ids: Sequence[str] = (),
    ) -> dict[str, Any] | None: ...
    def claim_event_for_supervisor(self, event_id: str, delivered_at: str) -> bool: ...


class InMemoryStore:
    """Thread-safe in-memory SupervisionStore for tests and ephemeral runs."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.participants: dict[str, dict[str, Any]] = {}
        self.presences: dict[str, dict[str, Any]] = {}
        self.instances: dict[str, dict[str, Any]] = {}
        self.edges: dict[str, dict[str, Any]] = {}
        self.mandates: dict[str, dict[str, Any]] = {}
        self.audits: dict[str, dict[str, Any]] = {}
        self.dispatches: dict[str, dict[str, Any]] = {}
        self.returns: dict[str, dict[str, Any]] = {}
        self.events: dict[str, dict[str, Any]] = {}
        self._events_by_key: dict[str, str] = {}

    def create_participant(self, address: str, harness: str) -> dict[str, Any]:
        with self._lock:
            rec = {
                "address": address,
                "harness": harness,
                "created_at": _now_iso(),
                "ended_at": None,
            }
            self.participants[address] = rec
            return dict(rec)

    def get_participant(self, address: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.participants.get(address)
            return dict(rec) if rec is not None else None

    def create_presence(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.presences[record["presence_id"]] = dict(record)
            return dict(record)

    def get_presence(self, presence_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.presences.get(presence_id)
            return dict(rec) if rec is not None else None

    def find_active_presence(
        self,
        *,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            for rec in reversed(list(self.presences.values())):
                if rec.get("ended_at") is not None:
                    continue
                if (
                    vendor_session_id
                    and rec.get("vendor_session_id") == vendor_session_id
                ):
                    return dict(rec)
                if tmux_pane and rec.get("tmux_pane") == tmux_pane:
                    return dict(rec)
            return None

    def list_active_presences(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                dict(rec)
                for rec in self.presences.values()
                if rec.get("ended_at") is None
            ]

    def update_presence_vendor_session_id(
        self, presence_id: str, vendor_session_id: str
    ) -> None:
        with self._lock:
            rec = self.presences.get(presence_id)
            if rec is not None:
                rec["vendor_session_id"] = vendor_session_id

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
        vendor_session_id: str | None = None,
        endpoint_kind: str | None = None,
        endpoint_addr: str | None = None,
        pid: int | None = None,
        capabilities: list[str] | None = None,
        seen_at: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self.presences.get(presence_id)
            if rec is None:
                raise ProtocolError(
                    ErrorCode.NOT_FOUND, f"presence not found: {presence_id}"
                )
            if vendor_session_id:
                rec["vendor_session_id"] = vendor_session_id
            if endpoint_kind and endpoint_kind != "none":
                rec["endpoint_kind"] = endpoint_kind
            if endpoint_addr:
                rec["endpoint_addr"] = endpoint_addr
            if pid and pid > 0:
                rec["pid"] = pid
            if capabilities:
                rec["capabilities"] = list(capabilities)
            rec["seen_at"] = seen_at or _now_iso()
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
            return [
                dict(rec)
                for rec in self.instances.values()
                if rec.get("ended_at") is None
            ]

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

    def list_active_edges(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                dict(edge)
                for edge in self.edges.values()
                if edge.get("retired_at") is None
            ]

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

    def create_approval_mandate(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.mandates[record["mandate_id"]] = dict(record)
            return dict(record)

    def get_approval_mandate(self, mandate_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.mandates.get(mandate_id)
            return dict(rec) if rec is not None else None

    def list_active_approval_mandates_for_edge(
        self, edge_id: str
    ) -> list[dict[str, Any]]:
        with self._lock:
            return [
                dict(rec)
                for rec in self.mandates.values()
                if rec.get("edge_id") == edge_id and rec.get("revoked_at") is None
            ]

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
            record = self.presences[presence_id]
            if record.get("ended_at") is None:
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

    def get_event_by_producer_key(self, producer_key: str) -> dict[str, Any] | None:
        with self._lock:
            event_id = self._events_by_key.get(producer_key)
            if event_id is None:
                return None
            return dict(self.events[event_id])

    def suppress_stop_wake(
        self, presence_id: str, edge_id: str, turn: str, *, adapter: bool
    ) -> bool:
        with self._lock:
            if any(
                ev["kind"] == "stop"
                and ev["presence_id"] == presence_id
                and ev.get("edge_id") == edge_id
                and ev.get("vendor_turn_id") == turn
                and not _suppressed_stop(ev)
                for ev in self.events.values()
            ):
                return True
            if not adapter:
                return False
            rows = [d for d in self.dispatches.values() if d["edge_id"] == edge_id]
            return bool(rows) and all(
                d.get("settled_at")
                and d.get("vendor_turn_id")
                and d["vendor_turn_id"] != turn
                for d in rows
            )

    def create_event_or_get(
        self, record: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        with self._lock:
            existing_id = self._events_by_key.get(record["producer_key"])
            if existing_id is not None:
                return dict(self.events[existing_id]), False
            self.events[record["event_id"]] = dict(record)
            self._events_by_key[record["producer_key"]] = record["event_id"]
            return dict(record), True

    def list_events_for_edge(
        self, edge_id: str, *, limit: int = 20
    ) -> list[dict[str, Any]]:
        with self._lock:
            matched = [
                dict(ev) for ev in self.events.values() if ev.get("edge_id") == edge_id
            ]
            return matched[-limit:]

    def pop_undelivered_event_for_supervisor(
        self,
        supervisor_presence_id: str,
        delivered_at: str,
        *,
        exclude_event_ids: Sequence[str] = (),
    ) -> dict[str, Any] | None:
        excluded = set(exclude_event_ids)
        with self._lock:
            active_edges = {
                edge["edge_id"]
                for edge in self.edges.values()
                if edge["supervisor_presence_id"] == supervisor_presence_id
                and edge["retired_at"] is None
            }
            if not active_edges:
                return None
            for ev in self.events.values():
                if (
                    ev.get("edge_id") in active_edges
                    and ev.get("presence_id") != supervisor_presence_id
                    and ev.get("kind") != "session_start"
                    and ev.get("delivered_to_supervisor_at") is None
                    and ev.get("event_id") not in excluded
                ):
                    ev["delivered_to_supervisor_at"] = delivered_at
                    return dict(ev)
            return None

    def claim_event_for_supervisor(self, event_id: str, delivered_at: str) -> bool:
        with self._lock:
            ev = self.events.get(event_id)
            if ev is None or ev.get("delivered_to_supervisor_at") is not None:
                return False
            ev["delivered_to_supervisor_at"] = delivered_at
            return True


class PostgresStore:
    """Postgres SupervisionStore backed by agent_record (lazy-imports psycopg)."""

    def __init__(self, dsn: str, *, schema_name: str = "public") -> None:
        self._dsn = dsn
        self._schema = schema._validate_identifier(schema_name)
        self._psycopg = importlib.import_module("psycopg")
        self._dict_row = importlib.import_module("psycopg.rows").dict_row
        self._sql = importlib.import_module("psycopg.sql")
        self._schema_id = self._sql.Identifier(self._schema)

    def _q(self, template: LiteralString) -> Any:
        return self._sql.SQL(template).format(s=self._schema_id)

    def _connect(self) -> Any:
        return self._psycopg.Connection[dict[str, Any]].connect(
            self._dsn, autocommit=False, row_factory=self._dict_row
        )

    def _fetch_one(self, query: Any, params: tuple[Any, ...]) -> dict[str, Any] | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(query, params)
            row = cur.fetchone()
            return _normalize_row(row) if row is not None else None

    def _execute(self, query: Any, params: tuple[Any, ...]) -> int:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(query, params)
            count = cur.rowcount
            conn.commit()
            return count

    def _execute_returning_one(
        self, query: Any, params: tuple[Any, ...]
    ) -> dict[str, Any] | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(query, params)
            row = cur.fetchone()
            conn.commit()
            return _normalize_row(row) if row is not None else None

    def create_participant(self, address: str, harness: str) -> dict[str, Any]:
        row = self._execute_returning_one(
            self._q(
                "INSERT INTO {s}.participants (address, harness) "
                "VALUES (%s, %s) RETURNING *"
            ),
            (address, harness),
        )
        if row is None:
            raise ProtocolError(ErrorCode.INTERNAL_ERROR, "participant insert failed")
        return row

    def get_participant(self, address: str) -> dict[str, Any] | None:
        return self._fetch_one(
            self._q("SELECT * FROM {s}.participants WHERE address = %s"),
            (address,),
        )

    def create_presence(self, record: dict[str, Any]) -> dict[str, Any]:
        self._execute(
            self._q(
                "INSERT INTO {s}.participant_presence ("
                "presence_id, address, harness, vendor_session_id, project_realpath, "
                "tmux_server_pid, tmux_window, tmux_pane, pid, proc_start, "
                "endpoint_kind, endpoint_addr, capabilities"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)"
            ),
            (
                record["presence_id"],
                record["address"],
                record["harness"],
                record.get("vendor_session_id"),
                record["project_realpath"],
                record["tmux_server_pid"],
                record["tmux_window"],
                record["tmux_pane"],
                record["pid"],
                record.get("proc_start", 0),
                record["endpoint_kind"],
                record.get("endpoint_addr"),
                json.dumps(record.get("capabilities", [])),
            ),
        )
        return dict(record)

    def get_presence(self, presence_id: str) -> dict[str, Any] | None:
        return self._fetch_one(
            self._q("SELECT * FROM {s}.participant_presence WHERE presence_id = %s"),
            (presence_id,),
        )

    def ping_database(self) -> None:
        """Fail closed unless PostgreSQL is reachable and core schema is migrated."""
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(self._q("SELECT 1 FROM {s}.participant_presence LIMIT 0"))

    def find_active_presence(
        self,
        *,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
    ) -> dict[str, Any] | None:
        if not vendor_session_id and not tmux_pane:
            return None
        return self._fetch_one(
            self._q(
                "SELECT * FROM {s}.participant_presence "
                "WHERE ended_at IS NULL AND ("
                "(%s::text IS NOT NULL AND vendor_session_id = %s) OR "
                "(%s::text IS NOT NULL AND tmux_pane = %s)"
                ") ORDER BY seen_at DESC LIMIT 1"
            ),
            (vendor_session_id, vendor_session_id, tmux_pane, tmux_pane),
        )

    def list_active_presences(self) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT * FROM {s}.participant_presence "
                    "WHERE ended_at IS NULL ORDER BY seen_at DESC"
                )
            )
            return [_normalize_row(row) for row in cur.fetchall()]

    def update_presence_vendor_session_id(
        self, presence_id: str, vendor_session_id: str
    ) -> None:
        self._execute(
            self._q(
                "UPDATE {s}.participant_presence "
                "SET vendor_session_id = %s, seen_at = now() "
                "WHERE presence_id = %s"
            ),
            (vendor_session_id, presence_id),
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
        return self._fetch_one(
            self._q(
                "SELECT * FROM {s}.participant_presence "
                "WHERE ended_at IS NULL "
                "AND harness = %s AND tmux_server_pid = %s "
                "AND tmux_window = %s AND tmux_pane = %s "
                "AND (%s::text IS NULL OR vendor_session_id IS NULL "
                "OR vendor_session_id = %s) "
                "ORDER BY seen_at DESC LIMIT 1"
            ),
            (
                harness,
                tmux_server_pid,
                tmux_window,
                tmux_pane,
                vendor_session_id,
                vendor_session_id,
            ),
        )

    def update_presence(
        self,
        presence_id: str,
        *,
        vendor_session_id: str | None = None,
        endpoint_kind: str | None = None,
        endpoint_addr: str | None = None,
        pid: int | None = None,
        capabilities: list[str] | None = None,
        seen_at: str | None = None,
    ) -> dict[str, Any]:
        eff_kind = endpoint_kind if endpoint_kind and endpoint_kind != "none" else None
        eff_pid = pid if pid and pid > 0 else None
        eff_caps = json.dumps(capabilities) if capabilities else None
        row = self._execute_returning_one(
            self._q(
                "UPDATE {s}.participant_presence SET "
                "vendor_session_id = COALESCE(%s::text, vendor_session_id), "
                "endpoint_kind = COALESCE(%s::text, endpoint_kind), "
                "endpoint_addr = COALESCE(%s::text, endpoint_addr), "
                "pid = COALESCE(%s::integer, pid), "
                "capabilities = COALESCE(%s::jsonb, capabilities), "
                "seen_at = COALESCE(%s::timestamptz, now()) "
                "WHERE presence_id = %s RETURNING *"
            ),
            (
                vendor_session_id,
                eff_kind,
                endpoint_addr,
                eff_pid,
                eff_caps,
                seen_at,
                presence_id,
            ),
        )
        if row is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"presence not found: {presence_id}"
            )
        return row

    def create_supervisor_instance(self, record: dict[str, Any]) -> dict[str, Any]:
        self._execute(
            self._q(
                "INSERT INTO {s}.supervisor_instances ("
                "instance_id, supervisor_presence_id, supervisor_harness, "
                "tmux_server_pid, tmux_window, daemon_epoch, granted_by"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s)"
            ),
            (
                record["instance_id"],
                record["supervisor_presence_id"],
                record["supervisor_harness"],
                record["tmux_server_pid"],
                record["tmux_window"],
                record["daemon_epoch"],
                record["granted_by"],
            ),
        )
        return dict(record)

    def get_supervisor_instance(self, instance_id: str) -> dict[str, Any] | None:
        return self._fetch_one(
            self._q("SELECT * FROM {s}.supervisor_instances WHERE instance_id = %s"),
            (instance_id,),
        )

    def list_active_supervisor_instances(self) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT * FROM {s}.supervisor_instances "
                    "WHERE ended_at IS NULL ORDER BY started_at DESC"
                )
            )
            return [_normalize_row(row) for row in cur.fetchall()]

    def get_max_daemon_epoch(self) -> int:
        row = self._fetch_one(
            self._q(
                "SELECT COALESCE(MAX(daemon_epoch), 0) AS max_epoch "
                "FROM {s}.supervisor_instances"
            ),
            (),
        )
        return int(row["max_epoch"]) if row is not None else 0

    def retire_supervisor_and_edges(
        self, supervisor_presence_id: str, ended_at: str, reason: str
    ) -> tuple[int, int]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "UPDATE {s}.supervisor_instances SET ended_at = %s "
                    "WHERE supervisor_presence_id = %s AND ended_at IS NULL"
                ),
                (ended_at, supervisor_presence_id),
            )
            retired_instances = cur.rowcount
            cur.execute(
                self._q(
                    "UPDATE {s}.supervision_edges "
                    "SET retired_at = %s, retire_reason = %s "
                    "WHERE supervisor_presence_id = %s AND retired_at IS NULL"
                ),
                (ended_at, reason, supervisor_presence_id),
            )
            retired_edges = cur.rowcount
            conn.commit()
            return retired_instances, retired_edges

    def retire_all_instances_and_edges(self, ended_at: str, reason: str) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "UPDATE {s}.supervisor_instances SET ended_at = %s "
                    "WHERE ended_at IS NULL"
                ),
                (ended_at,),
            )
            cur.execute(
                self._q(
                    "UPDATE {s}.supervision_edges "
                    "SET retired_at = %s, retire_reason = %s "
                    "WHERE retired_at IS NULL"
                ),
                (ended_at, reason),
            )
            conn.commit()

    def create_edge(self, record: dict[str, Any]) -> dict[str, Any]:
        self._execute(
            self._q(
                "INSERT INTO {s}.supervision_edges ("
                "edge_id, instance_id, supervisor_presence_id, supervisor_harness, "
                "supervisee_presence_id, supervisee_harness, tmux_server_pid, "
                "tmux_window, mandate, allowed_scope"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            ),
            (
                record["edge_id"],
                record["instance_id"],
                record["supervisor_presence_id"],
                record["supervisor_harness"],
                record["supervisee_presence_id"],
                record["supervisee_harness"],
                record["tmux_server_pid"],
                record["tmux_window"],
                record["mandate"],
                record.get("allowed_scope"),
            ),
        )
        return dict(record)

    def get_edge(self, edge_id: str) -> dict[str, Any] | None:
        return self._fetch_one(
            self._q("SELECT * FROM {s}.supervision_edges WHERE edge_id = %s"),
            (edge_id,),
        )

    def retire_edge(
        self, edge_id: str, retired_at: str, reason: str
    ) -> dict[str, Any] | None:
        return self._execute_returning_one(
            self._q(
                "UPDATE {s}.supervision_edges "
                "SET retired_at = COALESCE(retired_at, %s), "
                "retire_reason = COALESCE(retire_reason, %s) "
                "WHERE edge_id = %s RETURNING *"
            ),
            (retired_at, reason, edge_id),
        )

    def list_active_edges(self) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT * FROM {s}.supervision_edges "
                    "WHERE retired_at IS NULL ORDER BY created_at DESC"
                )
            )
            return [_normalize_row(row) for row in cur.fetchall()]

    def list_active_edges_for_supervisee(
        self, supervisee_presence_id: str
    ) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT * FROM {s}.supervision_edges "
                    "WHERE supervisee_presence_id = %s AND retired_at IS NULL "
                    "ORDER BY created_at DESC, edge_id DESC"
                ),
                (supervisee_presence_id,),
            )
            return [_normalize_row(row) for row in cur.fetchall()]

    def create_approval_mandate(self, record: dict[str, Any]) -> dict[str, Any]:
        self._execute(
            self._q(
                "INSERT INTO {s}.approval_mandates ("
                "mandate_id, edge_id, supervisor_harness, supervisee_harness, "
                "task_statement, cwd_root, expires_at, granted_by"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
            ),
            (
                record["mandate_id"],
                record["edge_id"],
                record["supervisor_harness"],
                record["supervisee_harness"],
                record["task_statement"],
                record["cwd_root"],
                record["expires_at"],
                record["granted_by"],
            ),
        )
        return dict(record)

    def get_approval_mandate(self, mandate_id: str) -> dict[str, Any] | None:
        return self._fetch_one(
            self._q("SELECT * FROM {s}.approval_mandates WHERE mandate_id = %s"),
            (mandate_id,),
        )

    def list_active_approval_mandates_for_edge(
        self, edge_id: str
    ) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT * FROM {s}.approval_mandates "
                    "WHERE edge_id = %s AND revoked_at IS NULL"
                ),
                (edge_id,),
            )
            return [_normalize_row(row) for row in cur.fetchall()]

    def create_approval_audit(self, record: dict[str, Any]) -> dict[str, Any]:
        self._execute(
            self._q(
                "INSERT INTO {s}.approval_audit ("
                "audit_id, mandate_id, edge_id, request_id, vendor_request_id, "
                "tool_name, request_summary, task_statement, decision, "
                "one_line_reason, post_approval_message"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            ),
            (
                record["audit_id"],
                record["mandate_id"],
                record["edge_id"],
                record["request_id"],
                record.get("vendor_request_id"),
                record["tool_name"],
                record["request_summary"],
                record["task_statement"],
                record["decision"],
                record["one_line_reason"],
                record.get("post_approval_message"),
            ),
        )
        return dict(record)

    def create_dispatch(self, record: dict[str, Any]) -> dict[str, Any]:
        self._execute(
            self._q(
                "INSERT INTO {s}.dispatches ("
                "dispatch_id, edge_id, mandate, subject, prompt_text, prompt_sha256, "
                "predecessor_dispatch_id, vendor_turn_id, delivery_state"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
            ),
            (
                record["dispatch_id"],
                record["edge_id"],
                record["mandate"],
                record["subject"],
                record["prompt_text"],
                record["prompt_sha256"],
                record.get("predecessor_dispatch_id"),
                record.get("vendor_turn_id"),
                record["delivery_state"],
            ),
        )
        return dict(record)

    def get_dispatch(self, dispatch_id: str) -> dict[str, Any] | None:
        return self._fetch_one(
            self._q("SELECT * FROM {s}.dispatches WHERE dispatch_id = %s"),
            (dispatch_id,),
        )

    def update_dispatch_state(
        self,
        dispatch_id: str,
        delivery_state: str,
        settled_at: str,
        vendor_turn_id: str | None = None,
    ) -> dict[str, Any]:
        row = self._execute_returning_one(
            self._q(
                "UPDATE {s}.dispatches SET delivery_state = %s, settled_at = %s, "
                "vendor_turn_id = COALESCE(%s, vendor_turn_id) "
                "WHERE dispatch_id = %s RETURNING *"
            ),
            (delivery_state, settled_at, vendor_turn_id, dispatch_id),
        )
        if row is None:
            raise ProtocolError(ErrorCode.NOT_FOUND, f"dispatch {dispatch_id} missing")
        return row

    def count_returns_for_dispatch(self, dispatch_id: str) -> int:
        row = self._fetch_one(
            self._q("SELECT count(*) AS cnt FROM {s}.returns WHERE dispatch_id = %s"),
            (dispatch_id,),
        )
        return int(row["cnt"]) if row is not None else 0

    def count_lineage_rejections(self, dispatch_id: str) -> int:
        row = self._fetch_one(
            self._q(
                "WITH RECURSIVE lineage AS ("
                "SELECT dispatch_id, predecessor_dispatch_id "
                "FROM {s}.dispatches WHERE dispatch_id = %s "
                "UNION ALL "
                "SELECT d.dispatch_id, d.predecessor_dispatch_id "
                "FROM {s}.dispatches d "
                "JOIN lineage l ON d.dispatch_id = l.predecessor_dispatch_id"
                ") "
                "SELECT count(*) AS cnt FROM {s}.returns r "
                "JOIN lineage l ON l.dispatch_id = r.dispatch_id "
                "WHERE r.review_disposition = 'changes_requested'"
            ),
            (dispatch_id,),
        )
        return int(row["cnt"]) if row is not None else 0

    def has_pending_return(self, edge_id: str) -> bool:
        row = self._fetch_one(
            self._q(
                "SELECT 1 AS has_pending FROM {s}.returns r "
                "JOIN {s}.dispatches d ON d.dispatch_id = r.dispatch_id "
                "WHERE d.edge_id = %s AND r.review_disposition = 'pending' "
                "LIMIT 1"
            ),
            (edge_id,),
        )
        return row is not None

    def create_return(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            self._insert_return(cur, record)
        return dict(record)

    def _insert_return(self, cursor: Any, record: dict[str, Any]) -> None:
        cursor.execute(
            self._q(
                "INSERT INTO {s}.returns ("
                "return_id, dispatch_id, vendor_turn_id, review_round, summary, "
                "artifact_refs, artifact_manifest_sha256, review_disposition, "
                "demonstrated_gap"
                ") VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)"
            ),
            (
                record["return_id"],
                record["dispatch_id"],
                record.get("vendor_turn_id"),
                record["review_round"],
                record["summary"],
                json.dumps(record.get("artifact_refs", [])),
                record["artifact_manifest_sha256"],
                record["review_disposition"],
                record.get("demonstrated_gap"),
            ),
        )

    def finish_review_event(
        self, event: dict[str, Any], returned: dict[str, Any] | None
    ) -> bool:
        with self._connect() as conn, conn.cursor() as cur:
            created = self._insert_event(cur, event) is not None
            if created and returned is not None:
                self._insert_return(cur, returned)
            return created

    def end_review_presence(self, presence_id: str, ended_at: str) -> None:
        self._execute(
            self._q(
                "UPDATE {s}.participant_presence SET ended_at = %s "
                "WHERE presence_id = %s AND ended_at IS NULL"
            ),
            (ended_at, presence_id),
        )

    def get_return(self, return_id: str) -> dict[str, Any] | None:
        return self._fetch_one(
            self._q("SELECT * FROM {s}.returns WHERE return_id = %s"),
            (return_id,),
        )

    def update_return_review(
        self,
        return_id: str,
        disposition: str,
        demonstrated_gap: str | None,
    ) -> dict[str, Any]:
        row = self._execute_returning_one(
            self._q(
                "UPDATE {s}.returns SET review_disposition = %s, demonstrated_gap = %s "
                "WHERE return_id = %s RETURNING *"
            ),
            (disposition, demonstrated_gap, return_id),
        )
        if row is None:
            raise ProtocolError(ErrorCode.NOT_FOUND, f"return {return_id} missing")
        return row

    def get_event_by_producer_key(self, producer_key: str) -> dict[str, Any] | None:
        return self._fetch_one(
            self._q("SELECT * FROM {s}.events WHERE producer_key = %s"),
            (producer_key,),
        )

    def suppress_stop_wake(
        self, presence_id: str, edge_id: str, turn: str, *, adapter: bool
    ) -> bool:
        row = self._fetch_one(
            self._q(
                "SELECT EXISTS (SELECT 1 FROM {s}.events "
                "WHERE presence_id = %s AND edge_id = %s AND kind = 'stop' "
                "AND vendor_turn_id = %s "
                "AND delivered_to_supervisor_at IS DISTINCT FROM received_at) "
                "OR (%s AND (SELECT bool_and(settled_at IS NOT NULL "
                "AND vendor_turn_id IS NOT NULL AND vendor_turn_id <> '' "
                "AND vendor_turn_id <> %s) FROM {s}.dispatches WHERE edge_id = %s)) "
                "AS suppressed"
            ),
            (presence_id, edge_id, turn, adapter, turn, edge_id),
        )
        return bool(row and row["suppressed"])

    def create_event_or_get(
        self, record: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        with self._connect() as conn, conn.cursor() as cur:
            inserted = self._insert_event(cur, record)
            if inserted is not None:
                conn.commit()
                return _normalize_row(inserted), True
            cur.execute(
                self._q("SELECT * FROM {s}.events WHERE producer_key = %s"),
                (record["producer_key"],),
            )
            existing = cur.fetchone()
            conn.commit()
            if existing is None:
                raise ProtocolError(
                    ErrorCode.INTERNAL_ERROR,
                    f"event conflict for {record['producer_key']} returned no row",
                )
            return _normalize_row(existing), False

    def _insert_event(self, cursor: Any, record: dict[str, Any]) -> Any:
        cursor.execute(
            self._q(
                "INSERT INTO {s}.events ("
                "event_id, producer_key, presence_id, edge_id, kind, "
                "vendor_turn_id, payload_json, delivered_to_supervisor_at"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, "
                "CASE WHEN %s THEN now() ELSE %s::timestamptz END) "
                "ON CONFLICT (producer_key) DO NOTHING RETURNING *"
            ),
            (
                record["event_id"],
                record["producer_key"],
                record["presence_id"],
                record.get("edge_id"),
                record["kind"],
                record.get("vendor_turn_id"),
                json.dumps(record.get("payload_json", {})),
                _suppressed_stop(record),
                record.get("delivered_to_supervisor_at"),
            ),
        )
        return cursor.fetchone()

    def list_events_for_edge(
        self, edge_id: str, *, limit: int = 20
    ) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT * FROM {s}.events WHERE edge_id = %s "
                    "ORDER BY received_at DESC LIMIT %s"
                ),
                (edge_id, limit),
            )
            return [_normalize_row(row) for row in cur.fetchall()]

    def pop_undelivered_event_for_supervisor(
        self,
        supervisor_presence_id: str,
        delivered_at: str,
        *,
        exclude_event_ids: Sequence[str] = (),
    ) -> dict[str, Any] | None:
        excluded = [str(eid) for eid in exclude_event_ids]
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "UPDATE {s}.events SET delivered_to_supervisor_at = %s "
                    "WHERE event_id = ("
                    "SELECT e.event_id FROM {s}.events e "
                    "JOIN {s}.supervision_edges se ON se.edge_id = e.edge_id "
                    "WHERE se.supervisor_presence_id = %s "
                    "AND se.retired_at IS NULL "
                    "AND e.presence_id <> %s "
                    "AND e.kind <> 'session_start' "
                    "AND e.delivered_to_supervisor_at IS NULL "
                    "AND NOT (e.event_id::text = ANY(%s::text[])) "
                    "ORDER BY e.received_at ASC LIMIT 1 FOR UPDATE SKIP LOCKED"
                    ") RETURNING *"
                ),
                (
                    delivered_at,
                    supervisor_presence_id,
                    supervisor_presence_id,
                    excluded,
                ),
            )
            row = cur.fetchone()
            conn.commit()
            return _normalize_row(row) if row is not None else None

    def claim_event_for_supervisor(self, event_id: str, delivered_at: str) -> bool:
        row = self._execute_returning_one(
            self._q(
                "UPDATE {s}.events SET delivered_to_supervisor_at = %s "
                "WHERE event_id = %s AND delivered_to_supervisor_at IS NULL "
                "RETURNING event_id"
            ),
            (delivered_at, event_id),
        )
        return row is not None


def _adapter_result_to_dict(result: Any) -> dict[str, Any]:
    if hasattr(result, "to_dict"):
        return dict(result.to_dict())
    if isinstance(result, Mapping):
        return dict(result)
    return {"ok": True, "status": "ok", "payload": {"result": result}}


def _serialize_review_pass_result(result: Any) -> dict[str, Any]:
    if isinstance(result, Mapping):
        return dict(result)
    provenance = getattr(result, "provenance", None)
    prov_dict: dict[str, Any] | None = None
    if provenance is not None:
        prov_dict = {
            "ok": bool(provenance.ok),
            "status": str(getattr(provenance, "status", "verified")),
            "verified": [
                {
                    "quote": q.quote,
                    "path": q.path,
                    "line": q.line,
                    **(
                        {"source_path": q.source_path}
                        if getattr(q, "source_path", None)
                        else {}
                    ),
                }
                for q in provenance.verified
            ],
            "unverified": list(provenance.unverified),
        }
    locator_map = getattr(result, "locator_map", None)
    return {
        "ok": bool(result.ok),
        "mandate": str(result.mandate),
        "supervisor_harness": str(result.supervisor_harness),
        "reviewer_harness": str(result.reviewer_harness),
        "pane_id": str(result.pane_id) if result.pane_id is not None else None,
        "staging_dir": str(result.staging_dir),
        "edge_id": result.edge_id,
        "review_output": dict(result.review_output),
        "provenance": prov_dict,
        "locator_map": dict(locator_map) if isinstance(locator_map, Mapping) else {},
    }


def _requires_keyword_param(fn: Any, name: str) -> bool:
    try:
        param = inspect.signature(fn).parameters.get(name)
    except TypeError, ValueError:
        return False
    return param is not None and param.default is inspect.Parameter.empty


def _safe_query_tmux_pane(pane_id: str) -> PaneMembership | None:
    try:
        return TmuxController().query_pane(pane_id)
    except TmuxError, OSError:
        return None


def _safe_adapter_query(
    fn: Any, presence: dict[str, Any], **kwargs: Any
) -> tuple[bool, dict[str, Any], str | None]:
    try:
        res = fn(presence, **kwargs)
    except Exception as exc:
        return False, {}, str(exc)
    raw_payload = getattr(res, "payload", None)
    payload = dict(raw_payload) if isinstance(raw_payload, Mapping) else {}
    if getattr(res, "ok", False):
        return True, payload, None
    msg = getattr(res, "message", None)
    startup = payload if payload.get("startup_blocker") else {}
    return False, startup, str(msg) if msg else "live query failed"


def _normalize_audit_request_ids(
    edge_id: str, request_id: str, vendor_request_id: str | None
) -> tuple[str, str | None]:
    """Ensure approval_audit.request_id is a valid UUID while preserving vendor IDs."""
    raw = str(request_id)
    try:
        return str(uuid.UUID(raw)), vendor_request_id
    except ValueError:
        derived = str(uuid.uuid5(uuid.NAMESPACE_OID, f"{edge_id}:{raw}"))
        return derived, (vendor_request_id if vendor_request_id is not None else raw)


def _extract_target_path(tool_input: Mapping[str, Any] | None) -> str | None:
    if not isinstance(tool_input, Mapping):
        return None
    for key in ("Path", "file_path", "path", "Cwd", "cwd"):
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _mandate_covers_path(
    mandate: Mapping[str, Any], target_path: str | None, now: datetime
) -> bool:
    expires_raw = mandate.get("expires_at")
    cwd_root = mandate.get("cwd_root")
    valid = (
        mandate.get("revoked_at") is None
        and mandate.get("supervisor_harness") != mandate.get("supervisee_harness")
        and bool(str(mandate.get("task_statement") or "").strip())
        and isinstance(expires_raw, datetime | str)
        and _parse_dt(expires_raw) > now
        and isinstance(cwd_root, str)
        and bool(cwd_root.strip())
    )
    if not valid or target_path is None:
        return valid
    try:
        Path(target_path).expanduser().resolve().relative_to(
            Path(str(cwd_root)).expanduser().resolve()
        )
    except ValueError, OSError:
        return False
    return True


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
    exp_dt = _parse_dt(expires_at)
    if exp_dt <= datetime.now(UTC):
        raise ProtocolError(
            ErrorCode.MANDATE_VIOLATION, "expires_at must be in the future"
        )
    return exp_dt


class SupervisionService:
    """Domain service governing presence, edges, mandates, dispatches, and reviews."""

    def __init__(
        self,
        store: SupervisionStore,
        *,
        daemon_epoch: int = 1,
        default_review_cap: int = 2,
        adapters: Mapping[str, Any] | None = None,
        review_pass_runner: Callable[..., Any] | None = None,
        permission_coordinator: Any | None = None,
        claude_state_checker: Callable[[Mapping[str, Any]], str | None] | None = None,
        sync_push_wake: bool = False,
    ) -> None:
        self.store = store
        self.daemon_epoch = daemon_epoch
        self.default_review_cap = default_review_cap
        self.adapters: dict[str, Any] = dict(adapters) if adapters is not None else {}
        self.review_pass_runner = review_pass_runner
        self.permission_coordinator = permission_coordinator
        self.claude_state_checker = claude_state_checker
        self._sync_push_wake = sync_push_wake
        self._event_cond = threading.Condition()
        self._wake_lock = threading.Lock()
        self._wake_in_flight: set[str] = set()
        self._stale_endpoints: dict[str, str] = {}
        self._wake_failures: list[dict[str, Any]] = []
        self._review_results_lock = threading.Lock()
        self._bound_review_lock = threading.RLock()
        self._review_results: dict[str, dict[str, Any]] = {}
        self._verified_disk_manifests: dict[str, tuple[str, list[str]]] = {}
        self._wire_adapter_callbacks()

    def _wire_adapter_callbacks(self) -> None:
        for adapter in self.adapters.values():
            setter = getattr(adapter, "set_event_callback", None)
            if callable(setter):
                setter(self._on_adapter_event)

    def _find_presence_for_adapter_event(
        self, event: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        thread_id = event.get("thread_id")
        if isinstance(thread_id, str) and thread_id:
            found = self.store.find_active_presence(vendor_session_id=thread_id)
            if found is not None:
                return found
        socket_path = event.get("socket_path")
        if isinstance(socket_path, str) and socket_path:
            for presence in self.store.list_active_presences():
                if presence.get("endpoint_addr") == socket_path:
                    return presence
        return None

    def _has_push_wake_endpoint(self, presence: Mapping[str, Any] | None) -> bool:
        if presence is None:
            return False
        presence_id = str(presence.get("presence_id") or "")
        if presence_id in self._stale_endpoints:
            return False
        if not str(presence.get("endpoint_addr") or "").strip():
            return False
        harness = str(presence.get("harness") or "")
        adapter = self.adapters.get(harness)
        if adapter is None or not callable(getattr(adapter, "wake", None)):
            return False
        if harness == "agy":
            secrets = getattr(adapter, "_secret_store", None)
            if secrets is not None and not secrets.get(
                presence_id, "antigravity_csrf_token"
            ):
                return False
        return True

    def _supervisor_wake_delivery(self, edge: Mapping[str, Any]) -> str:
        sup = self.store.get_presence(str(edge["supervisor_presence_id"]))
        return "push" if self._has_push_wake_endpoint(sup) else "manual_wait_required"

    def _record_wake_failure(
        self, sup_presence_id: str, event_id: str, reason: str
    ) -> None:
        with self._wake_lock:
            self._stale_endpoints[sup_presence_id] = reason
            self._wake_failures.append(
                {
                    "presence_id": sup_presence_id,
                    "event_id": event_id,
                    "reason": reason,
                    "at": _now_iso(),
                }
            )
            if len(self._wake_failures) > 50:
                del self._wake_failures[:-50]

    def _resolve_push_target(
        self, stored: Mapping[str, Any]
    ) -> tuple[str, str, dict[str, Any]] | None:
        wake_pointer = stored.get("wake_pointer")
        edge_id = stored.get("edge_id")
        event_id = str(stored.get("event_id") or "")
        if (
            not wake_pointer
            or not edge_id
            or not event_id
            or stored.get("deduplicated")
            or stored.get("delivered_to_supervisor_at") is not None
        ):
            return None
        edge = self.store.get_edge(str(edge_id))
        if edge is None or (
            edge.get("retired_at") is not None
            and stored.get("producer_key") != f"bound-review:end:{edge_id}"
        ):
            return None
        sup_presence = self.store.get_presence(str(edge["supervisor_presence_id"]))
        if not self._has_push_wake_endpoint(sup_presence) or sup_presence is None:
            return None
        return event_id, str(wake_pointer), sup_presence

    def _push_wake_for_event(self, stored: Mapping[str, Any]) -> bool:
        """Atomically deliver one push wake; claims event only on ack."""
        target = self._resolve_push_target(stored)
        if target is None:
            return False
        event_id, wake_pointer, sup_presence = target
        sup_presence_id = str(sup_presence["presence_id"])
        with self._wake_lock:
            if event_id in self._wake_in_flight:
                return False
            self._wake_in_flight.add(event_id)
        try:
            sup_adapter = self.adapters[str(sup_presence["harness"])]
            try:
                res = sup_adapter.wake(sup_presence, pointer=wake_pointer)
            except Exception as exc:
                self._record_wake_failure(sup_presence_id, event_id, str(exc))
                return False
            if getattr(res, "ok", True):
                claimed = self.store.claim_event_for_supervisor(event_id, _now_iso())
                with self._wake_lock:
                    self._stale_endpoints.pop(sup_presence_id, None)
                return claimed
            reason = str(getattr(res, "message", None) or "wake adapter refused")
            self._record_wake_failure(sup_presence_id, event_id, reason)
            return False
        finally:
            with self._wake_lock:
                self._wake_in_flight.discard(event_id)

    def _schedule_push_wake(self, stored: Mapping[str, Any]) -> None:
        if self._sync_push_wake:
            self._push_wake_for_event(stored)
            return
        threading.Thread(
            target=self._push_wake_for_event, args=(dict(stored),), daemon=True
        ).start()

    def _on_adapter_event(self, event: dict[str, Any]) -> None:
        """Record an asynchronous adapter event and best-effort wake the supervisor."""
        kind = str(event.get("kind") or "")
        if kind not in schema.EVENT_KINDS:
            return
        presence = self._find_presence_for_adapter_event(event)
        if presence is None:
            return
        presence_id = str(presence["presence_id"])
        vendor_req = event.get("vendor_request_id")
        vendor_turn = event.get("vendor_turn_id")
        unique = (
            vendor_req if vendor_req is not None else (vendor_turn or str(uuid.uuid7()))
        )
        producer_key = f"adapter:{presence_id}:{kind}:{unique}"
        raw_payload = event.get("payload")
        payload = dict(raw_payload) if isinstance(raw_payload, Mapping) else {}
        try:
            stored = self.record_event(
                producer_key=producer_key,
                presence_id=presence_id,
                kind=kind,
                vendor_turn_id=str(vendor_turn) if vendor_turn is not None else None,
                payload_json=payload,
                schedule_wake=False,
            )
        except Exception:
            return
        self._push_wake_for_event(stored)

    def start_daemon_epoch(self) -> int:
        """Advance daemon_epoch past stored max and expire pre-restart edges."""
        with self._bound_review_lock:
            self.daemon_epoch = self.store.get_max_daemon_epoch() + 1
            self._expire_bound_reviews()
            self.store.retire_all_instances_and_edges(_now_iso(), "daemon_restart")
        return self.daemon_epoch

    def restart_daemon(self) -> int:
        """Increment daemon_epoch and expire ALL active instances and edges (AC-11)."""
        with self._bound_review_lock:
            self.daemon_epoch = (
                max(self.daemon_epoch, self.store.get_max_daemon_epoch()) + 1
            )
            self._expire_bound_reviews()
            self.store.retire_all_instances_and_edges(_now_iso(), "daemon_restarted")
        with self._event_cond:
            self._event_cond.notify_all()
        return self.daemon_epoch

    @staticmethod
    def _fill_missing_tmux_identity(
        tmux_server_pid: int, tmux_window: str, tmux_pane: str, pid: int
    ) -> tuple[int, str, int]:
        if tmux_server_pid > 0 and tmux_window and pid > 0:
            return tmux_server_pid, tmux_window, pid
        membership = _safe_query_tmux_pane(tmux_pane) if tmux_pane else None
        fallback_pid = max(os.getppid(), 1)
        resolved_server = (
            tmux_server_pid
            if tmux_server_pid > 0
            else (membership.server_pid if membership else fallback_pid)
        )
        resolved_window = tmux_window or (membership.window_id if membership else "@0")
        resolved_pid = (
            pid if pid > 0 else (membership.pane_pid if membership else fallback_pid)
        )
        return resolved_server, resolved_window, resolved_pid

    def register_presence(
        self,
        *,
        harness: str,
        project_realpath: str,
        tmux_server_pid: int,
        tmux_window: str,
        tmux_pane: str,
        pid: int,
        endpoint_kind: str = "none",
        endpoint_addr: str | None = None,
        vendor_session_id: str | None = None,
        address: str | None = None,
        proc_start: int = 0,
        capabilities: list[str] | None = None,
    ) -> dict[str, Any]:
        """Register or refresh a live pane-backed participant presence."""
        if harness not in schema.HARNESSES:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid harness: {harness}"
            )
        if endpoint_kind not in schema.ENDPOINT_KINDS:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid endpoint_kind: {endpoint_kind}"
            )
        tmux_server_pid, tmux_window, pid = self._fill_missing_tmux_identity(
            tmux_server_pid, tmux_window, tmux_pane, pid
        )
        existing = self.store.find_matching_presence_for_upsert(
            harness=harness,
            tmux_server_pid=tmux_server_pid,
            tmux_window=tmux_window,
            tmux_pane=tmux_pane,
            vendor_session_id=vendor_session_id,
        )
        if existing is not None:
            updated = self.store.update_presence(
                str(existing["presence_id"]),
                vendor_session_id=vendor_session_id,
                endpoint_kind=endpoint_kind,
                endpoint_addr=endpoint_addr,
                pid=pid,
                capabilities=list(capabilities) if capabilities else None,
                seen_at=_now_iso(),
            )
            with self._wake_lock:
                self._stale_endpoints.pop(str(updated["presence_id"]), None)
            return updated
        if vendor_session_id:
            self._retire_replaced_supervisor_in_pane(
                harness=harness,
                tmux_server_pid=tmux_server_pid,
                tmux_window=tmux_window,
                tmux_pane=tmux_pane,
                new_vendor_session_id=vendor_session_id,
            )
        if address is None:
            address = generate_address()
            self.store.create_participant(address, harness)
        elif self.store.get_participant(address) is None:
            self.store.create_participant(address, harness)

        record = {
            "presence_id": str(uuid.uuid7()),
            "address": address,
            "harness": harness,
            "vendor_session_id": vendor_session_id,
            "project_realpath": project_realpath,
            "tmux_server_pid": tmux_server_pid,
            "tmux_window": tmux_window,
            "tmux_pane": tmux_pane,
            "pid": pid,
            "proc_start": proc_start,
            "endpoint_kind": endpoint_kind,
            "endpoint_addr": endpoint_addr,
            "capabilities": list(capabilities or []),
            "seen_at": _now_iso(),
            "ended_at": None,
        }
        return self.store.create_presence(record)

    def _retire_replaced_supervisor_in_pane(
        self,
        *,
        harness: str,
        tmux_server_pid: int,
        tmux_window: str,
        tmux_pane: str,
        new_vendor_session_id: str,
    ) -> None:
        """Retire prior supervisor when a new session starts in the same pane."""
        active_sup_ids = {
            str(inst["supervisor_presence_id"])
            for inst in self.store.list_active_supervisor_instances()
        }
        for pres in self.store.list_active_presences():
            pid = str(pres["presence_id"])
            old_vid = pres.get("vendor_session_id")
            if (
                pid in active_sup_ids
                and pres.get("harness") == harness
                and pres.get("tmux_server_pid") == tmux_server_pid
                and pres.get("tmux_window") == tmux_window
                and pres.get("tmux_pane") == tmux_pane
                and old_vid
                and old_vid != new_vendor_session_id
            ):
                self.restart_supervisor(pid)

    def start_supervisor_instance(
        self, supervisor_presence_id: str, *, granted_by: str
    ) -> dict[str, Any]:
        """Create a per-instance supervisor authority record in current epoch."""
        presence = self.store.get_presence(supervisor_presence_id)
        if presence is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"presence not found: {supervisor_presence_id}"
            )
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
            "started_at": _now_iso(),
            "ended_at": None,
        }
        return self.store.create_supervisor_instance(record)

    def restart_supervisor(self, supervisor_presence_id: str) -> dict[str, Any]:
        """Retire ONLY this supervisor's instances and edges (AC-11)."""
        with self._bound_review_lock:
            reviewed = self._expire_bound_reviews(supervisor_presence_id)
            retired_instances, retired_edges = self.store.retire_supervisor_and_edges(
                supervisor_presence_id, _now_iso(), "supervisor_restarted"
            )
        with self._event_cond:
            self._event_cond.notify_all()
        return {
            "supervisor_presence_id": supervisor_presence_id,
            "retired_instances": retired_instances,
            "retired_edges": len(reviewed) + retired_edges,
        }

    def _require_active_instance(self, instance_id: str) -> dict[str, Any]:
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
        return inst

    def _require_active_edge(self, edge_id: str) -> dict[str, Any]:
        edge = self.store.get_edge(edge_id)
        if edge is None:
            raise ProtocolError(ErrorCode.NOT_FOUND, f"edge not found: {edge_id}")
        if edge["retired_at"] is not None:
            raise ProtocolError(ErrorCode.EDGE_EXPIRED, f"edge expired: {edge_id}")
        self._require_active_instance(edge["instance_id"])
        return edge

    def bind_edge(
        self,
        instance_id: str,
        supervisee_presence_id: str,
        *,
        mandate: str,
        allowed_scope: str | None = None,
    ) -> dict[str, Any]:
        """Bind a live supervisee pane in the same tmux server and window."""
        inst = self._require_active_instance(instance_id)
        if mandate not in schema.MANDATES:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid mandate: {mandate}"
            )
        worker = self.store.get_presence(supervisee_presence_id)
        if worker is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"supervisee not found: {supervisee_presence_id}"
            )
        if inst["supervisor_presence_id"] == supervisee_presence_id:
            raise ProtocolError(ErrorCode.REFUSED, "self-supervision is prohibited")
        if (
            inst["tmux_server_pid"] != worker["tmux_server_pid"]
            or inst["tmux_window"] != worker["tmux_window"]
        ):
            raise ProtocolError(
                ErrorCode.REFUSED,
                "cross-window or cross-server supervision is prohibited",
            )
        record = {
            "edge_id": str(uuid.uuid7()),
            "instance_id": instance_id,
            "supervisor_presence_id": inst["supervisor_presence_id"],
            "supervisor_harness": inst["supervisor_harness"],
            "supervisee_presence_id": supervisee_presence_id,
            "supervisee_harness": worker["harness"],
            "tmux_server_pid": inst["tmux_server_pid"],
            "tmux_window": inst["tmux_window"],
            "mandate": mandate,
            "allowed_scope": allowed_scope,
            "created_at": _now_iso(),
            "retired_at": None,
            "retire_reason": None,
        }
        return self.store.create_edge(record)

    def grant_approval_mandate(
        self,
        edge_id: str,
        *,
        task_statement: str,
        cwd_root: str,
        expires_at: datetime | str,
        granted_by: str,
    ) -> dict[str, Any]:
        """Grant a cross-family, narrow-scope approval mandate (ADR 0011/0013/0022)."""
        edge = self._require_active_edge(edge_id)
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
        return self.store.create_approval_mandate(record)

    def _execute_live_approval(
        self,
        *,
        edge: Mapping[str, Any],
        mandate: Mapping[str, Any],
        request_id: str,
        vendor_request_id: str | None,
        decision: str,
        post_approval_message: str | None,
    ) -> str | None:
        if decision not in {"accept", "decline"}:
            return post_approval_message
        adapter = self.adapters.get(str(edge["supervisee_harness"]))
        if adapter is None:
            return post_approval_message
        if Capability.APPROVE not in getattr(adapter, "capabilities", ()):
            raise ProtocolError(
                ErrorCode.UNSUPPORTED_CAPABILITY,
                f"approve unsupported for harness: {edge['supervisee_harness']}",
            )
        presence = self.store.get_presence(str(edge["supervisee_presence_id"]))
        if presence is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND,
                f"supervisee presence not found: {edge['supervisee_presence_id']}",
            )
        res = adapter.approve(
            presence,
            request_id=request_id,
            decision=decision,
            vendor_request_id=vendor_request_id,
            approval_mandate=mandate,
        )
        if not getattr(res, "ok", False):
            raise ProtocolError(
                ErrorCode.REFUSED,
                getattr(res, "message", None) or "adapter refused approval",
            )
        if post_approval_message is None:
            payload = getattr(res, "payload", None)
            if isinstance(payload, Mapping) and payload.get("post_approval_message"):
                return str(payload["post_approval_message"])
        return post_approval_message

    def record_approval_decision(
        self,
        mandate_id: str,
        edge_id: str,
        *,
        request_id: str,
        tool_name: str,
        request_summary: str,
        decision: str,
        one_line_reason: str,
        vendor_request_id: str | None = None,
        post_approval_message: str | None = None,
    ) -> dict[str, Any]:
        """Record a single-action approval decision (standing grants refused)."""
        edge = self._require_active_edge(edge_id)
        if decision not in schema.APPROVAL_DECISIONS:
            raise ProtocolError(
                ErrorCode.REFUSED,
                f"invalid or standing-grant approval decision: {decision}",
            )
        if not one_line_reason.strip():
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION, "one_line_reason is required"
            )
        mandate = self.store.get_approval_mandate(mandate_id)
        if mandate is None or mandate["edge_id"] != edge_id:
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION, "approval mandate does not match edge"
            )
        if mandate["revoked_at"] is not None:
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION, "approval mandate is revoked"
            )
        if _parse_dt(mandate["expires_at"]) <= datetime.now(UTC):
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION, "approval mandate has expired"
            )
        post_approval_message = self._execute_live_approval(
            edge=edge,
            mandate=mandate,
            request_id=request_id,
            vendor_request_id=vendor_request_id,
            decision=decision,
            post_approval_message=post_approval_message,
        )
        audit_request_id, audit_vendor_id = _normalize_audit_request_ids(
            edge_id, request_id, vendor_request_id
        )
        record = {
            "audit_id": str(uuid.uuid7()),
            "mandate_id": mandate_id,
            "edge_id": edge_id,
            "request_id": audit_request_id,
            "vendor_request_id": audit_vendor_id,
            "tool_name": tool_name,
            "request_summary": request_summary,
            "task_statement": mandate["task_statement"],
            "decision": decision,
            "one_line_reason": one_line_reason.strip(),
            "post_approval_message": post_approval_message,
            "created_at": _now_iso(),
        }
        return self.store.create_approval_audit(record)

    def create_dispatch(
        self,
        edge_id: str,
        *,
        mandate: str,
        subject: str,
        prompt_text: str,
        predecessor_dispatch_id: str | None = None,
        vendor_turn_id: str | None = None,
        delivery_state: str = "intended",
        deliver: bool = True,
    ) -> dict[str, Any]:
        """Store an immutable bounded dispatch on an active edge."""
        edge = self._require_active_edge(edge_id)
        if self.store.has_pending_return(edge_id):
            raise ProtocolError(
                ErrorCode.REFUSED,
                f"cannot dispatch on edge {edge_id} while an unreviewed "
                "return is pending",
            )
        if mandate not in schema.MANDATES:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid mandate: {mandate}"
            )
        if mandate == "execute" and edge["mandate"] in {"plan", "review", "verify"}:
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION,
                f"cannot dispatch mandate 'execute' on {edge['mandate']!r} edge",
            )
        if delivery_state not in schema.DELIVERY_STATES:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid delivery_state: {delivery_state}"
            )
        record = {
            "dispatch_id": str(uuid.uuid7()),
            "edge_id": edge_id,
            "mandate": mandate,
            "subject": subject,
            "prompt_text": prompt_text,
            "prompt_sha256": hashlib.sha256(prompt_text.encode("utf-8")).hexdigest(),
            "predecessor_dispatch_id": predecessor_dispatch_id,
            "vendor_turn_id": vendor_turn_id,
            "delivery_state": delivery_state,
            "created_at": _now_iso(),
            "settled_at": None,
        }
        stored = self.store.create_dispatch(record)
        if deliver:
            settled = self._deliver_dispatch_if_capable(
                stored, edge=edge, mandate=mandate, prompt_text=prompt_text
            )
        else:
            settled = stored
        settled["wake_delivery"] = self._supervisor_wake_delivery(edge)
        return settled

    def _deliver_dispatch_if_capable(
        self,
        dispatch: dict[str, Any],
        *,
        edge: Mapping[str, Any],
        mandate: str,
        prompt_text: str,
    ) -> dict[str, Any]:
        adapter = self.adapters.get(str(edge["supervisee_harness"]))
        if adapter is None:
            return dispatch
        presence = self.store.get_presence(str(edge["supervisee_presence_id"]))
        if presence is None or not str(presence.get("endpoint_addr") or "").strip():
            return dispatch
        result = adapter.send(
            presence,
            dispatch_id=str(dispatch["dispatch_id"]),
            prompt_text=prompt_text,
            mandate=mandate,
        )
        raw_status = getattr(result, "status", None)
        if raw_status in {"confirmed", "refused", "uncertain"}:
            settled_state = str(raw_status)
        else:
            settled_state = "confirmed" if getattr(result, "ok", False) else "refused"
        payload = getattr(result, "payload", None)
        raw_turn = payload.get("turn_id") if isinstance(payload, Mapping) else None
        turn_id = str(raw_turn) if raw_turn else None
        settled = self.settle_dispatch(
            str(dispatch["dispatch_id"]), settled_state, vendor_turn_id=turn_id
        )
        if not getattr(result, "ok", False):
            settled["delivery_error"] = getattr(result, "message", None)
            settled["delivery_error_code"] = getattr(result, "error_code", None)
        elif isinstance(payload, Mapping) and payload.get("thread_id"):
            thread_id = str(payload["thread_id"])
            settled["thread_id"] = thread_id
            if not presence.get("vendor_session_id"):
                self.store.update_presence_vendor_session_id(
                    str(presence["presence_id"]), thread_id
                )
        return settled

    def settle_dispatch(
        self,
        dispatch_id: str,
        delivery_state: str,
        *,
        vendor_turn_id: str | None = None,
    ) -> dict[str, Any]:
        """Settle a dispatch delivery state (confirmed, refused, or uncertain)."""
        if delivery_state not in schema.DELIVERY_STATES:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid delivery_state: {delivery_state}"
            )
        if self.store.get_dispatch(dispatch_id) is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"dispatch not found: {dispatch_id}"
            )
        return self.store.update_dispatch_state(
            dispatch_id, delivery_state, _now_iso(), vendor_turn_id
        )

    def replay_dispatch(self, dispatch_id: str) -> dict[str, Any]:
        """Explicitly refuse auto-replay of any uncertain dispatch (AC-11)."""
        disp = self.store.get_dispatch(dispatch_id)
        if disp is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"dispatch not found: {dispatch_id}"
            )
        if disp["delivery_state"] == "uncertain":
            raise ProtocolError(
                ErrorCode.REFUSED,
                "uncertain dispatches are never auto-replayed; inspect worker first",
                details={"dispatch_id": dispatch_id},
            )
        return self.create_dispatch(
            disp["edge_id"],
            mandate=disp["mandate"],
            subject=disp["subject"],
            prompt_text=disp["prompt_text"],
            predecessor_dispatch_id=dispatch_id,
        )

    def _enforce_review_worker_dispatch_scope(
        self, caller_presence_id: str | None, dispatch: Mapping[str, Any]
    ) -> None:
        if caller_presence_id is None:
            return
        active_edges = self.store.list_active_edges_for_supervisee(caller_presence_id)
        review_edge_ids = {
            str(e["edge_id"]) for e in active_edges if e.get("mandate") == "review"
        }
        if review_edge_ids and str(dispatch["edge_id"]) not in review_edge_ids:
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION,
                "review-mandate worker may only return for its own dispatch",
            )

    def _edge_project_root(self, dispatch_id: str) -> str | None:
        disp = self.store.get_dispatch(dispatch_id)
        if disp is None:
            return None
        edge = self.store.get_edge(str(disp["edge_id"]))
        if edge is None:
            return None
        pres = self.store.get_presence(str(edge["supervisee_presence_id"]))
        if pres is None:
            return None
        root = pres.get("project_realpath")
        return str(root) if isinstance(root, str) and root else None

    def record_return(
        self,
        dispatch_id: str,
        *,
        summary: str,
        artifact_manifest_sha256: str,
        artifact_refs: list[str] | None = None,
        vendor_turn_id: str | None = None,
        findings: list[dict[str, Any]] | None = None,
        caller_presence_id: str | None = None,
    ) -> dict[str, Any]:
        """Record a worker return bound to artifact_manifest_sha256."""
        disp = self.store.get_dispatch(dispatch_id)
        if disp is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"dispatch not found: {dispatch_id}"
            )
        if self._bound_review_start(str(disp["edge_id"])) is not None:
            raise ProtocolError(
                ErrorCode.REFUSED,
                "bound review returns are collected from its reviewer",
            )
        self._enforce_review_worker_dispatch_scope(caller_presence_id, disp)
        if not artifact_manifest_sha256.strip():
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, "artifact_manifest_sha256 is required"
            )
        review_round = self.store.count_returns_for_dispatch(dispatch_id) + 1
        refs_list = list(artifact_refs or [])
        return_id = str(uuid.uuid7())
        digest_clean = artifact_manifest_sha256.strip()
        record: dict[str, Any] = {
            "return_id": return_id,
            "dispatch_id": dispatch_id,
            "vendor_turn_id": vendor_turn_id,
            "review_round": review_round,
            "summary": summary,
            "artifact_refs": refs_list,
            "artifact_manifest_sha256": digest_clean,
            "review_disposition": "pending",
            "demonstrated_gap": None,
            "created_at": _now_iso(),
        }
        stored = self.store.create_return(record)
        if findings is not None:
            stored["findings"] = list(findings)
        root = self._edge_project_root(dispatch_id)
        if root and refs_list:
            computed = compute_artifact_manifest_sha256(refs_list, root)
            if computed is not None and computed == digest_clean:
                self._verified_disk_manifests[return_id] = (root, refs_list)
        return stored

    def _verify_disk_manifest_unchanged(
        self,
        return_id: str,
        ret: Mapping[str, Any],
        *,
        expected_sha: str,
        verify_root: str | None,
    ) -> None:
        tracked = self._verified_disk_manifests.get(return_id)
        root = verify_root or (tracked[0] if tracked is not None else None)
        refs = (
            tracked[1] if tracked is not None else list(ret.get("artifact_refs") or [])
        )
        if not root or not refs:
            return
        current = compute_artifact_manifest_sha256(refs, root)
        if current != expected_sha:
            raise ProtocolError(
                ErrorCode.REFUSED,
                "artifact_manifest_sha256 mismatch; on-disk files changed since Stop",
            )

    def _escalate_ac13_halt(
        self,
        ret: Mapping[str, Any],
        *,
        rejection_count: int,
        gap_text: str,
        open_questions_root: str | None,
    ) -> tuple[str | None, str]:
        dispatch_id = str(ret["dispatch_id"])
        disp = self.store.get_dispatch(dispatch_id)
        edge_id = str(disp["edge_id"]) if disp is not None else ""
        root = open_questions_root or self._edge_project_root(dispatch_id)
        written_path: str | None = None
        if root and Path(root).is_dir():
            ticket_path = append_ac13_open_question(
                root,
                edge_id=edge_id,
                dispatch_id=dispatch_id,
                return_id=str(ret["return_id"]),
                rejection_count=rejection_count,
                demonstrated_gap=gap_text,
            )
            if ticket_path is not None:
                written_path = str(ticket_path)
        notice = (
            f"[supervision] AC-13 review cap halted edge={edge_id} "
            f"dispatch={dispatch_id} rejections={rejection_count}; "
            f"escalated to human" + (f" ({written_path})" if written_path else "")
        )
        return written_path, notice

    def review_return(
        self,
        return_id: str,
        *,
        artifact_manifest_sha256: str,
        disposition: str,
        demonstrated_gap: str | None = None,
        review_cap: int | None = None,
        verify_root: str | None = None,
        open_questions_root: str | None = None,
    ) -> dict[str, Any]:
        """Record review disposition bound to (return_id, artifact_manifest_sha256)."""
        ret = self.store.get_return(return_id)
        if ret is None:
            raise ProtocolError(ErrorCode.NOT_FOUND, f"return not found: {return_id}")
        if disposition not in schema.REVIEW_DISPOSITIONS:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid disposition: {disposition}"
            )
        if ret["artifact_manifest_sha256"] != artifact_manifest_sha256:
            raise ProtocolError(
                ErrorCode.REFUSED,
                "artifact_manifest_sha256 mismatch; deliverable changed since Stop",
            )
        self._verify_disk_manifest_unchanged(
            return_id,
            ret,
            expected_sha=artifact_manifest_sha256,
            verify_root=verify_root,
        )
        cap = self.default_review_cap if review_cap is None else review_cap
        escalated = False
        final_disposition = disposition
        gap_text = demonstrated_gap.strip() if demonstrated_gap else None
        open_q_path: str | None = None
        notice: str | None = None

        if disposition == "changes_requested":
            if not is_concrete_demonstrated_gap(gap_text):
                raise ProtocolError(
                    ErrorCode.MANDATE_VIOLATION,
                    "changes_requested requires concrete demonstrated_gap evidence",
                )
            lineage_rejects = self.store.count_lineage_rejections(
                str(ret["dispatch_id"])
            )
            rejection_count = max(int(ret["review_round"]), lineage_rejects + 1)
            if rejection_count > cap:
                final_disposition = "halted"
                escalated = True
                open_q_path, notice = self._escalate_ac13_halt(
                    ret,
                    rejection_count=rejection_count,
                    gap_text=str(gap_text),
                    open_questions_root=open_questions_root,
                )

        updated = self.store.update_return_review(
            return_id, final_disposition, gap_text
        )
        updated["escalated"] = escalated
        if open_q_path is not None:
            updated["open_question_path"] = open_q_path
        if notice is not None:
            updated["escalation_notice"] = notice
        return updated

    def _resolve_presence_id(
        self,
        presence_id: str | None,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
    ) -> str | None:
        if presence_id:
            return presence_id
        found = self.store.find_active_presence(
            vendor_session_id=vendor_session_id,
            tmux_pane=tmux_pane,
        )
        return str(found["presence_id"]) if found is not None else None

    def record_event(
        self,
        *,
        producer_key: str,
        kind: str,
        presence_id: str | None = None,
        edge_id: str | None = None,
        vendor_turn_id: str | None = None,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
        payload_json: dict[str, Any] | None = None,
        schedule_wake: bool = True,
    ) -> dict[str, Any]:
        """Record a deduplicated event and return a prose-free wake pointer."""
        if producer_key.startswith("bound-review:"):
            raise ProtocolError(ErrorCode.REFUSED, "reserved review event producer key")
        if kind not in schema.EVENT_KINDS:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid event kind: {kind}"
            )
        resolved_presence = self._resolve_presence_id(
            presence_id, vendor_session_id=vendor_session_id, tmux_pane=tmux_pane
        )
        if resolved_presence is None:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST,
                "presence_id could not be resolved from hook payload",
            )
        resolved_edge_in = edge_id
        if resolved_edge_in is None:
            resolved_edge_in = self._resolve_active_edge_for_supervisee(
                resolved_presence
            )
        event_id = str(uuid.uuid7())
        record = {
            "event_id": event_id,
            "producer_key": producer_key,
            "presence_id": resolved_presence,
            "edge_id": resolved_edge_in,
            "kind": kind,
            "vendor_turn_id": vendor_turn_id,
            "payload_json": dict(payload_json or {}),
            "observed_at": _now_iso(),
            "received_at": _now_iso(),
            "delivered_to_supervisor_at": None,
        }
        if kind == "stop" and resolved_edge_in and vendor_turn_id:
            # Delivery at receipt marks a history-only stop. Decide before insertion
            # so neither wait nor the pending pop can see a transient wake.
            adapter = producer_key.startswith("adapter:")
            worker = self.store.get_presence(resolved_presence) if adapter else None
            with self._wake_lock:
                if self.store.suppress_stop_wake(
                    resolved_presence,
                    resolved_edge_in,
                    vendor_turn_id,
                    adapter=worker is not None and worker["harness"] == "codex",
                ):
                    record["delivered_to_supervisor_at"] = record["received_at"]
                stored, created = self.store.create_event_or_get(record)
        else:
            stored, created = self.store.create_event_or_get(record)
        stored["deduplicated"] = not created
        resolved_edge = stored.get("edge_id")
        if resolved_edge is not None:
            stored["wake_pointer"] = format_wake_pointer(
                event_id=str(stored["event_id"]),
                edge_id=str(resolved_edge),
                kind=str(stored["kind"]),
                turn_id=stored.get("vendor_turn_id"),
            )
        self._post_record_event_side_effects(
            stored,
            kind=kind,
            resolved_presence=resolved_presence,
            resolved_edge=str(resolved_edge) if resolved_edge is not None else None,
            created=created,
            schedule_wake=schedule_wake,
        )
        return stored

    def _pop_pending_wake_pointer(self, supervisor_presence_id: str) -> str | None:
        with self._wake_lock:
            in_flight = tuple(self._wake_in_flight)
            undelivered = self.store.pop_undelivered_event_for_supervisor(
                supervisor_presence_id, _now_iso(), exclude_event_ids=in_flight
            )
        if undelivered is None or undelivered.get("edge_id") is None:
            return None
        return format_wake_pointer(
            event_id=str(undelivered["event_id"]),
            edge_id=str(undelivered["edge_id"]),
            kind=str(undelivered["kind"]),
            turn_id=undelivered.get("vendor_turn_id"),
        )

    def _post_record_event_side_effects(
        self,
        stored: dict[str, Any],
        *,
        kind: str,
        resolved_presence: str,
        resolved_edge: str | None,
        created: bool,
        schedule_wake: bool = True,
    ) -> None:
        if kind in {"completion", "error", "stop"} and (
            self.permission_coordinator is not None
        ):
            self.permission_coordinator.retire_on_native_answer(
                "running", presence_id=resolved_presence
            )
        if kind == "stop":
            pending_wake = self._pop_pending_wake_pointer(resolved_presence)
            if pending_wake is not None:
                stored["pending_wake"] = pending_wake
        if created:
            with self._event_cond:
                self._event_cond.notify_all()
            if (
                schedule_wake
                and resolved_edge is not None
                and kind in _WAIT_EVENT_KINDS
            ):
                self._schedule_push_wake(stored)

    def _find_matching_wait_event(
        self, edge_id: str, after_event_id: str | None
    ) -> dict[str, Any] | None:
        events = self.store.list_events_for_edge(edge_id, limit=50)
        matched = [
            ev
            for ev in events
            if ev.get("kind") in _WAIT_EVENT_KINDS
            and not _suppressed_stop(ev)
            and (
                str(ev["event_id"]) > after_event_id
                if after_event_id is not None
                else ev.get("delivered_to_supervisor_at") is None
            )
        ]
        if not matched:
            return None
        matched.sort(key=lambda ev: str(ev["event_id"]))
        return matched[0]

    def wait_event(
        self,
        *,
        edge_id: str,
        timeout: float = 300.0,
        after_event_id: str | None = None,
    ) -> dict[str, Any]:
        """Block one-shot until a wake-worthy event arrives or timeout expires."""
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._event_cond:
            while True:
                if self._bound_review_start(edge_id) is None:
                    self._require_active_edge(edge_id)
                    matched = self._find_matching_wait_event(edge_id, after_event_id)
                else:
                    matched = self._matching_bound_review_event(edge_id, after_event_id)
                if matched is not None:
                    event_id = str(matched["event_id"])
                    kind = str(matched["kind"])
                    turn_id = matched.get("vendor_turn_id")
                    return {
                        "timed_out": False,
                        "event_id": event_id,
                        "edge_id": edge_id,
                        "kind": kind,
                        "vendor_turn_id": turn_id,
                        "wake_pointer": format_wake_pointer(
                            event_id=event_id,
                            edge_id=edge_id,
                            kind=kind,
                            turn_id=turn_id,
                        ),
                    }
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"timed_out": True, "edge_id": edge_id}
                self._event_cond.wait(timeout=remaining)

    def check_mcp_permission(
        self, caller_presence_id: str | None, tool_name: str
    ) -> None:
        """Restrict mandate=review workers to supervision_return only."""
        if caller_presence_id is None:
            return
        active_edges = self.store.list_active_edges_for_supervisee(caller_presence_id)
        if any(edge["mandate"] == "review" for edge in active_edges) and (
            tool_name not in _REVIEW_ONLY_TOOLS
        ):
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION,
                f"review-mandate worker may call only supervision_return, "
                f"not {tool_name}",
            )

    def validate_spawn_request(
        self,
        harness: str,
        argv: Sequence[str],
        *,
        allow_agy_auto: bool = False,
    ) -> None:
        """Validate spawn arguments against bypass-flag policy (AC-11)."""
        try:
            validate_spawn_args(harness, argv, allow_agy_auto=allow_agy_auto)
        except SpawnPolicyError as exc:
            raise ProtocolError(ErrorCode.REFUSED, str(exc)) from exc

    def _require_adapter(self, harness: str) -> Any:
        adapter = self.adapters.get(harness)
        if adapter is None:
            raise ProtocolError(
                ErrorCode.UNSUPPORTED_CAPABILITY,
                f"no live adapter registered for harness: {harness}",
            )
        return adapter

    def _require_edge_and_supervisee(
        self, edge_id: str
    ) -> tuple[dict[str, Any], dict[str, Any], Any]:
        edge = self._require_active_edge(edge_id)
        presence = self.store.get_presence(edge["supervisee_presence_id"])
        if presence is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND,
                f"supervisee presence not found: {edge['supervisee_presence_id']}",
            )
        adapter = self._require_adapter(str(presence["harness"]))
        return edge, presence, adapter

    def _caller_presence(self, caller_presence_id: str | None) -> dict[str, Any] | None:
        if caller_presence_id is None:
            return None
        return self.store.get_presence(caller_presence_id)

    def _ensure_supervisor_presence(
        self,
        *,
        caller_presence_id: str | None,
        params: Mapping[str, Any],
        default_cwd: str,
    ) -> dict[str, Any] | None:
        caller = self._caller_presence(caller_presence_id)
        if caller is not None:
            return caller
        tmux_pane = params.get("tmux_pane")
        if not tmux_pane:
            return None
        raw_harness = str(params.get("caller_harness") or "agy")
        harness = raw_harness if raw_harness in schema.HARNESSES else "agy"
        membership = _safe_query_tmux_pane(str(tmux_pane))
        return self.register_presence(
            harness=harness,
            project_realpath=default_cwd,
            tmux_server_pid=membership.server_pid if membership else 0,
            tmux_window=(
                membership.window_id
                if membership
                else str(params.get("target_window") or "")
            ),
            tmux_pane=str(tmux_pane),
            pid=membership.pane_pid if membership else os.getpid(),
            vendor_session_id=(
                str(params["vendor_session_id"])
                if params.get("vendor_session_id")
                else None
            ),
            endpoint_kind=_HARNESS_ENDPOINT_KIND.get(harness, "none"),
        )

    def _ensure_supervisor_instance(
        self, supervisor_presence_id: str
    ) -> dict[str, Any]:
        for inst in self.store.list_active_supervisor_instances():
            if (
                inst["supervisor_presence_id"] == supervisor_presence_id
                and int(inst["daemon_epoch"]) == self.daemon_epoch
            ):
                return inst
        return self.start_supervisor_instance(
            supervisor_presence_id, granted_by="human_command"
        )

    def _register_spawned_worker(
        self,
        *,
        harness: str,
        cwd: str,
        pane_id: str,
        socket_path: Path | str | None,
        caller: Mapping[str, Any] | None,
        target_window: str,
        adapter: Any = None,
        vendor_session_id: str | None = None,
    ) -> dict[str, Any]:
        membership = _safe_query_tmux_pane(pane_id)
        server_pid = (
            membership.server_pid
            if membership is not None
            else (int(caller["tmux_server_pid"]) if caller is not None else 0)
        )
        window_id = (
            membership.window_id
            if membership is not None
            else (str(caller["tmux_window"]) if caller is not None else target_window)
        )
        pane_pid = membership.pane_pid if membership is not None else 0
        endpoint_addr = (
            str(socket_path) if harness == "codex" and socket_path is not None else None
        )
        raw_caps = getattr(adapter, "capabilities", ())
        capabilities = sorted(
            c.value if hasattr(c, "value") else str(c) for c in raw_caps
        )
        return self.register_presence(
            harness=harness,
            project_realpath=cwd,
            tmux_server_pid=server_pid,
            tmux_window=window_id,
            tmux_pane=pane_id,
            pid=pane_pid,
            endpoint_kind=_HARNESS_ENDPOINT_KIND.get(harness, "none"),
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
        for opt_key in ("extra_args", "env", "sandbox", "socket_path"):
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
        raw_extra = params.get("extra_args")
        extra_args = tuple(str(arg) for arg in raw_extra) if raw_extra else ()
        allow_agy_auto = bool(params.get("allow_agy_auto", False))
        self.validate_spawn_request(
            harness,
            [harness, *extra_args],
            allow_agy_auto=allow_agy_auto,
        )
        adapter = self._require_adapter(harness)
        caller = self._ensure_supervisor_presence(
            caller_presence_id=caller_presence_id, params=params, default_cwd=cwd
        )
        instance = (
            self._ensure_supervisor_instance(str(caller["presence_id"]))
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
        result_dict = _adapter_result_to_dict(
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
                target_window=target_window,
                adapter=adapter,
            )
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
        target_window: str,
        adapter: Any = None,
    ) -> None:
        raw_payload = result_dict.get("payload")
        payload = raw_payload if isinstance(raw_payload, Mapping) else {}
        pane_id = payload.get("pane_id") or result_dict.get("pane_id")
        socket_path = payload.get("socket_path") or spawn_kwargs.get("socket_path")
        raw_thread_id = payload.get("thread_id")
        vendor_session_id = str(raw_thread_id) if raw_thread_id else None
        if pane_id:
            worker = self._register_spawned_worker(
                harness=harness,
                cwd=cwd,
                pane_id=str(pane_id),
                socket_path=socket_path,
                caller=caller,
                target_window=target_window,
                adapter=adapter,
                vendor_session_id=vendor_session_id,
            )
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

    def _resolve_active_edge_for_supervisee(self, presence_id: str) -> str | None:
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
        inst = self._require_active_instance(instance_id)
        worker = self.store.get_presence(supervisee_id)
        if worker is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"supervisee not found: {supervisee_id}"
            )
        _validate_approval_mandate_fields(
            supervisor_harness=str(inst["supervisor_harness"]),
            supervisee_harness=str(worker["harness"]),
            task_statement=str(mandate_spec["task_statement"]),
            cwd_root=str(mandate_spec["cwd_root"]),
            expires_at=mandate_spec["expires_at"],
        )

    def _handle_bind_edge(
        self,
        params: dict[str, Any],
        *,
        caller_presence_id: str | None = None,
    ) -> dict[str, Any]:
        supervisee_id = params.get("supervisee_presence_id")
        if not supervisee_id:
            pane = params.get("supervisee_pane")
            if not pane:
                raise ProtocolError(
                    ErrorCode.INVALID_REQUEST,
                    "supervisee_presence_id or supervisee_pane is required",
                )
            found = self.store.find_active_presence(tmux_pane=str(pane))
            if found is None:
                raise ProtocolError(
                    ErrorCode.NOT_FOUND,
                    f"no active presence found for pane: {pane}",
                )
            supervisee_id = str(found["presence_id"])
        instance_id = params.get("instance_id")
        if not instance_id:
            caller = self._ensure_supervisor_presence(
                caller_presence_id=caller_presence_id, params=params, default_cwd="."
            )
            if caller is None:
                raise ProtocolError(
                    ErrorCode.INVALID_REQUEST,
                    "instance_id is required when supervisor presence is unknown",
                )
            inst = self._ensure_supervisor_instance(str(caller["presence_id"]))
            instance_id = str(inst["instance_id"])
        mandate_spec = _extract_approval_mandate_spec(params)
        if mandate_spec is not None:
            self._prevalidate_bind_approval_mandate(
                str(instance_id), str(supervisee_id), mandate_spec
            )
        edge = self.bind_edge(
            str(instance_id),
            str(supervisee_id),
            mandate=str(params["mandate"]),
            allowed_scope=params.get("allowed_scope"),
        )
        if mandate_spec is not None:
            try:
                mandate_row = self.grant_approval_mandate(
                    str(edge["edge_id"]),
                    task_statement=mandate_spec["task_statement"],
                    cwd_root=mandate_spec["cwd_root"],
                    expires_at=mandate_spec["expires_at"],
                    granted_by=mandate_spec["granted_by"],
                )
            except Exception:
                self.store.retire_edge(
                    str(edge["edge_id"]), _now_iso(), "bind_mandate_failed"
                )
                raise
            edge["approval_mandate"] = mandate_row
        return edge

    def _handle_new_session(self, params: dict[str, Any]) -> dict[str, Any]:
        _edge, presence, adapter = self._require_edge_and_supervisee(params["edge_id"])
        result = adapter.new(
            presence,
            cwd=str(params["cwd"]),
            model=params.get("model"),
            effort=params.get("effort"),
        )
        res_dict = _adapter_result_to_dict(result)
        payload = res_dict.get("payload")
        if res_dict.get("ok") and isinstance(payload, Mapping):
            new_tid = payload.get("thread_id") or payload.get("vendor_session_id")
            if isinstance(new_tid, str) and new_tid:
                self.store.update_presence_vendor_session_id(
                    str(presence["presence_id"]), new_tid
                )
        return res_dict

    def _handle_steer_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        _edge, presence, adapter = self._require_edge_and_supervisee(params["edge_id"])
        result = adapter.steer(presence, message=str(params["message"]))
        return _adapter_result_to_dict(result)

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
                TmuxController().kill_pane(pane_id)
            except (TmuxError, OSError) as exc:
                return [f"kill_pane {pane_id} failed: {exc}"]
        return []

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
            self._bound_review_start(edge_id) if edge["mandate"] == "review" else None
        )
        if start is not None:
            self._finish_bound_review(
                start,
                self._failed_bound_review(
                    "crash" if reason == "pane_gone" else "refused", reason
                ),
            )
            return {
                "ok": True,
                "edge_id": edge_id,
                "retired": True,
                "pane_id": start["payload_json"]["review"]["pane_id"],
            }
        self.store.retire_edge(edge_id, _now_iso(), reason)
        with self._event_cond:
            self._event_cond.notify_all()
        presence = self.store.get_presence(str(edge["supervisee_presence_id"]))
        pane_id = (
            str(presence["tmux_pane"])
            if presence is not None and presence.get("tmux_pane")
            else None
        )
        remaining = self.store.list_active_edges_for_supervisee(
            str(edge["supervisee_presence_id"])
        )
        if remaining:
            return {
                "ok": True,
                "edge_id": edge_id,
                "retired": True,
                "pane_id": pane_id,
                "runtime_retained": True,
            }
        cleanup_errors = self._retire_supervisee_runtime(presence, kill_pane=kill_pane)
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
        return _adapter_result_to_dict(result)

    def _handle_compact_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        _edge, presence, adapter = self._require_edge_and_supervisee(params["edge_id"])
        compact_fn = getattr(adapter, "compact", None)
        if not callable(compact_fn):
            raise ProtocolError(
                ErrorCode.UNSUPPORTED_CAPABILITY,
                f"compact not supported for harness: {presence['harness']}",
            )
        return _adapter_result_to_dict(compact_fn(presence))

    def _await_held_permission(
        self,
        entry: Any,
        *,
        presence: Mapping[str, Any],
        request_id: str,
        hold_timeout: float,
    ) -> None:
        deadline = time.monotonic() + max(0.05, float(hold_timeout))
        checker = self.claude_state_checker
        coordinator = self.permission_coordinator
        if checker is None or coordinator is None:
            entry.resolved.wait(timeout=max(0.0, deadline - time.monotonic()))
            return
        saw_blocked = False
        while not entry.resolved.is_set() and time.monotonic() < deadline:
            state_val = checker(presence)
            if state_val == "blocked":
                saw_blocked = True
            elif saw_blocked and state_val in {"idle", "running"}:
                coordinator.retire_on_native_answer(state_val, request_id=request_id)
                return
            entry.resolved.wait(
                timeout=min(0.05, max(0.0, deadline - time.monotonic()))
            )

    def hold_permission_request(
        self,
        *,
        producer_key: str,
        tool_name: str,
        presence_id: str | None = None,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
        edge_id: str | None = None,
        tool_input: dict[str, Any] | None = None,
        payload_json: dict[str, Any] | None = None,
        hold_timeout: float = 280.0,
    ) -> dict[str, Any]:
        """Hold a bound Claude PermissionRequest until approve or native retirement."""
        resolved_presence = self._resolve_presence_id(
            presence_id, vendor_session_id=vendor_session_id, tmux_pane=tmux_pane
        )
        if resolved_presence is None or self.permission_coordinator is None:
            return {"held": False, "decision": None}
        resolved_edge = edge_id or self._resolve_active_edge_for_supervisee(
            resolved_presence
        )
        if resolved_edge is None:
            return {"held": False, "decision": None}
        request_id = str(uuid.uuid7())
        target_path = _extract_target_path(tool_input)
        entry = self.permission_coordinator.register_pending(
            request_id,
            presence_id=resolved_presence,
            edge_id=resolved_edge,
            tool_name=tool_name,
            target_path=target_path,
        )
        ev_payload = {
            **dict(payload_json or {}),
            "request_id": request_id,
            "tool_name": tool_name,
            "tool_input": tool_input or {},
            "target_path": target_path,
        }
        self.record_event(
            producer_key=producer_key,
            presence_id=resolved_presence,
            edge_id=resolved_edge,
            kind="permission_request",
            payload_json=ev_payload,
        )
        presence = self.store.get_presence(resolved_presence) or {}
        self._await_held_permission(
            entry,
            presence=presence,
            request_id=request_id,
            hold_timeout=hold_timeout,
        )
        return {
            "held": True,
            "request_id": request_id,
            "edge_id": resolved_edge,
            "decision": entry.decision if entry.state == "decided" else None,
            "reason": entry.reason,
            "state": entry.state,
        }

    def _handle_retire_held_permission(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.permission_coordinator is None:
            return {"retired": []}
        retired = self.permission_coordinator.retire_on_native_answer(
            params.get("claude_state", "running"),
            presence_id=params.get("presence_id"),
            request_id=params.get("request_id"),
        )
        return {"retired": retired}

    def _watch_agy_ask_dialog(
        self,
        *,
        agy_adapter: Any,
        call: Any,
        edge_id: str,
        presence_id: str,
        poll_timeout: float,
    ) -> None:
        deadline = time.monotonic() + poll_timeout
        while time.monotonic() < deadline:
            if call.cleared.is_set() or call.state != "open":
                return
            if agy_adapter.is_dialog_open(call.pane_id):
                self.record_event(
                    producer_key=f"agy:pre_tool_use:{call.tool_call_id}",
                    presence_id=presence_id,
                    edge_id=edge_id,
                    kind="permission_request",
                    payload_json=call.to_summary(),
                )
                return
            call.cleared.wait(timeout=0.1)

    def _has_covering_approval_mandate(
        self, edge_id: str, target_path: str | None
    ) -> bool:
        now = datetime.now(UTC)
        mandates = self.store.list_active_approval_mandates_for_edge(edge_id)
        return any(_mandate_covers_path(m, target_path, now) for m in mandates)

    def report_agy_pre_tool_use(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        effective_decision: str,
        tool_args: dict[str, Any] | None = None,
        rewritten_args: dict[str, Any] | None = None,
        conversation_id: str | None = None,
        tmux_pane: str | None = None,
        presence_id: str | None = None,
        wait_for_dialog: bool = True,
        poll_timeout: float = 3.0,
    ) -> dict[str, Any]:
        """Track a bound agy supervisee PreToolUse call and trigger server bridge."""
        resolved_presence = self._resolve_presence_id(
            presence_id, vendor_session_id=conversation_id, tmux_pane=tmux_pane
        )
        agy_adapter = self.adapters.get("agy")
        coordinator = getattr(agy_adapter, "approval_coordinator", None)
        if resolved_presence is None or agy_adapter is None or coordinator is None:
            return {"bound": False, "action": "noop"}
        edge_id = self._resolve_active_edge_for_supervisee(resolved_presence)
        if edge_id is None:
            return {"bound": False, "action": "noop"}
        if effective_decision == "deny":
            return {"bound": True, "action": "denied_by_approver"}
        presence = self.store.get_presence(resolved_presence) or {}
        pane_id = str(tmux_pane or presence.get("tmux_pane") or "")
        args_map = dict(tool_args or {})
        target_path = _extract_target_path(rewritten_args or args_map)
        call = coordinator.open_call(
            tool_call_id=tool_call_id,
            presence_id=resolved_presence,
            edge_id=edge_id,
            pane_id=pane_id,
            tool_name=tool_name,
            tool_args=args_map,
            effective_decision=effective_decision,
            rewritten_args=rewritten_args,
            target_path=target_path,
        )
        if effective_decision == "allow":
            threading.Thread(
                target=agy_adapter.auto_settle_allowed_call,
                args=(call,),
                kwargs={"poll_timeout": poll_timeout},
                daemon=True,
            ).start()
            return {"bound": True, "action": "server_auto_settle", "edge_id": edge_id}
        if self._has_covering_approval_mandate(edge_id, target_path):
            if wait_for_dialog:
                threading.Thread(
                    target=self._watch_agy_ask_dialog,
                    kwargs={
                        "agy_adapter": agy_adapter,
                        "call": call,
                        "edge_id": edge_id,
                        "presence_id": resolved_presence,
                        "poll_timeout": poll_timeout,
                    },
                    daemon=True,
                ).start()
            else:
                self.record_event(
                    producer_key=f"agy:pre_tool_use:{call.tool_call_id}",
                    presence_id=resolved_presence,
                    edge_id=edge_id,
                    kind="permission_request",
                    payload_json=call.to_summary(),
                )
            return {"bound": True, "action": "supervisor_wake", "edge_id": edge_id}
        coordinator.mark_escalated(tool_call_id)
        return {"bound": True, "action": "escalate_human", "edge_id": edge_id}

    def report_agy_post_tool_use(
        self,
        *,
        tool_call_id: str | None = None,
        conversation_id: str | None = None,
        tmux_pane: str | None = None,
        presence_id: str | None = None,
    ) -> dict[str, Any]:
        """Clear an open agy PreToolUse tool_call_id on PostToolUse."""
        agy_adapter = self.adapters.get("agy")
        coordinator = getattr(agy_adapter, "approval_coordinator", None)
        if coordinator is None:
            return {"cleared": []}
        resolved = self._resolve_presence_id(
            presence_id, vendor_session_id=conversation_id, tmux_pane=tmux_pane
        )
        cleared = coordinator.clear_call(tool_call_id, presence_id=resolved)
        return {"cleared": cleared}

    def _handle_list_pending_agy_approvals(
        self, params: dict[str, Any]
    ) -> dict[str, Any]:
        agy_adapter = self.adapters.get("agy")
        coordinator = getattr(agy_adapter, "approval_coordinator", None)
        if coordinator is None:
            return {"pending": []}
        return {
            "pending": coordinator.list_open(
                edge_id=params.get("edge_id"),
                presence_id=params.get("presence_id"),
                escalated_only=bool(params.get("escalated_only", False)),
            )
        }

    def _handle_human_answer_agy_approval(
        self, params: dict[str, Any]
    ) -> dict[str, Any]:
        agy_adapter = self._require_adapter("agy")
        coordinator = getattr(agy_adapter, "approval_coordinator", None)
        tool_call_id = str(params["tool_call_id"])
        call = coordinator.get(tool_call_id) if coordinator is not None else None
        if call is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"no open agy approval: {tool_call_id}"
            )
        if (
            not call.escalated_to_human
            or params.get("presence_id", call.presence_id) != call.presence_id
            or params.get("edge_id", call.edge_id) != call.edge_id
        ):
            raise ProtocolError(ErrorCode.REFUSED, "agy escalation no longer matches")
        presence = self.store.get_presence(call.presence_id) or {
            "presence_id": call.presence_id,
            "tmux_pane": call.pane_id,
        }
        res = agy_adapter.approve(
            presence,
            request_id=tool_call_id,
            decision=str(params["decision"]),
            vendor_request_id=tool_call_id,
            human_override=True,
            expected_call=call,
        )
        return _adapter_result_to_dict(res)

    def _store_review_result(self, record: dict[str, Any]) -> None:
        with self._review_results_lock:
            for key in ("pass_id", "dispatch_id", "edge_id"):
                val = record.get(key)
                if isinstance(val, str) and val:
                    self._review_results[val] = dict(record)

    def _bound_review_start(self, edge_id: str) -> dict[str, Any] | None:
        return self.store.get_event_by_producer_key(f"bound-review:start:{edge_id}")

    def _matching_bound_review_event(
        self, edge_id: str, after_event_id: str | None = None
    ) -> dict[str, Any] | None:
        edge = self.store.get_edge(edge_id)
        if edge is None or edge.get("retired_at") is None:
            return None
        terminal = self.store.get_event_by_producer_key(f"bound-review:end:{edge_id}")
        return (
            terminal
            if terminal and str(terminal["event_id"]) > (after_event_id or "")
            else None
        )

    def _read_bound_review(self, edge_id: str) -> dict[str, Any] | None:
        start = self._bound_review_start(edge_id)
        if start is None:
            return None
        end = self._matching_bound_review_event(edge_id)
        if end is not None:
            return dict(end["payload_json"])
        return dict(start["payload_json"]["review"])

    def get_review_result(
        self,
        *,
        dispatch_id: str | None = None,
        edge_id: str | None = None,
        pass_id: str | None = None,
    ) -> dict[str, Any]:
        """Read durable review-pass result by dispatch_id, edge_id, or pass_id."""
        lookup = dispatch_id or pass_id
        dispatch = self.store.get_dispatch(lookup) if lookup else None
        resolved_edge = edge_id or (
            dispatch["edge_id"] if dispatch is not None else None
        )
        if resolved_edge:
            durable = self._read_bound_review(str(resolved_edge))
            if durable is not None and (
                lookup is None or lookup == durable["dispatch_id"]
            ):
                return durable
        with self._review_results_lock:
            for lookup in (dispatch_id, edge_id, pass_id):
                if lookup and lookup in self._review_results:
                    return dict(self._review_results[lookup])
        raise ProtocolError(
            ErrorCode.NOT_FOUND,
            "review-pass result not found for given dispatch_id/edge_id/pass_id",
        )

    @staticmethod
    def _failed_bound_review(failure: str, message: str) -> dict[str, Any]:
        return {
            "ok": False,
            "status": "failed",
            "failure": failure,
            "review_output": {"error": message},
            "provenance": {
                "ok": False,
                "status": "unverified",
                "verified": [],
                "unverified": [],
            },
        }

    def _cleanup_bound_review(self, start: Mapping[str, Any]) -> None:
        worker_id = str(start["presence_id"])
        worker = self.store.get_presence(worker_id)
        if worker is None:
            return
        tmux = TmuxController()
        try:
            member = tmux.query_pane(str(worker["tmux_pane"]))
        except TmuxError, OSError:
            member = None
        if member is not None and (
            member.server_pid,
            member.window_id,
            member.pane_pid,
        ) == (worker["tmux_server_pid"], worker["tmux_window"], worker["pid"]):
            try:
                tmux.kill_pane(member.pane_id)
            except TmuxError:
                # A pane may finish between the identity check and kill.
                if self._pane_alive(tmux, member.pane_id):
                    raise
        payload = start["payload_json"]
        parent = Path(worker["project_realpath"]).parent
        for raw, prefix in (
            (payload["review"]["staging_dir"], "denubis-review-"),
            (payload["output_dir"], "denubis-review-output-"),
        ):
            path = Path(raw)
            if path.parent == parent and path.name.startswith(prefix):
                shutil.rmtree(path, ignore_errors=True)
        now = _now_iso()
        self.store.end_review_presence(worker_id, now)
        self.store.retire_edge(str(start["edge_id"]), now, "review_pass_finished")
        with self._event_cond:
            self._event_cond.notify_all()

    def _finish_bound_review(
        self, start: Mapping[str, Any], outcome: Mapping[str, Any], *, wake: bool = True
    ) -> None:
        with self._bound_review_lock:
            stored = dict(start["payload_json"]["review"])
            stored.update(outcome)
            edge_id = str(start["edge_id"])
            dispatch_id = str(stored["dispatch_id"])
            review_output = stored["review_output"]
            returned = None
            if isinstance(review_output.get("findings"), list):
                refs = sorted(
                    {item["path"] for item in stored["provenance"]["verified"]}
                )
                staged_root = str(stored["staging_dir"])
                digest = compute_artifact_manifest_sha256(refs, staged_root)
                returned = {
                    "return_id": dispatch_id,
                    "dispatch_id": dispatch_id,
                    "review_round": 1,
                    "summary": review_output.get("summary") or review_output["text"],
                    "artifact_refs": refs,
                    "artifact_manifest_sha256": digest
                    or hashlib.sha256(b"").hexdigest(),
                    "review_disposition": "accepted" if stored["ok"] else "halted",
                    "created_at": _now_iso(),
                }
                stored["return_id"] = dispatch_id
            event_id = str(uuid.uuid7())
            event = {
                "event_id": event_id,
                "producer_key": f"bound-review:end:{edge_id}",
                "presence_id": start["presence_id"],
                "edge_id": edge_id,
                "kind": "completion" if stored["ok"] else "error",
                "payload_json": stored,
                "observed_at": _now_iso(),
                "received_at": _now_iso(),
                "delivered_to_supervisor_at": None,
            }
            created = self.store.finish_review_event(event, returned)
            self._cleanup_bound_review(start)
        if created and wake:
            event["wake_pointer"] = format_wake_pointer(
                event_id=event_id, edge_id=edge_id, kind=event["kind"]
            )
            self._push_wake_for_event(event)

    def _expire_bound_reviews(
        self, supervisor_presence_id: str | None = None
    ) -> list[str]:
        retired = []
        with self._bound_review_lock:
            for edge in self.store.list_active_edges():
                if (
                    supervisor_presence_id
                    and edge["supervisor_presence_id"] != supervisor_presence_id
                ):
                    continue
                start = self._bound_review_start(str(edge["edge_id"]))
                if start is not None:
                    self._finish_bound_review(
                        start,
                        self._failed_bound_review(
                            "restart",
                            "supervisor restarted"
                            if supervisor_presence_id
                            else "daemon restarted",
                        ),
                        wake=False,
                    )
                    retired.append(str(edge["edge_id"]))
        return retired

    def _run_bound_review(
        self, start: Mapping[str, Any], reviewer: BoundReviewer, *, timeout: float
    ) -> None:
        initial = start["payload_json"]["review"]
        staging = Path(initial["staging_dir"])
        try:
            reviewer.release()
            raw = reviewer.wait(TmuxController(), timeout=timeout)
            ok, output, provenance = _evaluate_review_output(
                raw, staging, locator_map=initial["locator_map"]
            )
            outcome = _serialize_review_pass_result(
                ReviewPassResult(
                    ok=ok,
                    mandate="review",
                    supervisor_harness=initial["supervisor_harness"],
                    reviewer_harness=initial["reviewer_harness"],
                    pane_id=reviewer.pane_id,
                    staging_dir=staging,
                    edge_id=initial["edge_id"],
                    review_output=output,
                    provenance=provenance,
                    locator_map=initial["locator_map"],
                )
            )
            outcome["status"] = "completed" if ok else "failed"
            if not ok:
                outcome["failure"] = output.get("failure", "unverified_findings")
        except ReviewPassError as exc:
            outcome = self._failed_bound_review("missing_return", str(exc))
        except Exception as exc:
            outcome = self._failed_bound_review("crash", str(exc))
        self._finish_bound_review(start, outcome)

    def _start_bound_review(
        self,
        caller: Mapping[str, Any],
        *,
        reviewer_harness: str,
        source_root: str,
        prompt: str,
        model: str | None,
        effort: str | None,
        include: tuple[str, ...],
        include_confirmed: bool,
        timeout: float,
    ) -> dict[str, Any]:
        supervisor_harness = str(caller["harness"])
        if supervisor_harness == reviewer_harness:
            raise ReviewPassError(
                f"same-harness review-pass is refused ({reviewer_harness})"
            )
        if not prompt.strip():
            raise ReviewPassError("review-pass requires a non-empty prompt")
        tmux = TmuxController()
        try:
            owner = tmux.query_pane(str(caller["tmux_pane"]))
        except (TmuxError, OSError) as exc:
            raise ReviewPassError("registered supervisor pane is unavailable") from exc
        if caller.get("ended_at") is not None or (
            owner.server_pid,
            owner.window_id,
            owner.pane_id,
        ) != (
            caller["tmux_server_pid"],
            caller["tmux_window"],
            caller["tmux_pane"],
        ):
            raise ReviewPassError("registered supervisor pane identity changed")
        staging, locators = stage_review_tree_with_map(
            source_root,
            include=include,
            include_confirmed=include_confirmed,
        )
        staging = staging.resolve()
        review_prompt = (
            prompt + "\n\nReturn only one JSON object with keys summary and findings. "
            "Each finding has a relative path, a 1-based integer line, and a verbatim "
            "quote from that exact line. Use an empty findings list if there are no "
            "findings. If you must refuse the review, also set status to refused "
            "and explain the refusal in summary. Do not change any files."
        )
        if locators:
            review_prompt += "\nStaged external files: " + ", ".join(locators)
        reviewer = None
        worker = None
        edge = None
        try:
            reviewer = spawn_bound_reviewer(
                tmux,
                str(caller["tmux_window"]),
                reviewer_harness,
                staging,
                review_prompt,
                model=model,
                effort=effort,
            )
            member = tmux.query_pane(reviewer.pane_id)
            instance = self._ensure_supervisor_instance(str(caller["presence_id"]))
            worker = self.register_presence(
                harness=reviewer_harness,
                project_realpath=str(staging),
                tmux_server_pid=member.server_pid,
                tmux_window=member.window_id,
                tmux_pane=member.pane_id,
                pid=member.pane_pid,
            )
            edge = self.bind_edge(
                str(instance["instance_id"]),
                str(worker["presence_id"]),
                mandate="review",
                allowed_scope=str(staging),
            )
            edge_id = str(edge["edge_id"])
            dispatch = self.create_dispatch(
                edge_id,
                mandate="review",
                subject="Bound review pass",
                prompt_text=review_prompt,
                deliver=False,
            )
            dispatch_id = str(dispatch["dispatch_id"])
            self.settle_dispatch(dispatch_id, "confirmed")
            initial = {
                "ok": True,
                "status": "running",
                "pass_id": dispatch_id,
                "edge_id": edge_id,
                "dispatch_id": dispatch_id,
                "mandate": "review",
                "pane_id": reviewer.pane_id,
                "supervisor_harness": supervisor_harness,
                "reviewer_harness": reviewer_harness,
                "staging_dir": str(staging),
                "locator_map": locators,
            }
            now = _now_iso()
            start, _ = self.store.create_event_or_get(
                {
                    "event_id": str(uuid.uuid7()),
                    "producer_key": f"bound-review:start:{edge_id}",
                    "presence_id": worker["presence_id"],
                    "edge_id": edge_id,
                    "kind": "session_start",
                    "observed_at": now,
                    "received_at": now,
                    "delivered_to_supervisor_at": now,
                    "payload_json": {
                        "review": initial,
                        "output_dir": str(reviewer.output_dir.resolve()),
                    },
                }
            )
        except BaseException:
            if reviewer is not None:
                with contextlib.suppress(TmuxError, OSError):
                    tmux.kill_pane(reviewer.pane_id)
                shutil.rmtree(reviewer.output_dir, ignore_errors=True)
            shutil.rmtree(staging, ignore_errors=True)
            if worker is not None:
                self.store.end_review_presence(str(worker["presence_id"]), _now_iso())
            if edge is not None:
                self.store.retire_edge(
                    str(edge["edge_id"]), _now_iso(), "review_start_failed"
                )
            raise
        return self._launch_bound_review(start, reviewer, timeout=timeout)

    def _launch_bound_review(
        self, start: dict[str, Any], reviewer: BoundReviewer, *, timeout: float
    ) -> dict[str, Any]:
        try:
            threading.Thread(
                target=self._run_bound_review,
                args=(start, reviewer),
                kwargs={"timeout": timeout},
                daemon=True,
            ).start()
        except BaseException as exc:
            self._finish_bound_review(
                start,
                self._failed_bound_review("crash", f"review could not start: {exc}"),
                wake=False,
            )
            if isinstance(exc, Exception):
                return self.get_review_result(edge_id=str(start["edge_id"]))
            raise
        return dict(start["payload_json"]["review"])

    def _run_async_review_worker(
        self,
        *,
        pass_id: str,
        edge_id: str,
        dispatch_id: str,
        supervisor_harness: str,
        reviewer_harness: str,
        staging_dir: Path,
        locator_map: dict[str, str],
        prompt: str,
        model: str | None,
        effort: str | None,
        supervisor_presence_id: str | None,
        timeout: float,
    ) -> None:
        try:
            output = _default_execute_review(
                reviewer_harness,
                staging_dir,
                prompt,
                model=model,
                effort=effort,
                timeout=timeout,
            )
            ok, review_output, provenance = _evaluate_review_output(
                output, staging_dir, locator_map=locator_map
            )
            serialized = _serialize_review_pass_result(
                ReviewPassResult(
                    ok=ok,
                    mandate="review",
                    supervisor_harness=supervisor_harness,
                    reviewer_harness=reviewer_harness,
                    pane_id=None,
                    staging_dir=staging_dir,
                    edge_id=edge_id,
                    review_output=review_output,
                    provenance=provenance,
                    locator_map=locator_map,
                )
            )
            serialized.update(
                {
                    "pass_id": pass_id,
                    "dispatch_id": dispatch_id,
                    "edge_id": edge_id,
                    "status": "completed" if ok else "failed",
                }
            )
        except Exception as exc:
            serialized = {
                "ok": False,
                "status": "failed",
                "pass_id": pass_id,
                "dispatch_id": dispatch_id,
                "edge_id": edge_id,
                "mandate": "review",
                "supervisor_harness": supervisor_harness,
                "reviewer_harness": reviewer_harness,
                "review_output": {"error": str(exc)},
                "provenance": {
                    "ok": False,
                    "status": "unverified",
                    "verified": [],
                    "unverified": [],
                },
                "locator_map": dict(locator_map),
            }
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)
        self._store_review_result(serialized)
        if supervisor_presence_id is not None:
            sup_presence = self.store.get_presence(supervisor_presence_id)
            if self._has_push_wake_endpoint(sup_presence) and sup_presence is not None:
                pointer = format_wake_pointer(
                    event_id=pass_id,
                    edge_id=edge_id,
                    kind="completion",
                )
                with contextlib.suppress(Exception):
                    self.adapters[str(sup_presence["harness"])].wake(
                        sup_presence, pointer=pointer
                    )

    def _start_async_review_pass(
        self,
        *,
        supervisor_harness: str,
        reviewer_harness: str,
        source_root: str,
        prompt: str,
        model: str | None,
        effort: str | None,
        include: tuple[str, ...],
        include_confirmed: bool,
        supervisor_presence_id: str | None,
        timeout: float,
    ) -> dict[str, Any]:
        if supervisor_harness == reviewer_harness:
            raise ReviewPassError(
                f"same-harness review-pass is refused "
                f"({supervisor_harness} -> {reviewer_harness})"
            )
        if not prompt.strip():
            raise ReviewPassError("review-pass requires a non-empty prompt")
        staging_dir, locator_map = stage_review_tree_with_map(
            source_root, include=include, include_confirmed=include_confirmed
        )
        pass_id = str(uuid.uuid7())
        edge_id = str(uuid.uuid7())
        dispatch_id = str(uuid.uuid7())
        initial: dict[str, Any] = {
            "ok": True,
            "status": "running",
            "pass_id": pass_id,
            "edge_id": edge_id,
            "dispatch_id": dispatch_id,
            "mandate": "review",
            "supervisor_harness": supervisor_harness,
            "reviewer_harness": reviewer_harness,
            "locator_map": dict(locator_map),
        }
        self._store_review_result(initial)
        threading.Thread(
            target=self._run_async_review_worker,
            kwargs={
                "pass_id": pass_id,
                "edge_id": edge_id,
                "dispatch_id": dispatch_id,
                "supervisor_harness": supervisor_harness,
                "reviewer_harness": reviewer_harness,
                "staging_dir": staging_dir,
                "locator_map": locator_map,
                "prompt": prompt,
                "model": model,
                "effort": effort,
                "supervisor_presence_id": supervisor_presence_id,
                "timeout": timeout,
            },
            daemon=True,
        ).start()
        return initial

    def _handle_review_pass(
        self,
        params: dict[str, Any],
        *,
        caller_presence_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            timeout = parse_review_timeout(
                params.get("timeout", DEFAULT_REVIEW_TIMEOUT)
            )
        except ValueError as exc:
            raise ProtocolError(ErrorCode.INVALID_REQUEST, str(exc)) from exc
        reviewer_harness = str(
            params.get("target_harness") or params["reviewer_harness"]
        )
        self._require_adapter(reviewer_harness)
        caller = self._caller_presence(caller_presence_id)
        resolved_supervisor = params.get("supervisor_harness") or (
            caller["harness"] if caller is not None else None
        )
        if not resolved_supervisor or str(resolved_supervisor) == "unknown":
            raise ProtocolError(
                ErrorCode.REFUSED,
                "supervisor_harness could not be resolved; register presence "
                "or provide supervisor_harness",
            )
        supervisor_harness = str(resolved_supervisor)
        source_root = str(
            params.get("cwd")
            or (caller["project_realpath"] if caller is not None else ".")
        )
        target_window = str(
            params.get("target_window")
            or (caller["tmux_window"] if caller is not None else "")
        )
        wait_sync = bool(params.get("wait", False))
        try:
            if self.review_pass_runner is None and not wait_sync:
                if caller is not None:
                    with self._bound_review_lock:
                        return self._start_bound_review(
                            caller,
                            reviewer_harness=reviewer_harness,
                            source_root=source_root,
                            prompt=str(params.get("prompt", "")),
                            model=params.get("target_model") or params.get("model"),
                            effort=params.get("effort"),
                            include=tuple(params.get("paths") or ()),
                            include_confirmed=bool(
                                params.get("include_confirmed", False)
                            ),
                            timeout=timeout,
                        )
                return self._start_async_review_pass(
                    supervisor_harness=supervisor_harness,
                    reviewer_harness=reviewer_harness,
                    source_root=source_root,
                    prompt=str(params.get("prompt", "")),
                    model=params.get("target_model") or params.get("model"),
                    effort=params.get("effort"),
                    include=tuple(params.get("paths") or ()),
                    include_confirmed=bool(params.get("include_confirmed", False)),
                    supervisor_presence_id=(
                        str(caller["presence_id"]) if caller is not None else None
                    ),
                    timeout=timeout,
                )
            runner = self.review_pass_runner or run_review_pass
            result = runner(
                supervisor_harness=supervisor_harness,
                reviewer_harness=reviewer_harness,
                source_root=source_root,
                target_window=target_window,
                prompt=str(params.get("prompt", "")),
                model=params.get("target_model") or params.get("model"),
                effort=params.get("effort"),
                include=tuple(params.get("paths") or ()),
                include_confirmed=bool(params.get("include_confirmed", False)),
                timeout=timeout,
            )
        except ReviewPassError as exc:
            raise ProtocolError(ErrorCode.REFUSED, str(exc)) from exc
        serialized = _serialize_review_pass_result(result)
        serialized.setdefault("pass_id", str(uuid.uuid7()))
        serialized.setdefault("dispatch_id", str(uuid.uuid7()))
        serialized.setdefault(
            "status", "completed" if serialized.get("ok") else "failed"
        )
        self._store_review_result(serialized)
        return serialized

    def reconcile_live_panes(
        self, *, tmux: TmuxController | None = None
    ) -> dict[str, Any]:
        """Detect vanished supervisor/worker panes and retire only affected edges."""
        ctrl = tmux or TmuxController()
        retired_edges: list[str] = []
        for edge in self.store.list_active_edges():
            edge_id = str(edge["edge_id"])
            sup = self.store.get_presence(str(edge["supervisor_presence_id"]))
            wrk = self.store.get_presence(str(edge["supervisee_presence_id"]))
            sup_gone = sup is not None and not self._pane_alive(
                ctrl, sup.get("tmux_pane")
            )
            wrk_gone = wrk is not None and not self._pane_alive(
                ctrl, wrk.get("tmux_pane")
            )
            if not (sup_gone or wrk_gone):
                continue
            self.retire_edge(edge_id, kill_pane=False, reason="pane_gone")
            retired_edges.append(edge_id)
            if (
                wrk_gone
                and wrk is not None
                and not sup_gone
                and self._bound_review_start(edge_id) is None
            ):
                with contextlib.suppress(Exception):
                    self.record_event(
                        producer_key=f"pane_gone:{edge_id}",
                        presence_id=str(wrk["presence_id"]),
                        edge_id=edge_id,
                        kind="crash",
                        payload_json={"reason": "pane_gone"},
                    )
        return {"retired_edges": retired_edges}

    @staticmethod
    def _pane_alive(ctrl: TmuxController, pane_id: Any) -> bool:
        if not isinstance(pane_id, str) or not pane_id:
            return True
        try:
            ctrl.query_pane(pane_id)
        except TmuxError, OSError:
            return False
        return True

    def _dispatch_rpc(
        self,
        method: str,
        params: dict[str, Any],
        *,
        caller_presence_id: str | None = None,
    ) -> dict[str, Any]:
        handlers: dict[str, Any] = {
            "ping": lambda _p: {"daemon_epoch": self.daemon_epoch, "status": "ok"},
            "status": lambda _p: {
                "daemon_epoch": self.daemon_epoch,
                "presences": self.store.list_active_presences(),
                "supervisor_instances": self.store.list_active_supervisor_instances(),
                "active_edges": self.store.list_active_edges(),
                "stale_endpoints": dict(self._stale_endpoints),
                "wake_failures": list(self._wake_failures[-10:]),
            },
            "register_presence": lambda p: self.register_presence(**p),
            "start_supervisor": lambda p: self.start_supervisor_instance(**p),
            "restart_supervisor": lambda p: self.restart_supervisor(**p),
            "restart_daemon": lambda _p: {"daemon_epoch": self.restart_daemon()},
            "bind_edge": lambda p: self._handle_bind_edge(
                p, caller_presence_id=caller_presence_id
            ),
            "grant_approval_mandate": lambda p: self.grant_approval_mandate(**p),
            "record_approval": lambda p: self.record_approval_decision(**p),
            "create_dispatch": lambda p: self.create_dispatch(**p),
            "settle_dispatch": lambda p: self.settle_dispatch(**p),
            "replay_dispatch": lambda p: self.replay_dispatch(**p),
            "record_return": lambda p: self.record_return(
                **p, caller_presence_id=caller_presence_id
            ),
            "review_return": lambda p: self.review_return(**p),
            "review_result": lambda p: self.get_review_result(**p),
            "reconcile_live_panes": lambda _p: self.reconcile_live_panes(),
            "record_event": lambda p: self.record_event(**p),
            "hold_permission_request": lambda p: self.hold_permission_request(**p),
            "retire_held_permission": self._handle_retire_held_permission,
            "report_agy_pre_tool_use": lambda p: self.report_agy_pre_tool_use(**p),
            "report_agy_post_tool_use": lambda p: self.report_agy_post_tool_use(**p),
            "list_pending_agy_approvals": self._handle_list_pending_agy_approvals,
            "human_answer_agy_approval": self._handle_human_answer_agy_approval,
            "wait_event": lambda p: self.wait_event(**p),
            "tail_edge": self._handle_tail_edge,
            "inspect_edge": self._handle_inspect_edge,
            "spawn_worker": lambda p: self._handle_spawn_worker(
                p, caller_presence_id=caller_presence_id
            ),
            "new_session": self._handle_new_session,
            "steer_edge": self._handle_steer_edge,
            "interrupt_edge": self._handle_interrupt_edge,
            "compact_edge": self._handle_compact_edge,
            "retire_edge": self._handle_retire_edge,
            "review_pass": lambda p: self._handle_review_pass(
                p, caller_presence_id=caller_presence_id
            ),
        }
        handler = handlers.get(method)
        if handler is None:
            raise ProtocolError(ErrorCode.INVALID_REQUEST, f"unknown method: {method}")
        return handler(params)

    def _live_supervisee(
        self, edge: Mapping[str, Any], *, include_agy_startup: bool = False
    ) -> tuple[Any, dict[str, Any]] | None:
        harness = str(edge["supervisee_harness"])
        adapter = self.adapters.get(harness)
        if adapter is None:
            return None
        presence = self.store.get_presence(str(edge["supervisee_presence_id"]))
        if presence is None:
            return None
        if str(presence.get("endpoint_addr") or "").strip() or (
            include_agy_startup and harness == "agy" and presence.get("tmux_pane")
        ):
            return adapter, presence
        return None

    def _query_live_supervisee(self, edge: Mapping[str, Any]) -> dict[str, Any]:
        live = self._live_supervisee(edge, include_agy_startup=True)
        if live is None:
            return {}
        adapter, presence = live
        extra: dict[str, Any] = {}
        errors: list[str] = []
        pending_fn = getattr(adapter, "pending_approvals", None)
        if callable(pending_fn):
            ok, payload, err = _safe_adapter_query(pending_fn, presence)
            if ok:
                extra["pending_approvals"] = list(payload.get("pending", []))
            elif err:
                errors.append(err)
        check_fn = getattr(adapter, "check_presence", None)
        if callable(check_fn):
            ok, payload, err = _safe_adapter_query(check_fn, presence)
            if ok:
                extra["live_status"] = payload
            elif payload.get("startup_blocker"):
                return {"live_status": payload, "live_error": err}
            elif err:
                errors.append(err)
        if errors:
            extra["live_error"] = "; ".join(errors)
        return extra

    def _handle_inspect_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        edge_id = params["edge_id"]
        edge = self.store.get_edge(edge_id)
        with self._review_results_lock:
            stored_review = self._review_results.get(edge_id)
        if stored_review is None and edge is not None and edge["mandate"] == "review":
            stored_review = self._read_bound_review(edge_id)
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
        if edge.get("retired_at") is None:
            result.update(self._query_live_supervisee(edge))
        return result

    def _handle_tail_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        edge_id = params["edge_id"]
        limit = int(params.get("limit", 20))
        edge = self._require_active_edge(edge_id)
        result: dict[str, Any] = {
            "events": self.store.list_events_for_edge(edge_id, limit=limit)
        }
        live = self._live_supervisee(edge)
        if live is not None:
            adapter, presence = live
            tail = getattr(adapter, "tail", None)
            if callable(tail):
                ok, payload, error = _safe_adapter_query(tail, presence, limit=limit)
                items = payload.get("items")
                if ok and isinstance(items, list):
                    result["items"] = items
                elif error:
                    result["live_error"] = error
        return result

    def _resolve_caller_tmux(
        self, params: Mapping[str, Any]
    ) -> tuple[int, str, str, int]:
        pane = params.get("caller_tmux_pane")
        pane_str = str(pane) if isinstance(pane, str) and pane else ""
        membership = _safe_query_tmux_pane(pane_str) if pane_str else None
        fallback_pid = max(os.getppid(), 1)
        raw_pid = params.get("caller_pid")
        pid = (
            int(raw_pid)
            if isinstance(raw_pid, int) and raw_pid > 0
            else (membership.pane_pid if membership else fallback_pid)
        )
        return (
            membership.server_pid if membership else fallback_pid,
            membership.window_id if membership else "@0",
            membership.pane_id if membership else (pane_str or "%0"),
            pid,
        )

    def _auto_upsert_caller_presence(
        self, params: Mapping[str, Any], caller_presence_id: str | None
    ) -> str | None:
        harness = params.get("caller_harness")
        pane = params.get("caller_tmux_pane")
        vendor_id = params.get("caller_vendor_session_id")
        endpoint_addr = params.get("caller_endpoint_addr")
        if not any((pane, vendor_id, endpoint_addr)):
            return caller_presence_id
        if not isinstance(harness, str) or harness not in schema.HARNESSES:
            return caller_presence_id
        server_pid, window_id, final_pane, pid = self._resolve_caller_tmux(params)
        endpoint_kind = str(
            params.get("caller_endpoint_kind")
            or _HARNESS_ENDPOINT_KIND.get(harness, "none")
        )
        cwd = str(params.get("caller_cwd") or ".")
        upserted = self.register_presence(
            harness=harness,
            project_realpath=os.path.realpath(cwd) if cwd != "." else ".",
            tmux_server_pid=server_pid,
            tmux_window=window_id,
            tmux_pane=final_pane,
            pid=pid,
            endpoint_kind=endpoint_kind,
            endpoint_addr=str(endpoint_addr) if endpoint_addr else None,
            vendor_session_id=str(vendor_id) if vendor_id else None,
        )
        return str(upserted["presence_id"])

    def handle_request_with_context(
        self, request: Request
    ) -> tuple[Response, str | None]:
        """Handle one decoded Request and return (Response, resolved_presence_id)."""
        caller_id: str | None = None
        try:
            caller_id = self._auto_upsert_caller_presence(
                request.params, request.caller_presence_id
            )
            caller_id = self._resolve_presence_id(
                caller_id,
                vendor_session_id=request.params.get("vendor_session_id"),
                tmux_pane=request.params.get("tmux_pane"),
            )
            self.check_mcp_permission(caller_id, request.method)
            if request.method in _CALLER_METADATA_METHODS:
                dispatch_params = {
                    key: value
                    for key, value in request.params.items()
                    if key not in _AUTO_CALLER_KEYS
                }
            else:
                dispatch_params = {
                    key: value
                    for key, value in request.params.items()
                    if key not in _CALLER_METADATA_KEYS
                }
            result = self._dispatch_rpc(
                request.method,
                dispatch_params,
                caller_presence_id=caller_id,
            )
            resolved_out = (
                str(result["presence_id"])
                if isinstance(result, Mapping)
                and isinstance(result.get("presence_id"), str)
                else caller_id
            )
            return Response.success(request.request_id, result), resolved_out
        except ProtocolError as exc:
            return (
                Response.failure(
                    request.request_id, exc.code, exc.message, details=exc.details
                ),
                caller_id,
            )
        except (KeyError, ValueError, TypeError) as exc:
            return (
                Response.failure(
                    request.request_id,
                    ErrorCode.INVALID_REQUEST,
                    f"invalid parameters for {request.method}: {exc}",
                ),
                caller_id,
            )
        except Exception as exc:
            return (
                Response.failure(
                    request.request_id,
                    ErrorCode.INTERNAL_ERROR,
                    f"internal error handling {request.method}: {exc}",
                ),
                caller_id,
            )

    def handle_request(self, request: Request) -> Response:
        """Handle one decoded protocol Request and return a Response."""
        response, _resolved_id = self.handle_request_with_context(request)
        return response
