"""A PostgreSQL schema for one live test."""

from __future__ import annotations

import contextlib
import importlib
import uuid
from typing import TYPE_CHECKING

from denubis_supervision.schema import ROLE_OWNER

if TYPE_CHECKING:
    from collections.abc import Iterator

OWNER_DSN = f"dbname=agent_record options='-c role={ROLE_OWNER}'"
PREFIX = "sup_scratch_"


@contextlib.contextmanager
def scratch_schema(dsn: str = OWNER_DSN) -> Iterator[str]:
    """Create an empty schema, after dropping those that killed tests left.

    A test locks its schema's name before creating it. PostgreSQL frees the lock when
    the test's connection closes, so a name that can be locked belongs to no test.
    """
    psycopg = importlib.import_module("psycopg")
    sql = importlib.import_module("psycopg.sql")
    drop = sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE")
    name = f"{PREFIX}{uuid.uuid4().hex[:12]}"
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute("SET lock_timeout = '30s'")
        found = connection.execute(
            "SELECT nspname, pg_try_advisory_lock(hashtext(nspname)) FROM pg_namespace "
            "WHERE starts_with(nspname, %s) AND pg_has_role(nspowner, 'USAGE')",
            (PREFIX,),
        ).fetchall()
        for left_behind in (schema for schema, unused in found if unused):
            connection.execute(drop.format(sql.Identifier(left_behind)))
        connection.execute("SELECT pg_advisory_lock(hashtext(%s))", (name,))
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        try:
            yield name
        finally:
            connection.execute(drop.format(sql.Identifier(name)))
