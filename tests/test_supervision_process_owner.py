"""Real private process groups and owner records at the supervision boundary."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from dataclasses import asdict, replace
from typing import TYPE_CHECKING

import pytest
from denubis_supervision.process_owner import (
    OwnerRecord,
    ProcessCleanupError,
    ProcessOwner,
    group_members,
    read_owner_record,
    socket_record_path,
    stop_recorded_group,
)

if TYPE_CHECKING:
    from pathlib import Path


def _refuse_signals(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = os.killpg

    def check(pgid: int, signum: int) -> None:
        assert signum == 0, f"reader attempted to signal group {pgid} with {signum}"
        probe(pgid, signum)

    monkeypatch.setattr(os, "killpg", check)


def test_stopping_a_leader_alone_leaves_its_group_member() -> None:
    with (
        subprocess.Popen(["sleep", "30"], process_group=0) as leader,
        subprocess.Popen(["sleep", "30"], process_group=leader.pid) as member,
    ):
        try:
            leader.terminate()
            assert leader.wait(timeout=2) == -signal.SIGTERM
            assert [process.pid for process in group_members(leader.pid)] == [
                member.pid
            ]
        finally:
            member.terminate()


def test_starter_stops_descendants_before_reaping(tmp_path: Path) -> None:
    owner = ProcessOwner(tmp_path / "owners")
    command = (
        "import signal, subprocess\n"
        "signal.signal(signal.SIGTERM, lambda *_: None)\n"
        "child = subprocess.Popen(['sleep', '30'])\n"
        "print(child.pid, flush=True)\n"
        "child.wait()\n"
    )
    with (tmp_path / "ready").open("w+b") as ready:
        child = owner.start([sys.executable, "-c", command], stdout=ready, kind="test")
        try:
            from time import monotonic, sleep

            deadline = monotonic() + 2
            result = b""
            while not result and monotonic() < deadline:
                sleep(0.01)
                result = os.pread(ready.fileno(), 128, 0)
            worker = int(result)
            assert {row.pid for row in group_members(child.pid)} == {child.pid, worker}
            assert read_owner_record(child.path).pgid == child.pid
            wait = subprocess.Popen.wait

            def check_reap(proc, timeout=None):
                if proc.pid == child.pid:
                    [leader] = group_members(child.pid)
                    assert leader.pid == child.pid and leader.exited
                return wait(proc, timeout=timeout)

            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(subprocess.Popen, "wait", check_reap)
                assert owner.stop(child) == 0
            assert not child.path.exists()
            with pytest.raises(ProcessLookupError):
                os.killpg(child.pid, 0)
        finally:
            if child.path.exists():
                os.killpg(child.pid, signal.SIGTERM)
                owner.stop(child)


def test_reader_refuses_changed_start_time(tmp_path: Path) -> None:
    owner = ProcessOwner(tmp_path / "owners")
    child = owner.start(["sleep", "30"], kind="test")
    try:
        start = child.record.start_time
        if start is None:
            pytest.skip("this platform does not expose /proc process start times")
        wrong = replace(child.record, start_time=start + 1)
        child.path.write_text(json.dumps(asdict(wrong)))
        with (
            pytest.MonkeyPatch.context() as patch,
            pytest.raises(ProcessCleanupError, match="start time or group has changed"),
        ):
            _refuse_signals(patch)
            stop_recorded_group(child.path)
        assert not child.exited()
        assert child.path.is_file()
    finally:
        owner.stop(child)


def test_reader_refuses_when_leader_is_gone_with_members(tmp_path: Path) -> None:
    socket = tmp_path / "retained.sock"
    socket.touch()
    record = socket_record_path(socket)
    with (
        subprocess.Popen(["sleep", "30"], process_group=0) as leader,
        subprocess.Popen(["sleep", "30"], process_group=leader.pid) as member,
    ):
        try:
            leader.terminate()
            leader.wait(timeout=2)
            record.write_text(
                json.dumps(
                    asdict(
                        OwnerRecord(
                            leader.pid,
                            123,
                            (str(socket),),
                            None,
                            "test",
                        )
                    )
                )
            )
            with (
                pytest.MonkeyPatch.context() as patch,
                pytest.raises(ProcessCleanupError, match=f"leader gone.*{member.pid}"),
            ):
                _refuse_signals(patch)
                stop_recorded_group(record)
            assert member.poll() is None
            assert record.exists() and socket.exists()
        finally:
            member.terminate()


@pytest.mark.parametrize("legacy", [False, True])
def test_reader_removes_record_for_empty_group(tmp_path: Path, legacy: bool) -> None:
    socket = tmp_path / "gone.sock"
    socket.touch()
    with subprocess.Popen(["sleep", "30"], start_new_session=True) as leader:
        leader.terminate()
        leader.wait(timeout=2)
    record = socket_record_path(socket)
    data = (
        {"pid": leader.pid, "socket_path": str(socket)}
        if legacy
        else asdict(OwnerRecord(leader.pid, 123, (str(socket),), None, "test"))
    )
    record.write_text(json.dumps(data))
    stop_recorded_group(record)
    assert not record.exists()
    assert not socket.exists()


def test_reader_preserves_live_legacy_record(tmp_path: Path) -> None:
    socket = tmp_path / "legacy.sock"
    socket.touch()
    record = socket_record_path(socket)
    with subprocess.Popen(["sleep", "30"], start_new_session=True) as leader:
        try:
            record.write_text(
                json.dumps({"pid": leader.pid, "socket_path": str(socket)})
            )
            with (
                pytest.MonkeyPatch.context() as patch,
                pytest.raises(ProcessCleanupError, match="no recorded start time"),
            ):
                _refuse_signals(patch)
                stop_recorded_group(record)
            assert leader.poll() is None
            assert record.is_file() and socket.exists()
        finally:
            leader.terminate()


def test_reader_stops_a_group_with_matching_start_time(tmp_path: Path) -> None:
    path = tmp_path / "test.owner.json"
    with subprocess.Popen(["sleep", "30"], start_new_session=True) as leader:
        [status] = group_members(leader.pid)
        if status.start_time is None:
            leader.terminate()
            pytest.skip("this platform does not expose /proc process start times")
        path.write_text(
            json.dumps(
                asdict(OwnerRecord(leader.pid, status.start_time, (), None, "test"))
            )
        )
        reaper = threading.Thread(target=leader.wait)
        reaper.start()
        try:
            stop_recorded_group(path)
            reaper.join(timeout=2)
            assert not reaper.is_alive()
            assert not path.exists()
            with pytest.raises(ProcessLookupError):
                os.killpg(leader.pid, 0)
        finally:
            if reaper.is_alive():
                leader.terminate()
                reaper.join(timeout=2)
