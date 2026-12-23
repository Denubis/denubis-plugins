"""Live tests have a PostgreSQL server of their own, and leave nothing behind."""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import LiteralString

import pytest
import supervision_postgres
from denubis_supervision import schema

HOLD_A_SERVER = """
import time
import supervision_postgres
supervision_postgres.new_schema()
print(supervision_postgres.dsn(), flush=True)
time.sleep(60)
"""
FAIL_ONCE_STARTED = """#!/bin/sh
"$(pg_config --bindir)/$(basename "$0")" "$@" || exit
[ "$3" != start ] || {{ cat "$2/postmaster.pid" > {record}; exit 1; }}
"""


@pytest.fixture
def no_server_yet(monkeypatch) -> None:
    """Have `dsn()` start a server, whether or not this process has one."""
    start = supervision_postgres._server_directory.__wrapped__
    monkeypatch.setattr(supervision_postgres, "_server_directory", start)


@pytest.fixture
def no_psycopg(monkeypatch) -> None:
    """Hide psycopg, as an install without the `daemon` extra would."""
    for name in ("psycopg", "psycopg.conninfo", "psycopg.sql"):
        monkeypatch.setitem(sys.modules, name, None)


def _rows(dsn: str, query: LiteralString) -> list[tuple]:
    psycopg = importlib.import_module("psycopg")
    with psycopg.connect(dsn) as connection:
        return connection.execute(query).fetchall()


@pytest.mark.live
def test_a_new_server_gets_the_three_record_roles() -> None:
    roles = "SELECT rolname, rolcanlogin, rolsuper FROM pg_roles WHERE oid >= 16384"
    expected = {
        (schema.ROLE_OWNER, True, False),
        (schema.ROLE_APP, True, False),
        (schema.ROLE_READER, True, False),
    }
    dsn = supervision_postgres.dsn()
    assert set(_rows(dsn, roles)) == expected
    psycopg = importlib.import_module("psycopg")
    with psycopg.connect(dsn) as connection:
        connection.execute(schema.build_roles_ddl().encode("ascii"))
    assert set(_rows(dsn, roles)) == expected


@pytest.mark.live
def test_a_second_run_has_its_own_server_and_a_killed_run_leaves_nothing(
    tmp_path,
) -> None:
    process_id = "SELECT pg_postmaster_start_time(), current_setting('data_directory')"
    own_server = _rows(supervision_postgres.dsn(), process_id)
    conninfo = importlib.import_module("psycopg.conninfo")
    too_long_for_a_socket = tmp_path / ("long" * 25)
    too_long_for_a_socket.mkdir()
    # Nothing listens on port 1, so a run that takes this address cannot connect.
    shell = {"PGHOSTADDR": "127.0.0.1", "PGPORT": "1"}
    with subprocess.Popen(
        [sys.executable, "-c", HOLD_A_SERVER],
        cwd=Path(__file__).parent,
        env={**os.environ, **shell, "TMPDIR": str(too_long_for_a_socket)},
        stdout=subprocess.PIPE,
        text=True,
    ) as holder:
        assert holder.stdout is not None
        dsn = holder.stdout.readline()
        directory = Path(str(conninfo.conninfo_to_dict(dsn)["host"]))
        assert _rows(dsn, process_id) != own_server
        server = int((directory / "data/postmaster.pid").read_text().split()[0])
        holder.kill()
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and directory.exists():
        time.sleep(0.05)
    assert not directory.exists()
    assert not Path(f"/proc/{server}").exists()
    assert _rows(supervision_postgres.dsn(), process_id) == own_server


@pytest.mark.live
@pytest.mark.usefixtures("no_server_yet")
def test_a_server_whose_start_is_reported_as_failed_is_stopped(
    monkeypatch, tmp_path
) -> None:
    record = tmp_path / "postmaster.pid"
    for name in ("initdb", "pg_ctl"):
        program = tmp_path / name
        program.write_text(FAIL_ONCE_STARTED.format(record=record))
        program.chmod(0o755)
    monkeypatch.setattr(supervision_postgres, "server_programs", lambda: str(tmp_path))
    with pytest.raises(RuntimeError, match="did not start"):
        supervision_postgres.dsn()
    server, data = record.read_text().split()[:2]
    assert not Path(f"/proc/{server}").exists()
    assert not Path(data).parent.exists()


def test_no_postgres_setting_from_the_callers_shell_reaches_a_test() -> None:
    options = importlib.import_module("psycopg.pq").Conninfo.get_defaults()
    names = {option.envvar.decode() for option in options if option.envvar}
    assert "PGHOSTADDR" in names
    kept = subprocess.check_output(
        [sys.executable, "-c", "import os, supervision_postgres; print(*os.environ)"],
        cwd=Path(__file__).parent,
        env={**os.environ, **dict.fromkeys(names, "elsewhere")},
        text=True,
    )
    assert not names & set(kept.split())


@pytest.mark.usefixtures("no_server_yet", "no_psycopg")
@pytest.mark.parametrize(
    "ask", [supervision_postgres.dsn, supervision_postgres.new_schema]
)
def test_an_offline_run_skips_a_test_that_needs_a_server(monkeypatch, ask) -> None:
    monkeypatch.delenv("DENUBIS_LIVE_TESTS", raising=False)
    with pytest.raises(pytest.skip.Exception, match="set DENUBIS_LIVE_TESTS=1"):
        ask()


@pytest.mark.usefixtures("no_server_yet", "no_psycopg")
@pytest.mark.parametrize("installed", ["nothing", "client only"])
def test_a_live_run_without_a_server_to_start_says_what_to_install(
    monkeypatch, tmp_path, installed
) -> None:
    if installed == "client only":
        pg_config = tmp_path / "pg_config"
        pg_config.write_text(f"#!/bin/sh\necho {tmp_path}/bin\n")
        pg_config.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("DENUBIS_LIVE_TESTS", "1")
    missing = "pg_config is not on PATH" if installed == "nothing" else "has no initdb"
    with pytest.raises(FileNotFoundError, match=missing) as failure:
        supervision_postgres.dsn()
    assert "Install the PostgreSQL server package" in str(failure.value)
