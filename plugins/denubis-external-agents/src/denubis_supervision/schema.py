"""Authoritative agent_record DDL, migrations, roles, and value sets."""

from __future__ import annotations

import importlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from denubis_supervision.tmux import PaneMembership, TmuxPaneGone, query_pane

if TYPE_CHECKING:
    from collections.abc import Callable

DB_NAME = "agent_record"
DEFAULT_SCHEMA = "public"
ROLE_OWNER = "agent_record_owner"
ROLE_APP = "agent_record_app"
ROLE_READER = "agent_record_reader"

HARNESSES: tuple[str, ...] = ("claude", "codex", "agy")
MANDATES: tuple[str, ...] = ("investigate", "plan", "review", "execute", "verify")
ENDPOINT_KINDS: tuple[str, ...] = ("codex_rpc", "agy_agentapi", "claude_inbox", "none")
APPROVAL_DECISIONS: tuple[str, ...] = ("accept", "decline", "escalate")
DELIVERY_STATES: tuple[str, ...] = ("intended", "confirmed", "refused", "uncertain")
REVIEW_DISPOSITIONS: tuple[str, ...] = (
    "pending",
    "accepted",
    "changes_requested",
    "halted",
)
EVENT_KINDS: tuple[str, ...] = (
    "session_start",
    "stop",
    "permission_request",
    "completion",
    "error",
    "crash",
)

TABLES: tuple[str, ...] = (
    "schema_migrations",
    "participants",
    "participant_presence",
    "supervisor_instances",
    "supervision_edges",
    "approval_mandates",
    "approval_audit",
    "dispatches",
    "returns",
    "events",
)

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _validate_identifier(name: str) -> str:
    if not _IDENT_RE.fullmatch(name):
        raise ValueError(f"invalid SQL identifier: {name!r}")
    return name


def _sql_in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


@dataclass(frozen=True)
class PresenceEnd:
    """One active row ended by a migration."""

    presence_id: str
    reason: str


@dataclass(frozen=True)
class Migration:
    """One versioned DDL migration for agent_record."""

    version: int
    name: str
    apply: Callable[[Any, str, Callable[[str], PaneMembership]], list[PresenceEnd]]


_ROLE_CHECK_TEMPLATE = (
    "  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '__ROLE__') THEN\n"
    "    CREATE ROLE __ROLE__ LOGIN;\n"
    "  END IF;"
)


def build_roles_ddl(
    *,
    owner_role: str = ROLE_OWNER,
    app_role: str = ROLE_APP,
    reader_role: str = ROLE_READER,
) -> str:
    """Return idempotent role creation DDL per ADR 0026."""
    validated = [
        _validate_identifier(role) for role in (owner_role, app_role, reader_role)
    ]
    blocks = [_ROLE_CHECK_TEMPLATE.replace("__ROLE__", role) for role in validated]
    return "\n".join(["DO $$", "BEGIN", *blocks, "END", "$$;"])


def build_schema_ddl(schema: str = DEFAULT_SCHEMA) -> str:
    """Build declarative DDL for agent_record tables, FKs, and CHECK constraints."""
    s = _validate_identifier(schema)
    harnesses = _sql_in(HARNESSES)
    mandates = _sql_in(MANDATES)
    endpoint_kinds = _sql_in(ENDPOINT_KINDS)
    approval_decisions = _sql_in(APPROVAL_DECISIONS)
    delivery_states = _sql_in(DELIVERY_STATES)
    review_dispositions = _sql_in(REVIEW_DISPOSITIONS)
    event_kinds = _sql_in(EVENT_KINDS)

    return f"""\
CREATE TABLE IF NOT EXISTS {s}.schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {s}.participants (
    address TEXT PRIMARY KEY CHECK (address ~ '^ag-[a-z2-7]{{10}}$'),
    harness TEXT NOT NULL CHECK (harness IN ({harnesses})),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at TIMESTAMPTZ,
    UNIQUE (address, harness)
);

CREATE TABLE IF NOT EXISTS {s}.participant_presence (
    presence_id UUID PRIMARY KEY,
    address TEXT NOT NULL,
    harness TEXT NOT NULL CHECK (harness IN ({harnesses})),
    vendor_session_id TEXT,
    project_realpath TEXT NOT NULL,
    tmux_server_pid INTEGER NOT NULL CHECK (tmux_server_pid > 0),
    tmux_window TEXT NOT NULL CHECK (btrim(tmux_window) <> ''),
    tmux_pane TEXT NOT NULL CHECK (btrim(tmux_pane) <> ''),
    pid INTEGER NOT NULL CHECK (pid > 0),
    proc_start BIGINT NOT NULL DEFAULT 0,
    endpoint_kind TEXT NOT NULL CHECK (endpoint_kind IN ({endpoint_kinds})),
    endpoint_addr TEXT,
    capabilities JSONB NOT NULL DEFAULT '[]'::jsonb,
    seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at TIMESTAMPTZ,
    FOREIGN KEY (address, harness)
        REFERENCES {s}.participants (address, harness),
    UNIQUE (presence_id, harness, tmux_server_pid, tmux_window)
);

CREATE TABLE IF NOT EXISTS {s}.supervisor_instances (
    instance_id UUID PRIMARY KEY,
    supervisor_presence_id UUID NOT NULL,
    supervisor_harness TEXT NOT NULL CHECK (supervisor_harness IN ({harnesses})),
    tmux_server_pid INTEGER NOT NULL,
    tmux_window TEXT NOT NULL,
    daemon_epoch INTEGER NOT NULL CHECK (daemon_epoch >= 1),
    granted_by TEXT NOT NULL CHECK (btrim(granted_by) <> ''),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at TIMESTAMPTZ,
    FOREIGN KEY (
        supervisor_presence_id,
        supervisor_harness,
        tmux_server_pid,
        tmux_window
    ) REFERENCES {s}.participant_presence (
        presence_id,
        harness,
        tmux_server_pid,
        tmux_window
    ),
    UNIQUE (
        instance_id,
        supervisor_presence_id,
        supervisor_harness,
        tmux_server_pid,
        tmux_window
    )
);

CREATE TABLE IF NOT EXISTS {s}.supervision_edges (
    edge_id UUID PRIMARY KEY,
    instance_id UUID NOT NULL,
    supervisor_presence_id UUID NOT NULL,
    supervisor_harness TEXT NOT NULL CHECK (supervisor_harness IN ({harnesses})),
    supervisee_presence_id UUID NOT NULL,
    supervisee_harness TEXT NOT NULL CHECK (supervisee_harness IN ({harnesses})),
    tmux_server_pid INTEGER NOT NULL,
    tmux_window TEXT NOT NULL,
    mandate TEXT NOT NULL CHECK (mandate IN ({mandates})),
    allowed_scope TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    retired_at TIMESTAMPTZ,
    retire_reason TEXT,
    CHECK (supervisor_presence_id <> supervisee_presence_id),
    FOREIGN KEY (
        instance_id,
        supervisor_presence_id,
        supervisor_harness,
        tmux_server_pid,
        tmux_window
    ) REFERENCES {s}.supervisor_instances (
        instance_id,
        supervisor_presence_id,
        supervisor_harness,
        tmux_server_pid,
        tmux_window
    ),
    FOREIGN KEY (
        supervisee_presence_id,
        supervisee_harness,
        tmux_server_pid,
        tmux_window
    ) REFERENCES {s}.participant_presence (
        presence_id,
        harness,
        tmux_server_pid,
        tmux_window
    ),
    UNIQUE (edge_id, supervisor_harness, supervisee_harness)
);

CREATE TABLE IF NOT EXISTS {s}.approval_mandates (
    mandate_id UUID PRIMARY KEY,
    edge_id UUID NOT NULL,
    supervisor_harness TEXT NOT NULL CHECK (supervisor_harness IN ({harnesses})),
    supervisee_harness TEXT NOT NULL CHECK (supervisee_harness IN ({harnesses})),
    task_statement TEXT NOT NULL CHECK (btrim(task_statement) <> ''),
    cwd_root TEXT NOT NULL CHECK (btrim(cwd_root) <> ''),
    expires_at TIMESTAMPTZ NOT NULL,
    granted_by TEXT NOT NULL CHECK (btrim(granted_by) <> ''),
    revoked_at TIMESTAMPTZ,
    CHECK (supervisor_harness <> supervisee_harness),
    FOREIGN KEY (edge_id, supervisor_harness, supervisee_harness)
        REFERENCES {s}.supervision_edges (
            edge_id,
            supervisor_harness,
            supervisee_harness
        ),
    UNIQUE (mandate_id, edge_id)
);

CREATE TABLE IF NOT EXISTS {s}.approval_audit (
    audit_id UUID PRIMARY KEY,
    mandate_id UUID NOT NULL,
    edge_id UUID NOT NULL,
    request_id UUID NOT NULL,
    vendor_request_id TEXT,
    tool_name TEXT NOT NULL CHECK (btrim(tool_name) <> ''),
    request_summary TEXT NOT NULL,
    task_statement TEXT NOT NULL CHECK (btrim(task_statement) <> ''),
    decision TEXT NOT NULL CHECK (decision IN ({approval_decisions})),
    one_line_reason TEXT NOT NULL CHECK (btrim(one_line_reason) <> ''),
    post_approval_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (mandate_id, edge_id)
        REFERENCES {s}.approval_mandates (mandate_id, edge_id)
);

CREATE TABLE IF NOT EXISTS {s}.dispatches (
    dispatch_id UUID PRIMARY KEY,
    edge_id UUID NOT NULL REFERENCES {s}.supervision_edges (edge_id),
    mandate TEXT NOT NULL CHECK (mandate IN ({mandates})),
    subject TEXT NOT NULL,
    prompt_text TEXT NOT NULL,
    prompt_sha256 TEXT NOT NULL,
    predecessor_dispatch_id UUID REFERENCES {s}.dispatches (dispatch_id),
    vendor_turn_id TEXT,
    delivery_state TEXT NOT NULL CHECK (delivery_state IN ({delivery_states})),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    settled_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS {s}.returns (
    return_id UUID PRIMARY KEY,
    dispatch_id UUID NOT NULL REFERENCES {s}.dispatches (dispatch_id),
    vendor_turn_id TEXT,
    review_round INTEGER NOT NULL DEFAULT 1 CHECK (review_round >= 1),
    summary TEXT NOT NULL,
    artifact_refs JSONB NOT NULL DEFAULT '[]'::jsonb,
    artifact_manifest_sha256 TEXT NOT NULL
        CHECK (btrim(artifact_manifest_sha256) <> ''),
    review_disposition TEXT NOT NULL DEFAULT 'pending'
        CHECK (review_disposition IN ({review_dispositions})),
    demonstrated_gap TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (dispatch_id, review_round),
    CHECK (
        review_disposition <> 'changes_requested'
        OR (demonstrated_gap IS NOT NULL AND btrim(demonstrated_gap) <> '')
    )
);

CREATE TABLE IF NOT EXISTS {s}.events (
    event_id UUID PRIMARY KEY,
    producer_key TEXT NOT NULL UNIQUE,
    presence_id UUID NOT NULL REFERENCES {s}.participant_presence (presence_id),
    edge_id UUID REFERENCES {s}.supervision_edges (edge_id),
    kind TEXT NOT NULL CHECK (kind IN ({event_kinds})),
    vendor_turn_id TEXT,
    payload_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    delivered_to_supervisor_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_supervision_edges_active_supervisee
    ON {s}.supervision_edges (supervisee_presence_id)
    WHERE retired_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_supervision_edges_active_supervisor
    ON {s}.supervision_edges (supervisor_presence_id)
    WHERE retired_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_supervisor_instances_active_supervisor
    ON {s}.supervisor_instances (supervisor_presence_id)
    WHERE ended_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_events_edge_received
    ON {s}.events (edge_id, received_at DESC);

CREATE INDEX IF NOT EXISTS idx_returns_dispatch
    ON {s}.returns (dispatch_id);
"""


def build_grants_ddl(
    schema: str = DEFAULT_SCHEMA,
    *,
    app_role: str = ROLE_APP,
    reader_role: str = ROLE_READER,
    grantees: frozenset[str] | Literal[True] = True,
) -> str:
    """Return role grant DDL separating app and reader roles per ADR 0026."""
    s = _validate_identifier(schema)
    app = _validate_identifier(app_role)
    reader = _validate_identifier(reader_role)
    mutable_tables = (
        "participants",
        "participant_presence",
        "supervisor_instances",
        "supervision_edges",
        "approval_mandates",
        "returns",
    )
    selected = [role for role in (app, reader) if grantees is True or role in grantees]
    if not selected:
        return ""
    recipients = ", ".join(selected)
    lines = [
        f"GRANT USAGE ON SCHEMA {s} TO {recipients};",
        f"GRANT SELECT ON {s}.schema_migrations TO {recipients};",
    ]
    if app in selected:
        lines.extend(
            [
                *[
                    f"GRANT SELECT, INSERT, UPDATE ON {s}.{table} TO {app};"
                    for table in mutable_tables
                ],
                f"GRANT SELECT, INSERT ON {s}.approval_audit TO {app};",
                (
                    f"GRANT SELECT, INSERT, "
                    f"UPDATE (delivery_state, settled_at, vendor_turn_id) "
                    f"ON {s}.dispatches TO {app};"
                ),
                (
                    f"GRANT SELECT, INSERT, DELETE, "
                    f"UPDATE (delivered_to_supervisor_at) "
                    f"ON {s}.events TO {app};"
                ),
            ]
        )
    if reader in selected:
        lines.extend(
            f"GRANT SELECT ON {s}.{table} TO {reader};"
            for table in TABLES
            if table != "schema_migrations"
        )
    return "\n".join(lines)


def _apply_initial_schema(
    cursor: Any, schema_name: str, _observe: Callable[[str], PaneMembership]
) -> list[PresenceEnd]:
    cursor.execute(build_schema_ddl(schema_name))
    return []


def _active_pane_reason(
    presence: dict[str, Any],
    observe: Callable[[str], PaneMembership],
    confirmed: set[tuple[int, str]],
) -> str | None:
    pane = presence["tmux_pane"]
    try:
        membership = observe(pane)
    except TmuxPaneGone:
        return "unconfirmed_tmux_identity"
    if not membership.matches_presence(presence):
        return "unconfirmed_tmux_identity"
    key = (membership.server_pid, membership.pane_id)
    if key in confirmed:
        return "duplicate_active_pane"
    confirmed.add(key)
    return None


def _apply_active_pane_index(
    cursor: Any, schema_name: str, observe: Callable[[str], PaneMembership]
) -> list[PresenceEnd]:
    sql = importlib.import_module("psycopg.sql")
    identifier = sql.Identifier(schema_name)
    cursor.execute(
        sql.SQL(
            "LOCK TABLE {}.participant_presence IN SHARE ROW EXCLUSIVE MODE"
        ).format(identifier)
    )
    cursor.execute(
        sql.SQL(
            "SELECT presence_id, tmux_server_pid, tmux_window, tmux_pane, pid "
            "FROM {}.participant_presence WHERE ended_at IS NULL "
            "ORDER BY seen_at DESC, presence_id DESC"
        ).format(identifier)
    )
    confirmed: set[tuple[int, str]] = set()
    ended: list[PresenceEnd] = []
    for presence_id, server, window, pane, pid in cursor.fetchall():
        reason = _active_pane_reason(
            {
                "tmux_server_pid": server,
                "tmux_window": window,
                "tmux_pane": pane,
                "pid": pid,
            },
            observe,
            confirmed,
        )
        if reason is not None:
            cursor.execute(
                sql.SQL(
                    "UPDATE {}.participant_presence SET ended_at = now() "
                    "WHERE presence_id = %s"
                ).format(identifier),
                (presence_id,),
            )
            ended.append(PresenceEnd(str(presence_id), reason))
    cursor.execute(
        sql.SQL(
            "CREATE UNIQUE INDEX idx_participant_presence_active_pane "
            "ON {}.participant_presence (tmux_server_pid, tmux_pane) "
            "WHERE ended_at IS NULL"
        ).format(identifier)
    )
    return ended


def _apply_stop_wakes(
    cursor: Any, schema_name: str, _observe: Callable[[str], PaneMembership]
) -> list[PresenceEnd]:
    sql = importlib.import_module("psycopg.sql")
    cursor.execute(
        sql.SQL("""
        ALTER TABLE {s}.events ADD COLUMN wake_suppressed bool NOT NULL DEFAULT false;
        -- The version-2 hotfix used transaction time for both timestamps.
        -- History-only rows must never compete with a pending or delivered owner.
        UPDATE {s}.events SET wake_suppressed = true
        WHERE kind = 'stop' AND edge_id IS NOT NULL AND vendor_turn_id <> ''
          AND delivered_to_supervisor_at = received_at;
        WITH ranked AS (
            SELECT event_id, row_number() OVER (
                PARTITION BY presence_id, edge_id, vendor_turn_id
                ORDER BY delivered_to_supervisor_at NULLS LAST, received_at, event_id
            ) AS position
            FROM {s}.events
            WHERE kind = 'stop' AND edge_id IS NOT NULL AND vendor_turn_id <> ''
              AND NOT wake_suppressed
        )
        UPDATE {s}.events SET wake_suppressed = true
        FROM ranked WHERE events.event_id = ranked.event_id AND ranked.position > 1;
        CREATE UNIQUE INDEX idx_events_stop_wake
            ON {s}.events (presence_id, edge_id, vendor_turn_id)
            WHERE kind = 'stop' AND vendor_turn_id <> '' AND NOT wake_suppressed
    """).format(s=sql.Identifier(schema_name))
    )
    return []


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "initial_agent_record_supervision_core", _apply_initial_schema),
    Migration(2, "one_active_presence_per_tmux_pane", _apply_active_pane_index),
    Migration(3, "one_stop_wake_per_turn", _apply_stop_wakes),
)


class SchemaVersionError(RuntimeError):
    """The installed daemon cannot use the selected record."""


def missing_versions(name: str, applied: set[int]) -> list[int]:
    required = {m.version for m in MIGRATIONS}
    if unknown := applied - required:
        raise SchemaVersionError(
            f"Schema {name} has newer or unrecognised migrations {sorted(unknown)}. "
            "Install matching supervision software before starting the daemon."
        )
    return sorted(required - applied)


def apply_migrations(
    conn_or_dsn: Any,
    *,
    schema: str = DEFAULT_SCHEMA,
    apply_grants: bool | frozenset[str] = False,
    observe: Callable[[str], PaneMembership] = query_pane,
    through_version: int | None = None,
    report_ended: Callable[[PresenceEnd], None] | None = None,
) -> list[int]:
    """Apply pending agent_record migrations to a Postgres connection or DSN.

    Lazy-imports `psycopg` only when given a DSN string so `schema.py` remains
    100% importable in stdlib-only environments.
    """
    s = _validate_identifier(schema)
    owns_conn = isinstance(conn_or_dsn, str)
    if owns_conn:
        psycopg = importlib.import_module("psycopg")
        conn = psycopg.connect(conn_or_dsn, autocommit=False)
    else:
        conn = conn_or_dsn

    applied: list[int] = []
    ended: list[PresenceEnd] = []
    pg_sql = importlib.import_module("psycopg.sql")
    schema_id = pg_sql.Identifier(s)
    try:
        with conn.cursor() as cur:
            cur.execute(
                pg_sql.SQL(
                    "CREATE TABLE IF NOT EXISTS {s}.schema_migrations ("
                    "version INTEGER PRIMARY KEY, "
                    "name TEXT NOT NULL, "
                    "applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
                ).format(s=schema_id)
            )
            cur.execute(
                pg_sql.SQL("SELECT version FROM {s}.schema_migrations").format(
                    s=schema_id
                )
            )
            existing = {row[0] for row in cur.fetchall()}
            pending = missing_versions(s, existing)

            for migration in MIGRATIONS:
                if through_version is not None and migration.version > through_version:
                    break
                if migration.version not in pending:
                    continue
                ended.extend(migration.apply(cur, s, observe))
                cur.execute(
                    pg_sql.SQL(
                        "INSERT INTO {s}.schema_migrations (version, name) "
                        "VALUES (%s, %s)"
                    ).format(s=schema_id),
                    (migration.version, migration.name),
                )
                applied.append(migration.version)
            if apply_grants:
                cur.execute(build_grants_ddl(s, grantees=apply_grants).encode("ascii"))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()
    if report_ended is not None:
        for presence in ended:
            report_ended(presence)
    return applied
