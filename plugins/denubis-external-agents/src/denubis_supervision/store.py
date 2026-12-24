"""Supervision storage protocol and shared row rules."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

# What a registration knows of one run of its program, and not of the pane.
type RunField = Literal["vendor_session_id", "endpoint_addr"]

WAIT_EVENT_KINDS = frozenset(
    {"permission_request", "stop", "completion", "error", "crash"}
)


def _normalize_value(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def normalize_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize Postgres UUID and datetime columns to JSON-safe strings."""
    return {
        key: _normalize_value(value)
        for key, value in row.items()
        if key != "wake_suppressed"
    }


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def parse_dt(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def stop_key(event: Mapping[str, Any]) -> tuple[str, str, str] | None:
    if event["kind"] == "stop" and event.get("edge_id") and event.get("vendor_turn_id"):
        return event["presence_id"], event["edge_id"], event["vendor_turn_id"]
    return None


@dataclass(frozen=True)
class Sibling:
    edge_id: str
    worker: dict[str, Any]
    pending_wake: bool


class Addresses(Protocol):
    """Who can be written to: one address for each conversation of a program.

    A registration that names no conversation has an address that nobody can see.
    """

    def create(self, address: str, harness: str) -> None:
        """Store an address whose conversation is not known yet."""
        ...

    def of_conversation(self, harness: str, conversation: str, spare: str) -> str:
        """Return the conversation's address, which takes mail again if it had ended.

        A conversation without one gets `spare`: a new address, or one that names no
        conversation yet.
        """
        ...

    def end(self, address: str) -> list[str]:
        """Let an address take no more mail, until its conversation is resumed.

        Its open mail closes with it. Return the addresses that waited for an answer
        from it, which will not come.
        """
        ...

    def has_ended(self, harness: str, conversation: str) -> bool:
        """Whether this conversation had an address, and it has ended."""
        ...


class SupervisionStore(Protocol):
    """Storage boundary implemented by InMemoryStore and PostgresStore."""

    read_errors: tuple[type[Exception], ...]
    addresses: Addresses

    def database_versions(self) -> list[int] | None: ...
    def effective_role(self) -> str | None: ...
    def wake_pending(self, event_id: str) -> bool: ...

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
        """Set the values given. Any other stays, unless `forget` names it."""
        ...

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
    def sibling_workers(self, edge_id: str) -> list[Sibling]: ...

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
    def claim_stop_batch(
        self, owner: str, event_ids: list[str], delivered_at: str, *, deadline: float
    ) -> set[str]: ...

    def claim_event_for_supervisor(self, event_id: str, delivered_at: str) -> bool: ...
    def delete_events_ended_before(self, moment: datetime) -> int: ...
