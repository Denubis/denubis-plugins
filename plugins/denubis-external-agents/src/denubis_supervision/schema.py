"""Authoritative agent_record DDL, migrations, roles, and value sets."""

from __future__ import annotations

import importlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from collections.abc import Collection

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

# What the service's role may do with each table. The reader's role may read them all.
_APP_PRIVILEGES: dict[str, str] = {
    "schema_migrations": "SELECT",
    "participants": "SELECT, INSERT, UPDATE",
    "participant_presence": "SELECT, INSERT, UPDATE",
    "supervisor_instances": "SELECT, INSERT, UPDATE",
    "supervision_edges": "SELECT, INSERT, UPDATE",
    "approval_mandates": "SELECT, INSERT, UPDATE",
    "approval_audit": "SELECT, INSERT",
    "dispatches": (
        "SELECT, INSERT, UPDATE (delivery_state, settled_at, vendor_turn_id)"
    ),
    "returns": "SELECT, INSERT, UPDATE",
    "events": "SELECT, INSERT, DELETE, UPDATE (delivered_to_supervisor_at)",
    "mail_messages": (
        "SELECT, INSERT, DELETE, UPDATE (withdrawn_at, withdrawn_by, withdrawn_reason)"
    ),
    "mail_deliveries": (
        "SELECT, INSERT, DELETE, "
        "UPDATE (announced_at, read_at, closed_at, close_reason, sender_told_at)"
    ),
    "mail_list_members": "SELECT, INSERT, DELETE",
}
TABLES: tuple[str, ...] = tuple(_APP_PRIVILEGES)

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def validate_identifier(name: str) -> str:
    if not _IDENT_RE.fullmatch(name):
        raise ValueError(f"invalid SQL identifier: {name!r}")
    return name


@dataclass(frozen=True)
class Migration:
    """One versioned change. `ddl` names the schema `{s}` and doubles other braces."""

    version: int
    name: str
    ddl: str


# The allowed values are written out. A new one in the lists above needs a migration.
_CREATE_RECORD = """\
CREATE TABLE {s}.participants (
    address TEXT PRIMARY KEY CHECK (address ~ '^ag-[a-z2-7]{{10}}$'),
    harness TEXT NOT NULL CHECK (harness IN ('claude', 'codex', 'agy')),
    UNIQUE (address, harness)
);

CREATE TABLE {s}.participant_presence (
    presence_id UUID PRIMARY KEY,
    address TEXT NOT NULL,
    harness TEXT NOT NULL CHECK (harness IN ('claude', 'codex', 'agy')),
    vendor_session_id TEXT,
    project_realpath TEXT NOT NULL,
    tmux_server_pid INTEGER NOT NULL CHECK (tmux_server_pid > 0),
    tmux_window TEXT NOT NULL CHECK (btrim(tmux_window) <> ''),
    tmux_pane TEXT NOT NULL CHECK (btrim(tmux_pane) <> ''),
    pid INTEGER NOT NULL CHECK (pid > 0),
    endpoint_kind TEXT NOT NULL CHECK (
        endpoint_kind IN ('codex_rpc', 'agy_agentapi', 'claude_inbox', 'none')
    ),
    endpoint_addr TEXT,
    capabilities JSONB NOT NULL DEFAULT '[]'::jsonb,
    seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at TIMESTAMPTZ,
    FOREIGN KEY (address, harness)
        REFERENCES {s}.participants (address, harness),
    UNIQUE (presence_id, harness, tmux_server_pid, tmux_window)
);

CREATE TABLE {s}.supervisor_instances (
    instance_id UUID PRIMARY KEY,
    supervisor_presence_id UUID NOT NULL,
    supervisor_harness TEXT NOT NULL CHECK (
        supervisor_harness IN ('claude', 'codex', 'agy')
    ),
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

CREATE TABLE {s}.supervision_edges (
    edge_id UUID PRIMARY KEY,
    instance_id UUID NOT NULL,
    supervisor_presence_id UUID NOT NULL,
    supervisor_harness TEXT NOT NULL CHECK (
        supervisor_harness IN ('claude', 'codex', 'agy')
    ),
    supervisee_presence_id UUID NOT NULL,
    supervisee_harness TEXT NOT NULL CHECK (
        supervisee_harness IN ('claude', 'codex', 'agy')
    ),
    tmux_server_pid INTEGER NOT NULL,
    tmux_window TEXT NOT NULL,
    mandate TEXT NOT NULL CHECK (
        mandate IN ('investigate', 'plan', 'review', 'execute', 'verify')
    ),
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

CREATE TABLE {s}.approval_mandates (
    mandate_id UUID PRIMARY KEY,
    edge_id UUID NOT NULL,
    supervisor_harness TEXT NOT NULL CHECK (
        supervisor_harness IN ('claude', 'codex', 'agy')
    ),
    supervisee_harness TEXT NOT NULL CHECK (
        supervisee_harness IN ('claude', 'codex', 'agy')
    ),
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

CREATE TABLE {s}.approval_audit (
    audit_id UUID PRIMARY KEY,
    mandate_id UUID NOT NULL,
    edge_id UUID NOT NULL,
    request_id UUID NOT NULL,
    vendor_request_id TEXT,
    tool_name TEXT NOT NULL CHECK (btrim(tool_name) <> ''),
    request_summary TEXT NOT NULL,
    task_statement TEXT NOT NULL CHECK (btrim(task_statement) <> ''),
    decision TEXT NOT NULL CHECK (decision IN ('accept', 'decline', 'escalate')),
    one_line_reason TEXT NOT NULL CHECK (btrim(one_line_reason) <> ''),
    post_approval_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (mandate_id, edge_id)
        REFERENCES {s}.approval_mandates (mandate_id, edge_id)
);

CREATE TABLE {s}.dispatches (
    dispatch_id UUID PRIMARY KEY,
    edge_id UUID NOT NULL REFERENCES {s}.supervision_edges (edge_id),
    mandate TEXT NOT NULL CHECK (
        mandate IN ('investigate', 'plan', 'review', 'execute', 'verify')
    ),
    subject TEXT NOT NULL,
    prompt_text TEXT NOT NULL,
    predecessor_dispatch_id UUID REFERENCES {s}.dispatches (dispatch_id),
    vendor_turn_id TEXT,
    delivery_state TEXT NOT NULL CHECK (
        delivery_state IN ('intended', 'confirmed', 'refused', 'uncertain')
    ),
    settled_at TIMESTAMPTZ
);

CREATE TABLE {s}.returns (
    return_id UUID PRIMARY KEY,
    dispatch_id UUID NOT NULL REFERENCES {s}.dispatches (dispatch_id),
    vendor_turn_id TEXT,
    review_round INTEGER NOT NULL DEFAULT 1 CHECK (review_round >= 1),
    summary TEXT NOT NULL,
    artifact_refs JSONB NOT NULL DEFAULT '[]'::jsonb,
    artifact_manifest_sha256 TEXT NOT NULL
        CHECK (btrim(artifact_manifest_sha256) <> ''),
    review_disposition TEXT NOT NULL DEFAULT 'pending'
        CHECK (
            review_disposition IN ('pending', 'accepted', 'changes_requested', 'halted')
        ),
    demonstrated_gap TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (dispatch_id, review_round),
    CHECK (
        review_disposition <> 'changes_requested'
        OR (demonstrated_gap IS NOT NULL AND btrim(demonstrated_gap) <> '')
    )
);

CREATE TABLE {s}.events (
    event_id UUID PRIMARY KEY,
    producer_key TEXT NOT NULL UNIQUE,
    presence_id UUID NOT NULL REFERENCES {s}.participant_presence (presence_id),
    edge_id UUID REFERENCES {s}.supervision_edges (edge_id),
    kind TEXT NOT NULL CHECK (
        kind IN (
            'session_start', 'stop', 'permission_request', 'completion', 'error',
            'crash'
        )
    ),
    vendor_turn_id TEXT,
    payload_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    delivered_to_supervisor_at TIMESTAMPTZ,
    wake_suppressed BOOLEAN NOT NULL DEFAULT false
);

CREATE UNIQUE INDEX idx_participant_presence_active_pane
    ON {s}.participant_presence (tmux_server_pid, tmux_pane)
    WHERE ended_at IS NULL;

CREATE INDEX idx_supervision_edges_active_supervisee
    ON {s}.supervision_edges (supervisee_presence_id)
    WHERE retired_at IS NULL;

CREATE INDEX idx_supervision_edges_active_supervisor
    ON {s}.supervision_edges (supervisor_presence_id)
    WHERE retired_at IS NULL;

CREATE INDEX idx_supervisor_instances_active_supervisor
    ON {s}.supervisor_instances (supervisor_presence_id)
    WHERE ended_at IS NULL;

CREATE INDEX idx_events_edge_received
    ON {s}.events (edge_id, received_at DESC);

CREATE UNIQUE INDEX idx_events_stop_wake
    ON {s}.events (presence_id, edge_id, vendor_turn_id)
    WHERE kind = 'stop' AND vendor_turn_id <> '' AND NOT wake_suppressed;

CREATE INDEX idx_returns_dispatch
    ON {s}.returns (dispatch_id);
"""

_CROSS_WINDOW_EDGES = """\
ALTER TABLE {s}.supervision_edges
    ADD COLUMN supervisee_tmux_window TEXT,
    ADD COLUMN allow_cross_window BOOLEAN;

UPDATE {s}.supervision_edges
    SET supervisee_tmux_window = tmux_window, allow_cross_window = false;

-- Version 4 let PostgreSQL name the worker foreign key.
DO $$
DECLARE
    worker_fk name;
BEGIN
    SELECT conname INTO STRICT worker_fk FROM pg_constraint
    WHERE conrelid = '{s}.supervision_edges'::regclass
      AND confrelid = '{s}.participant_presence'::regclass
      AND contype = 'f';
    EXECUTE format('ALTER TABLE {s}.supervision_edges DROP CONSTRAINT %I', worker_fk);
END $$;

ALTER TABLE {s}.supervision_edges
    ALTER COLUMN supervisee_tmux_window SET NOT NULL,
    ALTER COLUMN allow_cross_window SET NOT NULL,
    ADD CONSTRAINT supervision_edges_supervisee_presence_fkey
        FOREIGN KEY (supervisee_presence_id, supervisee_harness,
                     tmux_server_pid, supervisee_tmux_window)
        REFERENCES {s}.participant_presence
            (presence_id, harness, tmux_server_pid, tmux_window),
    ADD CONSTRAINT supervision_edges_cross_window_check
        CHECK (allow_cross_window OR tmux_window = supervisee_tmux_window);
"""

_ADD_MAIL = """\
ALTER TABLE {s}.participants
    DROP CONSTRAINT participants_address_check,
    DROP CONSTRAINT participants_harness_check,
    ADD COLUMN conversation_id TEXT CHECK (conversation_id <> ''),
    ADD COLUMN ended_at TIMESTAMPTZ,
    ADD CONSTRAINT participants_harness_check
        CHECK (harness IN ('claude', 'codex', 'agy', 'human')),
    ADD CONSTRAINT participants_address_check CHECK (
        CASE WHEN harness = 'human'
            THEN address = 'human' AND conversation_id IS NULL AND ended_at IS NULL
            ELSE address ~ '^ag-[a-z2-7]{{10}}$'
        END
    ),
    ADD CONSTRAINT participants_conversation_key UNIQUE (harness, conversation_id);

INSERT INTO {s}.participants (address, harness) VALUES ('human', 'human');

-- An address keeps its last conversation, and a conversation its newest address.
WITH latest AS (
    SELECT DISTINCT ON (address)
        address, harness, vendor_session_id, seen_at, presence_id
    FROM {s}.participant_presence
    ORDER BY address, seen_at DESC, presence_id DESC
), kept AS (
    SELECT DISTINCT ON (harness, vendor_session_id) address, vendor_session_id
    FROM latest
    WHERE vendor_session_id <> ''
    ORDER BY harness, vendor_session_id, seen_at DESC, presence_id DESC
)
UPDATE {s}.participants p
SET conversation_id = kept.vendor_session_id
FROM kept
WHERE p.address = kept.address;

UPDATE {s}.participant_presence r
SET address = p.address
FROM {s}.participants p
WHERE r.ended_at IS NULL AND r.address <> p.address
    AND (r.harness, r.vendor_session_id) = (p.harness, p.conversation_id);

CREATE INDEX idx_participant_presence_active_address
    ON {s}.participant_presence (address)
    WHERE ended_at IS NULL;

CREATE TABLE {s}.mail_messages (
    message_id TEXT PRIMARY KEY CHECK (message_id ~ '^m-[a-z2-7]{{8}}$'),
    sender_address TEXT NOT NULL REFERENCES {s}.participants (address),
    sent_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    audience TEXT NOT NULL CHECK (audience IN ('one', 'project', 'list', 'all')),
    audience_name TEXT,
    reply_to TEXT REFERENCES {s}.mail_messages (message_id) ON DELETE SET NULL,
    subject TEXT NOT NULL CHECK (
        char_length(subject) BETWEEN 1 AND 120 AND subject !~ '[[:cntrl:]]'
    ),
    body TEXT NOT NULL CHECK (octet_length(body) <= 16384),
    wants_answer BOOLEAN NOT NULL,
    wakes BOOLEAN NOT NULL,
    withdrawn_at TIMESTAMPTZ,
    withdrawn_by TEXT,
    withdrawn_reason TEXT CHECK (btrim(withdrawn_reason) <> ''),
    CONSTRAINT mail_messages_group_name
        CHECK ((audience IN ('project', 'list')) = (audience_name IS NOT NULL)),
    CONSTRAINT mail_messages_plain_group CHECK (
        audience = 'one' OR (reply_to IS NULL AND NOT wants_answer AND NOT wakes)
    ),
    CONSTRAINT mail_messages_withdrawn_by_check
        CHECK (withdrawn_by IN (sender_address, 'human')),
    CONSTRAINT mail_messages_whole_withdrawal
        CHECK (num_nulls(withdrawn_at, withdrawn_by, withdrawn_reason) IN (0, 3))
);

CREATE INDEX idx_mail_messages_sender ON {s}.mail_messages (sender_address);

CREATE INDEX idx_mail_messages_reply_to
    ON {s}.mail_messages (reply_to)
    WHERE reply_to IS NOT NULL;

CREATE TABLE {s}.mail_deliveries (
    message_id TEXT NOT NULL
        REFERENCES {s}.mail_messages (message_id) ON DELETE CASCADE,
    recipient_address TEXT NOT NULL REFERENCES {s}.participants (address),
    announced_at TIMESTAMPTZ,
    read_at TIMESTAMPTZ,
    closed_at TIMESTAMPTZ,
    close_reason TEXT CHECK (
        close_reason IN ('read', 'answered', 'withdrawn', 'ended')
    ),
    sender_told_at TIMESTAMPTZ,
    PRIMARY KEY (message_id, recipient_address),
    CONSTRAINT mail_deliveries_closed_with_reason
        CHECK ((closed_at IS NULL) = (close_reason IS NULL)),
    CONSTRAINT mail_deliveries_told_of_ending
        CHECK (sender_told_at IS NULL OR COALESCE(close_reason, '') = 'ended')
);

CREATE INDEX idx_mail_deliveries_open
    ON {s}.mail_deliveries (recipient_address)
    WHERE closed_at IS NULL;

CREATE TABLE {s}.mail_list_members (
    list_name TEXT NOT NULL CHECK (list_name ~ '^[a-z0-9-]{{1,40}}$'),
    address TEXT NOT NULL REFERENCES {s}.participants (address)
        CHECK (address <> 'human'),
    PRIMARY KEY (list_name, address)
);

CREATE INDEX idx_mail_list_members_address ON {s}.mail_list_members (address);
"""

# Versions 1 to 3 built records that no longer have an upgrade path.
MIGRATIONS: tuple[Migration, ...] = (
    Migration(4, "create_record", _CREATE_RECORD),
    Migration(5, "explicit_cross_window_supervision_edges", _CROSS_WINDOW_EDGES),
    Migration(6, "add_mail", _ADD_MAIL),
)


def build_grants_ddl(
    schema: str = DEFAULT_SCHEMA,
    *,
    app_role: str = ROLE_APP,
    reader_role: str = ROLE_READER,
    grantees: frozenset[str] | Literal[True] = True,
    tables: Collection[str] = TABLES,
) -> str:
    """Return role grant DDL separating app and reader roles per ADR 0026."""
    s = validate_identifier(schema)
    app = validate_identifier(app_role)
    reader = validate_identifier(reader_role)
    selected = [role for role in (app, reader) if grantees is True or role in grantees]
    if not selected or not tables:
        return ""
    recipients = ", ".join(selected)
    lines = [f"GRANT USAGE ON SCHEMA {s} TO {recipients};"]
    for table in tables:
        if _APP_PRIVILEGES[table] == "SELECT":
            lines.append(f"GRANT SELECT ON {s}.{table} TO {recipients};")
            continue
        if app in selected:
            lines.append(f"GRANT {_APP_PRIVILEGES[table]} ON {s}.{table} TO {app};")
        if reader in selected:
            lines.append(f"GRANT SELECT ON {s}.{table} TO {reader};")
    return "\n".join(lines)


class SchemaVersionError(RuntimeError):
    """The installed daemon cannot use the selected record."""


def migration_instructions(dsn: str, schema_name: str) -> str:
    conninfo = importlib.import_module("psycopg.conninfo")
    params = conninfo.conninfo_to_dict(dsn)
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
        "Password omitted. " if "password" in params or "sslpassword" in params else ""
    )
    return (
        f"{notice}Run from the plugins checkout: "
        "uv run --frozen --all-packages --all-extras "
        f'supervision-migrate --dsn "{quoted}" --schema {schema_name}'
    )


def missing_versions(name: str, applied: set[int]) -> list[int]:
    required = {m.version for m in MIGRATIONS}
    unknown = sorted(applied - required)
    if unknown and unknown[0] < min(required):
        raise SchemaVersionError(
            f"Schema {name} was built by migrations {unknown}, which this version "
            "cannot upgrade. Stop the daemon and follow 'Rebuild the record' in the "
            "denubis-external-agents README."
        )
    if unknown:
        raise SchemaVersionError(
            f"Schema {name} has newer or unrecognised migrations {unknown}. "
            "Install matching supervision software before starting the daemon."
        )
    return sorted(required - applied)


def _existing_tables(cur: Any, name: str) -> set[str]:
    cur.execute(
        "SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname = %s", (name,)
    )
    return {row[0] for row in cur.fetchall()}


def apply_migrations(
    conn_or_dsn: Any,
    *,
    schema: str = DEFAULT_SCHEMA,
    apply_grants: bool | frozenset[str] = False,
) -> list[int]:
    """Apply pending agent_record migrations to a Postgres connection or DSN.

    `apply_grants` covers the tables that this call creates. Older ones keep theirs.

    Lazy-imports `psycopg` only when given a DSN string so `schema.py` remains
    100% importable in stdlib-only environments.
    """
    s = validate_identifier(schema)
    owns_conn = isinstance(conn_or_dsn, str)
    if owns_conn:
        psycopg = importlib.import_module("psycopg")
        conn = psycopg.connect(conn_or_dsn, autocommit=False)
    else:
        conn = conn_or_dsn

    applied: list[int] = []
    pg_sql = importlib.import_module("psycopg.sql")
    schema_id = pg_sql.Identifier(s)
    try:
        with conn.cursor() as cur:
            before = _existing_tables(cur, s)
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
                if migration.version not in pending:
                    continue
                cur.execute(migration.ddl.format(s=s).encode("ascii"))
                cur.execute(
                    pg_sql.SQL(
                        "INSERT INTO {s}.schema_migrations (version, name) "
                        "VALUES (%s, %s)"
                    ).format(s=schema_id),
                    (migration.version, migration.name),
                )
                applied.append(migration.version)
            if apply_grants:
                created = _existing_tables(cur, s) - before
                grants = build_grants_ddl(
                    s,
                    grantees=apply_grants,
                    tables=[table for table in TABLES if table in created],
                )
                cur.execute(grants.encode("ascii"))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()
    return applied
