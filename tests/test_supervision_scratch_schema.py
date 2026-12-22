"""An interrupted live test leaves no schema in the shared database."""

from __future__ import annotations

import importlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from supervision_scratch_schema import OWNER_DSN

HOLD_A_SCHEMA = """
import sys, time
from supervision_scratch_schema import scratch_schema
with scratch_schema("sup_interrupted") as name:
    print(name, flush=True)
    time.sleep(60)
"""


def _schema_exists(name: str) -> bool:
    psycopg = importlib.import_module("psycopg")
    with psycopg.connect(OWNER_DSN) as connection:
        row = connection.execute("SELECT to_regnamespace(%s)::text", (name,)).fetchone()
    return row != (None,)


@pytest.mark.live
@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM, signal.SIGKILL])
def test_a_stopped_test_process_leaves_no_schema(signum: signal.Signals) -> None:
    if os.environ.get("DENUBIS_LIVE_TESTS") != "1":
        pytest.skip("Set DENUBIS_LIVE_TESTS=1 to run live PostgreSQL tests")
    with subprocess.Popen(
        [sys.executable, "-c", HOLD_A_SCHEMA],
        cwd=Path(__file__).parent,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    ) as holder:
        assert holder.stdout is not None
        name = holder.stdout.readline().strip()
        assert _schema_exists(name)
        holder.send_signal(signum)
        holder.wait(timeout=60)
    deadline = time.monotonic() + 30
    while _schema_exists(name) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _schema_exists(name)
