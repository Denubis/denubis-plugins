"""The PostgreSQL server that live tests use: one for each test process, then deleted.

The server listens on a Unix socket in its own temporary directory. No test reaches the
database that the supervision daemon uses.
"""

from __future__ import annotations

import atexit
import functools
import importlib
import itertools
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from denubis_supervision import schema

SUPERUSER = "postgres"
_schema_numbers = itertools.count(1)

# PostgreSQL's programs and libpq take any setting that a command or connection string
# does not name from a PG* variable, and PGHOSTADDR overrides a host that it does name.
# Removing them here covers this process and every process that it starts.
for _setting in [name for name in os.environ if name.startswith("PG")]:
    del os.environ[_setting]


def dsn(role: str = SUPERUSER) -> str:
    """Return a connection string for a superuser session that has taken this role."""
    directory = _server_directory()
    conninfo = importlib.import_module("psycopg.conninfo")
    return conninfo.make_conninfo(
        host=directory,
        user=SUPERUSER,
        dbname="postgres",
        options=f"-c role={role}",
    )


def new_schema(owner: str = schema.ROLE_OWNER) -> str:
    """Create an empty schema for one test. It goes when the server does."""
    superuser = dsn()
    psycopg = importlib.import_module("psycopg")
    sql = importlib.import_module("psycopg.sql")
    name = f"record_{next(_schema_numbers)}"
    with psycopg.connect(superuser) as connection:
        connection.execute(
            sql.SQL("CREATE SCHEMA {} AUTHORIZATION {}").format(
                sql.Identifier(name), sql.Identifier(owner)
            )
        )
    return name


@functools.cache
def _server_directory() -> str:
    """Start this process's server, with the record's roles, on first use."""
    if os.environ.get("DENUBIS_LIVE_TESTS") != "1":
        pytest.skip("set DENUBIS_LIVE_TESTS=1 to run tests that need PostgreSQL")
    programs = server_programs()
    psycopg = importlib.import_module("psycopg")
    keeper = subprocess.Popen(
        [sys.executable, __file__, programs],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    atexit.register(keeper.communicate)
    assert keeper.stdout is not None
    directory = keeper.stdout.readline().strip()
    if not directory:
        raise RuntimeError("the tests' PostgreSQL server did not start; see stderr")
    with psycopg.connect(
        host=directory, user=SUPERUSER, dbname="postgres"
    ) as connection:
        sql = importlib.import_module("psycopg.sql")
        for role in (schema.ROLE_OWNER, schema.ROLE_APP, schema.ROLE_READER):
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(role))
            )
    return directory


def server_programs() -> str:
    """Return the directory that holds `initdb` and `pg_ctl`."""
    advice = (
        "Live tests start their own PostgreSQL server. Install the PostgreSQL server "
        "package and put its pg_config on PATH."
    )
    pg_config = shutil.which("pg_config")
    if pg_config is None:
        raise FileNotFoundError(f"pg_config is not on PATH. {advice}")
    directory = subprocess.check_output([pg_config, "--bindir"], text=True).strip()
    for program in ("initdb", "pg_ctl"):
        if shutil.which(program, path=directory) is None:
            raise FileNotFoundError(f"{directory} has no {program}. {advice}")
    return directory


def _keep_server(programs: Path) -> None:
    """Run a new server until standard input closes, which a killed test also does."""
    # The path of a Unix socket has a length limit, so this does not follow TMPDIR.
    with tempfile.TemporaryDirectory(prefix="sup-postgres-", dir="/tmp") as directory:
        settings = {
            "listen_addresses": "",
            "unix_socket_directories": directory,
            "fsync": "off",
            "log_min_messages": "fatal",
        }

        def run(program: str, *arguments: str) -> None:
            subprocess.run(
                [programs / program, "-D", f"{directory}/data", *arguments],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                check=True,
            )

        run(
            "initdb",
            f"--username={SUPERUSER}",
            "--auth=trust",
            "--encoding=UTF8",
            "--no-sync",
            *(f"--set={name}={value}" for name, value in settings.items()),
        )
        try:
            run("pg_ctl", "start")
            print(directory, flush=True)
            sys.stdin.read()
        finally:
            run("pg_ctl", "stop", "--mode=immediate")


if __name__ == "__main__":
    _keep_server(Path(sys.argv[1]))
