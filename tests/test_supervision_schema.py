from __future__ import annotations

import importlib
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from denubis_supervision import daemon, migrate, schema
from denubis_supervision.service import PostgresStore, SupervisionService
from supervision_fake_tmux import FakeTmux
from supervision_postgres import SUPERUSER, dsn, new_schema


def test_authoritative_value_sets() -> None:
    assert schema.HARNESSES == ("claude", "codex", "agy")
    assert schema.MANDATES == ("investigate", "plan", "review", "execute", "verify")
    assert schema.ENDPOINT_KINDS == (
        "codex_rpc",
        "agy_agentapi",
        "claude_inbox",
        "none",
    )
    assert schema.APPROVAL_DECISIONS == ("accept", "decline", "escalate")
    assert schema.DELIVERY_STATES == ("intended", "confirmed", "refused", "uncertain")
    assert schema.REVIEW_DISPOSITIONS == (
        "pending",
        "accepted",
        "changes_requested",
        "halted",
    )
    assert schema.EVENT_KINDS == (
        "session_start",
        "stop",
        "permission_request",
        "completion",
        "error",
        "crash",
    )


def test_schema_importable_without_psycopg() -> None:
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import importlib\n"
            "import sys\n"
            'assert "psycopg" not in sys.modules, "probe started with psycopg loaded"\n'
            "importlib.import_module(sys.argv[1]).build_grants_ddl('test_s')\n"
            'assert "psycopg" not in sys.modules, "schema import loaded psycopg"\n',
            schema.__name__,
        ],
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr


def test_ddl_contains_declarative_invariants_and_roles() -> None:
    created = schema.MIGRATIONS[0]
    ddl = created.ddl.format(s="agent_s")
    assert "CHECK (supervisor_presence_id <> supervisee_presence_id)" in ddl
    assert "CHECK (supervisor_harness <> supervisee_harness)" in ddl
    assert "task_statement TEXT NOT NULL" in ddl
    assert "cwd_root TEXT NOT NULL" in ddl
    assert "expires_at TIMESTAMPTZ NOT NULL" in ddl
    assert "artifact_manifest_sha256 TEXT NOT NULL" in ddl
    assert "producer_key TEXT NOT NULL UNIQUE" in ddl
    assert "vendor_request_id TEXT," in ddl
    assert "vendor_turn_id TEXT," in ddl
    assert "UNIQUE (mandate_id, edge_id)" in ddl
    assert "UNIQUE (dispatch_id, review_round)" in ddl
    assert "idx_supervision_edges_active_supervisee" in ddl
    assert "idx_supervision_edges_active_supervisor" in ddl
    assert "idx_supervisor_instances_active_supervisor" in ddl
    assert "idx_events_edge_received" in ddl
    assert "idx_returns_dispatch" in ddl

    normalized = " ".join(ddl.split())
    assert (
        "FOREIGN KEY ( instance_id, supervisor_presence_id, supervisor_harness, "
        "tmux_server_pid, tmux_window )" in normalized
    )
    assert (
        "FOREIGN KEY ( supervisee_presence_id, supervisee_harness, "
        "tmux_server_pid, tmux_window )" in normalized
    )
    assert (
        "FOREIGN KEY (mandate_id, edge_id) "
        "REFERENCES agent_s.approval_mandates (mandate_id, edge_id)" in normalized
    )

    grants = schema.build_grants_ddl("agent_s")
    assert schema.ROLE_APP in grants
    assert schema.ROLE_READER in grants
    assert "ALL TABLES IN SCHEMA" not in grants
    for table in schema.TABLES:
        assert any(
            f"ON agent_s.{table} TO " in line and schema.ROLE_READER in line
            for line in grants.splitlines()
        )
    assert (
        f"GRANT SELECT ON agent_s.schema_migrations TO "
        f"{schema.ROLE_APP}, {schema.ROLE_READER};" in grants
    )
    assert f"GRANT SELECT, INSERT ON agent_s.approval_audit TO {schema.ROLE_APP};" in (
        grants
    )
    assert (
        "GRANT SELECT, INSERT, UPDATE (delivery_state, settled_at, vendor_turn_id) "
        f"ON agent_s.dispatches TO {schema.ROLE_APP};" in grants
    )
    assert (
        "GRANT SELECT, INSERT, DELETE, UPDATE (delivered_to_supervisor_at) "
        f"ON agent_s.events TO {schema.ROLE_APP};" in grants
    )
    assert "ON ALL TABLES IN SCHEMA agent_s TO agent_record_app" not in grants


def _edge_participants(conn, test_schema):
    p1 = str(uuid.uuid7())
    p2 = str(uuid.uuid7())
    p3 = str(uuid.uuid7())
    p4_other_srv = str(uuid.uuid7())
    inst1 = str(uuid.uuid7())
    p_claude2 = str(uuid.uuid7())

    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO {test_schema}.participants (address, harness) "
            "VALUES ('ag-aaaaaaaaaa', 'claude'), "
            "('ag-bbbbbbbbbb', 'codex'), ('ag-cccccccccc', 'claude')"
        )
        cur.execute(
            f"INSERT INTO {test_schema}.participant_presence "
            "(presence_id, address, harness, project_realpath, "
            "tmux_server_pid, tmux_window, tmux_pane, pid, endpoint_kind) "
            "VALUES "
            "(%s, 'ag-aaaaaaaaaa', 'claude', '/tmp', 100, '@1', '%%1', "
            "200, 'claude_inbox'), "
            "(%s, 'ag-bbbbbbbbbb', 'codex', '/tmp', 100, '@1', '%%2', "
            "201, 'codex_rpc'), "
            "(%s, 'ag-bbbbbbbbbb', 'codex', '/tmp', 100, '@2', '%%3', "
            "202, 'codex_rpc'), "
            "(%s, 'ag-cccccccccc', 'claude', '/tmp', 100, '@1', '%%4', "
            "203, 'claude_inbox'), "
            "(%s, 'ag-bbbbbbbbbb', 'codex', '/tmp', 999, '@1', '%%5', "
            "204, 'codex_rpc')",
            (p1, p2, p3, p_claude2, p4_other_srv),
        )
        cur.execute(
            f"INSERT INTO {test_schema}.supervisor_instances "
            "(instance_id, supervisor_presence_id, supervisor_harness, "
            "tmux_server_pid, tmux_window, daemon_epoch, granted_by) "
            "VALUES (%s, %s, 'claude', 100, '@1', 1, 'human')",
            (inst1, p1),
        )
        conn.commit()

    return p1, p2, p3, p4_other_srv, inst1, p_claude2


def _assert_live_edge_and_mandate_constraints(
    psycopg, conn, test_schema: str
) -> tuple[str, str, str, str]:
    edge1 = str(uuid.uuid7())
    edge_same_fam = str(uuid.uuid7())
    mandate1 = str(uuid.uuid7())
    p1, p2, p3, p4_other_srv, inst1, p_claude2 = _edge_participants(conn, test_schema)
    with conn.cursor() as cur:
        edge_sql = (
            f"INSERT INTO {test_schema}.supervision_edges "
            "(edge_id, instance_id, supervisor_presence_id, supervisor_harness, "
            "supervisee_presence_id, supervisee_harness, tmux_server_pid, "
            "tmux_window, mandate, supervisee_tmux_window, allow_cross_window) VALUES "
            "(%s, %s, %s, 'claude', %s, %s, 100, '@1', 'execute', %s, %s)"
        )
        for target, harness, window, allowed, exc_cls in (
            (p1, "claude", "@1", True, psycopg.errors.CheckViolation),
            (p3, "codex", "@1", True, psycopg.errors.ForeignKeyViolation),
            (p3, "codex", "@2", False, psycopg.errors.CheckViolation),
            (p4_other_srv, "codex", "@1", True, psycopg.errors.ForeignKeyViolation),
        ):
            with pytest.raises(exc_cls):
                cur.execute(
                    edge_sql,
                    (uuid.uuid7(), inst1, p1, target, harness, window, allowed),
                )
            conn.rollback()

        cur.execute(edge_sql, (uuid.uuid7(), inst1, p1, p3, "codex", "@2", True))
        cur.execute(edge_sql, (edge1, inst1, p1, p2, "codex", "@1", False))
        cur.execute(
            edge_sql, (edge_same_fam, inst1, p1, p_claude2, "claude", "@1", False)
        )
        conn.commit()

        exp = datetime.now(UTC) + timedelta(hours=1)
        mandate_sql = (
            f"INSERT INTO {test_schema}.approval_mandates "
            "(mandate_id, edge_id, supervisor_harness, supervisee_harness, "
            "task_statement, cwd_root, expires_at, granted_by) VALUES "
            "(%s, %s, 'claude', %s, %s, '/tmp', %s, 'human')"
        )
        for bad_edge, bad_harness, bad_stmt in (
            (edge_same_fam, "claude", "run tests"),
            (edge1, "codex", "   "),
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                cur.execute(
                    mandate_sql,
                    (str(uuid.uuid7()), bad_edge, bad_harness, bad_stmt, exp),
                )
            conn.rollback()

        cur.execute(mandate_sql, (mandate1, edge1, "codex", "run tests", exp))
        conn.commit()
    return p2, edge1, edge_same_fam, mandate1


def _assert_live_audit_return_event_constraints(
    psycopg,
    conn,
    test_schema: str,
    *,
    p2: str,
    edge1: str,
    edge_same_fam: str,
    mandate1: str,
) -> None:
    disp1 = str(uuid.uuid7())
    audit_sql = (
        f"INSERT INTO {test_schema}.approval_audit "
        "(audit_id, mandate_id, edge_id, request_id, tool_name, "
        "request_summary, task_statement, decision, one_line_reason) "
        "VALUES (%s, %s, %s, %s, 'Bash', 'pytest', 'run tests', %s, 'reason')"
    )
    with conn.cursor() as cur:
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(
                audit_sql,
                (
                    str(uuid.uuid7()),
                    mandate1,
                    edge1,
                    str(uuid.uuid7()),
                    "acceptForSession",
                ),
            )
        conn.rollback()
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            cur.execute(
                audit_sql,
                (
                    str(uuid.uuid7()),
                    mandate1,
                    edge_same_fam,
                    str(uuid.uuid7()),
                    "accept",
                ),
            )
        conn.rollback()

        cur.execute(
            f"INSERT INTO {test_schema}.dispatches "
            "(dispatch_id, edge_id, mandate, subject, prompt_text, "
            "delivery_state) VALUES "
            "(%s, %s, 'execute', 'sub', 'prompt', 'confirmed')",
            (disp1, edge1),
        )
        conn.commit()
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(
                f"INSERT INTO {test_schema}.returns "
                "(return_id, dispatch_id, review_round, summary, "
                "artifact_manifest_sha256, review_disposition, "
                "demonstrated_gap) VALUES "
                "(%s, %s, 1, 'sum', 'sha-1', 'changes_requested', '  ')",
                (str(uuid.uuid7()), disp1),
            )
        conn.rollback()

        ev_sql = (
            f"INSERT INTO {test_schema}.events "
            "(event_id, producer_key, presence_id, edge_id, kind) "
            "VALUES (%s, 'dup-key-1', %s, %s, 'stop')"
        )
        cur.execute(ev_sql, (str(uuid.uuid7()), p2, edge1))
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation):
            cur.execute(ev_sql, (str(uuid.uuid7()), p2, edge1))
        conn.rollback()


def _assert_postgres_store_roundtrip(test_schema: str) -> None:
    from denubis_supervision.protocol import ErrorCode, ProtocolError, Request

    pg_store = PostgresStore(dsn(schema.ROLE_APP), schema_name=test_schema)
    pg_store.ping_database()
    assert pg_store.delete_events_ended_before(datetime.now(UTC)) == 0
    svc = SupervisionService(
        pg_store, tmux=FakeTmux(777, {"%91": ("@9", 9001), "%92": ("@9", 9002)})
    )
    epoch = svc.start_daemon_epoch()
    assert epoch >= 2
    sup = svc.register_presence(
        harness="agy",
        project_realpath="/tmp",
        tmux_server_pid=777,
        tmux_window="@9",
        tmux_pane="%91",
        pid=9001,
        endpoint_kind="agy_agentapi",
        vendor_session_id="conv-live-sup-1",
    )
    wrk = svc.register_presence(
        harness="codex",
        project_realpath="/tmp",
        tmux_server_pid=777,
        tmux_window="@9",
        tmux_pane="%92",
        pid=9002,
        endpoint_kind="codex_rpc",
        vendor_session_id="thread-live-wrk-1",
    )

    # Verify find_active_presence via Postgres 18.7 (vendor-only, pane-only, combined)
    found_vendor = pg_store.find_active_presence(vendor_session_id="thread-live-wrk-1")
    assert found_vendor is not None
    assert found_vendor["presence_id"] == wrk["presence_id"]

    found_pane = pg_store.find_active_presence(tmux_pane="%92", tmux_server_pid=777)
    assert found_pane is not None
    assert found_pane["presence_id"] == wrk["presence_id"]

    found_both = pg_store.find_active_presence(
        vendor_session_id="conv-live-sup-1",
        tmux_pane="%91",
        tmux_server_pid=777,
    )
    assert found_both is not None
    assert found_both["presence_id"] == sup["presence_id"]

    # Also exercise real RPC paths invoking find_active_presence under app role
    for key, extra, expected_id in (
        (
            "pg-live-rpc-vendor-only",
            {"vendor_session_id": "thread-live-wrk-1"},
            wrk["presence_id"],
        ),
        (
            "pg-live-rpc-pane-only",
            {"tmux_pane": "%92"},
            wrk["presence_id"],
        ),
        (
            "pg-live-rpc-combined",
            {"vendor_session_id": "conv-live-sup-1", "tmux_pane": "%91"},
            sup["presence_id"],
        ),
    ):
        rpc_ev = svc.handle_request(
            Request(
                method="record_event",
                params={"producer_key": key, "kind": "session_start", **extra},
            )
        )
        assert rpc_ev.ok is True
        assert rpc_ev.result is not None
        assert rpc_ev.result["presence_id"] == expected_id

    inst = svc.start_supervisor_instance(sup["presence_id"], granted_by="brian")
    edge = svc.bind_edge(inst["instance_id"], wrk["presence_id"], mandate="execute")
    _assert_postgres_stop_wake(
        svc, sup["presence_id"], wrk["presence_id"], edge["edge_id"]
    )
    mandate = svc.grant_approval_mandate(
        edge["edge_id"],
        task_statement="run unit tests",
        cwd_root="/tmp",
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
        granted_by="brian",
    )
    audit = svc.record_approval_decision(
        mandate["mandate_id"],
        edge["edge_id"],
        request_id=str(uuid.uuid7()),
        tool_name="Bash",
        request_summary="pytest",
        decision="accept",
        one_line_reason="matches task",
    )
    assert audit["decision"] == "accept"
    disp = svc.create_dispatch(
        edge["edge_id"], mandate="execute", subject="step 1", prompt_text="implement"
    )
    assert svc.settle_dispatch(disp["dispatch_id"], "confirmed")["delivery_state"] == (
        "confirmed"
    )
    ret = svc.record_return(
        disp["dispatch_id"], summary="done", artifact_manifest_sha256="sha-live-1"
    )
    rev = svc.review_return(
        ret["return_id"], artifact_manifest_sha256="sha-live-1", disposition="accepted"
    )
    assert rev["review_disposition"] == "accepted"
    ev1 = svc.record_event(
        producer_key="pg-live-dup",
        presence_id=wrk["presence_id"],
        edge_id=edge["edge_id"],
        kind="stop",
    )
    ev2 = svc.record_event(
        producer_key="pg-live-dup",
        presence_id=wrk["presence_id"],
        edge_id=edge["edge_id"],
        kind="stop",
    )
    assert ev1["deduplicated"] is False
    assert ev2["deduplicated"] is True
    assert ev2["event_id"] == ev1["event_id"]

    svc2 = SupervisionService(
        pg_store, tmux=FakeTmux(777, {"%91": ("@9", 9001), "%92": ("@9", 9002)})
    )
    assert svc2.start_daemon_epoch() == epoch + 1
    with pytest.raises(ProtocolError) as exc_exp:
        svc2.create_dispatch(
            edge["edge_id"], mandate="execute", subject="after", prompt_text="nope"
        )
    assert exc_exp.value.code is ErrorCode.EDGE_EXPIRED


def _assert_postgres_stop_wake(
    service, supervisor_id: str, worker_id: str, edge_id: str
) -> None:
    store = service.store
    now = datetime.now(UTC).isoformat()
    start, created = store.create_event_or_get(
        {
            "event_id": str(uuid.uuid7()),
            "producer_key": "pg-live-delivered-start",
            "presence_id": worker_id,
            "edge_id": edge_id,
            "kind": "session_start",
            "delivered_to_supervisor_at": now,
        }
    )
    assert created
    assert start["delivered_to_supervisor_at"] is not None
    service.record_event(
        producer_key="pg-live-worker-start",
        presence_id=worker_id,
        edge_id=edge_id,
        kind="session_start",
        schedule_wake=False,
    )
    wake = service.record_event(
        producer_key="pg-live-worker-permission",
        presence_id=worker_id,
        edge_id=edge_id,
        kind="permission_request",
        schedule_wake=False,
    )
    stop = service.record_event(
        producer_key="pg-live-supervisor-stop",
        presence_id=supervisor_id,
        kind="stop",
        schedule_wake=False,
    )
    assert stop["pending_wake"] == wake["wake_pointer"]
    assert store.pending_wakes(supervisor_id) == []


@pytest.fixture
def migration_schema():
    name = new_schema()
    psycopg = importlib.import_module("psycopg")
    with psycopg.connect(dsn(schema.ROLE_OWNER)) as conn:
        yield conn, name, psycopg


def _migration_insert(
    conn, sql, name: str, *, pane: str, pid: int, seen_at: str
) -> uuid.UUID:
    presence_id = uuid.uuid7()
    conn.execute(
        sql.SQL(
            "INSERT INTO {}.participant_presence "
            "(presence_id, address, harness, project_realpath, tmux_server_pid, "
            "tmux_window, tmux_pane, pid, endpoint_kind, seen_at) "
            "VALUES (%s, 'ag-aaaaaaaaaa', 'codex', '/tmp', 100, '@1', "
            "%s, %s, 'none', %s)"
        ).format(sql.Identifier(name)),
        (presence_id, pane, pid, seen_at),
    )
    return presence_id


@pytest.mark.live
def test_migration_runner_applies_each_pending_version_once(migration_schema) -> None:
    conn, name, _ = migration_schema
    assert schema.apply_migrations(conn, schema=name) == [4, 5, 6]
    assert schema.apply_migrations(conn, schema=name) == []


@pytest.mark.live
def test_migration_preserves_same_window_link(migration_schema, monkeypatch):
    conn, name, _ = migration_schema
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS", schema.MIGRATIONS[:1])
        assert schema.apply_migrations(conn, schema=name) == [4]
    supervisor, worker, _, _, instance, _ = _edge_participants(conn, name)
    edge = uuid.uuid7()
    conn.execute(
        f"INSERT INTO {name}.supervision_edges "
        "(edge_id, instance_id, supervisor_presence_id, supervisor_harness, "
        "supervisee_presence_id, supervisee_harness, tmux_server_pid, "
        "tmux_window, mandate) "
        "VALUES (%s, %s, %s, 'claude', %s, 'codex', 100, '@1', 'execute')",
        (edge, instance, supervisor, worker),
    )
    conn.commit()
    assert schema.apply_migrations(conn, schema=name) == [5, 6]
    assert conn.execute(
        f"SELECT edge_id, tmux_window, supervisee_tmux_window, allow_cross_window, "
        f"retired_at FROM {name}.supervision_edges"
    ).fetchall() == [(edge, "@1", "@1", False, None)]


@pytest.mark.live
def test_a_pane_has_one_active_presence(migration_schema) -> None:
    conn, name, psycopg = migration_schema
    schema.apply_migrations(conn, schema=name)
    conn.execute(
        psycopg.sql.SQL(
            "INSERT INTO {}.participants (address, harness) "
            "VALUES ('ag-aaaaaaaaaa', 'codex')"
        ).format(psycopg.sql.Identifier(name))
    )
    _migration_insert(
        conn, psycopg.sql, name, pane="%8", pid=222, seen_at="2026-01-02T00:00:00Z"
    )
    with pytest.raises(psycopg.errors.UniqueViolation) as violation:
        _migration_insert(
            conn, psycopg.sql, name, pane="%8", pid=222, seen_at="2026-01-03T00:00:00Z"
        )
    assert (
        violation.value.diag.constraint_name == "idx_participant_presence_active_pane"
    )


@pytest.mark.live
def test_a_new_record_allows_exactly_the_listed_values(migration_schema) -> None:
    """The creation script writes its values out, so a new one needs a migration."""
    conn, name, _ = migration_schema
    schema.apply_migrations(conn, schema=name)
    checks = conn.execute(
        "SELECT conrelid::regclass::text, attname, "
        "ARRAY(SELECT m[1] FROM regexp_matches("
        "pg_get_constraintdef(c.oid), $$'([^']+)'::text$$, 'g') AS m) "
        "FROM pg_constraint c JOIN pg_attribute a "
        "ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey) "
        "WHERE contype = 'c' AND connamespace = %s::regnamespace "
        "AND cardinality(conkey) = 1 "
        "AND pg_get_constraintdef(c.oid) LIKE '%%= ANY (ARRAY[%%'",
        (name,),
    ).fetchall()
    allowed = {
        (table.removeprefix(f"{name}."), column): set(values)
        for table, column, values in checks
    }
    harnesses = set(schema.HARNESSES)
    mandates = set(schema.MANDATES)
    assert allowed == {
        # The human has an address and never registers.
        ("participants", "harness"): harnesses | {"human"},
        ("participant_presence", "harness"): harnesses,
        ("participant_presence", "endpoint_kind"): set(schema.ENDPOINT_KINDS),
        ("supervisor_instances", "supervisor_harness"): harnesses,
        ("supervision_edges", "supervisor_harness"): harnesses,
        ("supervision_edges", "supervisee_harness"): harnesses,
        ("supervision_edges", "mandate"): mandates,
        ("approval_mandates", "supervisor_harness"): harnesses,
        ("approval_mandates", "supervisee_harness"): harnesses,
        ("approval_audit", "decision"): set(schema.APPROVAL_DECISIONS),
        ("dispatches", "mandate"): mandates,
        ("dispatches", "delivery_state"): set(schema.DELIVERY_STATES),
        ("returns", "review_disposition"): set(schema.REVIEW_DISPOSITIONS),
        ("events", "kind"): set(schema.EVENT_KINDS),
        ("mail_messages", "audience"): {"one", "project", "list", "all"},
        ("mail_deliveries", "close_reason"): {
            "read",
            "answered",
            "withdrawn",
            "ended",
        },
    }


_READ, _ADD = {"SELECT"}, {"SELECT", "INSERT"}
_APP_PRIVILEGES: dict[str, set[str]] = {
    "schema_migrations": _READ,
    "participants": _ADD | {"UPDATE"},
    "participant_presence": _ADD | {"UPDATE"},
    "supervisor_instances": _ADD | {"UPDATE"},
    "supervision_edges": _ADD | {"UPDATE"},
    "approval_mandates": _ADD | {"UPDATE"},
    "returns": _ADD | {"UPDATE"},
    "approval_audit": _ADD,
    "dispatches": _ADD
    | {"UPDATE delivery_state", "UPDATE settled_at", "UPDATE vendor_turn_id"},
    "events": _ADD | {"DELETE", "UPDATE delivered_to_supervisor_at"},
    "mail_messages": _ADD
    | {
        "DELETE",
        "UPDATE withdrawn_at",
        "UPDATE withdrawn_by",
        "UPDATE withdrawn_reason",
    },
    "mail_deliveries": _ADD
    | {
        "DELETE",
        "UPDATE announced_at",
        "UPDATE read_at",
        "UPDATE closed_at",
        "UPDATE close_reason",
        "UPDATE sender_told_at",
    },
    "mail_list_members": _ADD | {"DELETE"},
}
_READER_PRIVILEGES = dict.fromkeys(schema.TABLES, _READ)


def _privileges(conn, name: str, role: str) -> dict[str, set[str]]:
    """PostgreSQL answers for what a role can do, however it came by the privilege."""
    rows = conn.execute(
        "SELECT place, array_agg(privilege) FROM ("
        "SELECT nspname AS place, privilege_type AS privilege "
        "FROM pg_namespace AS n, aclexplode(acldefault('n', nspowner)) "
        "WHERE nspname = %(schema)s "
        "AND has_schema_privilege(%(role)s, n.oid, privilege_type) UNION ALL "
        "SELECT relname, privilege_type "
        "FROM pg_class AS c, aclexplode(acldefault('r', relowner)) "
        "WHERE relnamespace = %(schema)s::regnamespace "
        "AND has_table_privilege(%(role)s, c.oid, privilege_type) UNION ALL "
        "SELECT relname, privilege || ' ' || attname "
        "FROM pg_class AS c JOIN pg_attribute ON attrelid = c.oid AND attnum > 0, "
        "unnest('{SELECT,INSERT,UPDATE,REFERENCES}'::text[]) AS privilege "
        "WHERE relnamespace = %(schema)s::regnamespace "
        "AND has_column_privilege(%(role)s, c.oid, attnum, privilege) "
        "AND NOT has_table_privilege(%(role)s, c.oid, privilege)"
        ") AS able GROUP BY place",
        {"schema": name, "role": role},
    )
    return {place: set(able) for place, able in rows}


@pytest.mark.live
def test_each_role_gets_exactly_its_privileges(migration_schema) -> None:
    conn, name, _ = migration_schema
    schema.apply_migrations(conn, schema=name, apply_grants=True)
    assert _privileges(conn, name, schema.ROLE_READER) == {
        name: {"USAGE"},
        **_READER_PRIVILEGES,
    }
    assert _privileges(conn, name, schema.ROLE_APP) == {
        name: {"USAGE"},
        **_APP_PRIVILEGES,
    }


@pytest.mark.live
def test_an_upgrade_gives_the_roles_its_new_tables_and_nothing_else(
    migration_schema, monkeypatch
) -> None:
    conn, name, _ = migration_schema
    args = ["--dsn", dsn(), "--schema", name]
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS", schema.MIGRATIONS[:2])
        assert migrate.main(args) == 0
    conn.execute(f"REVOKE INSERT ON {name}.events FROM {schema.ROLE_APP}")
    conn.commit()
    assert migrate.main(args) == 0
    assert _privileges(conn, name, schema.ROLE_APP) == {
        name: {"USAGE"},
        **_APP_PRIVILEGES,
        "events": _APP_PRIVILEGES["events"] - {"INSERT"},
    }
    assert _privileges(conn, name, schema.ROLE_READER) == {
        name: {"USAGE"},
        **_READER_PRIVILEGES,
    }


@pytest.mark.live
def test_live_postgres_throwaway_schema_constraints(migration_schema) -> None:
    conn, test_schema, psycopg = migration_schema
    schema.apply_migrations(conn, schema=test_schema, apply_grants=True)
    p2, edge1, edge_same_fam, mandate1 = _assert_live_edge_and_mandate_constraints(
        psycopg, conn, test_schema
    )
    _assert_live_audit_return_event_constraints(
        psycopg,
        conn,
        test_schema,
        p2=p2,
        edge1=edge1,
        edge_same_fam=edge_same_fam,
        mandate1=mandate1,
    )
    _assert_postgres_store_roundtrip(test_schema)


@pytest.mark.parametrize("state", ["empty", "old", "newer", "current"])
def test_database_startup_checks_every_version(monkeypatch, capsys, state):
    versions = [m.version for m in schema.MIGRATIONS]
    applied = {
        "empty": [],
        "old": [1, 2, 3],
        "newer": [*versions, max(versions) + 1],
        "current": versions,
    }[state]
    conn = MagicMock()
    cursor = conn.__enter__.return_value.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [{"version": v} for v in applied]
    monkeypatch.setattr(PostgresStore, "_connect", lambda self: conn)
    if state == "current":
        store = PostgresStore("dbname=example", schema_name="scratch")
        store.ping_database()
        assert store.database_versions() == versions
        return

    def no_socket(*args, **kwargs):
        pytest.fail("outdated schema reached daemon construction")

    monkeypatch.setattr(daemon, "SupervisionDaemon", no_socket)
    assert daemon.main(["--dsn", "dbname=example", "--schema", "scratch"]) == 2
    error = capsys.readouterr().err
    assert "refusing startup" in error and "scratch" in error
    if state == "newer":
        assert "newer" in error and str(applied[-1]) in error
        assert "supervision-migrate" not in error
    elif state == "old":
        assert "[1, 2, 3]" in error and "'Rebuild the record'" in error
        assert "supervision-migrate" not in error
    else:
        assert "missing" in error
        assert all(str(v) in error for v in versions if v not in applied)
        assert 'supervision-migrate --dsn "dbname=example" --schema scratch' in error


@pytest.mark.parametrize(
    ("owners", "roles", "switch", "grants"),
    [
        ([], [], None, False),
        ([], [schema.ROLE_OWNER], schema.ROLE_OWNER, False),
        (
            [],
            [schema.ROLE_OWNER, schema.ROLE_APP, schema.ROLE_READER],
            schema.ROLE_OWNER,
            True,
        ),
        (["operator"], [schema.ROLE_OWNER], None, False),
        (["archive owner"], [schema.ROLE_OWNER], "archive owner", False),
        (["operator", "other"], [], None, False),
    ],
)
def test_migration_command_uses_record_owner(
    monkeypatch, capsys, *, owners, roles, switch, grants
):
    psycopg = importlib.import_module("psycopg")
    sql = importlib.import_module("psycopg.sql")
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = (
        "operator",
        owners,
        roles,
        schema.ROLE_OWNER in roles,
    )
    connect = MagicMock()
    connect.return_value.__enter__.return_value = conn
    monkeypatch.setattr(psycopg, "connect", connect)
    apply = MagicMock(return_value=[])
    monkeypatch.setattr(migrate, "apply_migrations", apply)
    args = ["--dsn", "dbname=example"]
    if owners or roles:
        args.extend(["--schema", "example"])
    rc = migrate.main(args)
    connect.assert_called_once_with("dbname=example")
    if len(owners) > 1:
        assert rc == 1 and "owners" in capsys.readouterr().err
        apply.assert_not_called()
        return
    assert rc == 0
    assert apply.call_args.args == (conn,)
    assert apply.call_args.kwargs["schema"] == (
        "example" if owners or roles else "public"
    )
    assert apply.call_args.kwargs["apply_grants"] == (
        {schema.ROLE_APP, schema.ROLE_READER} if grants else set()
    )
    commands = [call.args[0] for call in conn.execute.call_args_list[1:]]
    assert commands == (
        [sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(switch))] if switch else []
    )


@pytest.mark.live
def test_migration_command_creates_the_record_once(migration_schema, capsys):
    conn, name, psycopg = migration_schema
    sql = psycopg.sql
    store = PostgresStore(dsn(schema.ROLE_OWNER), schema_name=name)
    with pytest.raises(RuntimeError, match="supervision-migrate"):
        store.ping_database()

    def privileges():
        return conn.execute(
            "SELECT tablename, tableowner, relacl FROM pg_tables JOIN pg_class "
            "ON relname=tablename JOIN pg_namespace n ON n.oid=relnamespace "
            "WHERE schemaname=%s AND nspname=schemaname ORDER BY tablename",
            (name,),
        ).fetchall()

    args = ["--dsn", dsn(), "--schema", name]
    assert migrate.main(args) == 0
    fresh = privileges()
    assert len(fresh) == len(schema.TABLES)
    conn.execute(
        sql.SQL("GRANT TRUNCATE ON {}.events TO PUBLIC").format(sql.Identifier(name))
    )
    conn.commit()
    before = privileges()
    assert before != fresh
    store.ping_database()
    assert privileges() == before
    assert conn.execute(
        "SELECT DISTINCT pg_get_userbyid(relowner) FROM pg_class c JOIN pg_namespace n "
        "ON n.oid=c.relnamespace WHERE n.nspname=%s AND relkind='i'",
        (name,),
    ).fetchall() == [(schema.ROLE_OWNER,)]
    assert migrate.main(args) == 0
    assert "none pending" in capsys.readouterr().out
    assert privileges() == before
    assert SupervisionService(store).doctor()["database_versions"] == [
        m.version for m in schema.MIGRATIONS
    ]
    conn.execute(
        sql.SQL(
            "INSERT INTO {}.schema_migrations (version,name) VALUES (%s,'future')"
        ).format(sql.Identifier(name)),
        (max(m.version for m in schema.MIGRATIONS) + 1,),
    )
    conn.commit()
    with pytest.raises(RuntimeError, match="newer"):
        store.ping_database()


def test_missing_ledger_gives_safe_operator_command(monkeypatch):
    psycopg = importlib.import_module("psycopg")
    store = PostgresStore("dbname=example password=private")
    conn = MagicMock()
    cursor = conn.__enter__.return_value.cursor.return_value.__enter__.return_value
    cursor.execute.side_effect = psycopg.errors.UndefinedTable("no ledger")
    monkeypatch.setattr(store, "_connect", lambda: conn)
    with pytest.raises(RuntimeError, match="supervision-migrate") as failure:
        store.ping_database()
    assert "private" not in str(failure.value)
    assert "password omitted" in str(failure.value).lower()


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        (
            "dbname=example options='-c role=agent_record_app'",
            {"dbname": "example"},
        ),
        (
            "postgresql://operator:hidden@db.example:5433/second%20record?sslmode=require",
            {
                "dbname": "second record",
                "host": "db.example",
                "port": "5433",
                "user": "operator",
                "sslmode": "require",
            },
        ),
        (
            "dbname=local user=brian passfile=/tmp/private options='-c role=secret'",
            {"dbname": "local", "user": "brian"},
        ),
    ],
)
def test_deployment_command_uses_operator_connection(
    monkeypatch, capsys, configured, expected
):
    import shlex

    conninfo = importlib.import_module("psycopg.conninfo")
    conn = MagicMock()
    cur = conn.__enter__.return_value.cursor.return_value.__enter__.return_value
    cur.fetchall.return_value = []
    monkeypatch.setattr(PostgresStore, "_connect", lambda self: conn)
    monkeypatch.delenv("DENUBIS_SUPERVISION_DSN", raising=False)
    monkeypatch.setenv("AGENT_RECORD_DSN", configured)
    assert daemon.main([]) == 2
    message = capsys.readouterr().err
    assert not any(
        word in message
        for word in (
            "hidden",
            "private",
            "secret",
            "options",
            "agent_record_app",
            "DENUBIS_SUPERVISION_DSN",
        )
    )
    args = shlex.split(message.split("supervision-migrate ", 1)[1])
    assert args[0] == "--dsn" and args[2:] == ["--schema", "public"]
    assert conninfo.conninfo_to_dict(args[1]) == expected
    if "hidden" in configured:
        assert "password omitted" in message.lower()


def test_fresh_owner_without_create_keeps_caller_and_grants():
    conn = MagicMock()
    roles = [schema.ROLE_OWNER, schema.ROLE_APP, schema.ROLE_READER]
    conn.execute.return_value.fetchone.return_value = ("operator", [], roles, False)
    assert migrate._prepare_owner(conn, "scratch") == {
        schema.ROLE_APP,
        schema.ROLE_READER,
    }
    conn.execute.assert_called_once()
    query, params = conn.execute.call_args.args
    assert "has_schema_privilege" in query and "'CREATE'" in query
    assert params[-2:] == ("scratch", schema.ROLE_OWNER)


@pytest.mark.live
def test_fresh_caller_owned_schema():
    name = new_schema(owner=SUPERUSER)
    psycopg = importlib.import_module("psycopg")
    with psycopg.connect(dsn()) as conn:
        assert conn.execute(
            "SELECT has_schema_privilege(%s, %s, 'CREATE')", (schema.ROLE_OWNER, name)
        ).fetchone() == (False,)
        conn.commit()
        assert migrate.main(["--dsn", dsn(), "--schema", name]) == 0
        owned = conn.execute(
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname=%s AND tableowner=current_user",
            (name,),
        ).fetchall()
        assert {row[0] for row in owned} == set(schema.TABLES)
        for role, privilege in [
            (schema.ROLE_APP, "INSERT"),
            (schema.ROLE_READER, "SELECT"),
        ]:
            assert conn.execute(
                "SELECT has_schema_privilege(%s,%s,'USAGE') "
                "AND has_table_privilege(%s,%s,%s)",
                (role, name, role, f"{name}.participants", privilege),
            ).fetchone() == (True,)


@pytest.mark.parametrize("role", [schema.ROLE_APP, schema.ROLE_READER])
def test_fresh_single_grantee(role):
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = ("operator", [], [role], None)
    roles = migrate._prepare_owner(conn, "scratch")
    assert roles == {role}
    grants = schema.build_grants_ddl("scratch", grantees=roles)
    assert role in grants
    assert ({schema.ROLE_APP, schema.ROLE_READER} - {role}).pop() not in grants
