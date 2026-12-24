"""Codex startup probes, model catalogue validation and server ownership."""

from unittest.mock import Mock

import pytest
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.adapters.codex_connection import (
    CodexAdapterError,
    CodexRpcClient,
)
from denubis_supervision.adapters.codex_launch import (
    _default_launch_app_server,
    _project_trust_required,
    _startup_rpc_blocker,
    default_runtime_dir,
    load_cli_catalogue,
    strip_question_tools,
)
from denubis_supervision.process_owner import OwnedProcess, ProcessOwner


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ([], "not a JSON object"),
        ({}, "no list of models"),
        ({"models": [1]}, "not a JSON object"),
        ({"models": [{"experimental_supported_tools": [1]}]}, "unrecognised shape"),
    ],
)
def test_invalid_catalogue(value, reason):
    with pytest.raises(CodexAdapterError, match=reason):
        strip_question_tools(value)


def test_catalogue_retries_and_reports_both_failures(monkeypatch):
    run = Mock(
        side_effect=[
            Mock(returncode=1),
            Mock(returncode=0, stdout="{}"),
            Mock(returncode=0, stdout="?"),
            Mock(returncode=0, stdout="[]"),
        ]
    )
    monkeypatch.setattr("denubis_supervision.adapters.codex_launch.subprocess.run", run)
    assert load_cli_catalogue() == {}
    with pytest.raises(CodexAdapterError, match=r"invalid JSON.*top-level JSON"):
        load_cli_catalogue()
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    assert default_runtime_dir().name == "codex"


def test_startup_without_project_config():
    client = Mock(spec=CodexRpcClient)
    client.call.return_value = {}
    assert _startup_rpc_blocker(client, None) == "still_booting"
    assert not _project_trust_required({"config": {"projects": {}}}, "/repo")


def test_socket_start_and_early_exit(tmp_path):
    path = tmp_path / "s"
    owner = Mock(spec=ProcessOwner)
    proc = owner.start.return_value
    proc.exited.return_value = True
    with pytest.raises(CodexAdapterError, match="exited early"):
        _default_launch_app_server(path, owner=owner)
    owner.stop.assert_called_once_with(proc)
    path.touch()
    assert _default_launch_app_server(path, owner=owner) is proc


def test_new_launch_uses_rebound_owner(monkeypatch, tmp_path):
    adapter = CodexAdapter()
    owner = ProcessOwner()
    adapter.set_process_owner(owner)
    proc = Mock(spec=OwnedProcess)
    launch = Mock(return_value=proc)
    monkeypatch.setattr(
        "denubis_supervision.adapters.codex_launch._default_launch_app_server", launch
    )
    path = tmp_path / "s"
    assert adapter._launch.ensure_app_server(path) is proc
    assert launch.call_args.kwargs["owner"] is owner
    adapter.record_presence_owner(str(path), "presence")
    proc.set_presence.assert_called_once_with("presence")
    assert adapter._cleanup_spawn_server(path, None) == []


def test_startup_deadline_and_reprobe(monkeypatch, tmp_path):
    adapter = CodexAdapter()
    path = tmp_path / "s"
    path.touch()
    poll = Mock(return_value=(None, "still_booting"))
    monkeypatch.setattr(adapter._launch, "_poll_initial_thread_once", poll)
    assert adapter._launch._discover_initial_thread(path, "/repo", "", timeout=0) == (
        None,
        "still_booting",
    )
    poll.side_effect = [(None, None), ("found", None)]
    assert adapter._launch._discover_initial_thread(path, "/repo", "") == (
        "found",
        None,
    )


def test_pane_gone_on_failed_connection(monkeypatch, tmp_path):
    adapter = CodexAdapter()
    monkeypatch.setattr(adapter._tmux, "pane_exited", lambda pane: True)
    assert (
        adapter.check_presence(
            {"endpoint_addr": str(tmp_path / "missing"), "tmux_pane": "%1"}
        ).status
        == "pane_exited"
    )


def test_server_timeout_and_ambiguous_loaded_threads(tmp_path, monkeypatch):
    path = tmp_path / "s"
    owner = Mock(spec=ProcessOwner)
    owner.start.return_value.exited.return_value = False
    with pytest.raises(CodexAdapterError, match="timed out"):
        _default_launch_app_server(path, owner=owner, timeout=0)
    owner.stop.assert_called_once_with(owner.start.return_value)
    client = Mock(spec=CodexRpcClient, wire=Mock())
    client.loaded_threads.return_value = ["a", "b"]
    connection = Mock(return_value=(Mock(), client))
    monkeypatch.setattr("denubis_supervision.adapters.codex_launch.connect", connection)
    adapter = CodexAdapter()
    assert adapter._launch._poll_initial_thread_once(path, None) == (None, None)
    assert adapter.check_presence({}).status == "unavailable"


@pytest.mark.parametrize("early", [True, False])
def test_spawn_reports_cleanup_failures(early, tmp_path):
    from denubis_supervision.process_owner import ProcessCleanupError
    from denubis_supervision.tmux import TmuxController

    owner = Mock(spec=ProcessOwner)
    owner.stop.side_effect = ProcessCleanupError("cleanup failed")
    tmux = Mock(spec=TmuxController)
    tmux.split_window.return_value = "%1"
    tmux.pane_exited.return_value = True
    launcher = Mock(return_value=Mock(spec=OwnedProcess))
    if early:
        launcher.side_effect = ProcessCleanupError("cleanup failed")
    adapter = CodexAdapter(
        tmux=tmux,
        process_owner=owner,
        server_launcher=launcher,
        runtime_dir=tmp_path,
        catalogue_loader=lambda: {"models": []},
    )
    result = adapter.spawn(
        "@1", cwd=str(tmp_path), socket_path=tmp_path / "s", model="gpt-6.2-sol"
    )
    assert result.status == ("refused" if early else "pane_exited")
    assert result.payload["cleanup_errors"] == ["cleanup failed"]


def test_cleanup_keeps_failed_server_and_ignores_stale_owner(tmp_path):
    from denubis_supervision.process_owner import ProcessCleanupError

    path = tmp_path / "server"
    endpoint = str(path)
    proc = Mock(spec=OwnedProcess)
    owner = Mock(spec=ProcessOwner)
    adapter = CodexAdapter(process_owner=owner, server_launcher=lambda _: proc)
    assert adapter._launch.ensure_app_server(path) is proc
    watcher = Mock()
    adapter._watchers[endpoint] = watcher
    assert (
        adapter._cleanup_endpoint_runtime(
            endpoint, expected_proc=Mock(spec=OwnedProcess)
        )
        == []
    )
    watcher.stop.assert_not_called()
    owner.stop.assert_not_called()
    owner.stop.side_effect = ProcessCleanupError("still running")
    assert adapter._cleanup_endpoint_runtime(endpoint, expected_proc=proc) == [
        "still running"
    ]
    watcher.stop.assert_called_once_with()
    adapter.record_presence_owner(endpoint, "worker")
    proc.set_presence.assert_called_once_with("worker")
    owner.stop.side_effect = None
    assert adapter._cleanup_endpoint_runtime(endpoint, expected_proc=proc) == []
    assert owner.stop.call_count == 2
    assert adapter._cleanup_endpoint_runtime(endpoint) == []
    owner.stop_socket.assert_called_once_with(path)


def test_overlapping_cleanups_take_one_watcher_but_can_stop_the_same_server_twice(
    tmp_path,
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    path = tmp_path / "server"
    proc = Mock(spec=OwnedProcess)
    owner = Mock(spec=ProcessOwner)
    adapter = CodexAdapter(process_owner=owner, server_launcher=lambda _: proc)
    assert adapter._launch.ensure_app_server(path) is proc
    both_stopping = Barrier(2)
    watcher = Mock()
    adapter._watchers[str(path)] = watcher

    def stop(server):
        watcher.stop.assert_called_once_with()
        assert server is proc
        both_stopping.wait(timeout=5)

    owner.stop.side_effect = stop
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [
            pool.submit(
                adapter._cleanup_endpoint_runtime, str(path), expected_proc=proc
            )
            for _ in range(2)
        ]
        assert [task.result(timeout=6) for task in calls] == [[], []]
    assert owner.stop.call_count == 2
    watcher.stop.assert_called_once_with()
