"""Live tests clear up after a killed one, and leave a running one alone."""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from supervision_scratch_schema import OWNER_DSN, scratch_schema

HOLD_A_SCHEMA = """
import time
from supervision_scratch_schema import scratch_schema
with scratch_schema() as name:
    print(name, flush=True)
    time.sleep(60)
"""


@pytest.fixture(autouse=True)
def live_postgres() -> None:
    if os.environ.get("DENUBIS_LIVE_TESTS") != "1":
        pytest.skip("Set DENUBIS_LIVE_TESTS=1 to run live PostgreSQL tests")


def _schema_exists(name: str) -> bool:
    psycopg = importlib.import_module("psycopg")
    with psycopg.connect(OWNER_DSN) as connection:
        row = connection.execute("SELECT to_regnamespace(%s)::text", (name,)).fetchone()
    return row != (None,)


@pytest.mark.live
def test_the_next_run_drops_a_killed_runs_schema() -> None:
    with subprocess.Popen(
        [sys.executable, "-c", HOLD_A_SCHEMA],
        cwd=Path(__file__).parent,
        stdout=subprocess.PIPE,
        text=True,
    ) as holder:
        assert holder.stdout is not None
        name = holder.stdout.readline().strip()
        assert _schema_exists(name)
        holder.kill()
    # PostgreSQL frees the lock when it notices that the connection has closed.
    deadline = time.monotonic() + 30
    while _schema_exists(name) and time.monotonic() < deadline:
        with scratch_schema():
            pass
        time.sleep(0.1)
    assert not _schema_exists(name)


@pytest.mark.live
def test_a_running_tests_schema_is_left_alone() -> None:
    with scratch_schema() as running:
        with scratch_schema() as other:
            assert _schema_exists(running)
            assert _schema_exists(other)
        assert not _schema_exists(other)
        assert _schema_exists(running)
    assert not _schema_exists(running)
