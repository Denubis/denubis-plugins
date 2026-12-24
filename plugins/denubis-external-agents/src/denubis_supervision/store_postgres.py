"""PostgreSQL supervision store with lazy psycopg imports."""

from __future__ import annotations

import importlib
import json
import time
import uuid
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, LiteralString

from denubis_supervision import schema
from denubis_supervision.event_keys import PENDING_WAKE_SQL, Key
from denubis_supervision.mail_store import MailStore
from denubis_supervision.postgres_addresses import PostgresAddresses
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.schema import migration_instructions
from denubis_supervision.store import (
    WAIT_EVENT_KINDS,
    Sibling,
    SupervisionStore,
    normalize_row,
    stop_key,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Generator, Sequence
    from datetime import datetime

    from denubis_supervision.store import RunField

    type Run = Callable[..., list[dict[str, Any]]]


class PostgresStore(SupervisionStore):
    """Postgres SupervisionStore backed by agent_record (lazy-imports psycopg)."""

    def __init__(self, dsn: str, *, schema_name: str = schema.DEFAULT_SCHEMA) -> None:
        self._dsn = dsn
        self._schema = schema.validate_identifier(schema_name)
        self._psycopg = importlib.import_module("psycopg")
        self.read_errors: tuple[type[Exception], ...] = (OSError, self._psycopg.Error)
        self._dict_row = importlib.import_module("psycopg.rows").dict_row
        self._sql = importlib.import_module("psycopg.sql")
        self._schema_id = self._sql.Identifier(self._schema)
        self.mail = MailStore(self)
        self.addresses = PostgresAddresses(
            self.transaction, self._psycopg.errors.UniqueViolation, self.mail.end
        )

    def _q(self, template: LiteralString) -> Any:
        return self._sql.SQL(template).format(s=self._schema_id)

    def effective_role(self) -> str:
        with self._connect() as conn:
            return str(conn.execute("SELECT current_user").fetchone()["current_user"])

    def _connect(self) -> Any:
        return self._psycopg.Connection[dict[str, Any]].connect(
            self._dsn, autocommit=False, row_factory=self._dict_row
        )

    @contextmanager
    def transaction(self, deadline: float | None = None) -> Generator[Run]:
        """Commit all the statements run here, or none. `{s}` in one is the schema.

        With a `deadline`, a moment of `time.monotonic`, PostgreSQL ends each statement
        that has not finished in the time left when it began.
        """
        limit = "SELECT set_config('statement_timeout', %s, true)"
        with self._connect() as conn:

            def run(statement: LiteralString, **values: object) -> list[dict[str, Any]]:
                try:
                    if deadline is not None:
                        # 0 would mean no limit.
                        left = max(1, int((deadline - time.monotonic()) * 1000))
                        conn.execute(limit, (str(left),))
                    cur = conn.execute(self._q(statement), values)
                except self._psycopg.Error as error:
                    # PostgreSQL's detail quotes the refused row, message and all.
                    raise type(error)(
                        error.diag.message_primary or str(error)
                    ) from None
                return [normalize_row(row) for row in cur] if cur.description else []

            yield run

    def _fetch_one(self, query: Any, params: tuple[Any, ...]) -> dict[str, Any] | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(query, params)
            row = cur.fetchone()
            return normalize_row(row) if row is not None else None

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
            return normalize_row(row) if row is not None else None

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

    def ping_database(self) -> None:
        """Fail closed unless PostgreSQL is reachable and core schema is migrated."""
        missing = schema.missing_versions(self._schema, set(self.database_versions()))
        if missing:
            raise schema.SchemaVersionError(
                f"Schema {self._schema} is missing migrations {missing}. "
                f"Stop the daemon. {migration_instructions(self._dsn, self._schema)}"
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
            return [normalize_row(row) for row in cur.fetchall()]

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
        eff_kind = endpoint_kind if endpoint_kind and endpoint_kind != "none" else None
        eff_pid = pid if pid and pid > 0 else None
        eff_caps = json.dumps(capabilities) if capabilities else None
        row = self._execute_returning_one(
            self._q(
                "UPDATE {s}.participant_presence SET "
                "address = COALESCE(%s::text, address), "
                "vendor_session_id = COALESCE(%s::text, "
                "CASE WHEN NOT %s THEN vendor_session_id END), "
                "endpoint_kind = COALESCE(%s::text, endpoint_kind), "
                "endpoint_addr = COALESCE(%s::text, "
                "CASE WHEN NOT %s THEN endpoint_addr END), "
                "project_realpath = COALESCE(%s::text, project_realpath), "
                "pid = COALESCE(%s::integer, pid), "
                "capabilities = COALESCE(%s::jsonb, capabilities), "
                "seen_at = COALESCE(%s::timestamptz, now()) "
                "WHERE presence_id = %s RETURNING *"
            ),
            (
                address,
                vendor_session_id or None,
                "vendor_session_id" in forget,
                eff_kind,
                endpoint_addr or None,
                "endpoint_addr" in forget,
                project_realpath or None,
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
            return [normalize_row(row) for row in cur.fetchall()]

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
                "tmux_window, supervisee_tmux_window, allow_cross_window, "
                "mandate, allowed_scope"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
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
                record["supervisee_tmux_window"],
                record["allow_cross_window"],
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

    def sibling_workers(self, edge_id: str) -> list[Sibling]:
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
                workers.append(Sibling(sibling, normalize_row(row), pending))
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
            return [normalize_row(row) for row in cur.fetchall()]

    def list_active_edges(self) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT * FROM {s}.supervision_edges "
                    "WHERE retired_at IS NULL ORDER BY created_at DESC"
                )
            )
            return [normalize_row(row) for row in cur.fetchall()]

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
            return [normalize_row(row) for row in cur.fetchall()]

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
            return [normalize_row(row) for row in cur.fetchall()]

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
                return normalize_row(inserted), True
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
            return normalize_row(existing), False

    def _suppress_stop(self, cursor: Any, record: dict[str, Any]) -> bool:
        key = stop_key(record)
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
        if not Key.ADAPTER.matches(record["producer_key"]):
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
            return [normalize_row(row) for row in cur.fetchall()]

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
            return [normalize_row(row) for row in cur.fetchall()]

    def pending_wakes(self, owner: str) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                self._q(
                    "SELECT e.* "
                    + PENDING_WAKE_SQL
                    + "ORDER BY e.received_at, e.event_id"
                ),
                (list(WAIT_EVENT_KINDS), owner, owner),
            )
            return [normalize_row(row) for row in cur.fetchall()]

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
                ).format(s=self._schema_id, pending=self._q(PENDING_WAKE_SQL)),
                (delivered_at, list(WAIT_EVENT_KINDS), owner, owner, event_ids),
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
            (Key.REVIEW.prefix, moment, moment),
        )
