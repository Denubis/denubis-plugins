"""A PostgreSQL schema for one live test, dropped however the test process ends."""

from __future__ import annotations

import contextlib
import importlib
import subprocess
import sys
import uuid
from typing import TYPE_CHECKING, LiteralString

from denubis_supervision.schema import ROLE_OWNER

if TYPE_CHECKING:
    from collections.abc import Iterator

OWNER_DSN = f"dbname=agent_record options='-c role={ROLE_OWNER}'"


@contextlib.contextmanager
def scratch_schema(prefix: str, dsn: str = OWNER_DSN) -> Iterator[str]:
    """Create an empty schema that a separate process removes.

    A killed test runs none of its own cleanup. The remover waits for its input to
    close, which the kernel does for a dead process too.
    """
    name = f"{prefix}_{uuid.uuid4().hex[:12]}"
    remover = subprocess.Popen(
        [sys.executable, __file__, dsn, name],
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        text=True,
    )
    try:
        _execute(dsn, "CREATE SCHEMA {}", name)
        yield name
    finally:
        _, errors = remover.communicate(timeout=60)
        assert remover.returncode == 0, errors


def _execute(dsn: str, statement: LiteralString, name: str) -> None:
    psycopg = importlib.import_module("psycopg")
    sql = importlib.import_module("psycopg.sql")
    with psycopg.connect(dsn) as connection:
        connection.execute("SET LOCAL lock_timeout = '30s'")
        connection.execute(sql.SQL(statement).format(sql.Identifier(name)))


if __name__ == "__main__":
    sys.stdin.read()
    _execute(sys.argv[1], "DROP SCHEMA IF EXISTS {} CASCADE", sys.argv[2])
