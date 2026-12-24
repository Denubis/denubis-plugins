"""Health checks through the RPC, command line, MCP and daemon startup."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from importlib.metadata import version
from pathlib import Path

import pytest
from denubis_supervision import cli, service
from denubis_supervision.build import build_service
from denubis_supervision.client import SupervisionClient
from denubis_supervision.daemon import SupervisionDaemon
from denubis_supervision.mcp_server import SupervisionMCPServer
from denubis_supervision.process_owner import (
    ProcessCleanupError,
    ProcessOwner,
    socket_record_path,
)
from denubis_supervision.protocol import Request
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.tmux import TmuxController, TmuxError


@pytest.fixture(autouse=True)
def tools(tmp_path, monkeypatch):
    for name in ("tmux", "codex", "claude", "agy", "uv"):
        (tmp_path / name).symlink_to("/bin/true")
    shell = tmp_path / "shell"
    shell.write_text('#!/bin/sh\n[ "$*" = "-l -c true" ]\n')
    shell.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("SHELL", str(shell))
    return tmp_path


def report(svc, repair=False):
    response = svc.handle_request(Request(method="doctor", params={"repair": repair}))
    assert response.ok and response.result, response.error
    return response.result


def test_healthy_and_shell_stderr(tools):
    svc = SupervisionService(InMemoryStore())
    result = report(svc)
    assert result["ok"] and result["version"] == version("denubis-supervision")
    assert Path(result["package_path"]) == Path(service.__file__).parent
    env = result["environment"]
    assert env["executable"] == sys.executable and env["PATH"] == str(tools)
    assert env["tools"]["tmux"] == str(tools / "tmux")
    (tools / "shell").write_text("#!/bin/sh\necho noisy >&2\n")
    result = report(svc)
    assert not result["ok"] and "noisy" in str(result["environment"])
    (tools / "shell").write_text("#!/bin/sh\nexit 7\n")
    assert not report(svc)["ok"]


@pytest.mark.parametrize("kind", ["reviewer", "codex_app_server"])
@pytest.mark.parametrize("repair", [False, True])
def test_in_progress(tools, kind, repair):
    owner = ProcessOwner(tools / "records")
    svc = SupervisionService(InMemoryStore())
    svc.set_process_owner(owner)
    socket = tools / "records" / "worker.sock"
    child = owner.start(["/bin/sleep", "60"], kind=kind, sockets=(socket,))
    socket.touch()
    try:
        result = report(svc, repair)
        assert not child.exited() and child.path.exists() and socket.exists()
        assert result["ok"] and not result["orphaned_groups"]
        assert result["in_progress"] == [{"pgid": child.pid, "kind": kind}]
        invalid = svc.handle_request(
            Request(method="doctor", params={"repair": "false"})
        )
        assert not invalid.ok and not child.exited()
    finally:
        owner.stop(child)


def test_bound_reviewer_registration(tools):
    owner = ProcessOwner(tools / "records")
    svc = SupervisionService(InMemoryStore())
    svc.set_process_owner(owner)
    with subprocess.Popen(["/bin/sleep", "60"], start_new_session=True) as proc:
        try:
            path = owner.record_external_group(
                proc.pid, kind="bound_reviewer", record_path=tools / "pane.owner.json"
            )
            result = report(svc, True)
            assert proc.poll() is None and result["ok"]
            assert result["in_progress"] == [
                {"pgid": proc.pid, "kind": "bound_reviewer"}
            ]
            owner.set_external_presence(path, "expired", pid=proc.pid)
            assert report(svc)["orphaned_groups"][0]["pgid"] == proc.pid
        finally:
            proc.terminate()


def test_failed_stop_with_unreaped_leader(tools, monkeypatch):
    owner = ProcessOwner(tools / "records")
    svc = SupervisionService(InMemoryStore())
    svc.set_process_owner(owner)
    child = owner.start(["/bin/true"], kind="reviewer")
    try:
        os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)
        with monkeypatch.context() as patch:

            def unavailable(_pid):
                raise OSError("cannot enumerate members")

            patch.setattr(
                "denubis_supervision.process_owner.group_members", unavailable
            )
            with pytest.raises(ProcessCleanupError, match="cannot enumerate"):
                owner.stop(child)
        assert not report(svc)["ok"] and child.path.exists()
        repaired = report(svc, True)
        assert repaired["ok"], repaired["cleanup_errors"]
        assert not child.path.exists()
        with pytest.raises(ChildProcessError):
            os.waitpid(child.pid, os.WNOHANG)
    finally:
        owner.stop(child)


def test_orphan_and_refused_record(tools):
    owner = ProcessOwner(tools / "records")
    svc = SupervisionService(InMemoryStore())
    svc.set_process_owner(ProcessOwner(owner.directory))
    socket = tools / "worker.sock"
    socket.touch()
    child = owner.start(["/bin/sleep", "60"], kind="test", sockets=(socket,))
    try:
        result = report(svc)
        assert not result["ok"] and result["orphaned_groups"][0]["pgid"] == child.pid
        assert (
            str(socket) in result["leftover_sockets"]
            and str(child.path) in result["owner_records"]
        )
        original = child.path.read_text()
        child.path.write_text(json.dumps({**json.loads(original), "start_time": None}))
        try:
            refused = report(svc, True)
            assert not refused["ok"] and "no recorded start time" in str(refused)
            assert not child.exited() and child.path.exists()
        finally:
            child.path.write_text(original)
        reaper = threading.Thread(target=child._proc.wait)
        reaper.start()
        try:
            assert report(svc, True)["ok"]
            assert child.exited() and not child.path.exists() and not socket.exists()
        finally:
            reaper.join(timeout=2)
    finally:
        owner.stop(child)
    broken = socket_record_path(tools / "records" / "bad.sock")
    broken.write_text("bad")
    assert str(broken) in report(svc)["owner_records"]
    assert not report(svc, True)["ok"] and broken.exists()


def test_missing_server_and_missing_path(tools):
    def observe(_argv):
        raise TmuxError("no server running on /example")

    svc = SupervisionService(InMemoryStore(), tmux=TmuxController(observe))
    SupervisionService(
        svc.store, tmux=TmuxController(lambda _: "12\t$1\t@1\t%1\t99")
    ).register_presence(
        harness="claude",
        project_realpath="/tmp",
        tmux_pane="%1",
        tmux_window="@1",
        tmux_server_pid=12,
        pid=99,
    )
    (tools / "tmux").unlink()
    result = report(svc)
    assert result["servers"]["12"][0]["status"] == "dead-server"
    repaired = report(svc, True)
    assert not repaired["servers"] and not repaired["ok"]
    assert repaired["environment"]["tools"]["tmux"] is None


def test_cli_mcp_and_socket_failure(tools, capsys):
    path = tools / "d.sock"
    args = ["--socket", str(path), "doctor"]
    assert cli.main(args) == 1
    assert str(path) in capsys.readouterr().out
    daemon = SupervisionDaemon(path, build_service(path, InMemoryStore()))
    thread = threading.Thread(target=daemon.serve_forever)
    thread.start()
    try:
        assert daemon.wait_until_ready()
        mcp = SupervisionMCPServer(socket_path=path)
        for failed in (False, True):
            if failed:
                (tools / "tmux").unlink()
            assert cli.main([*args, "--repair"]) == int(failed)
            result = json.loads(capsys.readouterr().out)["result"]
            reply = mcp.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "supervision_doctor",
                        "arguments": {"repair": True},
                    },
                }
            )
            assert reply and reply["result"]["isError"] is failed
            assert json.loads(reply["result"]["content"][0]["text"]) == result
    finally:
        daemon.shutdown()
        thread.join(6)
        assert not thread.is_alive()


def test_startup_logs_once_and_serves_ping(tools):
    (tools / "tmux").unlink()
    socket = tools / "startup.sock"
    with subprocess.Popen(
        [
            str(Path(sys.executable).with_name("supervision-daemon")),
            "--in-memory",
            "--socket",
            str(socket),
        ],
        stderr=subprocess.PIPE,
        text=True,
    ) as daemon:
        try:
            client = SupervisionClient(socket)
            deadline = time.monotonic() + 6
            while not client.call("ping", {}).ok:
                assert daemon.poll() is None and time.monotonic() < deadline
                time.sleep(0.02)
        finally:
            daemon.terminate()
            _, stderr = daemon.communicate(timeout=7)
    assert len(stderr.splitlines()) == 1 and "tmux" in stderr


def test_legacy_scope_and_unclaimed_socket(tools):
    legacy = tools / "legacy"
    legacy.mkdir()
    socket = legacy / "codex-old.sock"
    socket.touch()
    owner = ProcessOwner(tools / "records", legacy_directory=legacy)
    svc = SupervisionService(InMemoryStore())
    svc.set_process_owner(owner)
    result = report(svc)
    assert not result["ok"] and result["leftover_sockets"] == [str(socket)]
    with subprocess.Popen(["/bin/true"], start_new_session=True) as child:
        assert child.wait() == 0
        record = socket_record_path(socket)
        record.write_text(json.dumps({"pid": child.pid, "socket_path": str(socket)}))
        assert str(record) in report(svc)["owner_records"]
        assert not owner.shutdown()
        assert socket.exists() and record.exists()
        assert report(svc, True)["ok"]
        assert not socket.exists() and not record.exists()


@pytest.mark.parametrize("repair", [False, True])
def test_registration_during_doctor(tools, repair):
    svc = SupervisionService(
        InMemoryStore(), tmux=TmuxController(lambda _: "12\t$1\t@1\t%1\t99")
    )

    class RegisterOnInventory(ProcessOwner):
        def records(self, legacy=()):
            if not svc.store.list_active_presences():
                row = svc.register_presence(
                    harness="claude",
                    project_realpath="/tmp",
                    tmux_pane="%1",
                    tmux_window="@1",
                    tmux_server_pid=12,
                    pid=99,
                )
                self.set_external_presence(path, row["presence_id"], pid=proc.pid)
            return super().records(legacy)

    owner = RegisterOnInventory(tools / "records")
    svc.set_process_owner(owner)
    with subprocess.Popen(["/bin/sleep", "60"], start_new_session=True) as proc:
        try:
            path = owner.record_external_group(
                proc.pid, kind="bound_reviewer", record_path=tools / "pane.owner.json"
            )
            result = report(svc, repair)
            assert proc.poll() is None and path.exists()
            assert result["ok"] and not result["orphaned_groups"]
        finally:
            proc.terminate()


@pytest.mark.parametrize("case", ["pane_before_registration", "owner_write", "unbound"])
def test_abandoned_server(tools, monkeypatch, case):
    from denubis_supervision import process_owner
    from supervision_fake_tmux import FakeTmux

    owner = ProcessOwner(tools / "records")
    socket = tools / "worker.sock"
    child = owner.start(
        ["/bin/sleep", "180"], kind="codex_app_server", sockets=(socket,)
    )
    socket.touch()
    panes = FakeTmux(12, {"%1": ("@1", 99)})

    class Adapter:
        def record_presence_owner(self, endpoint, presence_id):
            assert endpoint == str(socket)
            child.set_presence(presence_id)

    svc = SupervisionService(InMemoryStore(), tmux=panes, adapters={"codex": Adapter()})
    svc.set_process_owner(owner)
    try:
        if case == "pane_before_registration":
            panes.kill_pane("%1")
            assert report(svc, True)["in_progress"]
            now = time.monotonic
            with monkeypatch.context() as patch:
                patch.setattr(process_owner.time, "monotonic", lambda: now() + 61)
                assert report(svc)["orphaned_groups"]
                assert report(svc, True)["ok"]
        else:

            def fail_write(path, record):
                raise OSError("owner record write failed")

            with monkeypatch.context() as patch:
                if case == "owner_write":
                    patch.setattr(process_owner, "_write_record", fail_write)
                response = svc.handle_request(
                    Request(
                        method="register_presence",
                        params={
                            "harness": "codex",
                            "project_realpath": str(tools),
                            "tmux_pane": "%1",
                            "tmux_window": "@1",
                            "tmux_server_pid": 12,
                            "pid": 99,
                            "endpoint_kind": "codex_rpc",
                            "endpoint_addr": str(socket),
                        },
                    )
                )
            if case == "owner_write":
                assert not response.ok and "owner record write failed" in str(
                    response.error
                )
            else:
                assert response.ok and report(svc, True)["ok"] and not child.exited()
                panes.kill_pane("%1")
                assert svc.reconcile_live_panes()["retired_edges"] == []
            assert not svc.store.list_active_presences()
            assert report(svc)["orphaned_groups"][0]["pgid"] == child.pid
            assert report(svc, True)["ok"]
        assert child.exited() and not child.path.exists() and not socket.exists()
    finally:
        owner.stop(child)


def test_server_registration_during_repair(tools):
    from supervision_fake_tmux import FakeTmux

    class RegisterOnLookup(InMemoryStore):
        def get_presence(self, presence_id):
            if presence_id == "expired":
                child.set_presence(active)
            return super().get_presence(presence_id)

    owner = ProcessOwner(tools / "records")
    svc = SupervisionService(RegisterOnLookup(), tmux=FakeTmux(12, {"%1": ("@1", 99)}))
    svc.set_process_owner(owner)
    active = svc.register_presence(
        harness="codex",
        project_realpath=str(tools),
        tmux_pane="%1",
        tmux_window="@1",
        tmux_server_pid=12,
        pid=99,
    )["presence_id"]
    child = owner.start(
        ["/bin/sleep", "60"],
        kind="codex_app_server",
        presence_id="expired",
        sockets=(tools / "server.sock",),
    )
    try:
        assert report(svc, True)["ok"]
        assert child.record.presence_id == active
        assert not child.exited() and child.path.exists()
    finally:
        owner.stop(child)
