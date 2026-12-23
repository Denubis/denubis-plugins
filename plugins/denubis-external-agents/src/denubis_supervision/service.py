"""Pure domain service, in-memory store, and lazy-psycopg Postgres store."""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import inspect
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping
from concurrent.futures import Future, wait
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol
from weakref import WeakValueDictionary

import denubis_supervision
from denubis_supervision import schema
from denubis_supervision.adapters.base import Capability, is_within_cwd_root
from denubis_supervision.adapters.claude import _approval_mandate_error_reason
from denubis_supervision.adapters.codex import (
    _FILE_CHANGE_METHOD,
    _check_affirmable,
    _parse_vendor_request_id,
    command_outside_paths,
)
from denubis_supervision.agy_transcript import read_transcript
from denubis_supervision.codex_defaults import LaunchSettingsError
from denubis_supervision.delivery import WakeDelivery, stop_deadline
from denubis_supervision.process_owner import ProcessCleanupError, ProcessOwner
from denubis_supervision.protocol import ErrorCode, ProtocolError, Request, Response
from denubis_supervision.retention import (
    REVIEW_RESULT_PREFIX,
    SESSION_WAIT_KINDS,
    is_tool_call,
)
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
    stop_bound_reviewer,
)
from denubis_supervision.tmux import (
    PaneMembership,
    SpawnPolicyError,
    TmuxController,
    TmuxError,
    TmuxPaneGone,
    validate_spawn_args,
)
from denubis_supervision.wake import (
    ERROR_WAKE_KINDS,
    PERMISSION_KINDS,
    bounded_request,
    format_wake_pointer,
    grant_fields,
    listing_request,
    permission_details,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from typing import LiteralString

    from denubis_supervision.adapters.agy import AgyPendingToolCall
    from denubis_supervision.adapters.base import AdapterResult

_BASE32_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
_LOGGER = logging.getLogger(__name__)
_REVIEW_ONLY_TOOLS = frozenset(
    {"supervision_return", "record_return", "record_event", "register_presence"}
)
_TARGET_SCOPED_RPCS = frozenset(
    {
        "send_presence_message",
        "read_presence_replies",
        "list_human_approvals",
        "human_answer_approval",
        "wait_presence_event",
    }
)
_READ_ONLY_RPCS = frozenset(
    {
        "list_workers",
        "read_presence_replies",
        "inspect_edge",
        "list_pending_agy_approvals",
        "list_human_approvals",
        "wait_presence_event",
        "ping",
        "review_result",
        "status",
        "tail_edge",
        "wait_event",
    }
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
    return {
        key: _normalize_value(value)
        for key, value in row.items()
        if key != "wake_suppressed"
    }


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


def _pointer_kind(event: Mapping[str, Any]) -> str:
    if event["kind"] == "error":
        prefix, separator, _ = event["producer_key"].partition(":")
        if separator and prefix in ERROR_WAKE_KINDS:
            return prefix
    return str(event["kind"])


def _can_receive_wakes(producer_key: str, payload: Mapping[str, Any]) -> bool:
    reason = payload.get("stop_reason")
    return not (
        producer_key.startswith("adapter:")
        or payload.get("compact_in_progress")
        or payload.get("compacting")
        or (isinstance(reason, str) and "compact" in reason.casefold())
    )


def _stop_key(event: Mapping[str, Any]) -> tuple[str, str, str] | None:
    if event["kind"] == "stop" and event.get("edge_id") and event.get("vendor_turn_id"):
        return event["presence_id"], event["edge_id"], event["vendor_turn_id"]
    return None


@dataclass(frozen=True)
class _Sibling:
    edge_id: str
    worker: dict[str, Any]
    pending_wake: bool


def _wake_owner(event: Mapping[str, Any], edge: Mapping[str, Any] | None) -> str | None:
    key = event["producer_key"]
    if event.get("edge_id") is None and key == f"unbound-review:{event['event_id']}":
        return event["presence_id"]
    if not edge or event["presence_id"] == edge["supervisor_presence_id"]:
        return None
    eid = edge["edge_id"]
    if edge["retired_at"] and key not in {
        f"daemon_restart:{eid}",
        f"pane_gone:{eid}",
        f"bound-review:end:{eid}",
    }:
        return None
    return edge["supervisor_presence_id"]


class SupervisionStore(Protocol):
    """Storage boundary implemented by InMemoryStore and PostgresStore."""

    read_errors: tuple[type[Exception], ...]

    def database_versions(self) -> list[int] | None: ...
    def effective_role(self) -> str | None: ...
    def wake_pending(self, event_id: str) -> bool: ...

    def create_participant(self, address: str, harness: str) -> dict[str, Any]: ...
    def get_participant(self, address: str) -> dict[str, Any] | None: ...
    def create_presence(self, record: dict[str, Any]) -> dict[str, Any]: ...
    def get_presence(self, presence_id: str) -> dict[str, Any] | None: ...
    def find_active_presence(
        self,
        *,
        presence_id: str | None = None,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
        tmux_server_pid: int | None = None,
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
    def sibling_workers(self, edge_id: str) -> list[_Sibling]: ...

    def linked_panes(self) -> list[dict[str, Any]]: ...
    def list_active_edges(self) -> list[dict[str, Any]]: ...
    def list_active_edges_for_supervisee(
        self, supervisee_presence_id: str
    ) -> list[dict[str, Any]]: ...
    def create_approval_mandate(
        self, record: dict[str, Any], *, replace: bool = False
    ) -> dict[str, Any]: ...
    def get_approval_mandate(self, mandate_id: str) -> dict[str, Any] | None: ...
    def list_active_approval_mandates_for_edge(
        self, edge_id: str, *, include_revoked: bool = False
    ) -> list[dict[str, Any]]: ...
    def prior_decision(
        self, edge: str, rid: str, vendor: str | None, since: str, until: str
    ) -> str | None: ...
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
    def get_event(self, event_id: str) -> dict[str, Any] | None: ...
    def get_event_by_producer_key(self, producer_key: str) -> dict[str, Any] | None: ...
    def create_event_or_get(
        self, record: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]: ...
    def list_events_for_edge(
        self,
        edge_id: str,
        *,
        limit: int | None = 20,
        wake_only: bool = False,
        permission_turn: str | None = None,
        permission_id: str | int | None = None,
    ) -> list[dict[str, Any]]: ...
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
        """Read newest first by default. Cursor reads always run forwards."""
        ...

    def pending_wakes(self, owner: str) -> list[dict[str, Any]]: ...
    def pop_undelivered_event_for_supervisor(
        self,
        supervisor_presence_id: str,
        delivered_at: str,
        *,
        exclude_event_ids: Sequence[str] = (),
    ) -> dict[str, Any] | None:
        for event in self.pending_wakes(supervisor_presence_id):
            eid = event["event_id"]
            if eid not in exclude_event_ids and self.claim_event_for_supervisor(
                eid, delivered_at
            ):
                return dict(event, delivered_to_supervisor_at=delivered_at)
        return None

    def claim_stop_batch(
        self, owner: str, event_ids: list[str], delivered_at: str, *, deadline: float
    ) -> set[str]: ...

    def claim_event_for_supervisor(self, event_id: str, delivered_at: str) -> bool: ...
    def delete_events_ended_before(self, moment: datetime) -> int: ...


class InMemoryStore(SupervisionStore):
    """Thread-safe in-memory SupervisionStore for tests and ephemeral runs."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.read_errors: tuple[type[Exception], ...] = (OSError,)
        self.participants: dict[str, dict[str, Any]] = {}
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

    def create_participant(self, address: str, harness: str) -> dict[str, Any]:
        with self._lock:
            rec = {"address": address, "harness": harness}
            self.participants[address] = rec
            return dict(rec)

    def get_participant(self, address: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.participants.get(address)
            return dict(rec) if rec is not None else None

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

    def update_presence_vendor_session_id(
        self, presence_id: str, vendor_session_id: str
    ) -> None:
        with self._lock:
            rec = self.presences.get(presence_id)
            if rec is not None:
                rec["vendor_session_id"] = vendor_session_id
                rec["seen_at"] = _now_iso()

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

    def sibling_workers(self, edge_id: str) -> list[_Sibling]:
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
                _Sibling(
                    sibling["edge_id"], dict(worker), sibling["edge_id"] in pending
                )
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
                        old["revoked_at"] = _now_iso()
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
            not producer.startswith("adapter:")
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
            if (key := _stop_key(record)) and not self._helper_stop(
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
            return _parse_dt(event["received_at"]), event["event_id"]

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
                and event["kind"] in _WAIT_EVENT_KINDS
                and _wake_owner(event, self.edges.get(event.get("edge_id", "")))
                == owner
            ]
        return sorted(rows, key=lambda row: (row["received_at"], row["event_id"]))

    def _owns_wake(self, event: Mapping[str, Any]) -> bool:
        if event["event_id"] in self._silent_events:
            return False
        key = _stop_key(event)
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
                and _wake_owner(row, self.edges.get(row.get("edge_id", ""))) == owner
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
            return when is not None and _parse_dt(when) < moment

        with self._lock:
            old = [
                event
                for event in self.events.values()
                if not event["producer_key"].startswith(REVIEW_RESULT_PREFIX)
                and (
                    ended(self.edges.get(event.get("edge_id") or ""), "retired_at")
                    or ended(self.presences.get(event["presence_id"]), "ended_at")
                )
            ]
            for event in old:
                del self.events[event["event_id"]]
                del self._events_by_key[event["producer_key"]]
                self._silent_events.discard(event["event_id"])
                if key := _stop_key(event):
                    self._stop_owners.pop(key, None)
            return len(old)


_PENDING_WAKE_SQL: LiteralString = (
    "FROM {s}.events e "
    "LEFT JOIN {s}.supervision_edges se ON se.edge_id = e.edge_id "
    "WHERE NOT e.wake_suppressed "
    "AND e.delivered_to_supervisor_at IS NULL "
    "AND e.kind = ANY(%s) AND ("
    "(se.supervisor_presence_id = %s AND e.presence_id <> %s AND "
    "(se.retired_at IS NULL OR e.producer_key = ANY(ARRAY["
    "'daemon_restart:' || se.edge_id::text, "
    "'pane_gone:' || se.edge_id::text, "
    "'bound-review:end:' || se.edge_id::text]))) OR "
    "(e.edge_id IS NULL AND e.presence_id = %s AND "
    "e.producer_key = 'unbound-review:' || e.event_id::text)) "
)


class PostgresStore(SupervisionStore):
    """Postgres SupervisionStore backed by agent_record (lazy-imports psycopg)."""

    def __init__(self, dsn: str, *, schema_name: str = schema.DEFAULT_SCHEMA) -> None:
        self._dsn = dsn
        self._schema = schema._validate_identifier(schema_name)
        self._psycopg = importlib.import_module("psycopg")
        self.read_errors: tuple[type[Exception], ...] = (OSError, self._psycopg.Error)
        self._dict_row = importlib.import_module("psycopg.rows").dict_row
        self._sql = importlib.import_module("psycopg.sql")
        self._schema_id = self._sql.Identifier(self._schema)

    def _q(self, template: LiteralString) -> Any:
        return self._sql.SQL(template).format(s=self._schema_id)

    def effective_role(self) -> str:
        with self._connect() as conn:
            return str(conn.execute("SELECT current_user").fetchone()["current_user"])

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
        pane = (record["tmux_server_pid"], record["tmux_pane"])
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", pane)
            cur.execute(
                self._q(
                    "UPDATE {s}.participant_presence SET ended_at = now() "
                    "WHERE tmux_server_pid = %s AND tmux_pane = %s AND ended_at IS NULL"
                ),
                pane,
            )
            cur.execute(
                self._q(
                    "INSERT INTO {s}.participant_presence ("
                    "presence_id, address, harness, vendor_session_id, "
                    "project_realpath, "
                    "tmux_server_pid, tmux_window, tmux_pane, pid, "
                    "endpoint_kind, endpoint_addr, capabilities"
                    ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                    "%s::jsonb)"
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

    def database_versions(self) -> list[int]:
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    self._q(
                        "SELECT version FROM {s}.schema_migrations ORDER BY version"
                    )
                )
                return [row["version"] for row in cur.fetchall()]
        except self._psycopg.errors.UndefinedTable:
            return []

    def _migration_instructions(self) -> str:
        conninfo = importlib.import_module("psycopg.conninfo")
        params = conninfo.conninfo_to_dict(self._dsn)
        # Only copy connection routing and transport settings into the journal.
        # In particular, the daemon's options may force the restricted app role.
        public = (
            "dbname",
            "host",
            "hostaddr",
            "port",
            "user",
            "service",
            "sslmode",
            "sslrootcert",
            "sslcert",
            "gssencmode",
            "channel_binding",
            "target_session_attrs",
            "connect_timeout",
            "load_balance_hosts",
        )
        target = conninfo.make_conninfo(
            **{k: str(params[k]) for k in public if params.get(k) is not None}
        )
        # libpq quoting and the shell's double quotes are separate layers.
        quoted = target.translate(str.maketrans({c: "\\" + c for c in '\\"$`'}))
        notice = (
            "Password omitted. "
            if "password" in params or "sslpassword" in params
            else ""
        )
        return (
            f"{notice}Run from the plugins checkout: "
            "uv run --frozen --all-packages --all-extras "
            f'supervision-migrate --dsn "{quoted}" --schema {self._schema}'
        )

    def ping_database(self) -> None:
        """Fail closed unless PostgreSQL is reachable and core schema is migrated."""
        missing = schema.missing_versions(self._schema, set(self.database_versions()))
        if missing:
            raise schema.SchemaVersionError(
                f"Schema {self._schema} is missing migrations {missing}. "
                f"Stop the daemon. {self._migration_instructions()}"
            )
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(self._q("SELECT 1 FROM {s}.participant_presence LIMIT 0"))

    def find_active_presence(
        self,
        *,
        presence_id: str | None = None,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
        tmux_server_pid: int | None = None,
    ) -> dict[str, Any] | None:
        return self._fetch_one(
            self._q(
                "SELECT * FROM {s}.participant_presence "
                "WHERE ended_at IS NULL AND ("
                "presence_id::text = %s OR vendor_session_id = %s OR "
                "(tmux_pane = %s AND tmux_server_pid = %s)"
                ") ORDER BY CASE WHEN presence_id::text = %s THEN 0 "
                "WHEN vendor_session_id = %s THEN 1 ELSE 2 END, "
                "seen_at DESC, presence_id DESC LIMIT 1"
            ),
            (
                presence_id or None,
                vendor_session_id or None,
                tmux_pane or None,
                tmux_server_pid,
                presence_id or None,
                vendor_session_id or None,
            ),
        )

    def list_active_presences(self) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT * FROM {s}.participant_presence "
                    "WHERE ended_at IS NULL ORDER BY seen_at DESC, presence_id DESC"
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
                "AND (%s::text IS NULL OR NULLIF(vendor_session_id, '') IS NULL "
                "OR vendor_session_id = %s) "
                "ORDER BY seen_at DESC LIMIT 1"
            ),
            (
                harness,
                tmux_server_pid,
                tmux_window,
                tmux_pane,
                vendor_session_id or None,
                vendor_session_id or None,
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
                vendor_session_id or None,
                eff_kind,
                endpoint_addr or None,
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

    def sibling_workers(self, edge_id: str) -> list[_Sibling]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT p.*, sibling.edge_id, EXISTS ("
                    "SELECT 1 FROM {s}.events e "
                    "WHERE e.edge_id = sibling.edge_id "
                    "AND e.kind = 'permission_request' "
                    "AND NOT e.wake_suppressed AND e.delivered_to_supervisor_at IS NULL"
                    ") AS pending_wake FROM {s}.supervision_edges source "
                    "JOIN {s}.supervision_edges sibling USING (instance_id) "
                    "JOIN {s}.participant_presence p "
                    "ON p.presence_id = sibling.supervisee_presence_id "
                    "WHERE source.edge_id = %s AND sibling.edge_id <> source.edge_id "
                    "AND sibling.retired_at IS NULL AND p.ended_at IS NULL"
                ),
                (edge_id,),
            )
            workers = []
            for row in cur.fetchall():
                pending = row.pop("pending_wake")
                sibling = str(row.pop("edge_id"))
                workers.append(_Sibling(sibling, _normalize_row(row), pending))
            return workers

    def linked_panes(self) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT p.tmux_pane, s.tmux_pane AS supervisor_pane, e.* "
                    "FROM {s}.supervision_edges e "
                    "JOIN {s}.participant_presence s "
                    "ON s.presence_id=e.supervisor_presence_id "
                    "JOIN {s}.participant_presence p "
                    "ON p.presence_id=e.supervisee_presence_id"
                )
            )
            return [_normalize_row(row) for row in cur.fetchall()]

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

    def create_approval_mandate(
        self, record: dict[str, Any], *, replace: bool = False
    ) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            if replace:
                cur.execute(
                    self._q(
                        "UPDATE {s}.approval_mandates SET revoked_at = now() "
                        "WHERE edge_id = %s AND revoked_at IS NULL"
                    ),
                    (record["edge_id"],),
                )
            cur.execute(
                self._q(
                    "INSERT INTO {s}.approval_mandates ("
                    "mandate_id, edge_id, supervisor_harness, supervisee_harness, "
                    "task_statement, cwd_root, expires_at, granted_by, revoked_at"
                    ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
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
                    record.get("revoked_at"),
                ),
            )
        return dict(record)

    def get_approval_mandate(self, mandate_id: str) -> dict[str, Any] | None:
        return self._fetch_one(
            self._q("SELECT * FROM {s}.approval_mandates WHERE mandate_id = %s"),
            (mandate_id,),
        )

    def list_active_approval_mandates_for_edge(
        self, edge_id: str, *, include_revoked: bool = False
    ) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT * FROM {s}.approval_mandates "
                    "WHERE edge_id = %s AND (%s OR revoked_at IS NULL)"
                ),
                (edge_id, include_revoked),
            )
            return [_normalize_row(row) for row in cur.fetchall()]

    def prior_decision(
        self, edge: str, rid: str, vendor: str | None, since: str, until: str
    ) -> str | None:
        row = self._fetch_one(
            self._q(
                "SELECT decision FROM {s}.approval_audit WHERE edge_id=%s "
                "AND request_id=%s AND vendor_request_id IS NOT DISTINCT FROM %s "
                "AND created_at >= %s AND created_at < %s LIMIT 1"
            ),
            (edge, rid, vendor, since, until),
        )
        return row["decision"] if row else None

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
                "dispatch_id, edge_id, mandate, subject, prompt_text, "
                "predecessor_dispatch_id, vendor_turn_id, delivery_state"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
            ),
            (
                record["dispatch_id"],
                record["edge_id"],
                record["mandate"],
                record["subject"],
                record["prompt_text"],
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

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        return self._fetch_one(
            self._q("SELECT * FROM {s}.events WHERE event_id = %s"), (event_id,)
        )

    def get_event_by_producer_key(self, producer_key: str) -> dict[str, Any] | None:
        return self._fetch_one(
            self._q("SELECT * FROM {s}.events WHERE producer_key = %s"),
            (producer_key,),
        )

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

    def _suppress_stop(self, cursor: Any, record: dict[str, Any]) -> bool:
        key = _stop_key(record)
        if key is None:
            return False
        # Serialise competing inserts before taking the next READ COMMITTED snapshot.
        cursor.execute(
            self._q(
                "SELECT edge_id FROM {s}.supervision_edges "
                "WHERE edge_id = %s FOR NO KEY UPDATE"
            ),
            (record["edge_id"],),
        )
        cursor.execute(
            self._q(
                "SELECT 1 FROM {s}.events WHERE presence_id = %s AND edge_id = %s "
                "AND vendor_turn_id = %s AND kind = 'stop' AND NOT wake_suppressed"
            ),
            key,
        )
        if cursor.fetchone() is not None:
            return True
        if not record["producer_key"].startswith("adapter:"):
            return False
        presence, edge, turn = key
        # No dispatches gives NULL, so a turn without evidence still wakes.
        cursor.execute(
            self._q(
                "SELECT 1 FROM {s}.participant_presence WHERE presence_id = %s "
                "AND harness = 'codex' AND (SELECT bool_and(settled_at IS NOT NULL "
                "AND vendor_turn_id IS NOT NULL AND vendor_turn_id <> '' "
                "AND vendor_turn_id <> %s) FROM {s}.dispatches WHERE edge_id = %s)"
            ),
            (presence, turn, edge),
        )
        return cursor.fetchone() is not None

    def _insert_event(self, cursor: Any, record: dict[str, Any]) -> Any:
        cursor.execute(
            self._q(
                "INSERT INTO {s}.events ("
                "event_id, producer_key, presence_id, edge_id, kind, "
                "vendor_turn_id, payload_json, delivered_to_supervisor_at, "
                "wake_suppressed"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s) "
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
                record.get("delivered_to_supervisor_at"),
                record.get("wake_suppressed", False)
                or self._suppress_stop(cursor, record),
            ),
        )
        return cursor.fetchone()

    def list_events_for_edge(
        self,
        edge_id: str,
        *,
        limit: int | None = 20,
        wake_only: bool = False,
        permission_turn: str | None = None,
        permission_id: str | int | None = None,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT * FROM {s}.events WHERE edge_id = %s "
                    "AND (%s::text IS NULL OR (kind='permission_request' "
                    "AND COALESCE(vendor_turn_id,payload_json->>'turn_id')=%s)) "
                    "AND (%s::text IS NULL OR (kind='permission_request' "
                    "AND payload_json->'request_id'=%s::jsonb)) "
                    "AND (NOT %s OR NOT wake_suppressed) "
                    "ORDER BY received_at DESC, event_id DESC LIMIT %s"
                ),
                (
                    edge_id,
                    permission_turn,
                    permission_turn,
                    permission_id,
                    json.dumps(permission_id),
                    wake_only,
                    limit,
                ),
            )
            return [_normalize_row(row) for row in cur.fetchall()]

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
        try:
            cursor_id = (
                uuid.UUID(after_event_id) if after_event_id is not None else None
            )
        except ValueError as exc:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, "event cursor not found for presence"
            ) from exc
        direction = self._sql.SQL(
            "ASC" if cursor_id is not None or oldest_first else "DESC"
        )
        kinds_param = list(kinds) if kinds is not None else None
        with self._connect() as conn, conn.cursor() as cur:
            received_at = None
            if cursor_id is not None:
                cur.execute(
                    self._q(
                        "SELECT received_at FROM {s}.events "
                        "WHERE presence_id = %s AND event_id = %s"
                    ),
                    (presence_id, cursor_id),
                )
                cursor = cur.fetchone()
                if cursor is None:
                    raise ProtocolError(
                        ErrorCode.NOT_FOUND, "event cursor not found for presence"
                    )
                received_at = cursor["received_at"]
            cur.execute(
                self._sql.SQL(
                    "SELECT * FROM {s}.events WHERE presence_id = %s "
                    "AND (%s::text[] IS NULL OR kind = ANY(%s::text[])) "
                    "AND (NOT %s OR NOT wake_suppressed) "
                    "AND (%s::timestamptz IS NULL OR "
                    "(received_at, event_id) > (%s, %s)) "
                    "ORDER BY received_at {direction}, event_id {direction} LIMIT %s"
                ).format(s=self._schema_id, direction=direction),
                (
                    presence_id,
                    kinds_param,
                    kinds_param,
                    wake_only,
                    received_at,
                    received_at,
                    cursor_id,
                    limit,
                ),
            )
            return [_normalize_row(row) for row in cur.fetchall()]

    def pending_wakes(self, owner: str) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT e.* "
                    + _PENDING_WAKE_SQL
                    + "ORDER BY e.received_at, e.event_id"
                ),
                (list(_WAIT_EVENT_KINDS), owner, owner, owner),
            )
            return [_normalize_row(row) for row in cur.fetchall()]

    def wake_pending(self, event_id: str) -> bool:
        return (
            self._fetch_one(
                self._q(
                    "SELECT event_id FROM {s}.events WHERE event_id = %s "
                    "AND NOT wake_suppressed AND delivered_to_supervisor_at IS NULL"
                ),
                (event_id,),
            )
            is not None
        )

    def claim_stop_batch(
        self, owner: str, event_ids: list[str], delivered_at: str, *, deadline: float
    ) -> set[str]:
        """One conditional update, rolling back if the reply window has closed."""
        with self._connect() as conn, conn.cursor() as cur:
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                return set()
            cur.execute(
                "SELECT set_config('statement_timeout', %s, true)", (str(remaining_ms),)
            )
            cur.execute(
                self._sql.SQL(
                    "UPDATE {s}.events SET delivered_to_supervisor_at = %s "
                    "WHERE delivered_to_supervisor_at IS NULL AND NOT wake_suppressed "
                    "AND event_id IN (SELECT e.event_id {pending}"
                    " AND e.event_id = ANY(%s::uuid[])) RETURNING event_id"
                ).format(s=self._schema_id, pending=self._q(_PENDING_WAKE_SQL)),
                (delivered_at, list(_WAIT_EVENT_KINDS), owner, owner, owner, event_ids),
            )
            claimed = {str(row["event_id"]) for row in cur.fetchall()}
            if time.monotonic() >= deadline:
                conn.rollback()
                return set()
            return claimed

    def claim_event_for_supervisor(self, event_id: str, delivered_at: str) -> bool:
        row = self._execute_returning_one(
            self._q(
                "UPDATE {s}.events SET delivered_to_supervisor_at = %s "
                "WHERE event_id = %s AND NOT wake_suppressed "
                "AND delivered_to_supervisor_at IS NULL "
                "RETURNING event_id"
            ),
            (delivered_at, event_id),
        )
        return row is not None

    def delete_events_ended_before(self, moment: datetime) -> int:
        return self._execute(
            self._q(
                "DELETE FROM {s}.events e "
                "WHERE NOT starts_with(e.producer_key, %s) AND ("
                "EXISTS (SELECT 1 FROM {s}.supervision_edges se "
                "WHERE se.edge_id = e.edge_id AND se.retired_at < %s) "
                "OR EXISTS (SELECT 1 FROM {s}.participant_presence p "
                "WHERE p.presence_id = e.presence_id AND p.ended_at < %s))"
            ),
            (REVIEW_RESULT_PREFIX, moment, moment),
        )


def _not_stored(presence_id: str, kind: str) -> dict[str, Any]:
    return {"presence_id": presence_id, "kind": kind, "stored": False}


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
    for key in ("Path", "file_path", "notebook_path", "path", "Cwd", "cwd"):
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _inactive_reason(mandate: Mapping[str, Any]) -> str | None:
    if mandate["revoked_at"] is not None:
        return "revoked"
    if _parse_dt(mandate["expires_at"]) <= datetime.now(UTC):
        return "expired"
    return None


def _grant_status(grants: list[dict[str, Any]]) -> dict[str, Any]:
    if not grants:
        return {"state": "none"}
    for grant in grants:
        if _inactive_reason(grant) is None:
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


def _codex_request_evidence(req: dict[str, Any]) -> dict[str, Any]:
    if req.get("method") != _FILE_CHANGE_METHOD:
        return dict(req)
    changes = req.get("changes")
    complete = changes and all(
        isinstance(change, dict) and isinstance(change.get("diff"), str)
        for change in changes
    )
    return {**req, "change_source": "watcher" if complete else "unavailable"}


def _match_hook_evidence(
    requests: list[dict[str, Any]], events: list[dict[str, Any]], session: str
) -> None:
    """Only attach a solitary hook to a solitary offer in this turn."""
    if len(requests) != 1:
        return
    hooks = [
        e["payload_json"]
        for e in events
        if e["producer_key"].startswith("codex:")
        and e["payload_json"].get("session_id") == session
    ]
    offers = [
        e["payload_json"] for e in events if e["producer_key"].startswith("offer:")
    ]
    if (
        len(hooks) != 1
        or len(offers) != 1
        or offers[0]["request_id"] != requests[0]["request_id"]
    ):
        return
    tool = hooks[0].get("tool_input")
    if not isinstance(tool, dict):
        return
    req = requests[0]
    patch = tool.get("command")
    if (
        req.get("change_source") == "unavailable"
        and hooks[0].get("tool_name") == "apply_patch"
        and isinstance(patch, str)
        and patch.strip()
    ):
        req.update(change_source="apply_patch", patch=patch)
    description = tool.get("description")
    if isinstance(description, str) and description.strip():
        req["description"] = description


def _covered_answer(
    req: Mapping[str, Any], grant: Mapping[str, Any], harness: str
) -> dict[str, Any]:
    """A covered request, naming any paths in a Codex command for the supervisor."""
    answer = {
        "can_answer": True,
        "reason": "covered",
        "mandate_id": grant["mandate_id"],
    }
    outside = (
        command_outside_paths(req, grant["cwd_root"]) if harness == "codex" else None
    )
    return answer | ({"outside_paths": outside} if outside else {})


def _request_answer(
    req: dict[str, Any], grants: list[dict[str, Any]], harness: str
) -> dict[str, Any]:
    if req.get("not_visible"):
        return {"can_answer": False, "reason": req["not_visible"]}
    if req.get("method") == "item/tool/requestUserInput":
        return {
            "can_answer": False,
            "reason": "A human must answer the question in the worker pane",
        }
    if req.get("escalate_to_human"):
        return {"can_answer": False, "reason": "pass to human"}
    reasons = set()
    for grant in grants:
        if reason := _inactive_reason(grant):
            reasons.add(reason)
            continue
        refusal = _approval_mandate_error_reason(
            grant, target_path=req.get("target_path"), now=datetime.now(UTC)
        )
        if harness == "codex" and not refusal:
            refusal = _check_affirmable(
                req, grant["cwd_root"], changes=req.get("changes", [])
            )
        if not refusal:
            return _covered_answer(req, grant, harness)
        if "cwd_root" not in refusal:
            return {"can_answer": False, "reason": refusal}
        reasons.add("outside rails")
    reason = next(
        (r for r in ("outside rails", "expired", "revoked") if r in reasons),
        "no mandate",
    )
    return {"can_answer": False, "reason": reason}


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
    return is_within_cwd_root(target_path, str(cwd_root))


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


def _presence_status(presence: Mapping[str, Any], tmux: TmuxController) -> str:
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
class _PaneChanges:
    ended: dict[str, None] = field(default_factory=dict)
    retired: dict[str, None] = field(default_factory=dict)


_hook_deadline: ContextVar[float | None] = ContextVar("hook_deadline", default=None)

# Edge retirement can expire other panes recursively on this request.
_pane_changes: ContextVar[_PaneChanges | None] = ContextVar(
    "pane_changes", default=None
)


class SupervisionService:
    """Domain service governing presence, edges, mandates, dispatches, and reviews."""

    _agy_poller: threading.Thread | None = None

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
        tmux: TmuxController | None = None,
        bound_reviewer_spawner: Callable[..., BoundReviewer] = spawn_bound_reviewer,
        review_staging_root: Path | None = None,
        brain_root: Path | None = None,
    ) -> None:
        self.store = store
        self._brain_root = brain_root
        self._send_locks: WeakValueDictionary[str, threading.Lock] = (
            WeakValueDictionary()
        )
        self.daemon_epoch = daemon_epoch
        self.default_review_cap = default_review_cap
        self.adapters: dict[str, Any] = dict(adapters) if adapters is not None else {}
        self.review_pass_runner = review_pass_runner
        self.permission_coordinator = permission_coordinator
        self.claude_state_checker = claude_state_checker
        self._wakes = WakeDelivery(self, sync_push_wake)
        self._tmux = tmux if tmux is not None else TmuxController()
        self._bound_reviewer_spawner = bound_reviewer_spawner
        self._process_owner = ProcessOwner()
        self._review_staging_root = review_staging_root
        self._sibling_slots = threading.BoundedSemaphore(8)
        self._binding_guard = threading.Lock()
        self._binding_locks: WeakValueDictionary[str, threading.RLock] = (
            WeakValueDictionary()
        )
        self._agy_watch_lock = threading.Lock()
        self._agy_watches: dict[str, tuple[AgyPendingToolCall, float, float]] = {}
        self._event_cond = threading.Condition()
        self._change_count = 0
        self._presence_lock = threading.Lock()
        self._outages: dict[str, str] = {}
        self._unwatched_outages: set[str] = set()
        self._permission_locks: WeakValueDictionary[str, threading.Lock] = (
            WeakValueDictionary()
        )
        self._review_results_lock = threading.Lock()
        self._bound_review_lock = threading.RLock()
        self._review_results: dict[str, dict[str, Any]] = {}
        self._verified_disk_manifests: dict[str, tuple[str, list[str]]] = {}
        self._wire_adapter_callbacks()

    def set_process_owner(self, owner: ProcessOwner) -> None:
        self._process_owner = owner

    def _wire_adapter_callbacks(self) -> None:
        for adapter in (*self.adapters.values(), self.permission_coordinator):
            on_change = getattr(adapter, "set_approval_change_callback", None)
            if callable(on_change):
                on_change(self._notify_change)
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
        if presence is None or presence.get("ended_at") is not None:
            return False
        presence_id = str(presence.get("presence_id") or "")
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

    def _reminder_edge_active(self, edge_id: str) -> bool:
        edge = self.store.get_edge(edge_id)
        return edge is not None and edge["retired_at"] is None

    def _wake_relevant(self, owner: str, event: dict[str, Any]) -> bool | None:
        eid = event["event_id"]
        edge = self.store.get_edge(event["edge_id"]) if event.get("edge_id") else None
        if _wake_owner(event, edge) != owner or not self.store.wake_pending(eid):
            return False
        if _pointer_kind(event) not in PERMISSION_KINDS:
            return True
        waiting = self._request_waiting(event)
        if waiting is False:
            self.store.claim_event_for_supervisor(eid, _now_iso())
        return waiting

    def _offer_state(self, event: dict[str, Any]) -> str | None:
        worker = self.store.get_presence(event["presence_id"])
        if (
            not worker
            or self._offer_key(worker, event["payload_json"], event["edge_id"])
            != event["producer_key"]
        ):
            return None
        adapter = self.adapters["codex"]
        if check := getattr(adapter, "offer_state", None):
            return check(worker, event["payload_json"])
        with adapter.pending_snapshot(worker) as pending:
            if pending is None:
                return None
            for req in pending:
                if (
                    self._offer_key(worker, req, event["edge_id"])
                    == event["producer_key"]
                ):
                    return "visible"
            return None

    def _request_waiting(self, event: dict[str, Any]) -> bool | None:
        rid = event["payload_json"].get("request_id")
        if rid is None:
            return True
        key = event["producer_key"]
        if key.startswith("offer:"):
            state = self._offer_state(event)
            return None if state is None else state != "ended"
        if key.startswith("agy:pre_tool_use:"):
            call = self.adapters["agy"].approval_coordinator.get(rid)
            if call is None or call.producer_key != key:
                return None
            return call.state == "open" and not call.answered
        if self.permission_coordinator:
            held = self.permission_coordinator.get(rid)
            if held:
                expected = (
                    "expired" if _pointer_kind(event) == "hold_ended" else "pending"
                )
                return held.state == expected
        return not self._event_decision(event)

    def _schedule_push_wake(self, stored: Mapping[str, Any]) -> None:
        if stored.get("deduplicated") or not stored.get("stored", True):
            return
        try:
            if not self.store.wake_pending(stored["event_id"]):
                return
            edge = (
                self.store.get_edge(stored["edge_id"])
                if stored.get("edge_id")
                else None
            )
            owner = _wake_owner(stored, edge)
            if owner and self._has_push_wake_endpoint(self.store.get_presence(owner)):
                self._wakes.notify(owner)
        except self.store.read_errors:
            # Publication committed. Recover routing from the table after an outage.
            self._wakes.notify(None)

    def resume_wakes(self, owner: str) -> None:
        if self._has_push_wake_endpoint(
            self.store.get_presence(owner)
        ) and self.store.pending_wakes(owner):
            self._wakes.notify(owner, route_changed=True)

    def _is_helper_thread(
        self, presence: Mapping[str, Any], event: Mapping[str, Any]
    ) -> bool:
        adapter = self.adapters.get(str(presence["harness"]))
        check = getattr(adapter, "is_helper_thread", None)
        return bool(check and check(presence, event.get("thread_id")))

    def _on_adapter_event(self, event: dict[str, Any]) -> None:
        """Record an asynchronous adapter event and best-effort wake the supervisor."""
        kind = str(event.get("kind") or "")
        if kind not in schema.EVENT_KINDS:
            return
        presence = self._find_presence_for_adapter_event(event)
        if presence is None:
            return
        presence_id = str(presence["presence_id"])
        if kind == "permission_request" and presence["harness"] == "codex":
            self._offer_pending(presence)
            return
        vendor_req = event.get("vendor_request_id")
        vendor_turn = event.get("vendor_turn_id")
        unique = (
            vendor_req if vendor_req is not None else (vendor_turn or str(uuid.uuid7()))
        )
        producer_key = f"adapter:{presence_id}:{kind}:{unique}"
        raw_payload = event.get("payload")
        payload = dict(raw_payload) if isinstance(raw_payload, Mapping) else {}
        try:
            if kind == "stop" and self._is_helper_thread(presence, event):
                # A proven helper's turn ending is history, not the worker stopping.
                self._record_resolved_event(
                    producer_key=producer_key,
                    kind=kind,
                    resolved_presence=presence_id,
                    vendor_turn_id=str(vendor_turn) if vendor_turn else None,
                    payload_json=dict(payload, lineage="helper"),
                    silent=True,
                )
                return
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
        self._schedule_push_wake(stored)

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

    def _scan_presences(
        self, ctrl: TmuxController, *, repair: bool, skip_unavailable: bool
    ) -> dict[str, list[dict[str, Any]]]:
        servers: dict[str, list[dict[str, Any]]] = {}
        for presence in self.store.list_active_presences():
            row = {
                key: presence[key]
                for key in ("presence_id", "harness", "tmux_pane", "tmux_window", "pid")
            }
            try:
                status = _presence_status(presence, ctrl)
            except ProtocolError as exc:
                if not skip_unavailable or exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                    raise
                row.update(observed=False, error=exc.message)
            else:
                if repair and status != "live":
                    self._expire_presence(presence, ctrl)
                    continue
                row.update(observed=True, status=status)
            servers.setdefault(str(presence["tmux_server_pid"]), []).append(row)
        return servers

    def _process_presence_active(self, presence_id: str) -> bool:
        # A bound reviewer can register during the inventory.
        row = self.store.get_presence(presence_id)
        return row is not None and row["ended_at"] is None

    def sweep_processes(self) -> list[str]:
        return self._process_owner.sweep(self._process_presence_active)

    def doctor(self, *, repair: bool = False) -> dict[str, Any]:
        if not isinstance(repair, bool):
            raise ProtocolError(ErrorCode.INVALID_REQUEST, "repair must be a boolean")
        environment = self.check_environment()
        changes = _PaneChanges()
        with _pane_changes.set(changes):
            servers = self._scan_presences(
                self._tmux, repair=repair, skip_unavailable=True
            )
        errors = self.sweep_processes() if repair else []
        processes = self._process_owner.diagnostics(self._process_presence_active)
        in_progress = processes.pop("in_progress")
        healthy = all(
            row.get("status") == "live" for rows in servers.values() for row in rows
        )
        failures = self._wakes.failures()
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

    def start_daemon_epoch(self) -> int:
        """Advance daemon_epoch past stored max and expire pre-restart edges."""
        with self._bound_review_lock:
            self.daemon_epoch = self.store.get_max_daemon_epoch() + 1
            groups: dict[str, list[dict[str, Any]]] = {}
            for edge in self.store.list_active_edges():
                groups.setdefault(edge["supervisor_presence_id"], []).append(edge)
            reviews = set(self._expire_bound_reviews())
            self.store.retire_all_instances_and_edges(_now_iso(), "daemon_restart")
        self.reconcile_live_panes(skip_unavailable=True)
        for supervisor, links in groups.items():
            if self._live_presence(supervisor, allow_unverified=True) is None:
                continue
            anchor = min(links, key=lambda link: link["edge_id"])
            self._record_resolved_event(
                producer_key=f"daemon_restart:{anchor['edge_id']}",
                kind="error",
                resolved_presence=anchor["supervisee_presence_id"],
                edge_id=anchor["edge_id"],
                payload_json={
                    "links": [self._restart_link(link, reviews) for link in links]
                },
            )
        for presence in self.store.list_active_presences():
            if presence["presence_id"] not in groups:
                self.resume_wakes(presence["presence_id"])
        return self.daemon_epoch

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
            live = self._observe_tmux_pane(pane, self._tmux)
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
        with self._bound_review_lock:
            self.daemon_epoch = (
                max(self.daemon_epoch, self.store.get_max_daemon_epoch()) + 1
            )
            self._expire_bound_reviews()
            self.store.retire_all_instances_and_edges(_now_iso(), "daemon_restarted")
        self._notify_change()
        return self.daemon_epoch

    @staticmethod
    def _observe_tmux_pane(pane: str, tmux: TmuxController) -> PaneMembership | None:
        try:
            return tmux.query_pane(pane)
        except TmuxPaneGone:
            return None
        except (OSError, TmuxError) as exc:
            raise ProtocolError(
                ErrorCode.SERVICE_UNAVAILABLE,
                f"tmux could not observe pane {pane!r}: {exc}",
            ) from exc

    def _require_tmux_pane(self, pane: str) -> PaneMembership:
        membership = self._observe_tmux_pane(pane, self._tmux)
        if membership is None:
            raise ProtocolError(
                ErrorCode.SERVICE_UNAVAILABLE, f"tmux has no pane {pane!r}"
            )
        return membership

    def _presence_confirmed(
        self, presence: Mapping[str, Any], tmux: TmuxController
    ) -> bool:
        return _presence_status(presence, tmux) == "live"

    def _live_presence(
        self, presence_id: str, *, allow_unverified: bool = False
    ) -> dict[str, Any] | None:
        presence = self.store.get_presence(presence_id)
        if presence is None or presence["ended_at"] is not None:
            return None
        try:
            confirmed = self._presence_confirmed(presence, self._tmux)
        except ProtocolError as exc:
            if not allow_unverified or exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return presence
        if confirmed:
            return presence
        self._expire_presence(presence, self._tmux)
        return None

    def _require_live_presence(
        self, presence_id: str, *, allow_unverified: bool = False
    ) -> dict[str, Any]:
        presence = self._live_presence(presence_id, allow_unverified=allow_unverified)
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
        return self._register_observed_presence(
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

    def _register_observed_presence(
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
        membership = self._require_tmux_pane(tmux_pane)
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
            "seen_at": _now_iso(),
            "ended_at": None,
        }
        with self._presence_lock:
            registered, previous, route_changed = self._upsert_observed_presence(record)
        record_owner = getattr(
            self.adapters.get(harness), "record_presence_owner", None
        )
        if callable(record_owner) and registered["endpoint_addr"]:
            presence_id = str(registered["presence_id"])
            try:
                record_owner(registered["endpoint_addr"], presence_id)
            except OSError as exc:
                self.store.end_review_presence(presence_id, _now_iso())
                raise ProtocolError(
                    ErrorCode.SERVICE_UNAVAILABLE,
                    f"could not record process owner: {exc}",
                ) from exc
        if previous is not None:
            self._retire_replaced_presence(previous)
        if endpoint_addr and route_changed:
            self.resume_wakes(registered["presence_id"])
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
            self.store.retire_edge(str(edge["edge_id"]), _now_iso(), "pane_gone")
        self._notify_change()
        try:
            self._process_owner.stop_presence(presence_id)
        except ProcessCleanupError as exc:
            raise ProtocolError(ErrorCode.SERVICE_UNAVAILABLE, str(exc)) from exc

    def start_supervisor_instance(
        self, supervisor_presence_id: str, *, granted_by: str
    ) -> dict[str, Any]:
        """Create a per-instance supervisor authority record in current epoch."""
        presence = self._require_live_presence(supervisor_presence_id)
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
        self._require_live_presence(supervisor_presence_id)
        return self._restart_supervisor(supervisor_presence_id)

    def _restart_supervisor(self, supervisor_presence_id: str) -> dict[str, Any]:
        with self._bound_review_lock:
            affected = {
                edge["supervisee_presence_id"]
                for edge in self.store.list_active_edges()
                if edge["supervisor_presence_id"] == supervisor_presence_id
                and edge["supervisee_harness"] == "codex"
            }
            reviewed = self._expire_bound_reviews(supervisor_presence_id)
            retired_instances, retired_edges = self.store.retire_supervisor_and_edges(
                supervisor_presence_id, _now_iso(), "supervisor_restarted"
            )
        for pid in affected:
            worker = self.store.get_presence(pid)
            if worker:
                self._offer_pending(worker)
        self._notify_change()
        return {
            "supervisor_presence_id": supervisor_presence_id,
            "retired_instances": retired_instances,
            "retired_edges": len(reviewed) + retired_edges,
        }

    def _require_active_instance(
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
        supervisor = self._live_presence(
            str(inst["supervisor_presence_id"]), allow_unverified=allow_unverified
        )
        if supervisor is None:
            raise ProtocolError(
                ErrorCode.EDGE_EXPIRED, f"supervisor pane gone: {instance_id}"
            )
        return inst

    def _require_active_edge(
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
        self._require_active_instance(
            edge["instance_id"], allow_unverified=allow_unverified
        )
        worker = self._live_presence(
            str(edge["supervisee_presence_id"]), allow_unverified=allow_unverified
        )
        if worker is None:
            raise ProtocolError(ErrorCode.EDGE_EXPIRED, f"worker pane gone: {edge_id}")
        return edge

    def _binding_lock(self, worker_id: str) -> threading.RLock:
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
    ) -> dict[str, Any]:
        with self._binding_lock(supervisee_presence_id):
            edge, _ = self._bind_or_reuse(
                instance_id, supervisee_presence_id, mandate, allowed_scope
            )
        self._watch_binding(edge)
        return edge

    def _watch_binding(self, edge: dict[str, Any]) -> None:
        if edge["supervisee_harness"] != "codex":
            return
        watch = getattr(self.adapters.get("codex"), "watch_bound_worker", None)
        worker = self.store.get_presence(edge["supervisee_presence_id"])
        if watch and worker and worker["endpoint_kind"] == "codex_rpc":
            pid = worker["presence_id"]
            if pid in self._outages or pid in self._unwatched_outages:
                self.adapters["codex"].retry_permission_watch(
                    worker, lambda ready: self._watch_result(worker, ready)
                )
            else:
                watch(worker)
            self._offer_pending(worker)

    def _bind_or_reuse(
        self,
        instance_id: str,
        supervisee_presence_id: str,
        mandate: str,
        allowed_scope: str | None,
    ) -> tuple[dict[str, Any], bool]:
        """Return the active binding and whether this call created it."""
        inst = self._require_active_instance(instance_id)
        if mandate not in schema.MANDATES:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid mandate: {mandate}"
            )
        worker = self._require_live_presence(supervisee_presence_id)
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
            "mandate": mandate,
            "allowed_scope": allowed_scope,
            "created_at": _now_iso(),
            "retired_at": None,
            "retire_reason": None,
        }
        edge = self.store.create_edge(record)
        self._notify_change()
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
        edge = self._require_active_edge(edge_id)
        with self._binding_lock(edge["supervisee_presence_id"]):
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
        grant = self.store.create_approval_mandate(record, replace=replace)
        # Binding with replacement also revokes the edge's previous mandates.
        self._notify_change()
        return grant

    @staticmethod
    def _offer_key(worker: Mapping[str, Any], req: Mapping[str, Any], edge: str) -> str:
        identity = [
            worker["presence_id"],
            worker.get("vendor_session_id"),
            req.get("thread_id"),
            req["request_id"],
            req.get("item_id"),
            edge,
        ]
        return "offer:" + json.dumps(identity, separators=(",", ":"))

    def _codex_permission_edge(
        self, worker: Mapping[str, Any], req: Mapping[str, Any]
    ) -> str | None:
        active = self.store.list_active_edges_for_supervisee(worker["presence_id"])
        for binding in active:
            edge = str(binding["edge_id"])
            if self.store.get_event_by_producer_key(self._offer_key(worker, req, edge)):
                return edge
        return str(active[0]["edge_id"]) if active else None

    def _codex_decision_edge(self, pid: str, vendor_id: int | str) -> str | None:
        worker = self.store.get_presence(pid)
        if not worker:
            return None
        recorded = getattr(self.adapters.get("codex"), "recorded_requests", None)
        pending = recorded(worker) if recorded else []
        req = next((r for r in pending if r["request_id"] == vendor_id), None)
        if req is None:
            if recorded and len(self.store.list_active_edges_for_supervisee(pid)) > 1:
                raise ProtocolError(
                    ErrorCode.MANDATE_VIOLATION,
                    "Cannot verify the owning edge. Reconnect with inspect or tail.",
                )
            req = {"request_id": vendor_id}
        return self._codex_permission_edge(worker, req)

    def _approval_request_edge(
        self, edge: Mapping[str, Any], request_id: str, vendor_request_id: str | None
    ) -> str | None:
        harness = edge["supervisee_harness"]
        if harness == "codex":
            vendor_id = _parse_vendor_request_id(
                vendor_request_id if vendor_request_id is not None else request_id
            )
            return self._codex_decision_edge(edge["supervisee_presence_id"], vendor_id)
        if harness == "claude":
            held = (
                self.permission_coordinator.get(request_id)
                if self.permission_coordinator
                else None
            )
            return held.edge_id if held else None
        coordinator = getattr(self.adapters.get(harness), "approval_coordinator", None)
        if coordinator is None:
            return None
        call = coordinator.get(vendor_request_id or request_id) or coordinator.get(
            request_id
        )
        return call.edge_id if call else None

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
        presence = self._require_live_presence(str(edge["supervisee_presence_id"]))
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
        self._notify_change()
        if post_approval_message is None:
            payload = getattr(res, "payload", None)
            if isinstance(payload, Mapping) and payload.get("post_approval_message"):
                return str(payload["post_approval_message"])
        return post_approval_message

    def _event_decision(self, event: dict[str, Any]) -> str | None:
        req = event["payload_json"]
        rid = req.get("request_id")
        vendor = json.dumps(rid) if event["producer_key"].startswith("offer:") else None
        edge = event["edge_id"]
        ids = _normalize_audit_request_ids(edge, str(rid), vendor)
        since = event["received_at"]
        until = "infinity"
        if vendor:
            offers = self.store.list_events_for_edge(
                edge, limit=None, permission_id=rid
            )
            for offer in offers:  # newest first, stop at this occurrence
                if offer["event_id"] == event["event_id"]:
                    break
                if offer["producer_key"].startswith("offer:"):
                    until = offer["received_at"]
        return self.store.prior_decision(edge, *ids, since, until)

    def _approval_event(
        self, edge: dict[str, Any], event_id: str, mandate_id: str
    ) -> dict[str, Any]:
        event = self.store.get_event(event_id)
        if (
            not event
            or event["edge_id"] != edge["edge_id"]
            or event["presence_id"] != edge["supervisee_presence_id"]
            or event["kind"] != "permission_request"
        ):
            raise ProtocolError(
                ErrorCode.REFUSED, "permission event does not match edge"
            )
        details = self._permission_details(event, edge["edge_id"])
        if decision := self._event_decision(event):
            raise ProtocolError(
                ErrorCode.REFUSED, f"already answered ({decision}), nothing left to do"
            )
        current = details.get("mandate_id")
        if details["reason"] == "outside rails":
            grants = self.store.list_active_approval_mandates_for_edge(edge["edge_id"])
            current = next(
                (g["mandate_id"] for g in grants if not _inactive_reason(g)), None
            )
        if current and current != mandate_id:
            raise ProtocolError(
                ErrorCode.REFUSED, f"grant replaced by mandate {current}"
            )
        if not details["can_answer"]:
            reason = details["reason"]
            raise ProtocolError(ErrorCode.REFUSED, reason)
        return details

    def _mark_answered(
        self,
        approved: dict[str, Any],
        answered: str | int,
        event_id: str | None,
        agy_key: str | None,
    ) -> None:
        if approved["supervisee_harness"] == "agy":
            # A replacement can already be open under the same vendor ID.
            event = self.store.get_event_by_producer_key(agy_key) if agy_key else None
            event_id = event["event_id"] if event else None
        elif event_id is None:
            events = self.store.list_events_for_edge(
                approved["edge_id"], limit=1, permission_id=answered
            )
            event_id = next((event["event_id"] for event in events), None)
        if event_id:
            self.store.claim_event_for_supervisor(event_id, _now_iso())

    def _remaining_requests(
        self,
        approved: dict[str, Any],
        request_id: str,
        vendor_id: str | None,
        event_id: str | None,
        agy_key: str | None = None,
    ) -> dict[str, Any]:
        """The audit is complete. Never retry an approval to recover this snapshot."""
        answered = (
            _parse_vendor_request_id(vendor_id or request_id)
            if approved["supervisee_harness"] == "codex"
            else request_id
        )
        try:
            self._mark_answered(approved, answered, event_id, agy_key)
            edges = self.store.list_active_edges()
        except self.store.read_errors:
            _LOGGER.exception("Cannot settle wake or list edges after approval")
            return {
                "remaining_requests": None,
                "remaining_requests_error": "unavailable",
            }
        remaining = []
        unreadable = []
        for edge in edges:
            if edge["instance_id"] != approved["instance_id"]:
                continue
            worker = None
            try:
                worker = self.store.get_presence(edge["supervisee_presence_id"])
                requests, reason = self._waiting_on_edge(
                    edge,
                    worker,
                    (agy_key or answered)
                    if edge["edge_id"] == approved["edge_id"]
                    else None,
                )
                remaining.extend(requests)
            except self.store.read_errors:
                _LOGGER.exception("Cannot read pending requests on %s", edge["edge_id"])
                reason = "request read failed"
            if reason:
                unreadable.append(
                    {
                        "edge_id": edge["edge_id"],
                        "pane": (worker or {}).get("tmux_pane"),
                        "reason": reason,
                    }
                )
        return {"remaining_requests": remaining, "unreadable_workers": unreadable}

    def _waiting_on_edge(
        self,
        edge: dict[str, Any],
        worker: dict[str, Any] | None,
        answered: int | str | None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        if not worker or worker["ended_at"]:
            return [], "worker presence unavailable"
        if worker["presence_id"] in self._outages:
            return [], "lost sight of worker"
        adapter = self.adapters.get(worker["harness"])
        recorded = getattr(adapter, "recorded_requests", None)
        if adapter is None or not recorded:
            return [], "daemon cannot list this worker's requests"
        pending = [
            req
            for req in recorded(worker)
            if req.get("agy_key", req["request_id"]) != answered
            and self._request_on_edge(req, worker, edge["edge_id"])
        ]
        if not pending:
            if worker["harness"] == "codex" and not adapter.has_live_subscription(
                worker
            ):
                return (
                    [],
                    "daemon cannot list requests without a live Codex subscription",
                )
            return [], None
        grants = self.store.list_active_approval_mandates_for_edge(
            edge["edge_id"], include_revoked=True
        )
        requests = []
        for req in self._with_request_evidence(edge, worker, pending):
            details = self._inspection_request(edge["edge_id"], worker, req, grants)
            details["edge_id"] = edge["edge_id"]
            event = details.get("event_id", "")
            requests.append(
                bounded_request(details, event_id=event, edge_id=edge["edge_id"])
            )
        return requests, None

    def _agy_approval_call(
        self, request_id: str, event_id: str | None
    ) -> AgyPendingToolCall | None:
        call = self.adapters["agy"].approval_coordinator.get(request_id)
        if event_id is not None:
            event = self.store.get_event(event_id)
            if (
                not call
                or call.state != "open"
                or call.answered
                or not event
                or call.producer_key != event["producer_key"]
            ):
                raise ProtocolError(ErrorCode.REFUSED, "request no longer waiting")
        return call

    def record_approval_decision(
        self,
        mandate_id: str,
        edge_id: str,
        *,
        request_id: str | None = None,
        tool_name: str | None = None,
        request_summary: str | None = None,
        event_id: str | None = None,
        decision: str,
        one_line_reason: str,
        vendor_request_id: str | None = None,
        post_approval_message: str | None = None,
    ) -> dict[str, Any]:
        """Record a single-action approval decision (standing grants refused)."""
        edge = self._require_active_edge(edge_id)
        if event_id is not None:
            details = self._approval_event(edge, event_id, mandate_id)
            request_id = details["request_id"]
            vendor_request_id = details.get("vendor_request_id")
            tool_name = details["worker"]["tool_name"]
            request_summary = f"{tool_name} (event {event_id})"
        if request_id is None or tool_name is None or request_summary is None:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, "missing approval request details"
            )
        if decision not in schema.APPROVAL_DECISIONS:
            raise ProtocolError(
                ErrorCode.REFUSED,
                f"invalid or standing-grant approval decision: {decision}",
            )
        if not one_line_reason.strip():
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION, "one_line_reason is required"
            )
        with self._binding_lock(edge["supervisee_presence_id"]):
            mandate = self.store.get_approval_mandate(mandate_id)
            if mandate is None or mandate["edge_id"] != edge_id:
                raise ProtocolError(
                    ErrorCode.MANDATE_VIOLATION, "approval mandate does not match edge"
                )
            inactive = _inactive_reason(mandate)
            if inactive:
                message = (
                    "approval mandate is revoked"
                    if inactive == "revoked"
                    else "approval mandate has expired"
                )
                raise ProtocolError(ErrorCode.MANDATE_VIOLATION, message)
            agy_call = None
            if edge["supervisee_harness"] == "agy":
                agy_call = self._agy_approval_call(
                    vendor_request_id or request_id, event_id
                )
            owner_edge = self._approval_request_edge(
                edge, request_id, vendor_request_id
            )
            if owner_edge is not None and owner_edge != edge_id:
                raise ProtocolError(
                    ErrorCode.MANDATE_VIOLATION,
                    "approval request belongs to another edge",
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
            audit = self.store.create_approval_audit(record)
            if agy_call is not None:
                agy_call.answered = True
        result = audit | self._remaining_requests(
            edge,
            request_id,
            vendor_request_id,
            event_id,
            agy_call.producer_key if agy_call else None,
        )
        result["what_next"] = self._approval_next_step(edge, result)
        return result

    def _approval_next_step(
        self, edge: Mapping[str, Any], result: Mapping[str, Any]
    ) -> str:
        """Use the returned snapshot. The decision is already recorded."""
        steps = []
        if result["decision"] == "escalate":
            steps.append("Ask the human to answer in the worker's pane.")
        if result["remaining_requests"] is None:
            steps.append(
                "Use workers to recover the request list. "
                "The decision stands. Do not repeat it."
            )
        if result.get("unreadable_workers"):
            steps.append("Report each unreadable worker's reason and pane if known.")
        if result["remaining_requests"]:
            steps.append(
                "Answer the next request in remaining_requests if covered. "
                "Otherwise tell the human."
            )
        if steps:
            return " ".join(steps)
        try:
            route = self._supervisor_wake_delivery(edge)
        except self.store.read_errors:
            _LOGGER.exception("Cannot check wake delivery after approval")
            return (
                "The decision stands. Report that the wake route could not be checked."
            )
        if route == "push":
            return (
                "Nothing else is waiting. End your turn. "
                "The worker's Stop will wake you. "
                "No need to look up the worker."
            )
        return (
            "Nothing else is waiting. No push route. Your Stop collects queued wakes. "
            "Use wait --once for a later wake."
        )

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
            "predecessor_dispatch_id": predecessor_dispatch_id,
            "vendor_turn_id": vendor_turn_id,
            "delivery_state": delivery_state,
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
        presence = self._live_presence(str(edge["supervisee_presence_id"]))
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
        *,
        allow_unverified: bool = False,
    ) -> str | None:
        if presence_id:
            presence = self._require_live_presence(
                presence_id, allow_unverified=allow_unverified
            )
            return str(presence["presence_id"])
        if vendor_session_id:
            session = self.store.find_active_presence(
                vendor_session_id=vendor_session_id
            )
            if session is not None:
                row = self._live_presence(
                    str(session["presence_id"]), allow_unverified=allow_unverified
                )
                return str(row["presence_id"]) if row is not None else None
        try:
            membership = (
                self._observe_tmux_pane(tmux_pane, self._tmux) if tmux_pane else None
            )
        except ProtocolError as exc:
            if not allow_unverified or exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            membership = None
        if membership is None:
            return None
        found = self.store.find_active_presence(
            tmux_pane=membership.pane_id, tmux_server_pid=membership.server_pid
        )
        if found is None:
            return None
        if not membership.matches_presence(found):
            self._expire_presence(found, self._tmux)
            return None
        return str(found["presence_id"])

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
        """Record a deduplicated event and return its wake message.

        A Claude tool call settles a held request and is not stored. Nor is an
        unsupervised session's event that no wait can return.
        """
        deadline = _hook_deadline.get() or stop_deadline()
        if producer_key.startswith(
            (
                "bound-review:",
                "unbound-review:",
                "pane_gone:",
                "offer:",
                *(kind + ":" for kind in ERROR_WAKE_KINDS),
            )
        ):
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
        if is_tool_call(producer_key, kind):
            self._release_held_permission(resolved_presence)
            return _not_stored(resolved_presence, kind)
        continuing = False
        if kind == "stop" and producer_key.startswith("agy:"):
            self._clear_agy_on_stop(resolved_presence)
            continuing = bool((payload_json or {}).get("continuationActive"))
        stored = self._record_resolved_event(
            producer_key=producer_key,
            kind=kind,
            resolved_presence=resolved_presence,
            edge_id=edge_id,
            vendor_turn_id=vendor_turn_id,
            payload_json=payload_json,
            schedule_wake=schedule_wake,
            silent=continuing,
        )

        if stored.get("edge_id") is not None:
            stored["wake_pointer"] = self._event_wake(stored, siblings=False)
        if kind != "stop" or continuing:
            return stored
        if _can_receive_wakes(producer_key, payload_json or {}):
            pending = self._wakes.collect(resolved_presence, deadline=deadline)
            if pending:
                stored["pending_wake"] = pending
        self._wakes.stopped(resolved_presence)
        return stored

    def _permission_lock(self, pid: str) -> threading.Lock:
        with self._binding_guard:
            return self._permission_locks.setdefault(pid, threading.Lock())

    def _offer_pending(self, worker: dict[str, Any]) -> None:
        pid = worker["presence_id"]
        snapshot = getattr(self.adapters.get("codex"), "pending_snapshot", None)
        if not snapshot:
            return
        offers = []
        with self._permission_lock(pid), snapshot(worker) as pending:
            for req in pending or ():
                edge = self._codex_permission_edge(worker, req)
                if not edge:
                    continue
                stored = self._record_resolved_event(
                    producer_key=self._offer_key(worker, req, edge),
                    kind="permission_request",
                    resolved_presence=pid,
                    edge_id=edge,
                    payload_json=req,
                    vendor_turn_id=req.get("turn_id"),
                    schedule_wake=False,
                )
                if not stored["deduplicated"]:
                    offers.append(stored)
        for offer in offers:
            self._schedule_push_wake(offer)

    def _watch_result(self, worker: dict[str, Any], ready: bool) -> bool:
        """Record one reconnect attempt; return whether to keep watching.

        An outage seen while the worker has no active edge is not watched
        until a binding resumes it, so nothing polls the store meanwhile.
        """
        pid = worker["presence_id"]
        with self._permission_lock(pid):
            if ready:
                self._outages.pop(pid, None)
                self._unwatched_outages.discard(pid)
                return False
            if pid in self._outages:
                return True
            edge = self._resolve_active_edge_for_supervisee(pid)
            if not edge:
                self._unwatched_outages.add(pid)
                return False
            self._unwatched_outages.discard(pid)
            key = f"lost_sight:{pid}:{uuid.uuid7()}"
            warning = self._record_resolved_event(
                producer_key=key,
                kind="error",
                resolved_presence=pid,
                edge_id=edge,
                payload_json={"lost_sight": True},
                schedule_wake=False,
            )
            self._outages[pid] = key
        self._schedule_push_wake(warning)
        return True

    def _record_hook_evidence(self, record: dict[str, Any]) -> None:
        worker = self.store.get_presence(record["presence_id"])
        if not worker or worker["harness"] != "codex":
            return
        key = record["producer_key"]
        turn = record["vendor_turn_id"]
        session = worker.get("vendor_session_id")
        if turn and key == f"codex:{session}:permission_request:{turn}":
            # A turn without individual hook IDs can contain several approvals.
            record["producer_key"] = f"{key}:{record['event_id']}"
        if worker["endpoint_kind"] == "codex_rpc" and worker.get("endpoint_addr"):
            record["wake_suppressed"] = True
            retry = getattr(self.adapters.get("codex"), "retry_permission_watch", None)
            if retry:
                retry(worker, lambda ready: self._watch_result(worker, ready))

    def _record_resolved_event(
        self,
        *,
        producer_key: str,
        kind: str,
        resolved_presence: str,
        edge_id: str | None = None,
        vendor_turn_id: str | None = None,
        payload_json: dict[str, Any] | None = None,
        schedule_wake: bool = True,
        silent: bool = False,
    ) -> dict[str, Any]:
        """Store an event; a `silent` one is history only and never wakes."""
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
            "received_at": _now_iso(),
            "delivered_to_supervisor_at": None,
        }
        if kind == "permission_request" and producer_key.startswith("codex:"):
            self._record_hook_evidence(record)
            if record.get("wake_suppressed"):
                schedule_wake = False
        if resolved_edge_in is None:
            return self._record_unsupervised_event(record, silent=silent)
        # Claude registers before publication. Serialise the audit
        # check and insert with answers from another approval's remaining list.
        # Codex offers instead hold the pending snapshot lock and reuse IDs.
        early = kind == "permission_request" and producer_key.startswith("claude:")
        with (
            self._binding_lock(resolved_presence) if early else contextlib.nullcontext()
        ):
            if (
                early
                and resolved_edge_in
                and (rid := record["payload_json"].get("request_id")) is not None
            ):
                ids = _normalize_audit_request_ids(resolved_edge_in, str(rid), None)
                silent = silent or bool(
                    self.store.prior_decision(
                        resolved_edge_in, *ids, "-infinity", "infinity"
                    )
                )
            if silent:
                record["wake_suppressed"] = True
            stored, created = self.store.create_event_or_get(record)
        stored["deduplicated"] = not created
        if silent:
            return stored
        resolved_edge = stored.get("edge_id")
        self._post_record_event_side_effects(
            stored,
            kind=kind,
            resolved_presence=resolved_presence,
            resolved_edge=str(resolved_edge) if resolved_edge is not None else None,
            created=created,
            schedule_wake=schedule_wake,
        )
        return stored

    def _record_unsupervised_event(
        self, record: dict[str, Any], *, silent: bool
    ) -> dict[str, Any]:
        """Store only what `wait_presence_event` returns, without its text."""
        kind, presence_id = record["kind"], record["presence_id"]
        if silent:
            return _not_stored(presence_id, kind)
        if kind not in SESSION_WAIT_KINDS:
            self._notify_change()
            return _not_stored(presence_id, kind)
        stored, created = self.store.create_event_or_get(record | {"payload_json": {}})
        stored["deduplicated"] = not created
        self._post_record_event_side_effects(
            stored,
            kind=kind,
            resolved_presence=presence_id,
            resolved_edge=None,
            created=created,
        )
        return stored

    def _event_wake(self, event: Mapping[str, Any], *, siblings: bool = True) -> str:
        if (
            event.get("edge_id") is None
            and event["producer_key"] == f"unbound-review:{event['event_id']}"
        ):
            return format_wake_pointer(
                event_id=event["event_id"],
                edge_id=event["payload_json"]["edge_id"],
                kind=event["kind"],
            )
        edge_id = str(event["edge_id"])
        kind = _pointer_kind(event)
        render = partial(
            format_wake_pointer,
            event_id=str(event["event_id"]),
            edge_id=edge_id,
            kind=kind,
            turn_id=event.get("vendor_turn_id"),
            siblings_waiting=self._siblings_waiting(edge_id) if siblings else 0,
        )
        if kind == "daemon_restart":
            links = " | ".join(event["payload_json"]["links"])
            return f"{render()} Daemon restarted. Links ended: {links}"
        if kind in PERMISSION_KINDS:
            try:
                return render(request=self._permission_details(event, edge_id))
            except Exception:
                _LOGGER.exception(
                    "Permission details unavailable for %s", event["event_id"]
                )
        return render()

    def _cached_offer(
        self, worker: dict[str, Any], edge_id: str, producer_key: str
    ) -> dict[str, Any] | None:
        """Use only watcher memory, matching the same typed identity as publication."""
        recorded = getattr(self.adapters.get("codex"), "recorded_requests", None)
        if recorded:
            for req in recorded(worker):
                if self._offer_key(worker, req, edge_id) == producer_key:
                    return req
        return None

    def _claude_hold_status(
        self, request_id: str, pane: str, *, reminder: bool
    ) -> dict[str, Any]:
        # The original wake may still be queued when its hold ends.
        coordinator = self.permission_coordinator
        held = coordinator.get(request_id) if coordinator else None
        if reminder or (held and held.state == "expired"):
            return {
                "can_answer": False,
                "reason": (
                    "Claude hold ended. Request no longer waiting for remote approval. "
                    "Ask the human to answer in the pane."
                ),
                "pane": pane,
            }
        if not held or held.state != "pending":
            return {
                "can_answer": False,
                "reason": "request no longer waiting: no pending Claude hold",
            }
        return {}

    def _reminder_request(self, event: Mapping[str, Any]) -> dict[str, Any]:
        """The original event owns the tool input, including large edits."""
        key = event["producer_key"].removeprefix("hold_ended:")
        source = self.store.get_event_by_producer_key(key)
        reference = event["payload_json"]
        if (
            source
            and source["payload_json"].get("request_id") == reference["request_id"]
        ):
            return source["payload_json"]
        return reference

    def _permission_details(
        self, event: Mapping[str, Any], edge_id: str
    ) -> dict[str, Any]:
        reminder = _pointer_kind(event) == "hold_ended"
        req = self._reminder_request(event) if reminder else event["payload_json"]
        worker = self.store.get_presence(event["presence_id"])
        if not worker or req.get("request_id") is None:
            return permission_details(
                req, {"can_answer": False, "reason": "no pending request id"}
            )
        harness = worker["harness"]
        if harness == "codex":
            if not event["producer_key"].startswith("offer:"):
                return permission_details(
                    req, {"can_answer": False, "reason": "hook evidence only"}
                )
            current = self._cached_offer(worker, edge_id, event["producer_key"])
            [req] = self._with_request_evidence(
                {"edge_id": edge_id}, worker, [current or req]
            )
            if current is None:
                return permission_details(
                    req, {"can_answer": False, "reason": "request no longer waiting"}
                )
        grants = self.store.list_active_approval_mandates_for_edge(
            edge_id, include_revoked=True
        )
        return self._pending_permission(req, worker, grants, reminder=reminder)

    def _pending_permission(
        self,
        req: dict[str, Any],
        worker: dict[str, Any],
        grants: list[dict[str, Any]],
        *,
        reminder: bool = False,
    ) -> dict[str, Any]:
        harness = worker["harness"]
        answer = _request_answer(req, grants, harness)
        if answer["can_answer"]:
            grant = next(g for g in grants if g["mandate_id"] == answer["mandate_id"])
            answer.update(grant_fields(grant))
        if harness == "claude":
            answer.update(
                self._claude_hold_status(
                    req["request_id"], worker["tmux_pane"], reminder=reminder
                )
            )
        return permission_details(req, answer)

    def _pop_pending_wake_pointer(self, supervisor_presence_id: str) -> str | None:
        return self._wakes.collect(supervisor_presence_id)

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
        if kind == "stop":
            self._release_held_permission(resolved_presence)
        if created:
            self._notify_change()
            if (
                schedule_wake
                and resolved_edge is not None
                and kind in _WAIT_EVENT_KINDS
            ):
                self._schedule_push_wake(stored)

    def _release_held_permission(self, presence_id: str) -> None:
        """The session moved on, so its held request was answered in the pane."""
        if self.permission_coordinator is not None:
            self.permission_coordinator.retire_on_native_answer(
                "running", presence_id=presence_id
            )

    def _clear_agy_on_stop(self, presence_id: str) -> None:
        coordinator = getattr(self.adapters.get("agy"), "approval_coordinator", None)
        if coordinator and coordinator.moved_on(presence_id):
            self._notify_change()

    def _change_version(self) -> int:
        with self._event_cond:
            return self._change_count

    def _wait_for_change(self, before: int, deadline: float) -> None:
        # Snapshot reads may acquire other locks or make database calls.
        # A change during those reads must trigger a fresh read without sleeping.
        with self._event_cond:
            if before == self._change_count:
                self._event_cond.wait(timeout=max(0.0, deadline - time.monotonic()))

    def _notify_change(self) -> None:
        with self._event_cond:
            self._change_count += 1
            self._event_cond.notify_all()

    @staticmethod
    def _tool_readback(row: dict[str, Any]) -> dict[str, Any]:
        args = row.get("rewritten_args")
        if args is None:
            args = row["tool_args"]
        target = (
            args.get("command")
            or args.get("CommandLine")
            or args.get("TargetFile")
            or _extract_target_path(args)
            or row.get("target_path")
        )
        return {
            "request_id": row.get("agy_key", row["request_id"]),
            "edge_id": row["edge_id"],
            "tool_name": row["tool_name"],
            "summary": json.dumps(args, sort_keys=True, ensure_ascii=False),
            "command_or_path": target,
            "approver_reason": (row.get("approver_output") or {}).get("reason"),
            "age_seconds": row["age_seconds"],
            "can_answer": row.get("can_answer", True),
        }

    def _human_requests(
        self, presence: dict[str, Any], edge_ids: set[str]
    ) -> list[dict[str, Any]]:
        pid = presence["presence_id"]
        harness = presence["harness"]
        adapter = self.adapters.get(harness)
        if harness == "agy" and (
            calls := getattr(adapter, "approval_coordinator", None)
        ):
            rows = calls.list_open(
                presence_id=pid, escalated_only=True, include_key=True
            )
        elif not edge_ids:
            return []
        elif harness == "claude" and self.permission_coordinator is not None:
            rows = [
                row
                for row in self.permission_coordinator.list_pending(presence_id=pid)
                if not self._has_covering_approval_mandate(
                    row["edge_id"],
                    row.get("target_path") or _extract_target_path(row["tool_args"]),
                )
            ]
        elif harness == "codex" and hasattr(adapter, "human_approval_requests"):
            return adapter.human_approval_requests(
                presence,
                mandates_for_edge=self.store.list_active_approval_mandates_for_edge,
                edge_id=next(iter(edge_ids))
                if len(edge_ids) == 1
                else partial(self._codex_permission_edge, presence),
            )
        else:
            return []
        return [
            self._tool_readback(row)
            for row in rows
            if row["edge_id"] in (edge_ids or {None})
        ]

    @staticmethod
    def _validate_presence_filter(presence_id: str | None) -> None:
        if presence_id is not None and (
            not isinstance(presence_id, str) or not presence_id.strip()
        ):
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, "presence_id must be a non-blank string"
            )

    def list_human_approvals(self, *, presence_id: str | None = None) -> dict[str, Any]:
        """Project visible requests and derive their digest from the same rows."""
        self._validate_presence_filter(presence_id)
        edges: dict[str, set[str]] = {}
        for edge in self.store.list_active_edges():
            edges.setdefault(edge["supervisee_presence_id"], set()).add(edge["edge_id"])
        pending = []
        for presence in self.store.list_active_presences():
            pid = presence["presence_id"]
            if presence_id is not None and pid != presence_id:
                continue
            for request in self._human_requests(presence, edges.get(pid, set())):
                pending.append(
                    {
                        **request,
                        "harness": presence["harness"],
                        "presence_id": pid,
                        "project": presence["project_realpath"],
                        "pane_id": presence["tmux_pane"],
                    }
                )
        pending.sort(key=lambda row: (row["presence_id"], row["request_id"]))
        stable = [
            {k: v for k, v in row.items() if k != "age_seconds"} for row in pending
        ]
        digest = hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()
        return {"pending": pending, "approval_fingerprint": digest}

    def _answer_claude_hold(
        self,
        presence_id: str,
        edge_ids: set[str],
        request_id: str,
        decision: str,
        reason: str | None,
    ) -> dict[str, Any]:
        holds = self.permission_coordinator
        if holds is None:
            raise ProtocolError(ErrorCode.REFUSED, "Claude holds unavailable")
        entry = holds.get(request_id)
        if entry is None or entry.presence_id != presence_id:
            raise ProtocolError(ErrorCode.REFUSED, "unknown or foreign Claude request")
        if entry.state != "pending":
            return {
                "settled": False,
                "status": "already_settled",
                "message": "Claude hold ended",
            }
        if entry.edge_id not in edge_ids:
            raise ProtocolError(ErrorCode.REFUSED, "Claude binding changed")
        resolved = holds.resolve(
            request_id,
            presence_id=presence_id,
            edge_id=entry.edge_id,
            decision="allow" if decision == "accept" else "deny",
            reason=reason,
        )
        if resolved is None:
            return {
                "settled": False,
                "status": "already_settled",
                "message": "Claude hold ended",
            }
        return {"settled": True, "status": "confirmed"}

    def human_answer_approval(
        self,
        *,
        harness: str,
        presence_id: str,
        request_id: str,
        decision: str,
        reason: str | None = None,
    ) -> dict[str, Any]:
        if decision not in ("accept", "decline"):
            raise ProtocolError(
                ErrorCode.REFUSED, "only single-action decisions are allowed"
            )
        presence = self._require_live_presence(presence_id)
        if presence["harness"] != harness:
            raise ProtocolError(
                ErrorCode.REFUSED, "approval harness does not match presence"
            )
        if harness == "agy":
            return self._human_answer_agy_approval(presence_id, request_id, decision)
        with self._binding_lock(presence_id):
            edge_ids = self._active_binding_ids(presence_id)
            if harness == "claude":
                return self._answer_claude_hold(
                    presence_id, edge_ids, request_id, decision, reason
                )
            if harness != "codex" or not edge_ids:
                raise ProtocolError(ErrorCode.REFUSED, "expected a bound Codex worker")
            result = self._require_adapter("codex").human_answer_approval(
                presence,
                edge_id=edge_ids,
                request_id=request_id,
                decision=decision,
                resolve_edge=partial(self._codex_permission_edge, presence)
                if len(edge_ids) > 1
                else None,
            )
        if not result.ok and result.status != "already_settled":
            raise ProtocolError(
                ErrorCode(result.error_code or ErrorCode.REFUSED),
                result.message or result.status,
            )
        return {
            "settled": result.ok,
            "status": result.status,
            "message": result.message or result.status,
        }

    def _agy_conversation(self, presence_id: str) -> tuple[dict[str, Any], str]:
        presence = self._require_agy_presence(presence_id, None)
        conversation_id = presence.get("vendor_session_id")
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ProtocolError(ErrorCode.REFUSED, "no registered agy conversation")
        return presence, conversation_id

    def send_presence_message(
        self, *, presence_id: str, content: str
    ) -> dict[str, Any]:
        """Capture both cursors before delivery, including when Stop races the CLI."""
        if not isinstance(content, str) or not content.strip() or "\x00" in content:
            raise ProtocolError(ErrorCode.INVALID_REQUEST, "invalid message content")
        with self._binding_guard:
            lock = self._send_locks.setdefault(presence_id, threading.Lock())
        with lock:
            presence, conversation_id = self._agy_conversation(presence_id)
            baseline = read_transcript(
                conversation_id, brain_root=self._brain_root, limit=0
            )
            events = self.store.list_events_for_presence(
                presence_id, wake_only=True, limit=1
            )
            result = self._require_adapter("agy").send_voice_message(
                presence, content=content
            )
            if not result.ok:
                raise ProtocolError(
                    ErrorCode.SERVICE_UNAVAILABLE, "agy voice delivery unconfirmed"
                )
            return {
                "ok": True,
                "presence_id": presence_id,
                "conversation_id": conversation_id,
                "baseline_step_index": baseline["latest_step_index"],
                "baseline_event_id": events[0]["event_id"] if events else None,
                "delivery_mode": "title_human_voice",
            }

    def read_presence_replies(
        self, *, presence_id: str, after_step_index: int | None = None, limit: int = 10
    ) -> dict[str, Any]:
        """Read replies and pending questions from the registered conversation."""
        _, conversation_id = self._agy_conversation(presence_id)
        # A Stop racing the file read must still wake the next event wait.
        events = self.store.list_events_for_presence(
            presence_id, wake_only=True, limit=1
        )
        transcript = read_transcript(
            conversation_id,
            brain_root=self._brain_root,
            after_step_index=after_step_index,
            limit=limit,
        )
        return {
            "presence_id": presence_id,
            "conversation_id": conversation_id,
            "latest_event_id": events[0]["event_id"] if events else None,
            **transcript,
        }

    def wait_presence_event(
        self,
        *,
        presence_id: str | None = None,
        after_event_id: str | None = None,
        approval_fingerprint: str | None = None,
        timeout: float = 25.0,
    ) -> dict[str, Any]:
        """Wait for a visible stop/error or a change to the supplied approval digest."""
        self._validate_presence_filter(presence_id)
        if presence_id is None and (
            approval_fingerprint is None or after_event_id is not None
        ):
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST,
                "provide a presence or an approval digest without a cursor",
            )
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            before = self._change_version()
            events = (
                self.store.list_events_for_presence(
                    presence_id,
                    kinds=SESSION_WAIT_KINDS,
                    oldest_first=True,
                    after_event_id=after_event_id,
                    wake_only=True,
                    limit=1,
                )
                if presence_id is not None
                else []
            )
            snapshot = self.list_human_approvals(presence_id=presence_id)
            digest = snapshot["approval_fingerprint"]
            changed = (
                approval_fingerprint is not None and digest != approval_fingerprint
            )
            remaining = deadline - time.monotonic()
            if events or changed or remaining <= 0:
                return {
                    "timed_out": not events and not changed,
                    "event": events[0] if events else None,
                    "approval_fingerprint": digest,
                    "approvals_changed": changed,
                }
            self._wait_for_change(before, deadline)

    def _find_matching_wait_event(
        self, edge_id: str, after_event_id: str | None
    ) -> dict[str, Any] | None:
        events = self.store.list_events_for_edge(edge_id, limit=50, wake_only=True)
        matched = [
            ev
            for ev in events
            if ev.get("kind") in _WAIT_EVENT_KINDS
            and not (
                after_event_id
                and ev["kind"] == "permission_request"
                and self._event_decision(ev)
            )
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
        if self._bound_review_start(edge_id) is None:
            self._require_active_edge(edge_id, allow_unverified=True)
        while True:
            before = self._change_version()
            if self._bound_review_start(edge_id) is None:
                matched = self._find_matching_wait_event(edge_id, after_event_id)
                edge = self.store.get_edge(edge_id)
                if edge is None or (
                    edge["retired_at"] is not None
                    and (matched is None or _pointer_kind(matched) == "hold_ended")
                ):
                    raise ProtocolError(
                        ErrorCode.EDGE_EXPIRED, f"edge expired: {edge_id}"
                    )
            else:
                matched = self._matching_bound_review_event(edge_id, after_event_id)
            if matched is not None:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"timed_out": True, "edge_id": edge_id}
            self._wait_for_change(before, deadline)
        event_id = str(matched["event_id"])
        kind = _pointer_kind(matched)
        turn_id = matched.get("vendor_turn_id")
        return {
            "timed_out": False,
            "event_id": event_id,
            "edge_id": edge_id,
            "kind": kind,
            "vendor_turn_id": turn_id,
            "wake_pointer": self._event_wake(matched),
        }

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
        presence = self._require_live_presence(str(edge["supervisee_presence_id"]))
        adapter = self._require_adapter(str(presence["harness"]))
        return edge, presence, adapter

    def _caller_presence(self, caller_presence_id: str | None) -> dict[str, Any] | None:
        if caller_presence_id is None:
            return None
        return self._require_live_presence(caller_presence_id)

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
        return self._register_observed_presence(
            harness=harness,
            project_realpath=default_cwd,
            tmux_pane=str(tmux_pane),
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
        return self._register_observed_presence(
            harness=harness,
            project_realpath=cwd,
            tmux_pane=pane_id,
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
                adapter=adapter,
            )
            if (
                caller
                and result_dict.get("pane_id")
                and target_window == caller["tmux_window"]
            ):
                try:
                    if self._presence_confirmed(caller, self._tmux):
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

    def _active_binding_ids(self, presence_id: str) -> set[str]:
        return {
            edge["edge_id"]
            for edge in self.store.list_active_edges_for_supervisee(presence_id)
        }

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
        worker = self._require_live_presence(supervisee_id)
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
        pane = params.get("supervisee_pane")
        if not supervisee_id and not pane:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST,
                "supervisee_presence_id or supervisee_pane is required",
            )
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
        if not supervisee_id:
            instance = self._require_active_instance(str(instance_id))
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
        with self._binding_lock(str(supervisee_id)):
            edge, created = self._bind_or_reuse(
                str(instance_id),
                str(supervisee_id),
                str(params["mandate"]),
                params.get("allowed_scope"),
            )
            if mandate_spec is not None:
                self._attach_grant(edge, created, mandate_spec)
        self._watch_binding(edge)
        return edge

    def _attach_grant(
        self, edge: dict[str, Any], created: bool, spec: dict[str, Any]
    ) -> None:
        edge_id = edge["edge_id"]
        try:
            old = self.store.list_active_approval_mandates_for_edge(edge_id)
            edge["replaced_live_mandate"] = any(
                _inactive_reason(g) is None for g in old
            )
            edge["approval_mandate"] = self._grant(edge_id, replace=True, **spec)
        except Exception:
            if created:
                self.store.retire_edge(edge_id, _now_iso(), "bind_mandate_failed")
            raise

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
                pid = None
                if presence["harness"] == "codex":
                    pane = self._require_tmux_pane(presence["tmux_pane"])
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
                self._tmux.kill_pane(pane_id)
            except (TmuxError, OSError) as exc:
                return [f"kill_pane {pane_id} failed: {exc}"]
        return []

    def _confirm_retiring_pane(
        self, presence: Mapping[str, Any] | None, edge_id: str
    ) -> bool:
        if presence is None or presence["ended_at"] is not None:
            return False
        if self._presence_confirmed(presence, self._tmux):
            return True
        self._expire_presence(presence, self._tmux, keep_edge=edge_id)
        return False

    def _end_presence_after_pane_close(self, presence: Mapping[str, Any]) -> list[str]:
        try:
            status = _presence_status(presence, self._tmux)
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return [exc.message]
        if status in {"live", "identity-mismatch"}:
            return [f"pane {presence['tmux_pane']} is still open"]
        if not presence["ended_at"]:
            self.store.end_review_presence(str(presence["presence_id"]), _now_iso())
        return []

    def _record_edge_retirement(self, edge_id: str, reason: str) -> None:
        self.store.retire_edge(edge_id, _now_iso(), reason)
        self._notify_change()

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
            cleanup_errors = self._finish_bound_review(
                start,
                self._failed_bound_review(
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
        with self._binding_lock(edge["supervisee_presence_id"]):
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
            self._watch_binding(remaining[0])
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
        if tool_name == "Bash":
            target_path = (
                _extract_target_path({"cwd": (payload_json or {}).get("cwd")})
                or target_path
            )
        entry = self.permission_coordinator.register_pending(
            request_id,
            presence_id=resolved_presence,
            edge_id=resolved_edge,
            tool_name=tool_name,
            target_path=target_path,
            tool_args=tool_input,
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
        presence = self._require_live_presence(resolved_presence)
        self._await_held_permission(
            entry,
            presence=presence,
            request_id=request_id,
            hold_timeout=hold_timeout,
        )
        if (
            presence["harness"] == "claude"
            and self.permission_coordinator.expire(request_id)
            and self._reminder_edge_active(resolved_edge)
        ):
            self._record_resolved_event(
                producer_key=f"hold_ended:{producer_key}",
                kind="error",
                resolved_presence=resolved_presence,
                edge_id=resolved_edge,
                payload_json={"request_id": request_id},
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

    def _watch_agy_ask_dialog(self, call: AgyPendingToolCall, timeout: float) -> None:
        with self._agy_watch_lock:
            now = time.monotonic()
            self._agy_watches.setdefault(call.producer_key, (call, now + timeout, now))
            if self._agy_poller is None or not self._agy_poller.is_alive():
                self._agy_poller = threading.Thread(
                    target=self._poll_agy_dialogs, daemon=True
                )
                self._agy_poller.start()

    def _poll_agy_dialogs(self) -> None:
        """Retry failed checks once a second, reporting once per watched occurrence."""
        reported: set[str] = set()
        while True:
            with self._agy_watch_lock:
                watches = list(self._agy_watches.values())
            for call, deadline, due in watches:
                now = time.monotonic()
                if now < due:
                    continue
                delay = self._agy_retry_delay(call, now >= deadline, reported)
                with self._agy_watch_lock:
                    if delay is None:
                        reported.discard(call.producer_key)
                        self._agy_watches.pop(call.producer_key, None)
                        if not self._agy_watches:
                            self._agy_poller = None
                            return
                    else:
                        self._agy_watches[call.producer_key] = (
                            call,
                            deadline,
                            now + delay,
                        )
            time.sleep(0.1)

    def _agy_retry_delay(
        self, call: AgyPendingToolCall, expired: bool, reported: set[str]
    ) -> float | None:
        """Isolate each check so a failing call cannot stop its siblings."""
        try:
            if self._poll_agy_call(call, expired):
                return None
        except Exception:
            if call.producer_key not in reported:
                _LOGGER.exception(
                    "Cannot check Antigravity request %s, retrying", call.producer_key
                )
                reported.add(call.producer_key)
            return 1.0
        return 1.0 if expired else 0.1

    def _poll_agy_call(self, call: AgyPendingToolCall, expired: bool) -> bool:
        adapter = self.adapters["agy"]
        coordinator = adapter.approval_coordinator
        if (
            call.state != "open"
            or call.answered
            or coordinator.get(call.tool_call_id) is not call
        ):
            return True
        if self._resolve_active_edge_for_supervisee(call.presence_id) != call.edge_id:
            self._clear_stale_agy_call(call)
            return True
        if not expired or not call.forced:
            try:
                if not adapter.is_dialog_open(call.pane_id):
                    return False
            except OSError, TmuxError:
                _LOGGER.debug("Cannot observe Antigravity prompt", exc_info=True)
                return False
        self._publish_agy_call(call)
        return True

    def _publish_agy_call(self, call: AgyPendingToolCall) -> None:
        def publish() -> None:
            call.awaiting_dialog = False
            if call.edge_id is not None:
                self._record_resolved_event(
                    producer_key=call.producer_key,
                    resolved_presence=call.presence_id,
                    edge_id=call.edge_id,
                    kind="permission_request",
                    payload_json=call.to_summary(),
                )

        with self._binding_lock(call.presence_id):
            if call.answered:
                return
            if (
                self._resolve_active_edge_for_supervisee(call.presence_id)
                != call.edge_id
            ):
                self._clear_stale_agy_call(call)
                return
            if self.adapters["agy"].approval_coordinator.apply_to_current(
                call, publish
            ):
                self._notify_change()

    def _clear_stale_agy_call(self, call: AgyPendingToolCall) -> None:
        coordinator = self.adapters["agy"].approval_coordinator
        if coordinator.apply_to_current(
            call, lambda: coordinator.clear_call(call.tool_call_id)
        ):
            self._notify_change()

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
        approver_output: dict[str, Any] | None = None,
        wait_for_dialog: bool = True,
        poll_timeout: float = 3.0,
    ) -> dict[str, Any]:
        """Track identifiable agy approvals and route them to their owner."""
        resolved_presence = self._resolve_presence_id(
            presence_id, vendor_session_id=conversation_id, tmux_pane=tmux_pane
        )
        agy_adapter = self.adapters.get("agy")
        coordinator = getattr(agy_adapter, "approval_coordinator", None)
        if resolved_presence is None or agy_adapter is None or coordinator is None:
            return {"bound": False, "action": "noop"}
        presence = self._require_agy_presence(resolved_presence, tmux_pane)
        args_map = dict(tool_args or {})
        target_path = _extract_target_path(
            rewritten_args if rewritten_args is not None else args_map
        )
        with self._binding_lock(resolved_presence):
            if coordinator.moved_on(resolved_presence, conversation_id, tool_call_id):
                self._notify_change()
            edge_id = self._resolve_active_edge_for_supervisee(resolved_presence)
            if edge_id is None and effective_decision != "ask":
                return {"bound": False, "action": "noop"}
            if effective_decision == "deny":
                return {"bound": True, "action": "denied_by_approver"}
            covered = (
                edge_id is not None
                and effective_decision == "ask"
                and self._has_covering_approval_mandate(edge_id, target_path)
            )
            escalated = effective_decision == "ask" and not covered
            call = coordinator.open_call(
                covered=covered,
                awaiting_dialog=(
                    (approver_output or {}).get("decision") != "force_ask"
                    if edge_id is None
                    else None
                ),
                escalated_to_human=escalated,
                tool_call_id=tool_call_id,
                conversation_id=conversation_id,
                presence_id=resolved_presence,
                edge_id=edge_id,
                pane_id=presence["tmux_pane"],
                tool_name=tool_name,
                tool_args=args_map,
                effective_decision=effective_decision,
                rewritten_args=rewritten_args,
                approver_output=approver_output,
                target_path=target_path,
            )
            if escalated and not call.awaiting_dialog:
                self._notify_change()
        return self._route_agy_call(
            call,
            covered=covered,
            wait_for_dialog=wait_for_dialog,
            poll_timeout=poll_timeout,
        )

    def _route_agy_call(
        self,
        call: AgyPendingToolCall,
        *,
        covered: bool,
        wait_for_dialog: bool,
        poll_timeout: float,
    ) -> dict[str, Any]:
        edge_id = call.edge_id
        result = {"bound": edge_id is not None, "edge_id": edge_id}
        if call.effective_decision == "allow":
            threading.Thread(
                target=self.adapters["agy"].auto_settle_allowed_call,
                args=(call,),
                kwargs={"poll_timeout": poll_timeout},
                daemon=True,
            ).start()
            return result | {"action": "server_auto_settle"}
        if covered:
            if call.forced and not wait_for_dialog:
                self._publish_agy_call(call)
            else:
                self._watch_agy_ask_dialog(call, poll_timeout)
            return result | {"action": "supervisor_wake"}
        if call.awaiting_dialog:
            self._watch_agy_ask_dialog(call, poll_timeout)
        return result | {"action": "escalate_human"}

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
        if cleared:
            self._notify_change()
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
                include_unbound=bool(params.get("include_unbound", False)),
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
            or call.awaiting_dialog
            or params.get("presence_id", call.presence_id) != call.presence_id
            or params.get("edge_id", call.edge_id) != call.edge_id
        ):
            raise ProtocolError(ErrorCode.REFUSED, "agy escalation no longer matches")
        return _adapter_result_to_dict(
            self._approve_agy_for_human(call, str(params["decision"]))
        )

    @contextlib.contextmanager
    def _agy_human_input_context(self, call: AgyPendingToolCall) -> Iterator[None]:
        with self._binding_lock(call.presence_id):
            if call.edge_id not in (
                self._active_binding_ids(call.presence_id) or {None}
            ):
                raise ProtocolError(ErrorCode.REFUSED, "agy approval binding changed")
            yield

    def _require_agy_presence(
        self, presence_id: str, pane_id: str | None
    ) -> dict[str, Any]:
        presence = self._require_live_presence(presence_id)
        if presence["harness"] != "agy" or (
            pane_id and presence["tmux_pane"] != pane_id
        ):
            raise ProtocolError(ErrorCode.REFUSED, "agy approval presence changed")
        return presence

    def _approve_agy_for_human(
        self, call: AgyPendingToolCall, decision: str
    ) -> AdapterResult:
        presence = self._require_agy_presence(call.presence_id, call.pane_id)
        return self._require_adapter("agy").approve(
            presence,
            request_id=call.tool_call_id,
            decision=decision,
            human_override=True,
            expected_call=call,
            input_context=self._agy_human_input_context(call),
            on_approval_change=self._notify_change,
        )

    def _human_answer_agy_approval(
        self, presence_id: str, request_id: str, decision: str
    ) -> dict[str, Any]:
        coordinator = self._require_adapter("agy").approval_coordinator
        occurrence = coordinator.human_occurrence(request_id)
        if occurrence is None:
            raise ProtocolError(ErrorCode.NOT_FOUND, "unknown agy approval occurrence")
        owner, call = occurrence
        if owner != presence_id:
            raise ProtocolError(
                ErrorCode.REFUSED, "agy approval belongs to another presence"
            )
        if call is None or call.state != "open":
            return {
                "settled": False,
                "status": "already_settled",
                "message": "agy approval occurrence was replaced or cleared",
            }
        result = self._approve_agy_for_human(call, decision)
        if result.status == "already_settled":
            return {
                "settled": False,
                "status": result.status,
                "message": result.message,
            }
        if not result.ok:
            raise ProtocolError(
                ErrorCode(result.error_code or ErrorCode.REFUSED.value),
                result.message or "agy approval refused",
            )
        return {
            **result.payload,
            "settled": True,
            "status": result.status,
            "request_id": request_id,
        }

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
            result = dict(end["payload_json"])
            cleanup = self.store.get_event_by_producer_key(
                f"bound-review:cleanup:{edge_id}"
            )
            if cleanup is not None:
                result["cleanup_errors"] = cleanup["payload_json"]["cleanup_errors"]
            return result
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

    def _close_review_pane(self, worker: Mapping[str, Any]) -> None:
        tmux = self._tmux
        if self._presence_confirmed(worker, tmux):
            try:
                tmux.kill_pane(str(worker["tmux_pane"]))
            except TmuxError:
                # A pane may finish between the identity check and kill.
                if self._presence_confirmed(worker, tmux):
                    raise

    def _cleanup_bound_review(self, start: Mapping[str, Any]) -> list[str]:
        worker_id = str(start["presence_id"])
        worker = self.store.get_presence(worker_id)
        if worker is None:
            return []
        payload = start["payload_json"]
        parent = Path(worker["project_realpath"]).parent
        output = Path(payload["output_dir"])
        staging = Path(payload["review"]["staging_dir"])
        cleanup_errors: list[str] = []
        try:
            output_matches = output.parent == parent and output.name.startswith(
                "denubis-review-output-"
            )
            if payload.get("owns_pane_group"):
                if not output_matches:
                    raise ProcessCleanupError(
                        f"invalid bound reviewer output: {output}"
                    )
                stop_bound_reviewer(
                    self._process_owner,
                    output,
                    close_confirmed=lambda: self._close_review_pane(worker),
                )
            else:
                self._close_review_pane(worker)
        except (ProcessCleanupError, ProtocolError, TmuxError, OSError) as exc:
            cleanup_errors.append(str(exc))
        else:
            if output_matches:
                shutil.rmtree(output, ignore_errors=True)
            if staging.parent == parent and staging.name.startswith("denubis-review-"):
                shutil.rmtree(staging, ignore_errors=True)
        now = _now_iso()
        edge_id = str(start["edge_id"])
        if cleanup_errors:
            self.store.create_event_or_get(
                {
                    "event_id": str(uuid.uuid7()),
                    "producer_key": f"bound-review:cleanup:{edge_id}",
                    "presence_id": worker_id,
                    "edge_id": edge_id,
                    "kind": "error",
                    "payload_json": {"cleanup_errors": cleanup_errors},
                    "received_at": now,
                    "delivered_to_supervisor_at": now,
                }
            )
        self.store.end_review_presence(worker_id, now)
        self.store.retire_edge(edge_id, now, "review_pass_finished")
        if changes := _pane_changes.get():
            if worker["ended_at"] is None:
                changes.ended[worker_id] = None
            changes.retired[edge_id] = None
        self._notify_change()
        return cleanup_errors

    def _finish_bound_review(
        self, start: Mapping[str, Any], outcome: Mapping[str, Any], *, wake: bool = True
    ) -> list[str]:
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
                "wake_suppressed": not wake,
                "received_at": _now_iso(),
                "delivered_to_supervisor_at": None,
            }
            created = self.store.finish_review_event(event, returned)
            cleanup_errors = self._cleanup_bound_review(start)
        for error in cleanup_errors:
            _LOGGER.warning("bound review %s cleanup: %s", edge_id, error)
        if created and wake:
            self._schedule_push_wake(event)
        return cleanup_errors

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
            raw = reviewer.wait(self._tmux, timeout=timeout)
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
        tmux = self._tmux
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
            staging_parent=self._review_staging_root,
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
            reviewer = self._bound_reviewer_spawner(
                tmux,
                str(caller["tmux_window"]),
                reviewer_harness,
                staging,
                review_prompt,
                model=model,
                effort=effort,
                process_owner=self._process_owner,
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
            if reviewer.owner_record is not None:
                self._process_owner.set_external_presence(
                    reviewer.owner_record,
                    str(worker["presence_id"]),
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
                    "received_at": now,
                    "delivered_to_supervisor_at": now,
                    "payload_json": {
                        "review": initial,
                        "output_dir": str(reviewer.output_dir.resolve()),
                        "owns_pane_group": reviewer.owner_record is not None,
                    },
                }
            )
        except BaseException:
            self._cleanup_unstarted_review(reviewer, staging)
            if worker is not None:
                self.store.end_review_presence(str(worker["presence_id"]), _now_iso())
            if edge is not None:
                self.store.retire_edge(
                    str(edge["edge_id"]), _now_iso(), "review_start_failed"
                )
            raise
        return self._launch_bound_review(start, reviewer, timeout=timeout)

    def _cleanup_unstarted_review(
        self, reviewer: BoundReviewer | None, staging: Path
    ) -> None:
        if reviewer is not None:
            try:
                if reviewer.owner_record is not None:
                    stop_bound_reviewer(self._process_owner, reviewer.output_dir)
                else:
                    self._tmux.kill_pane(reviewer.pane_id)
            except (ProcessCleanupError, TmuxError, OSError) as exc:
                _LOGGER.warning("bound review %s cleanup: %s", reviewer.pane_id, exc)
                return
            shutil.rmtree(reviewer.output_dir, ignore_errors=True)
        shutil.rmtree(staging, ignore_errors=True)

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
                process_owner=self._process_owner,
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
            event, created = self.store.create_event_or_get(
                {
                    "event_id": pass_id,
                    "producer_key": f"unbound-review:{pass_id}",
                    "presence_id": supervisor_presence_id,
                    "edge_id": None,
                    "kind": "completion",
                    "payload_json": {"edge_id": edge_id},
                    "received_at": _now_iso(),
                    "delivered_to_supervisor_at": None,
                }
            )
            if created:
                self._schedule_push_wake(event)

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
            source_root,
            include=include,
            include_confirmed=include_confirmed,
            staging_parent=self._review_staging_root,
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

    @staticmethod
    def _review_settings(
        reviewer_harness: str, adapter: Any, params: Mapping[str, Any]
    ) -> tuple[str | None, str | None]:
        """The reviewer's model and effort; None leaves the harness's own setting."""
        model = params.get("target_model") or params.get("model")
        effort = params.get("effort")
        if reviewer_harness != "codex":
            return model, effort
        try:
            return adapter.launch_settings(model, effort)
        except LaunchSettingsError as exc:
            raise ProtocolError(ErrorCode.REFUSED, str(exc)) from exc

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
        adapter = self._require_adapter(reviewer_harness)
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
        model, effort = self._review_settings(reviewer_harness, adapter, params)
        try:
            if self.review_pass_runner is None and not wait_sync:
                if caller is not None:
                    with self._bound_review_lock:
                        return self._start_bound_review(
                            caller,
                            reviewer_harness=reviewer_harness,
                            source_root=source_root,
                            prompt=str(params.get("prompt", "")),
                            model=model,
                            effort=effort,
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
                    model=model,
                    effort=effort,
                    include=tuple(params.get("paths") or ()),
                    include_confirmed=bool(params.get("include_confirmed", False)),
                    supervisor_presence_id=(
                        str(caller["presence_id"]) if caller is not None else None
                    ),
                    timeout=timeout,
                )
            runner = self.review_pass_runner or partial(
                run_review_pass,
                staging_parent=self._review_staging_root,
                process_owner=self._process_owner,
            )
            result = runner(
                supervisor_harness=supervisor_harness,
                reviewer_harness=reviewer_harness,
                source_root=source_root,
                target_window=target_window,
                prompt=str(params.get("prompt", "")),
                model=model,
                effort=effort,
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
        self, *, tmux: TmuxController | None = None, skip_unavailable: bool = False
    ) -> dict[str, Any]:
        """End presences with confirmed pane loss or identity mismatch."""
        changes = _PaneChanges()
        with _pane_changes.set(changes):
            self._scan_presences(
                tmux or self._tmux, repair=True, skip_unavailable=skip_unavailable
            )
        return {"retired_edges": list(changes.retired)}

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
            self.store.end_review_presence(presence_id, _now_iso())
            edges = [
                edge
                for edge in self.store.list_active_edges()
                if edge["edge_id"] != keep_edge
                and presence_id
                in (edge["supervisee_presence_id"], edge["supervisor_presence_id"])
            ]
        for edge in edges:
            self._retire_vanished_pane(edge, presence_id, tmux)
        if changes := _pane_changes.get():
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
            self._record_edge_retirement(edge_id, "pane_gone")
        if (
            edge["supervisee_presence_id"] == presence_id
            and self._bound_review_start(edge_id) is None
        ):
            self._record_pane_gone_crash(edge, tmux)

    def _record_pane_gone_crash(
        self, edge: Mapping[str, Any], tmux: TmuxController
    ) -> None:
        supervisor = self.store.get_presence(str(edge["supervisor_presence_id"]))
        if supervisor is None or supervisor["ended_at"] is not None:
            return
        try:
            if not self._presence_confirmed(supervisor, tmux):
                return
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            # The delivery worker retries transient tmux failures.
        edge_id = str(edge["edge_id"])
        self._record_resolved_event(
            producer_key=f"pane_gone:{edge_id}",
            resolved_presence=str(edge["supervisee_presence_id"]),
            edge_id=edge_id,
            kind="crash",
            payload_json={"reason": "pane_gone"},
        )

    @property
    def rpc_verbs(self) -> tuple[str, ...]:
        """Return the verbs accepted by the request dispatcher."""
        return tuple(self._rpc_handlers(None))

    def _rpc_handlers(
        self, caller_presence_id: str | None
    ) -> dict[str, Callable[[dict[str, Any]], dict[str, Any]]]:
        return {
            "ping": lambda _p: {"daemon_epoch": self.daemon_epoch, "status": "ok"},
            "status": lambda _p: {
                "daemon_epoch": self.daemon_epoch,
                "presences": self.store.list_active_presences(),
                "supervisor_instances": self.store.list_active_supervisor_instances(),
                "active_edges": self.store.list_active_edges(),
                "wake_failures": self._wakes.failures(),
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
            "send_presence_message": lambda p: self.send_presence_message(**p),
            "read_presence_replies": lambda p: self.read_presence_replies(**p),
            "wait_presence_event": lambda p: self.wait_presence_event(**p),
            "list_human_approvals": lambda p: self.list_human_approvals(**p),
            "human_answer_approval": lambda p: self.human_answer_approval(**p),
            "wait_event": lambda p: self.wait_event(**p),
            "tail_edge": self._handle_tail_edge,
            "doctor": lambda p: self.doctor(**p),
            "list_workers": lambda _p: self.list_workers(caller_presence_id),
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

    def _dispatch_rpc(
        self,
        method: str,
        params: dict[str, Any],
        *,
        caller_presence_id: str | None = None,
    ) -> dict[str, Any]:
        handler = self._rpc_handlers(caller_presence_id).get(method)
        if handler is None:
            raise ProtocolError(ErrorCode.INVALID_REQUEST, f"unknown method: {method}")
        return handler(params)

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
            presence = self._live_presence(str(edge["supervisee_presence_id"]))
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

    def _with_request_evidence(
        self,
        edge: Mapping[str, Any],
        worker: Mapping[str, Any],
        pending: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if worker["harness"] != "codex":
            return pending
        result = [_codex_request_evidence(req) for req in pending]
        session = worker.get("vendor_session_id")
        if not session:
            return result
        owned = [
            req
            for req in result
            if req.get("turn_id")
            and req.get("thread_id") == session
            and self._request_on_edge(req, worker, edge["edge_id"])
        ]
        for turn in {r["turn_id"] for r in owned}:
            events = self.store.list_events_for_edge(
                edge["edge_id"], limit=None, permission_turn=turn
            )
            observed = [e for e in events if e["presence_id"] == worker["presence_id"]]
            _match_hook_evidence(
                [r for r in owned if r["turn_id"] == turn], observed, session
            )
        return result

    def _pending_details(
        self,
        adapter: Any,
        presence: dict[str, Any],
        edge: Mapping[str, Any],
        *,
        readable: bool = False,
    ) -> dict[str, Any]:
        if presence["presence_id"] in self._outages:
            adapter.watch_bound_worker(presence)
            if not adapter.has_live_subscription(presence):
                return {"lost_sight": True, "pending_approvals": []}
            self._watch_result(presence, True)
        query = getattr(adapter, "pending_approvals", None)
        if readable:
            query = getattr(adapter, "pending_for_listing", query)
        if not callable(query):
            return {}
        ok, payload, error = _safe_adapter_query(query, presence)
        if not ok:
            return {"live_error": error} if error else {}
        return {
            "pending_approvals": self._with_request_evidence(
                edge,
                presence,
                [
                    req
                    for req in payload.get("pending", [])
                    if self._request_on_edge(req, presence, edge["edge_id"])
                ],
            )
        }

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
        extra.update(self._pending_details(adapter, presence, edge, readable=readable))
        if "live_error" in extra:
            errors.append(extra["live_error"])
        check_fn = getattr(adapter, "check_presence", None)
        if callable(check_fn):
            ok, payload, err = _safe_adapter_query(check_fn, presence)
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

    def _request_on_edge(
        self, req: dict[str, Any], worker: Mapping[str, Any], edge_id: str
    ) -> bool:
        if worker["harness"] == "codex":
            return self._codex_permission_edge(worker, req) == edge_id
        return req.get("edge_id", edge_id) == edge_id

    def _worker_pending(
        self, worker: dict[str, Any], adapter: Any
    ) -> tuple[list[dict[str, Any]], str | None]:
        try:
            if not self._presence_confirmed(worker, self._tmux):
                return [], "worker pane missing or replaced"
        except ProtocolError as exc:
            return [], str(exc)
        query = getattr(adapter, "pending_for_listing", None) or getattr(
            adapter, "pending_approvals", None
        )
        if query is None:
            return [], "pending approvals unavailable"
        _, payload, error = _safe_adapter_query(query, worker)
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
        if worker["presence_id"] in self._outages:
            return dict(row, state="lost_sight")
        pending, error = self._worker_pending(worker, adapter)
        if error:
            return dict(row, error=error)
        if pending and harness == "codex":
            row["state"] = "waiting"
        pending = [
            req for req in pending if self._request_on_edge(req, worker, edge_id)
        ]
        if pending:
            pending = self._with_request_evidence(edge, worker, pending)
            return dict(
                row,
                state="waiting",
                requests=[
                    listing_request(req, _request_answer(req, grants, harness), harness)
                    for req in pending
                ],
            )
        return (
            row
            if row["state"] == "waiting"
            else self._worker_status(row, adapter, worker)
        )

    @staticmethod
    def _worker_status(
        row: dict[str, Any], adapter: Any, worker: dict[str, Any]
    ) -> dict[str, Any]:
        _, info, error = _safe_adapter_query(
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
            live = self._observe_tmux_pane(pane, self._tmux)
            if live and live.matches_presence(row | {"pid": live.pane_pid}):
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
                    self._request_on_edge(req, worker, sibling.edge_id)
                    for req in pending(worker)
                )
            ):
                recorded += 1
            else:
                unknown.append(sibling)
        return recorded + self._probe_unknown_siblings(unknown, deadline)

    def _probe_unknown_siblings(self, workers: list[_Sibling], deadline: float) -> int:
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

    def _probe_sibling(self, sibling: _Sibling, result: Future[bool]) -> None:
        try:
            result.set_result(self._sibling_waiting(sibling))
        except Exception:
            _LOGGER.exception("Sibling state unknown for edge %s", sibling.edge_id)
            result.set_result(False)
        finally:
            self._sibling_slots.release()

    def _sibling_waiting(self, sibling: _Sibling) -> bool:
        worker = sibling.worker
        harness = worker["harness"]
        adapter = self.adapters.get(harness)
        pending, error = self._worker_pending(worker, adapter)
        if error or pending or harness != "codex":
            return not error and any(
                self._request_on_edge(req, worker, sibling.edge_id) for req in pending
            )
        # A status flag alone cannot identify one of several bindings.
        bindings = self.store.list_active_edges_for_supervisee(worker["presence_id"])
        return (
            len(bindings) == 1
            and bindings[0]["edge_id"] == sibling.edge_id
            and self._worker_status({"state": "unknown"}, adapter, worker)["state"]
            == "waiting"
        )

    def _inspection_request(
        self,
        edge_id: str,
        worker: dict[str, Any],
        req: dict[str, Any],
        grants: list[dict[str, Any]],
    ) -> dict[str, Any]:
        details = self._pending_permission(req, worker, grants)
        if worker["harness"] == "codex":
            event = self.store.get_event_by_producer_key(
                self._offer_key(worker, req, edge_id)
            )
        elif worker["harness"] == "agy":
            key = req.get("agy_key")
            if key is None:
                call = self.adapters["agy"].approval_coordinator.get(req["request_id"])
                key = call.producer_key if call else None
            event = self.store.get_event_by_producer_key(key) if key else None
        else:
            events = self.store.list_events_for_edge(
                edge_id, limit=1, permission_id=req["request_id"]
            )
            event = next(iter(events), None)
        if event:
            details["event_id"] = event["event_id"]
        return details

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
                    "state": _inactive_reason(g) or "live",
                }
                for g in grants
            ],
        }
        if edge.get("retired_at"):
            return result
        live = self._query_live_supervisee(edge, readable=True)
        if "pending_approvals" in live:
            live["pending_approvals"] = [
                self._inspection_request(edge["edge_id"], worker, req, grants)
                for req in live["pending_approvals"]
            ]
        return result | live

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
        edge = self._require_active_edge(edge_id, allow_unverified=True)
        result: dict[str, Any] = {
            "events": self.store.list_events_for_edge(edge_id, limit=limit)
        }
        if edge["supervisee_harness"] == "agy":
            result["pending_approvals"] = self._handle_list_pending_agy_approvals(
                {"edge_id": edge_id}
            )["pending"]
        live = self._live_supervisee(edge)
        if live is not None:
            adapter, presence = live
            if edge["supervisee_harness"] == "codex":
                result.update(self._pending_details(adapter, presence, edge))
            tail = getattr(adapter, "tail", None)
            if callable(tail):
                ok, payload, error = _safe_adapter_query(tail, presence, limit=limit)
                items = payload.get("items")
                if ok and isinstance(items, list):
                    result["items"] = items
                elif error:
                    result["live_error"] = error
        return result

    def _diagnostic_caller(self, request: Request) -> str | None:
        if request.caller_presence_id:
            return request.caller_presence_id
        params = request.params
        session = params.get("caller_vendor_session_id") or params.get(
            "vendor_session_id"
        )
        pane = params.get("caller_tmux_pane") or params.get("tmux_pane")
        if session:
            presence = self.store.find_active_presence(vendor_session_id=session)
            if presence:
                return str(presence["presence_id"])
        if not pane:
            return None
        try:
            return self._listing_caller(None, params)
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return None

    def _listing_caller(
        self, caller: str | None, params: Mapping[str, Any]
    ) -> str | None:
        pane = params.get("caller_tmux_pane") or params.get("tmux_pane")
        session = params.get("caller_vendor_session_id") or params.get(
            "vendor_session_id"
        )
        presence = None
        if caller:
            presence = self.store.get_presence(caller)
        elif session:
            presence = self.store.find_active_presence(vendor_session_id=str(session))
        if not caller and presence is None and pane:
            observed = self._require_tmux_pane(str(pane))
            presence = self.store.find_active_presence(
                tmux_pane=str(pane), tmux_server_pid=observed.server_pid
            )
        if (
            presence
            and not presence["ended_at"]
            and self._presence_confirmed(presence, self._tmux)
        ):
            return str(presence["presence_id"])
        return None

    def _auto_upsert_caller_presence(
        self,
        params: Mapping[str, Any],
        caller_presence_id: str | None,
    ) -> str | None:
        harness = params.get("caller_harness")
        pane = params.get("caller_tmux_pane")
        vendor_id = params.get("caller_vendor_session_id")
        endpoint_addr = params.get("caller_endpoint_addr")
        if not isinstance(harness, str) or harness not in schema.HARNESSES:
            return caller_presence_id
        if not isinstance(pane, str) and not any((vendor_id, endpoint_addr)):
            return caller_presence_id
        endpoint_kind = str(
            params.get("caller_endpoint_kind")
            or _HARNESS_ENDPOINT_KIND.get(harness, "none")
        )
        cwd = str(params.get("caller_cwd") or ".")
        try:
            upserted = self._register_observed_presence(
                harness=harness,
                project_realpath=os.path.realpath(cwd) if cwd != "." else ".",
                tmux_pane=pane if isinstance(pane, str) else "",
                endpoint_kind=endpoint_kind,
                endpoint_addr=str(endpoint_addr) if endpoint_addr else None,
                vendor_session_id=str(vendor_id) if vendor_id else None,
            )
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return caller_presence_id
        return str(upserted["presence_id"])

    def handle_request_with_context(
        self, request: Request
    ) -> tuple[Response, str | None]:
        """Handle one decoded Request and return (Response, resolved_presence_id)."""
        caller_id: str | None = None
        token = _hook_deadline.set(stop_deadline())
        try:
            if request.method == "doctor":
                caller_id = self._diagnostic_caller(request)
            elif request.method in _TARGET_SCOPED_RPCS:
                # Target metadata must never register or replace the caller.
                caller_id = self._resolve_presence_id(
                    request.caller_presence_id,
                    vendor_session_id=request.params.get("caller_vendor_session_id")
                    or request.params.get("vendor_session_id"),
                    tmux_pane=request.params.get("caller_tmux_pane")
                    or request.params.get("tmux_pane"),
                    allow_unverified=request.method in _READ_ONLY_RPCS,
                )
            elif request.method == "list_workers":
                caller_id = self._listing_caller(
                    request.caller_presence_id, request.params
                )
            else:
                caller_id = self._auto_upsert_caller_presence(
                    request.params,
                    request.caller_presence_id,
                )
                caller_id = self._resolve_presence_id(
                    caller_id,
                    vendor_session_id=request.params.get("vendor_session_id"),
                    tmux_pane=request.params.get("tmux_pane"),
                    allow_unverified=request.method in _READ_ONLY_RPCS,
                )
            self.check_mcp_permission(caller_id, request.method)
            excluded = (
                _AUTO_CALLER_KEYS
                if request.method in _CALLER_METADATA_METHODS
                else _CALLER_METADATA_KEYS
            )
            dispatch_params = {
                key: value
                for key, value in request.params.items()
                if key not in excluded
            }
            pane = request.params.get("caller_tmux_pane")
            if (
                pane
                and caller_id is None
                and request.method in {"spawn_worker", "bind_edge"}
            ):
                dispatch_params.setdefault("tmux_pane", pane)
            result = self._dispatch_rpc(
                request.method,
                dispatch_params,
                caller_presence_id=caller_id,
            )
            resolved_out = (
                str(result["presence_id"])
                if request.method not in _TARGET_SCOPED_RPCS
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
        finally:
            _hook_deadline.reset(token)

    def handle_request(self, request: Request) -> Response:
        """Handle one decoded protocol Request and return a Response."""
        response, _resolved_id = self.handle_request_with_context(request)
        return response
