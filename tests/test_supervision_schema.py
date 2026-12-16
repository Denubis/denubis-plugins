from __future__ import annotations

import importlib
import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from denubis_supervision import daemon, migrate, schema
from denubis_supervision.service import PostgresStore, SupervisionService
from supervision_fake_tmux import FakeTmux, fake_tmux_script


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
            "importlib.import_module(sys.argv[1]).build_schema_ddl('test_s')\n"
            'assert "psycopg" not in sys.modules, "schema import loaded psycopg"\n',
            schema.__name__,
        ],
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr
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
    dsn = "dbname=agent_record"
    try:
        conn = psycopg.connect(dsn, options=f"-c role={schema.ROLE_OWNER}")
    except psycopg.Error:
        return None
    return psycopg, conn, dsn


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

    app_dsn = f"{dsn} options='-c role={app_role}'" if app_role else dsn
    pg_store = PostgresStore(app_dsn, schema_name=test_schema)
    pg_store.ping_database()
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
    assert store.pop_undelivered_event_for_supervisor(supervisor_id, now) is None


@pytest.fixture
def postgres_schema():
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
        assert schema.apply_migrations(conn, schema=test_schema) == [1, 2, 3]
        if has_app_role:
            with conn.cursor() as cur:
                cur.execute(schema.build_grants_ddl(test_schema))
            conn.commit()
        yield psycopg, conn, dsn, test_schema, has_app_role
    finally:
        with conn.cursor() as cur:
            cur.execute(f"DROP SCHEMA IF EXISTS {test_schema} CASCADE")
        conn.commit()
        conn.close()


@pytest.fixture
def migration_schema():
    if os.environ.get("DENUBIS_LIVE_TESTS") != "1":
        pytest.skip("Set DENUBIS_LIVE_TESTS=1 to run migration 2 tests")
    psycopg = importlib.import_module("psycopg")
    sql = importlib.import_module("psycopg.sql")
    name = f"sup_migration_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(
        "dbname=agent_record", options=f"-c role={schema.ROLE_OWNER}"
    ) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        conn.commit()
        try:
            yield conn, name, psycopg
        finally:
            conn.rollback()
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))
            conn.commit()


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


@pytest.fixture
def legacy_presence_rows(migration_schema, tmp_path, monkeypatch):
    from denubis_supervision.tmux import PaneMembership
    from supervision_fake_tmux import fake_tmux_path

    conn, name, psycopg = migration_schema
    sql = psycopg.sql
    ident = sql.Identifier(name)
    conn.execute(schema.build_schema_ddl(name))
    initial = schema.MIGRATIONS[0]
    conn.execute(
        sql.SQL(
            "INSERT INTO {}.schema_migrations (version, name) VALUES (%s, %s)"
        ).format(ident),
        (initial.version, initial.name),
    )
    conn.execute(
        sql.SQL(
            "INSERT INTO {}.participants (address, harness) "
            "VALUES ('ag-aaaaaaaaaa', 'codex')"
        ).format(ident)
    )
    early = "2026-01-01T00:00:00Z"
    late = "2026-01-02T00:00:00Z"
    old = _migration_insert(conn, sql, name, pane="%8", pid=222, seen_at=early)
    live = _migration_insert(conn, sql, name, pane="%8", pid=222, seen_at=late)
    wrong_pid = _migration_insert(conn, sql, name, pane="%8", pid=333, seen_at=late)
    conn.commit()
    monkeypatch.setenv(
        "PATH", fake_tmux_path(tmp_path, PaneMembership(100, "$1", "@1", "%8", 222))
    )
    return conn, name, psycopg, old, live, wrong_pid


@pytest.mark.live
def test_migration_runner_applies_each_pending_version_once(migration_schema) -> None:
    conn, name, _ = migration_schema
    assert schema.apply_migrations(conn, schema=name) == [1, 2, 3]
    assert schema.apply_migrations(conn, schema=name) == []


@pytest.mark.live
def test_migration_keeps_only_the_newest_confirmed_active_presence(
    legacy_presence_rows,
) -> None:
    conn, name, psycopg, old, live, wrong_pid = legacy_presence_rows
    schema.apply_migrations(conn, schema=name)
    rows = conn.execute(
        psycopg.sql.SQL(
            "SELECT presence_id, ended_at IS NULL FROM {}.participant_presence"
        ).format(psycopg.sql.Identifier(name))
    ).fetchall()
    assert dict(rows) == {old: False, live: True, wrong_pid: False}


@pytest.mark.live
def test_migration_index_refuses_a_second_active_presence(legacy_presence_rows) -> None:
    conn, name, psycopg, *_ = legacy_presence_rows
    schema.apply_migrations(conn, schema=name)
    with pytest.raises(psycopg.errors.UniqueViolation) as violation:
        _migration_insert(
            conn, psycopg.sql, name, pane="%8", pid=222, seen_at="2026-01-03T00:00:00Z"
        )
    assert violation.value.sqlstate == "23505"
    assert (
        violation.value.diag.constraint_name == "idx_participant_presence_active_pane"
    )


@pytest.mark.live
@pytest.mark.parametrize("failure", ["missing", "timeout"])
def test_migration_command_rolls_back_when_tmux_cannot_finish_observing(
    legacy_presence_rows, tmp_path, failure: str
) -> None:
    conn, name, psycopg, old, live, wrong_pid = legacy_presence_rows
    sql = psycopg.sql
    ident = sql.Identifier(name)
    missing_pane = _migration_insert(
        conn, sql, name, pane="%7", pid=444, seen_at="2026-01-03T00:00:00Z"
    )
    conn.commit()
    # Tmux answers the preflight and the first row before the outage.
    after_first_row = '/bin/rm "$0"' if failure == "missing" else ":"
    fake_tmux_script(
        tmp_path / "tmux",
        f"""case "$4" in
    %99) printf '100\t$1\t@1\t%%99\t999\n' ;;
    %7) printf '100\t\t\t\t\n'; {after_first_row} ;;
    %8) exec /bin/sleep 30 ;;
esac""",
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "denubis_supervision.migrate",
            "--dsn",
            "dbname=agent_record",
            "--schema",
            name,
        ],
        env={
            **os.environ,
            "PATH": str(tmp_path),
            "TMUX": "fixture",
            "TMUX_PANE": "%99",
        },
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "tmux" in result.stderr
    assert result.stdout == ""
    assert conn.execute(
        sql.SQL("SELECT version FROM {}.schema_migrations").format(ident)
    ).fetchall() == [(1,)]
    rows = conn.execute(
        sql.SQL("SELECT presence_id, ended_at FROM {}.participant_presence").format(
            ident
        )
    ).fetchall()
    assert dict(rows) == dict.fromkeys((old, live, wrong_pid, missing_pane))
    assert conn.execute(
        "SELECT to_regclass(%s)", (f"{name}.idx_participant_presence_active_pane",)
    ).fetchone() == (None,)


def test_supervision_migrate_refuses_outside_tmux(tmp_path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "denubis_supervision.migrate",
            "--dsn",
            f"host={tmp_path} dbname=agent_record",
            "--schema",
            "outside_tmux_fixture",
        ],
        env={"PATH": os.environ["PATH"]},
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1
    assert "inside tmux" in result.stderr


@pytest.mark.live
def test_stop_wake_migration_preserves_deliveries(migration_schema) -> None:
    conn, name, psycopg = migration_schema
    assert schema.apply_migrations(conn, schema=name, through_version=2) == [1, 2]
    worker, edge, *_ = _assert_live_edge_and_mandate_constraints(psycopg, conn, name)
    ident = psycopg.sql.Identifier(name)
    for producer, turn, delivered in (
        ("early", "a", "pending"),
        ("later", "a", "delivered"),
        ("pending", "c", "pending"),
        ("duplicate", "c", "marker"),
        ("helper", "d", "marker"),
        ("marked", "e", "marker"),
        ("ack", "e", "delivered"),
        ("first", "b", "pending"),
        ("second", "b", "pending"),
    ):
        conn.execute(
            psycopg.sql.SQL("""
            INSERT INTO {}.events
              (event_id, producer_key, presence_id, edge_id, kind, vendor_turn_id,
               delivered_to_supervisor_at)
            VALUES (%s, %s, %s, %s, 'stop', %s, CASE %s::text
                WHEN 'delivered' THEN now() + interval '1 second'
                WHEN 'marker' THEN now() END)
        """).format(ident),
            (uuid.uuid7(), producer, worker, edge, turn, delivered),
        )
    conn.commit()
    assert schema.apply_migrations(conn, schema=name) == [3]
    assert schema.apply_migrations(conn, schema=name) == []
    rows = conn.execute(
        psycopg.sql.SQL("""
        SELECT producer_key, wake_suppressed, delivered_to_supervisor_at IS NOT NULL
        FROM {}.events ORDER BY producer_key
    """).format(ident)
    ).fetchall()
    assert rows == [
        ("ack", False, True),
        ("duplicate", True, True),
        ("early", True, False),
        ("first", False, False),
        ("helper", True, True),
        ("later", False, True),
        ("marked", True, True),
        ("pending", False, False),
        ("second", True, False),
    ]


@pytest.mark.live
def test_live_postgres_throwaway_schema_constraints(postgres_schema) -> None:
    psycopg, conn, dsn, test_schema, has_app_role = postgres_schema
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


@pytest.mark.parametrize("state", ["empty", "old", "gap", "newer", "current"])
def test_database_startup_checks_every_version(monkeypatch, capsys, state):
    versions = [m.version for m in schema.MIGRATIONS]
    applied = {
        "empty": [],
        "old": versions[:1],
        "gap": versions[1:],
        "newer": [*versions, max(versions) + 1],
        "current": versions,
    }[state]
    conn = MagicMock()
    cursor = conn.__enter__.return_value.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [{"version": v} for v in applied]
    monkeypatch.setattr(PostgresStore, "_connect", lambda self: conn)
    dsn = "dbname=agent_record"
    if state == "current":
        store = PostgresStore(dsn, schema_name="scratch")
        store.ping_database()
        assert store.database_versions() == versions
        return

    def no_socket(*args, **kwargs):
        pytest.fail("outdated schema reached daemon construction")

    monkeypatch.setattr(daemon, "SupervisionDaemon", no_socket)
    assert daemon.main(["--dsn", dsn, "--schema", "scratch"]) == 2
    error = capsys.readouterr().err
    assert "refusing startup" in error and "scratch" in error
    if state == "newer":
        assert "newer" in error and str(applied[-1]) in error
        assert "supervision-migrate" not in error
    else:
        assert "missing" in error
        assert all(str(v) in error for v in versions if v not in applied)
        assert (
            'supervision-migrate --dsn "dbname=agent_record" --schema scratch' in error
        )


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
    monkeypatch.setenv("TMUX", "fixture")
    monkeypatch.setenv("TMUX_PANE", "%1")
    monkeypatch.setattr(migrate, "query_pane", lambda _: None)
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
def test_migration_command_upgrades_existing_record_twice(
    migration_schema, monkeypatch, capsys
):
    conn, name, psycopg = migration_schema
    sql = psycopg.sql
    store = PostgresStore(
        f"dbname=agent_record options='-c role={schema.ROLE_OWNER}'", schema_name=name
    )
    with pytest.raises(RuntimeError, match="supervision-migrate"):
        store.ping_database()
    first = schema.MIGRATIONS[0].version
    schema.apply_migrations(conn, schema=name, through_version=first)
    with pytest.raises(RuntimeError, match="supervision-migrate"):
        store.ping_database()

    def privileges():
        return conn.execute(
            "SELECT tablename, tableowner, relacl FROM pg_tables JOIN pg_class "
            "ON relname=tablename JOIN pg_namespace n ON n.oid=relnamespace "
            "WHERE schemaname=%s AND nspname=schemaname ORDER BY tablename",
            (name,),
        ).fetchall()

    if conn.execute(
        "SELECT 1 FROM pg_roles WHERE rolname = %s", (schema.ROLE_READER,)
    ).fetchone():
        conn.execute(
            sql.SQL("GRANT SELECT ON {}.events TO {}").format(
                sql.Identifier(name), sql.Identifier(schema.ROLE_READER)
            )
        )
    before = privileges()
    assert len(before) == len(schema.TABLES)
    conn.commit()
    monkeypatch.setenv("TMUX", "fixture")
    monkeypatch.setenv("TMUX_PANE", "%1")
    monkeypatch.setattr(migrate, "query_pane", lambda _: None)
    args = ["--dsn", "dbname=agent_record", "--schema", name]
    assert migrate.main(args) == 0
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
    ("dsn", "expected"),
    [
        (
            "dbname=agent_record options='-c role=agent_record_app'",
            {"dbname": "agent_record"},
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
    monkeypatch, capsys, dsn, expected
):
    import shlex

    conninfo = importlib.import_module("psycopg.conninfo")
    conn = MagicMock()
    cur = conn.__enter__.return_value.cursor.return_value.__enter__.return_value
    cur.fetchall.return_value = [{"version": schema.MIGRATIONS[0].version}]
    monkeypatch.setattr(PostgresStore, "_connect", lambda self: conn)
    monkeypatch.delenv("DENUBIS_SUPERVISION_DSN", raising=False)
    monkeypatch.setenv("AGENT_RECORD_DSN", dsn)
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
    if "hidden" in dsn:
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
def test_fresh_caller_owned_schema(monkeypatch):
    if os.environ.get("DENUBIS_LIVE_TESTS") != "1":
        pytest.skip("Set DENUBIS_LIVE_TESTS=1 for scratch schema tests")
    psycopg = importlib.import_module("psycopg")
    sql = importlib.import_module("psycopg.sql")
    name = f"sup_fresh_{uuid.uuid4().hex[:12]}"
    dsn = "dbname=agent_record"
    monkeypatch.setenv("TMUX", "fixture")
    monkeypatch.setenv("TMUX_PANE", "%1")
    monkeypatch.setattr(migrate, "query_pane", lambda _: None)
    with psycopg.connect(dsn) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        assert conn.execute(
            "SELECT has_schema_privilege(%s, %s, 'CREATE')", (schema.ROLE_OWNER, name)
        ).fetchone() == (False,)
        conn.commit()
        try:
            assert migrate.main(["--dsn", dsn, "--schema", name]) == 0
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
        finally:
            conn.rollback()
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))
            conn.commit()


@pytest.mark.parametrize("role", [schema.ROLE_APP, schema.ROLE_READER])
def test_fresh_single_grantee(role):
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = ("operator", [], [role], None)
    roles = migrate._prepare_owner(conn, "scratch")
    assert roles == {role}
    grants = schema.build_grants_ddl("scratch", grantees=roles)
    assert role in grants
    assert ({schema.ROLE_APP, schema.ROLE_READER} - {role}).pop() not in grants
