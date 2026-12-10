from __future__ import annotations

import importlib
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from denubis_supervision import schema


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
    assert "psycopg" not in sys.modules
    ddl = schema.build_schema_ddl("test_s")
    assert "CREATE TABLE IF NOT EXISTS test_s.participants" in ddl
    assert "CREATE TABLE IF NOT EXISTS test_s.participant_presence" in ddl
    assert "CREATE TABLE IF NOT EXISTS test_s.supervisor_instances" in ddl
    assert "CREATE TABLE IF NOT EXISTS test_s.supervision_edges" in ddl
    assert "CREATE TABLE IF NOT EXISTS test_s.approval_mandates" in ddl
    assert "CREATE TABLE IF NOT EXISTS test_s.approval_audit" in ddl
    assert "CREATE TABLE IF NOT EXISTS test_s.dispatches" in ddl
    assert "CREATE TABLE IF NOT EXISTS test_s.returns" in ddl
    assert "CREATE TABLE IF NOT EXISTS test_s.events" in ddl


def test_ddl_contains_declarative_invariants_and_roles() -> None:
    ddl = schema.build_schema_ddl("agent_s")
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
        "GRANT SELECT, INSERT, UPDATE (delivered_to_supervisor_at) "
        f"ON agent_s.events TO {schema.ROLE_APP};" in grants
    )
    assert "ON ALL TABLES IN SCHEMA agent_s TO agent_record_app" not in grants

    roles_ddl = schema.build_roles_ddl()
    assert schema.ROLE_OWNER in roles_ddl
    assert schema.ROLE_APP in roles_ddl
    assert schema.ROLE_READER in roles_ddl


def _try_connect_postgres():
    try:
        psycopg = importlib.import_module("psycopg")
    except ModuleNotFoundError:
        return None
    for dsn in ("dbname=agent_record", "dbname=postgres"):
        try:
            conn = psycopg.connect(dsn, autocommit=False)
        except Exception:
            conn = None
        if conn is not None:
            return psycopg, conn, dsn
    return None


def _assert_live_edge_and_mandate_constraints(
    psycopg, conn, test_schema: str
) -> tuple[str, str, str, str]:
    p1 = str(uuid.uuid7())
    p2 = str(uuid.uuid7())
    p3 = str(uuid.uuid7())
    p4_other_srv = str(uuid.uuid7())
    inst1 = str(uuid.uuid7())
    edge1 = str(uuid.uuid7())
    edge_same_fam = str(uuid.uuid7())
    p_claude2 = str(uuid.uuid7())
    mandate1 = str(uuid.uuid7())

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

        # Self-binding, cross-window, and cross-server bindings must fail
        edge_sql = (
            f"INSERT INTO {test_schema}.supervision_edges "
            "(edge_id, instance_id, supervisor_presence_id, supervisor_harness, "
            "supervisee_presence_id, supervisee_harness, tmux_server_pid, "
            "tmux_window, mandate) VALUES "
            "(%s, %s, %s, 'claude', %s, %s, 100, '@1', 'execute')"
        )
        for bad_target, harness, exc_cls in (
            (p1, "claude", psycopg.errors.CheckViolation),
            (p3, "codex", psycopg.errors.ForeignKeyViolation),
            (p4_other_srv, "codex", psycopg.errors.ForeignKeyViolation),
        ):
            with pytest.raises(exc_cls):
                cur.execute(
                    edge_sql, (str(uuid.uuid7()), inst1, p1, bad_target, harness)
                )
            conn.rollback()

        cur.execute(
            f"INSERT INTO {test_schema}.supervision_edges "
            "(edge_id, instance_id, supervisor_presence_id, supervisor_harness, "
            "supervisee_presence_id, supervisee_harness, tmux_server_pid, "
            "tmux_window, mandate) VALUES "
            "(%s, %s, %s, 'claude', %s, 'codex', 100, '@1', 'execute'), "
            "(%s, %s, %s, 'claude', %s, 'claude', 100, '@1', 'execute')",
            (edge1, inst1, p1, p2, edge_same_fam, inst1, p1, p_claude2),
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
            "prompt_sha256, delivery_state) VALUES "
            "(%s, %s, 'execute', 'sub', 'prompt', 'sha', 'confirmed')",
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


def _assert_postgres_store_roundtrip(
    dsn: str, test_schema: str, *, app_role: str | None = None
) -> None:
    from denubis_supervision.protocol import ErrorCode, ProtocolError, Request
    from denubis_supervision.service import PostgresStore, SupervisionService

    app_dsn = f"{dsn} options='-c role={app_role}'" if app_role else dsn
    pg_store = PostgresStore(app_dsn, schema_name=test_schema)
    pg_store.ping_database()
    svc = SupervisionService(pg_store)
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

    found_pane = pg_store.find_active_presence(tmux_pane="%92")
    assert found_pane is not None
    assert found_pane["presence_id"] == wrk["presence_id"]

    found_both = pg_store.find_active_presence(
        vendor_session_id="conv-live-sup-1",
        tmux_pane="%91",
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

    svc2 = SupervisionService(pg_store)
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
    assert store.pop_undelivered_event_for_supervisor(supervisor_id, now) is None


@pytest.mark.live
def test_live_postgres_throwaway_schema_constraints() -> None:
    if os.environ.get("DENUBIS_LIVE_TESTS") != "1":
        pytest.skip("Set DENUBIS_LIVE_TESTS=1 to run live PostgreSQL tests")
    connected = _try_connect_postgres()
    if connected is None:
        pytest.fail("DENUBIS_LIVE_TESTS=1 set, but psycopg or Postgres is unreachable")
    psycopg, conn, dsn = connected
    test_schema = f"sup_test_{uuid.uuid4().hex[:12]}"
    try:
        with conn.cursor() as cur:
            cur.execute(f"CREATE SCHEMA {test_schema}")
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (schema.ROLE_APP,))
            has_app_role = cur.fetchone() is not None
            if has_app_role:
                cur.execute(
                    f"GRANT USAGE ON SCHEMA {test_schema} "
                    f"TO {schema.ROLE_APP}, {schema.ROLE_READER}"
                )
        conn.commit()
        assert schema.apply_migrations(conn, schema=test_schema) == [1]
        if has_app_role:
            with conn.cursor() as cur:
                cur.execute(schema.build_grants_ddl(test_schema))
            conn.commit()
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
        _assert_postgres_store_roundtrip(
            dsn, test_schema, app_role=schema.ROLE_APP if has_app_role else None
        )
    finally:
        with conn.cursor() as cur:
            cur.execute(f"DROP SCHEMA IF EXISTS {test_schema} CASCADE")
        conn.commit()
        conn.close()
