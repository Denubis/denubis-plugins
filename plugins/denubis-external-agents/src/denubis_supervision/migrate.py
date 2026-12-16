"""Apply supervision schema migrations as the record owner."""

from __future__ import annotations

import argparse
import importlib
import os
import sys
from typing import TYPE_CHECKING, Any

from denubis_supervision import schema
from denubis_supervision.schema import PresenceEnd, apply_migrations
from denubis_supervision.tmux import TmuxError, query_pane

if TYPE_CHECKING:
    from collections.abc import Sequence


def _report_ended(row: PresenceEnd) -> None:
    print(f"Ended presence {row.presence_id} ({row.reason})")


def _prepare_owner(conn: Any, name: str) -> frozenset[str]:
    """Select the record owner for this transaction and identify fresh role setup."""
    roles = [schema.ROLE_OWNER, schema.ROLE_APP, schema.ROLE_READER]
    current, owners, available, can_create = conn.execute(
        """
        SELECT current_user,
               ARRAY(SELECT DISTINCT tableowner::text FROM pg_catalog.pg_tables
                     WHERE schemaname = %s AND tablename = ANY(%s)),
               ARRAY(SELECT rolname::text FROM pg_catalog.pg_roles
                     WHERE rolname = ANY(%s)),
               (SELECT has_schema_privilege(oid, %s, 'CREATE')
                  FROM pg_catalog.pg_roles WHERE rolname = %s)
        """,
        (name, list(schema.TABLES), roles, name, schema.ROLE_OWNER),
    ).fetchone()
    if len(owners) > 1:
        raise ValueError(f"Schema {name} has conflicting record owners: {owners}")
    owner = schema.ROLE_OWNER if can_create else current
    if owners:
        owner = owners[0]
    if owner != current:
        sql = importlib.import_module("psycopg.sql")
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(owner)))
    # Existing relations keep their own ACLs. Only provision a new record.
    return frozenset() if owners else frozenset(available) - {schema.ROLE_OWNER}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="supervision-migrate")
    parser.add_argument("--dsn", required=True)
    parser.add_argument(
        "--schema",
        default=schema.DEFAULT_SCHEMA,
        help="Postgres schema name (default: %(default)s)",
    )
    args = parser.parse_args(argv)

    pane = os.environ.get("TMUX_PANE", "")
    if not os.environ.get("TMUX") or not pane:
        print("supervision-migrate must run from inside tmux", file=sys.stderr)
        return 1
    try:
        query_pane(pane)
    except TmuxError as exc:
        print(f"supervision-migrate could not reach tmux: {exc}", file=sys.stderr)
        return 1

    try:
        psycopg = importlib.import_module("psycopg")
    except ImportError as exc:
        print(f"supervision-migrate requires the daemon extra: {exc}", file=sys.stderr)
        return 1
    try:
        with psycopg.connect(args.dsn) as conn:
            provision = _prepare_owner(conn, args.schema)
            applied = apply_migrations(
                conn,
                schema=args.schema,
                apply_grants=provision,
                report_ended=_report_ended,
            )
    except (psycopg.Error, TmuxError, ValueError, schema.SchemaVersionError) as exc:
        print(f"supervision-migrate: {exc}", file=sys.stderr)
        return 1
    versions = ", ".join(map(str, applied)) or "none pending"
    print(f"Applied migrations: {versions}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
