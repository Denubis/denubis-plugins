"""Apply supervision schema migrations as the operator's owner role."""

from __future__ import annotations

import argparse
import importlib
import os
import sys
from typing import TYPE_CHECKING

from denubis_supervision.schema import ROLE_OWNER, PresenceEnd, apply_migrations
from denubis_supervision.tmux import TmuxError, query_pane

if TYPE_CHECKING:
    from collections.abc import Sequence


def _report_ended(row: PresenceEnd) -> None:
    print(f"Ended presence {row.presence_id} ({row.reason})")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="supervision-migrate")
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--schema", required=True)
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
        with psycopg.connect(args.dsn, options=f"-c role={ROLE_OWNER}") as conn:
            applied = apply_migrations(
                conn, schema=args.schema, report_ended=_report_ended
            )
    except (psycopg.Error, TmuxError, ValueError) as exc:
        print(f"supervision-migrate: {exc}", file=sys.stderr)
        return 1
    versions = ", ".join(map(str, applied)) or "none pending"
    print(f"Applied migrations: {versions}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
