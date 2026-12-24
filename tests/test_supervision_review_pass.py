"""Tests for ephemeral cross-model review-pass orchestrator (AC-08)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.process_owner import (
    OwnedProcess,
    ProcessOwner,
    read_owner_record,
)
from denubis_supervision.protocol import ErrorCode, ProtocolError, Request
from denubis_supervision.review_pass import (
    CLAUDE_READONLY_DISALLOWED_TOOLS,
    DEFAULT_REVIEW_TIMEOUT,
    BoundReviewer,
    ReviewPassError,
    _build_review_exec_argv,
    _default_execute_review,
    readonly_spawn_args,
    run_review_pass,
    verify_quote_provenance,
)
from denubis_supervision.review_staging import stage_review_tree_with_map
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.sessions import PaneChanges, pane_changes
from denubis_supervision.tmux import PaneMembership, TmuxController, TmuxPaneGone
from supervision_fake_codex import codex_reviewer_adapter
from supervision_fake_tmux import FakeTmux, ReviewPane
from test_supervision_store_contract import store as contract_store

__all__ = ["contract_store"]

if TYPE_CHECKING:
    from collections.abc import Sequence

    from denubis_supervision.adapters.codex import CodexAdapter


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=repo, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / ".gitignore").write_text(".env\nsecrets/\n*.log\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "module.py").write_text(
        "def compute(x: int) -> int:\n    return x * 2\n",
        encoding="utf-8",
    )
    (repo / ".env").write_text("API_KEY=super-secret\n", encoding="utf-8")
    (repo / "secrets").mkdir()
    (repo / "secrets" / "token.txt").write_text("do-not-leak\n", encoding="utf-8")
    (repo / "debug.log").write_text("ignored log\n", encoding="utf-8")


@pytest.mark.parametrize("harness", ["claude", "codex", "agy"])
def test_review_pass_refuses_same_harness(tmp_path: Path, harness: str) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    tmux_calls: list[tuple[str, ...]] = []
    tmux = TmuxController(runner=lambda cmd: (tmux_calls.append(cmd), "%99\n")[1])

    with pytest.raises(ReviewPassError, match="same-harness"):
        run_review_pass(
            supervisor_harness=harness,
            reviewer_harness=harness,
            source_root=repo,
            target_window="@1",
            tmux=tmux,
        )
    assert tmux_calls == []


def test_stage_review_tree_excludes_gitignored_and_guards_include(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)

    staged, _ = stage_review_tree_with_map(repo, staging_parent=tmp_path)
    try:
        assert staged.is_dir()
        assert (staged / "src" / "module.py").is_file()
        assert not (staged / ".env").exists()
        assert not (staged / "secrets" / "token.txt").exists()
        assert not (staged / "debug.log").exists()
    finally:
        if staged.exists():
            import shutil

            shutil.rmtree(staged)

    # Explicitly including a gitignored path without include_confirmed is refused
    with pytest.raises(ReviewPassError, match="include_confirmed"):
        stage_review_tree_with_map(
            repo,
            include=(".env",),
            include_confirmed=False,
            staging_parent=tmp_path,
        )

    # Explicitly including a gitignored path WITH include_confirmed=True succeeds
    staged_confirmed, _ = stage_review_tree_with_map(
        repo,
        include=(".env",),
        include_confirmed=True,
        staging_parent=tmp_path,
    )
    try:
        assert (staged_confirmed / ".env").read_text(encoding="utf-8") == (
            "API_KEY=super-secret\n"
        )
    finally:
        if staged_confirmed.exists():
            import shutil

            shutil.rmtree(staged_confirmed)

    # Recursive .gitignore check: including a directory containing subdir/.env
    # is refused without include_confirmed=True
    subdir = repo / "subdir"
    subdir.mkdir()
    (subdir / "ok.txt").write_text("visible\n", encoding="utf-8")
    (subdir / ".env").write_text("NESTED_SECRET=1\n", encoding="utf-8")
    with pytest.raises(ReviewPassError, match="include_confirmed"):
        stage_review_tree_with_map(
            repo,
            include=("subdir",),
            include_confirmed=False,
            staging_parent=tmp_path,
        )


def test_readonly_spawn_args_per_harness() -> None:
    codex_args = readonly_spawn_args("codex")
    assert codex_args[0] == "codex"
    assert "-s" in codex_args
    assert codex_args[codex_args.index("-s") + 1] == "read-only"

    claude_args = readonly_spawn_args("claude")
    assert claude_args[0] == "claude"
    assert "--disallowed-tools" in claude_args
    disallowed = set(
        claude_args[claude_args.index("--disallowed-tools") + 1].split(",")
    )
    expected_claude_disallowed = {
        "Bash",
        "BashOutput",
        "KillShell",
        "Write",
        "Edit",
        "NotebookEdit",
        "Task",
        "Agent",
        "AskUserQuestion",
    }
    assert expected_claude_disallowed <= disallowed

    agy_args = readonly_spawn_args("agy")
    assert agy_args[0] == "agy"
    assert "--settings" in agy_args
    assert "write_file(*)" in agy_args[agy_args.index("--settings") + 1]
    assert "edit_file(*)" in agy_args[agy_args.index("--settings") + 1]
    assert "--mode" not in agy_args

    with pytest.raises(ReviewPassError, match="unsupported reviewer harness"):
        readonly_spawn_args("unknown")


@pytest.mark.parametrize("interactive", [True, False])
def test_agy_review_deny_matches_native_file_and_command_permissions(
    tmp_path: Path, interactive: bool
) -> None:
    argv = (
        readonly_spawn_args("agy", staging_dir=tmp_path)
        if interactive
        else _build_review_exec_argv("agy", tmp_path, "Review the fixture")
    )
    permissions = json.loads(argv[argv.index("--settings") + 1])["permissions"]
    # Google documents action(*) as matching every target in that namespace.
    assert set(permissions["deny"]) >= {
        "write_file(*)",
        "edit_file(*)",
        "command(*)",
        "run_command(*)",
    }
    assert "allow" not in permissions


def test_staging_excludes_an_unconfirmed_external_symlink(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    external = tmp_path / "outside"
    external.write_text("not in the review scope")
    (source / "shortcut").symlink_to(external)
    staged, _ = stage_review_tree_with_map(source, staging_parent=tmp_path)
    assert not (staged / "shortcut").exists()


def test_confirmed_external_directory_preserves_canonical_in_scope_files(
    tmp_path: Path,
) -> None:
    source, external = tmp_path / "source", tmp_path / "external"
    source.mkdir()
    external.mkdir()
    target = external / "source.txt"
    target.write_text("confirmed")
    outside = tmp_path / "unconfirmed.txt"
    outside.write_text("outside selected subtree")
    (external / "inside-link.txt").symlink_to(target)
    (external / "outside-link.txt").symlink_to(outside)
    staged, locators = stage_review_tree_with_map(
        source, include=[str(external)], include_confirmed=True, staging_parent=tmp_path
    )
    assert locators["_external/00_external/inside-link.txt"] == str(target)
    assert not (staged / "_external/00_external/outside-link.txt").exists()


def test_bound_reviewer_decodes_native_claude_structured_envelope(
    tmp_path: Path,
) -> None:
    finding = {"path": "report.txt", "line": 2, "quote": "a verified quotation"}
    (tmp_path / "status").write_text("0\n")
    (tmp_path / "stderr").write_text("")
    (tmp_path / "stdout").write_text(
        json.dumps(
            {
                "type": "result",
                "result": "a prose acknowledgement",
                "structured_output": {
                    "status": "completed",
                    "summary": "Verified",
                    "findings": [finding],
                },
            }
        )
    )
    result = BoundReviewer("%8", tmp_path).wait(TmuxController())
    assert result["returncode"] == 0
    assert result["findings"] == [finding]


@pytest.mark.parametrize("return_at", [0.004, 0.1])
def test_bound_reviewer_respects_fractional_timeout(
    tmp_path: Path, return_at: float
) -> None:
    elapsed = 0.0

    class Clock:
        def monotonic(self) -> float:
            return elapsed

        def sleep(self, seconds: float, /) -> None:
            nonlocal elapsed
            elapsed += seconds
            if elapsed >= return_at:
                (tmp_path / "status").write_text("0\n")
                (tmp_path / "stderr").write_text("")
                (tmp_path / "stdout").write_text(
                    '{"summary": "Reviewed", "findings": []}'
                )

    tmux = TmuxController(runner=lambda _cmd: "123\t$0\t@1\t%8\t201\n")
    reviewer = BoundReviewer("%8", tmp_path, clock=Clock())
    if return_at < 0.01:
        assert reviewer.wait(tmux, timeout=0.01)["returncode"] == 0
        assert elapsed < 0.01
    else:
        with pytest.raises(ReviewPassError, match="timed out"):
            reviewer.wait(tmux, timeout=0.01)
        assert elapsed == pytest.approx(0.01)


def _assert_bound_review_does_not_wake_supervisor(
    service: SupervisionService, edge_id: str, supervisor_id: str
) -> None:
    start = service.store.get_event_by_producer_key(f"bound-review:start:{edge_id}")
    assert start is not None
    stop = service.record_event(
        producer_key="supervisor:stop:during-review",
        kind="stop",
        presence_id=supervisor_id,
    )
    assert "pending_wake" not in stop
    assert start["delivered_to_supervisor_at"] is not None


@pytest.mark.parametrize("mode", ["complete", "restart", "launch_failure"])
def test_bound_review_has_one_durable_terminal_transition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "fixture").write_text("header\nverified review line\n")
    output = tmp_path / "denubis-review-output-fixture"
    output.mkdir()
    started = threading.Event()
    proceed = threading.Event()
    killed = []
    store = InMemoryStore()

    class Terminal(TmuxController):
        def query_pane(self, pane_id: str) -> PaneMembership:
            if pane_id in killed:
                raise TmuxPaneGone("pane exited")
            return PaneMembership(123, "$0", "@1", pane_id, 200 + int(pane_id[1:]))

        def kill_pane(self, pane_id: str) -> None:
            assert any(
                event["kind"] in {"completion", "error"}
                for event in store.events.values()
            )
            killed.append(pane_id)

    class Reviewer(BoundReviewer):
        def release(self) -> None:
            started.set()

        def wait(
            self, tmux: TmuxController, *, timeout: float = DEFAULT_REVIEW_TIMEOUT
        ) -> dict[str, Any]:
            assert isinstance(tmux, Terminal)
            assert proceed.wait(timeout=5)
            assert timeout == 12.5
            return {
                "returncode": 0,
                "summary": "Verified",
                "text": "Verified",
                "findings": [
                    {"path": "fixture", "line": 2, "quote": "verified review line"}
                ],
            }

    if mode == "launch_failure":
        monkeypatch.setattr(threading.Thread, "start", _fail_thread_start)
    terminal = Terminal()
    service = SupervisionService(
        store,
        adapters={"codex": codex_reviewer_adapter()},
        tmux=terminal,
        bound_reviewer_spawner=lambda *args, **kwargs: Reviewer("%2", output),
        review_staging_root=tmp_path,
    )
    caller = service.register_presence(
        harness="claude",
        project_realpath=str(source),
        tmux_server_pid=123,
        tmux_window="@1",
        tmux_pane="%1",
        pid=201,
    )
    initial = service._handle_review_pass(
        {"target_harness": "codex", "prompt": "Review", "timeout": 12.5},
        caller_presence_id=caller["presence_id"],
    )
    dispatch_id, edge = initial["dispatch_id"], initial["edge_id"]
    if mode != "launch_failure":
        assert started.wait(timeout=5)
    fresh = SupervisionService(store, tmux=terminal)
    try:
        if mode == "complete":
            _assert_bound_review_does_not_wake_supervisor(
                service, edge, caller["presence_id"]
            )
        if mode == "restart":
            fresh.start_daemon_epoch()
    finally:
        proceed.set()
    deadline = time.monotonic() + 5
    while fresh.get_review_result(dispatch_id=dispatch_id)["status"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.01)
    result = fresh.get_review_result(dispatch_id=dispatch_id)
    assert fresh._handle_inspect_edge({"edge_id": edge})["review_result"] == result
    assert fresh.wait_event(edge_id=edge, timeout=0)["timed_out"] is False
    later = "ffffffff-ffff-ffff-ffff-ffffffffffff"
    assert fresh.wait_event(edge_id=edge, timeout=0, after_event_id=later)["timed_out"]
    staged = Path(initial["staging_dir"])
    assert not staged.exists()
    assert staged.parent == tmp_path
    assert killed == ["%2"]
    if mode != "complete":
        assert result["failure"] == ("restart" if mode == "restart" else "crash")
        assert store.count_returns_for_dispatch(dispatch_id) == 0
    else:
        assert result["provenance"]["status"] == "verified"
        assert store.count_returns_for_dispatch(dispatch_id) == 1


def _fail_thread_start(_thread: threading.Thread) -> None:
    raise RuntimeError("worker thread unavailable")


def _fake_review_binary(
    directory: Path, monkeypatch: pytest.MonkeyPatch, harness: str, output: str
) -> None:
    command = directory / harness
    command.write_text(f"#!{sys.executable}\nprint({output!r})\n")
    command.chmod(0o700)
    monkeypatch.setenv("PATH", str(directory), prepend=os.pathsep)


def _registered_review_caller(
    service: SupervisionService, source: Path, harness: str
) -> str:
    return str(
        service.register_presence(
            harness=harness,
            project_realpath=str(source),
            tmux_server_pid=123,
            tmux_window="@1",
            tmux_pane="%1",
            pid=201,
        )["presence_id"]
    )


@pytest.mark.parametrize(
    ("portable", "reject_stop"), [(True, False), (False, True), (False, False)]
)
def test_bound_reviewer_runs_in_the_recorded_pane_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reject_stop: bool, portable: bool
) -> None:
    if portable:
        monkeypatch.setattr(
            "denubis_supervision.process_owner._PROC", tmp_path / "missing"
        )
    source = tmp_path / "source"
    source.mkdir()
    reviewer = tmp_path / "claude"
    reviewer.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys, time\n"
        f"root = pathlib.Path({str(tmp_path)!r})\n"
        "(root / 'reviewer-argv').write_text(json.dumps(sys.argv))\n"
        "(root / 'reviewer-group').write_text(str(os.getpgrp()))\n"
        "print('Reviewer progress', file=sys.stderr, flush=True)\n"
        "while not (root / 'return').is_file(): time.sleep(0.01)\n"
        """print('{"summary": "Pane review", "findings": []}')\n"""
    )
    reviewer.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    owner = ProcessOwner(tmp_path / "owners")
    tmux = ReviewPane(tmp_path / "pane-output")
    service = SupervisionService(
        InMemoryStore(),
        adapters={"claude": object()},
        tmux=tmux,
        review_staging_root=tmp_path,
    )
    service.set_process_owner(owner)
    caller = _registered_review_caller(service, source, "codex")
    try:
        initial = service.handle_request(
            Request(
                method="review_pass",
                params={"target_harness": "claude", "prompt": "Review", "timeout": 5},
                caller_presence_id=caller,
            )
        )
        assert initial.ok, initial
        assert tmux.process is not None
        deadline = time.monotonic() + 5
        while not (tmp_path / "reviewer-group").is_file():
            assert time.monotonic() < deadline
            time.sleep(0.01)
        _assert_readonly_claude_review(tmp_path)
        [path] = owner.records()
        record = read_owner_record(path)
        assert int((tmp_path / "reviewer-group").read_text()) == tmux.process.pid
        assert record.pgid == tmux.process.pid
        _assert_worker_identity(service, record.presence_id, tmux.process.pid)
        _assert_visible_progress(tmux)
        assert initial.result is not None
        if portable:
            _assert_portable_retirement(service, initial.result, path)
            return
        elif reject_stop:
            _assert_bound_review_reports_cleanup_failure(service, initial.result, path)
            return
        (tmp_path / "return").touch()
        result = service.get_review_result(pass_id=initial.result["pass_id"])
        while result["status"] == "running" or path.exists():
            assert time.monotonic() < deadline
            time.sleep(0.01)
            result = service.get_review_result(pass_id=initial.result["pass_id"])
        assert result["status"] == "completed", result
        assert result["review_output"]["summary"] == "Pane review"
        assert "Pane review" in tmux.output.read_text()
        with pytest.raises(ProcessLookupError):
            os.killpg(record.pgid, 0)
    finally:
        (tmp_path / "return").touch()
        tmux.close()
        owner.shutdown()


def _assert_readonly_claude_review(tmp_path: Path) -> None:
    argv = json.loads((tmp_path / "reviewer-argv").read_text())
    assert "--permission-mode" not in argv
    assert argv[argv.index("--disallowed-tools") + 1] == ",".join(
        CLAUDE_READONLY_DISALLOWED_TOOLS
    )


def _assert_visible_progress(tmux: ReviewPane) -> None:
    visible_deadline = time.monotonic() + 2
    while "Reviewer progress" not in tmux.output.read_text():
        assert time.monotonic() < visible_deadline, "review progress missing from pane"
        time.sleep(0.01)


def _assert_portable_retirement(
    service: SupervisionService, initial: dict[str, Any], path: Path
) -> None:
    record = read_owner_record(path)
    assert record.start_time is None
    reply = service.handle_request(
        Request(method="retire_edge", params={"edge_id": initial["edge_id"]})
    )
    assert reply.result and reply.result["ok"], reply
    assert not path.exists()
    with pytest.raises(ProcessLookupError):
        os.killpg(record.pgid, 0)


def _assert_bound_review_reports_cleanup_failure(
    service: SupervisionService, initial: dict[str, Any], path: Path
) -> None:
    record = read_owner_record(path)
    wrong = replace(record, start_time=(record.start_time or 0) + 1)
    path.write_text(json.dumps(asdict(wrong)))
    reply = service.handle_request(
        Request(method="retire_edge", params={"edge_id": initial["edge_id"]})
    )
    assert reply.ok and reply.result is not None, reply
    assert reply.result["ok"] is False
    errors = reply.result["cleanup_errors"]
    assert "start time or group has changed" in errors[0]
    assert path.is_file()
    assert Path(initial["staging_dir"]).is_dir()
    os.killpg(record.pgid, 0)
    reader = SupervisionService(service.store)
    review = reader.handle_request(
        Request(method="review_result", params={"pass_id": initial["pass_id"]})
    )
    assert review.ok and review.result is not None, review
    assert review.result["cleanup_errors"] == errors


def test_unbound_review_retries_completion_when_supervisor_was_busy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, contract_store
) -> None:
    attempts: list[str] = []

    class Supervisor:
        def wake(self, presence: dict[str, Any], *, pointer: str) -> AdapterResult:
            attempts.append(pointer)
            if len(attempts) == 1:
                return AdapterResult(ok=False, status="refused", busy=True)
            return AdapterResult(ok=True, status="confirmed")

    store = contract_store
    pass_id = str(uuid.uuid7())
    service = SupervisionService(
        store,
        adapters={"codex": Supervisor()},
        tmux=FakeTmux(123, {"%1": ("@1", 201)}),
        sync_push_wake=True,
    )
    caller = service.register_presence(
        harness="codex",
        project_realpath=str(tmp_path),
        tmux_server_pid=123,
        tmux_window="@1",
        tmux_pane="%1",
        pid=201,
        endpoint_kind="codex_rpc",
        endpoint_addr=str(tmp_path / "supervisor.sock"),
        vendor_session_id="thread",
    )["presence_id"]
    monkeypatch.setattr(
        "denubis_supervision.service._default_execute_review",
        lambda *args, **kwargs: {"summary": "Reviewed", "findings": []},
    )
    staging = tmp_path / "staging"
    staging.mkdir()
    service._run_async_review_worker(
        pass_id=pass_id,
        edge_id="review-edge",
        dispatch_id="review-dispatch",
        supervisor_harness="codex",
        reviewer_harness="claude",
        staging_dir=staging,
        locator_map={},
        prompt="Review",
        model=None,
        effort=None,
        supervisor_presence_id=caller,
        timeout=1,
    )
    assert service.get_review_result(pass_id=pass_id)["status"] == "completed"
    [pointer] = attempts
    assert "kind=completion" in pointer
    [event] = store.pending_wakes(caller)
    assert event["event_id"] == pass_id
    assert store.wake_pending(event["event_id"])
    service.events.delivery.drain(caller)
    service.events.delivery.drain(caller)
    assert attempts == [pointer, pointer]
    assert not store.wake_pending(event["event_id"])


def test_startup_sweep_stops_unbound_review_with_live_caller(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reviewer = tmp_path / "codex"
    reviewer.write_text("#!/bin/sh\nexec sleep 30\n")
    reviewer.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    started = threading.Event()

    class ReviewOwner(ProcessOwner):
        def wait(self, child: OwnedProcess, timeout: float) -> int:
            started.set()
            return super().wait(child, timeout)

    old_owner = ReviewOwner(tmp_path / "owners")
    source = tmp_path / "source"
    source.mkdir()
    store = InMemoryStore()
    tmux = TmuxController(lambda _argv: "123\t$0\t@1\t%1\t201\n")
    service = SupervisionService(
        store, adapters={"codex": codex_reviewer_adapter()}, tmux=tmux
    )
    service.set_process_owner(old_owner)
    caller = _registered_review_caller(service, source, "claude")
    request = Request(
        method="review_pass",
        params={"target_harness": "codex", "prompt": "Review", "wait": True},
        caller_presence_id=caller,
    )
    with ThreadPoolExecutor() as executor:
        future = executor.submit(service.handle_request, request)
        try:
            assert started.wait(timeout=5)
            [path] = old_owner.records()
            record = read_owner_record(path)
            os.killpg(record.pgid, 0)
            fresh = SupervisionService(store, tmux=tmux)
            fresh.start_daemon_epoch()
            active = {row["presence_id"] for row in store.list_active_presences()}
            assert active == {caller}
            errors = ProcessOwner(old_owner.directory).sweep(active)
            if record.start_time is None:
                [error] = errors
                assert "no recorded start time" in error
                assert path.is_file()
            else:
                assert errors == []
                assert not path.exists(), record
                with pytest.raises(ProcessLookupError):
                    os.killpg(record.pgid, 0)
            assert record.presence_id is None
        finally:
            old_owner.shutdown()
        future.result(timeout=5)


@pytest.mark.parametrize("wait", [True, False])
@pytest.mark.parametrize("timeout", [None, 12.5])
def test_review_pass_timeout_reaches_reviewer_process(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    wait: bool,
    timeout: float | None,
) -> None:
    observed: list[float] = []
    _fake_review_binary(
        tmp_path, monkeypatch, "codex", '{"summary": "Reviewed", "findings": []}'
    )

    class ObservedOwner(ProcessOwner):
        def wait(self, child: OwnedProcess, timeout: float) -> int:
            observed.append(timeout)
            return super().wait(child, timeout)

    service = SupervisionService(
        InMemoryStore(), adapters={"codex": codex_reviewer_adapter()}
    )
    service.set_process_owner(ObservedOwner())
    params: dict[str, Any] = {
        "target_harness": "codex",
        "supervisor_harness": "claude",
        "cwd": str(tmp_path),
        "prompt": "Review",
        "wait": wait,
    }
    if timeout is not None:
        params["timeout"] = timeout
    result = service._handle_review_pass(params)
    deadline = time.monotonic() + 5
    while result["status"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.01)
        result = service.get_review_result(pass_id=result["pass_id"])
    assert result["status"] == "completed"
    assert observed == [1800.0 if timeout is None else timeout]


@pytest.mark.parametrize("timeout", [0.0, -1.0, float("nan"), float("inf")])
def test_review_pass_rejects_invalid_rpc_timeout(timeout: float) -> None:
    def unexpected_review(**kwargs: Any) -> Any:
        pytest.fail("invalid timeout reached a reviewer")

    service = SupervisionService(
        InMemoryStore(),
        adapters={"codex": codex_reviewer_adapter()},
        review_pass_runner=unexpected_review,
    )
    with pytest.raises(ProtocolError, match="timeout") as exc:
        service._handle_review_pass(
            {
                "target_harness": "codex",
                "supervisor_harness": "claude",
                "prompt": "Review",
                "timeout": timeout,
            }
        )
    assert exc.value.code is ErrorCode.INVALID_REQUEST


def _codex_review(
    tmp_path: Path, adapter: CodexAdapter, **params: str
) -> tuple[str | None, str | None]:
    """Run a Codex review pass and return the model and effort it was started on."""
    seen: list[tuple[str | None, str | None]] = []

    def runner(**kwargs: Any) -> dict[str, Any]:
        seen.append((kwargs["model"], kwargs["effort"]))
        return {"ok": True}

    service = SupervisionService(
        InMemoryStore(), adapters={"codex": adapter}, review_pass_runner=runner
    )
    service._handle_review_pass(
        {
            "target_harness": "codex",
            "supervisor_harness": "claude",
            "cwd": str(tmp_path),
            "prompt": "Review",
            **params,
        }
    )
    [settings] = seen
    return settings


@pytest.mark.parametrize(
    ("params", "settings"),
    [
        pytest.param({}, ("gpt-6.4-astra", "medium"), id="nothing named"),
        pytest.param(
            {"effort": "medium"}, ("gpt-6.4-astra", "medium"), id="medium named"
        ),
        pytest.param(
            {"target_model": "gpt-6.2-sol"}, ("gpt-6.2-sol", "xhigh"), id="sol named"
        ),
        pytest.param(
            {"target_model": "gpt-6.3-astra", "effort": "high"},
            ("gpt-6.3-astra", "high"),
            id="astra and effort named",
        ),
    ],
)
def test_codex_review_settings(
    tmp_path: Path, params: dict[str, str], settings: tuple[str, str]
) -> None:
    adapter = codex_reviewer_adapter("gpt-6.4-astra")
    assert _codex_review(tmp_path, adapter, **params) == settings


@pytest.mark.parametrize(
    ("named", "reason"),
    [
        ({"target_model": "gpt-6.3-astra"}, "explicit effort"),
        ({"target_model": "claude-fable-5"}, "explicit effort"),
        ({"effort": "xhigh"}, "name the model"),
    ],
)
def test_codex_review_refuses_settings_nobody_chose(
    tmp_path: Path, named: dict[str, str], reason: str
) -> None:
    with pytest.raises(ProtocolError, match=reason) as exc:
        _codex_review(tmp_path, codex_reviewer_adapter(), **named)
    assert exc.value.code is ErrorCode.REFUSED


@pytest.mark.parametrize("wait", [True, False])
def test_codex_review_process_is_started_on_the_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wait: bool
) -> None:
    _fake_review_binary(
        tmp_path, monkeypatch, "codex", '{"summary": "Reviewed", "findings": []}'
    )
    started: list[list[str]] = []

    class RecordingOwner(ProcessOwner):
        def start(self, argv: Sequence[str], **kwargs: Any) -> OwnedProcess:
            started.append(list(argv))
            return super().start(argv, **kwargs)

    service = SupervisionService(
        InMemoryStore(), adapters={"codex": codex_reviewer_adapter("gpt-6.4-astra")}
    )
    service.set_process_owner(RecordingOwner())
    result = service._handle_review_pass(
        {
            "target_harness": "codex",
            "supervisor_harness": "claude",
            "cwd": str(tmp_path),
            "prompt": "Review",
            "wait": wait,
        }
    )
    deadline = time.monotonic() + 5
    while result["status"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.01)
        result = service.get_review_result(pass_id=result["pass_id"])
    [argv] = started
    assert argv[argv.index("-m") + 1] == "gpt-6.4-astra"
    assert 'model_reasoning_effort="medium"' in argv


def test_codex_reviewer_pane_is_started_on_the_default(tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    def stop_before_launch(*_args: object, **kwargs: Any) -> BoundReviewer:
        seen.update(kwargs)
        raise ReviewPassError("stopped before launch")

    source = tmp_path / "source"
    source.mkdir()
    service = SupervisionService(
        InMemoryStore(),
        adapters={"codex": codex_reviewer_adapter("gpt-6.4-astra")},
        tmux=FakeTmux(123, {"%1": ("@1", 201)}),
        bound_reviewer_spawner=stop_before_launch,
        review_staging_root=tmp_path,
    )
    caller = _registered_review_caller(service, source, "claude")
    with pytest.raises(ProtocolError, match="stopped before launch"):
        service._handle_review_pass(
            {"target_harness": "codex", "prompt": "Review"}, caller_presence_id=caller
        )
    assert (seen["model"], seen["effort"]) == ("gpt-6.4-astra", "medium")


def test_verify_quote_provenance_accepts_verbatim_and_rejects_fabricated(
    tmp_path: Path,
) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    (root / "alpha.py").write_text(
        "def verify_invariant(x: int) -> bool:\n    return x > 0\n",
        encoding="utf-8",
    )

    ok_result = verify_quote_provenance(
        ["def verify_invariant(x: int) -> bool:", "return x > 0"],
        root,
    )
    assert ok_result.ok is True
    assert len(ok_result.verified) == 2
    assert ok_result.unverified == ()
    assert any("alpha.py" in m.path and m.line == 1 for m in ok_result.verified)

    bad_result = verify_quote_provenance(
        [
            "def verify_invariant(x: int) -> bool:",
            "def fabricated_function_that_does_not_exist() -> None:",
        ],
        root,
    )
    assert bad_result.ok is False
    assert len(bad_result.verified) == 1
    assert bad_result.unverified == (
        "def fabricated_function_that_does_not_exist() -> None:",
    )

    # Path traversal and absolute paths outside root are rejected without grep
    outside = tmp_path / "outside.txt"
    outside.write_text("SECRET_OUTSIDE_LINE\n", encoding="utf-8")
    escape_result = verify_quote_provenance(
        [
            {"quote": "SECRET_OUTSIDE_LINE", "path": "../outside.txt"},
            {"quote": "root:", "path": "/etc/passwd"},
        ],
        root,
    )
    assert escape_result.ok is False
    assert escape_result.verified == ()
    assert len(escape_result.unverified) == 2


def test_cli_register_explicit_pane_and_server(monkeypatch, tmp_path) -> None:
    from denubis_supervision.cli import build_parser, command_to_rpc

    monkeypatch.setenv("PATH", str(tmp_path))
    args = build_parser().parse_args(
        ["register", "--harness", "claude", "--pane", "%12"]
    )
    method, params = command_to_rpc(
        args, {"TMUX_PANE": "%1", "TMUX": "/tmp/with,comma,123,0"}
    )
    assert method == "register_presence"
    assert params["tmux_pane"] == "%12" and params["tmux_server_pid"] == 123
    assert "pid" not in params and "tmux_window" not in params


def test_cli_review_pass_parses_and_dispatches() -> None:
    from denubis_supervision.cli import build_parser, command_to_rpc

    parser = build_parser()
    args = parser.parse_args(
        [
            "review-pass",
            "--target-harness",
            "codex",
            "--target-model",
            "gpt-6-sol",
            "--effort",
            "medium",
            "--prompt",
            "Check invariants",
            "--cwd",
            "/repo",
            "--path",
            "src/app.py",
            "--include-confirmed",
        ]
    )
    method, params = command_to_rpc(args)
    assert method == "review_pass"
    assert params["target_harness"] == "codex"
    assert params["target_model"] == "gpt-6-sol"
    assert params["effort"] == "medium"
    assert params["prompt"] == "Check invariants"
    assert params["cwd"] == "/repo"
    assert params["paths"] == ["src/app.py"]
    assert params["include_confirmed"] is True
    assert params["mandate"] == "review"
    assert params["timeout"] == 1800.0

    alias_args = parser.parse_args(
        [
            "review-pass",
            "--target-harness",
            "codex",
            "--prompt",
            "Check alias",
            "--include",
            "src/other.py",
        ]
    )
    _, alias_params = command_to_rpc(alias_args)
    assert alias_params["paths"] == ["src/other.py"]


def test_cli_review_pass_wait_timeout() -> None:
    from denubis_supervision.cli import (
        build_parser,
        command_to_rpc,
    )
    from denubis_supervision.requests import OPERATIONS

    parser = build_parser()
    command = [
        "review-pass",
        "--target-harness",
        "codex",
        "--prompt",
        "Review",
        "--wait",
    ]
    method, params = command_to_rpc(parser.parse_args(command))
    assert OPERATIONS[method].timeout(params) == 1860.0

    method, params = command_to_rpc(parser.parse_args([*command, "--timeout", "12.5"]))
    assert params["timeout"] == 12.5
    assert OPERATIONS[method].timeout(params) == 72.5
    with pytest.raises(SystemExit, match="2"):
        parser.parse_args([*command, "--timeout", "0"])


def test_cli_review_result_can_select_pass_id() -> None:
    from denubis_supervision.cli import build_parser, command_to_rpc

    method, params = command_to_rpc(
        build_parser().parse_args(["review-result", "--pass-id", "review-123"])
    )
    assert method == "review_result"
    assert params["pass_id"] == "review-123"


def test_run_review_pass_auto_teardown_on_success_and_error(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)

    tmux_calls: list[tuple[str, ...]] = []
    retired_edges: list[tuple[str, str]] = []
    bound_mandates: list[str] = []

    def fake_tmux(cmd: tuple[str, ...]) -> str:
        tmux_calls.append(cmd)
        if "split-window" in cmd:
            return "%77\n"
        return ""

    def fake_bind(pane_id: str, mandate: str) -> str:
        bound_mandates.append(mandate)
        return f"edge-for-{pane_id}"

    def fake_retire(edge_id: str, reason: str) -> None:
        retired_edges.append((edge_id, reason))

    def fake_execute(
        pane_id: str, staging_dir: Path, edge_id: str | None
    ) -> dict[str, Any]:
        assert pane_id == "%77"
        assert staging_dir.is_dir()
        assert edge_id == "edge-for-%77"
        return {
            "summary": "Looks solid",
            "quotes": ["def compute(x: int) -> int:"],
        }

    result = run_review_pass(
        supervisor_harness="claude",
        reviewer_harness="codex",
        source_root=repo,
        target_window="@1",
        tmux=TmuxController(runner=fake_tmux),
        bind_edge=fake_bind,
        retire_edge=fake_retire,
        execute_review=fake_execute,
        staging_parent=tmp_path,
    )
    assert result.ok is True
    assert result.mandate == "review"
    assert bound_mandates == ["review"]
    assert result.provenance is not None and result.provenance.ok is True
    assert retired_edges == [("edge-for-%77", "review_pass_complete")]
    assert ("tmux", "kill-pane", "-t", "%77") in tmux_calls
    assert not result.staging_dir.exists()

    # Now verify teardown STILL runs in finally when execute_review raises
    tmux_calls.clear()
    retired_edges.clear()

    def failing_execute(
        pane_id: str, staging_dir: Path, edge_id: str | None
    ) -> dict[str, Any]:
        _ = (pane_id, staging_dir, edge_id)
        raise RuntimeError("reviewer crashed mid-pass")

    with pytest.raises(RuntimeError, match="reviewer crashed mid-pass"):
        run_review_pass(
            supervisor_harness="codex",
            reviewer_harness="claude",
            source_root=repo,
            target_window="@1",
            tmux=TmuxController(runner=fake_tmux),
            bind_edge=fake_bind,
            retire_edge=fake_retire,
            execute_review=failing_execute,
            staging_parent=tmp_path,
        )
    assert retired_edges == [("edge-for-%77", "review_pass_complete")]
    assert ("tmux", "kill-pane", "-t", "%77") in tmux_calls


def test_run_review_pass_refuses_empty_prompt_with_default_runner(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    tmux_calls: list[tuple[str, ...]] = []
    tmux = TmuxController(runner=lambda cmd: (tmux_calls.append(cmd), "%99\n")[1])

    for bad_prompt in ("", "   \n\t "):
        with pytest.raises(ReviewPassError, match="non-empty prompt"):
            run_review_pass(
                supervisor_harness="agy",
                reviewer_harness="codex",
                source_root=repo,
                target_window="@1",
                prompt=bad_prompt,
                tmux=tmux,
                staging_parent=tmp_path,
            )
    assert tmux_calls == []


@pytest.mark.parametrize(
    "bad_output",
    [
        {},
        {"text": "", "returncode": 0, "stderr": ""},
        {"text": "   \n", "returncode": 0, "stderr": ""},
        {"text": "partial review", "returncode": 1, "stderr": "reviewer failed"},
        {"summary": "has summary", "returncode": 2},
    ],
)
def test_run_review_pass_never_returns_ok_on_empty_or_nonzero_output(
    tmp_path: Path,
    bad_output: dict[str, Any],
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    tmux = TmuxController(runner=lambda cmd: "%88\n" if "split-window" in cmd else "")

    result = run_review_pass(
        supervisor_harness="claude",
        reviewer_harness="codex",
        source_root=repo,
        target_window="@1",
        tmux=tmux,
        execute_review=lambda _p, _d, _e: dict(bad_output),
        staging_parent=tmp_path,
    )
    assert result.ok is False
    assert isinstance(result.review_output.get("error"), str)
    assert result.review_output["error"]


def test_default_execute_review_builds_exact_argv_and_scrubs_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    staging = tmp_path / "staged"
    staging.mkdir()
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "conv-leak")
    monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "csrf-leak")

    recorded: list[dict[str, Any]] = []

    class RecordingOwner(ProcessOwner):
        def start(self, argv: Sequence[str], **kwargs: Any) -> OwnedProcess:
            recorded.append(
                {
                    "cmd": list(argv),
                    "kwargs": {
                        **kwargs,
                        "cwd": str(kwargs["cwd"]) if kwargs["cwd"] else None,
                    },
                }
            )
            return super().start(argv, **kwargs)

    owner = RecordingOwner()
    _fake_review_binary(tmp_path, monkeypatch, "claude", "claude review findings")
    _fake_review_binary(tmp_path, monkeypatch, "agy", "agy review findings")
    codex = tmp_path / "codex"
    codex.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('-o') + 1])\n"
        "out.write_text('Codex review findings\\n')\n"
    )
    codex.chmod(0o700)

    # 1. codex
    codex_out = _default_execute_review(
        "codex",
        staging,
        "Audit security",
        model="gpt-5.4",
        effort="medium",
        process_owner=owner,
    )
    assert codex_out == {
        "text": "Codex review findings",
        "returncode": 0,
        "stderr": "",
    }
    codex_cmd = recorded[0]["cmd"]
    assert codex_cmd[:7] == [
        "codex",
        "exec",
        "--skip-git-repo-check",
        "-s",
        "read-only",
        "-C",
        str(staging),
    ]
    assert codex_cmd[7:11] == [
        "-m",
        "gpt-5.4",
        "-c",
        'model_reasoning_effort="medium"',
    ]
    assert codex_cmd[11] == "-o"
    assert codex_cmd[13] == "Audit security"
    assert not any(k.startswith("ANTIGRAVITY_") for k in recorded[0]["kwargs"]["env"])

    # 2. claude
    claude_out = _default_execute_review(
        "claude",
        staging,
        "Audit invariants",
        model="sonnet",
        effort="high",
        process_owner=owner,
    )
    assert claude_out == {
        "text": "claude review findings",
        "returncode": 0,
        "stderr": "",
    }
    assert recorded[1]["cmd"] == [
        "claude",
        "-p",
        "--disallowed-tools",
        ",".join(CLAUDE_READONLY_DISALLOWED_TOOLS),
        "--model",
        "sonnet",
        "--effort",
        "high",
        "Audit invariants",
    ]
    assert recorded[1]["kwargs"]["cwd"] == str(staging)
    assert not any(k.startswith("ANTIGRAVITY_") for k in recorded[1]["kwargs"]["env"])

    # 3. agy
    agy_out = _default_execute_review(
        "agy",
        staging,
        "Audit design",
        model="gemini-4",
        effort="low",
        process_owner=owner,
    )
    assert agy_out == {
        "text": "agy review findings",
        "returncode": 0,
        "stderr": "",
    }
    from denubis_supervision.review_pass import AGY_READONLY_SETTINGS

    assert recorded[2]["cmd"] == [
        "agy",
        "--add-dir",
        str(staging),
        "--settings",
        AGY_READONLY_SETTINGS,
        "--model",
        "gemini-4",
        "--effort",
        "low",
        "-p=Audit design",
    ]
    assert recorded[2]["kwargs"]["cwd"] == str(staging)
    assert not any(k.startswith("ANTIGRAVITY_") for k in recorded[2]["kwargs"]["env"])


def test_run_review_pass_default_runner_skips_tmux_pane_and_returns_text(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)

    tmux_calls: list[tuple[str, ...]] = []
    tmux = TmuxController(runner=lambda cmd: (tmux_calls.append(cmd), "%99\n")[1])

    _fake_review_binary(tmp_path, monkeypatch, "claude", "Looks clean, no regressions.")

    result = run_review_pass(
        supervisor_harness="agy",
        reviewer_harness="claude",
        source_root=repo,
        target_window="@1",
        prompt="Review src/module.py",
        model="sonnet",
        effort="medium",
        tmux=tmux,
        staging_parent=tmp_path,
    )
    assert result.ok is True
    assert result.pane_id is None
    assert result.review_output["text"] == "Looks clean, no regressions."
    assert result.review_output["returncode"] == 0
    assert tmux_calls == []
    assert not result.staging_dir.exists()


def _assert_worker_identity(
    service: SupervisionService, presence_id: str | None, pid: int
) -> None:
    worker = service.store.find_active_presence(tmux_pane="%2", tmux_server_pid=123)
    assert worker is not None
    assert worker["presence_id"] == presence_id
    assert worker["pid"] == pid


@pytest.mark.parametrize(
    ("harness", "message"),
    [
        ("codex", "codex review execution requires an output file path"),
        ("unknown", "unsupported reviewer harness: 'unknown'"),
    ],
)
def test_review_command_refuses_invalid_launch(
    tmp_path: Path, harness: str, message: str
) -> None:
    with pytest.raises(ReviewPassError) as error:
        _build_review_exec_argv(harness, tmp_path, "Review")
    assert str(error.value) == message


def test_cleanup_without_reviewer_has_no_side_effects() -> None:
    store = InMemoryStore()
    service = SupervisionService(store)
    with pane_changes.set(changes := PaneChanges()):
        assert service._cleanup_bound_review({"presence_id": "gone"}) == []
    assert changes == PaneChanges()
    assert not store.events


@pytest.mark.parametrize("ended", [True, False])
def test_cleanup_preserves_unowned_directories(tmp_path: Path, *, ended: bool) -> None:
    store = InMemoryStore()
    tmux = FakeTmux(123, {"%1": ("@1", 201)})
    service = SupervisionService(store, tmux=tmux)
    staging = tmp_path / "source"
    staging.mkdir()
    output = tmp_path / "other-output"
    output.mkdir()
    worker = _registered_review_caller(service, staging, "codex")
    if ended:
        store.end_review_presence(worker, "2026-12-01T00:00:00Z")
    start = {
        "presence_id": worker,
        "edge_id": "review",
        "payload_json": {
            "output_dir": str(output),
            "review": {"staging_dir": str(staging)},
            "owns_pane_group": False,
        },
    }
    with pane_changes.set(changes := PaneChanges()):
        assert service._cleanup_bound_review(start) == []
    assert changes.ended == ({} if ended else {worker: None})
    assert changes.retired == {"review": None}
    assert staging.is_dir() and output.is_dir()


def test_invalid_owned_output_records_cleanup_error_and_ends_presence(
    tmp_path: Path,
) -> None:
    store = InMemoryStore()
    tmux = FakeTmux(123, {"%1": ("@1", 201)})
    service = SupervisionService(store, tmux=tmux)
    staging = tmp_path / "denubis-review-fixture"
    staging.mkdir()
    worker = _registered_review_caller(service, staging, "codex")
    start = {
        "presence_id": worker,
        "edge_id": "review",
        "payload_json": {
            "output_dir": str(tmp_path),
            "review": {"staging_dir": str(staging)},
            "owns_pane_group": True,
        },
    }
    errors = service._cleanup_bound_review(start)
    assert errors == [f"invalid bound reviewer output: {tmp_path}"]
    [event] = [row for row in store.events.values() if row["kind"] == "error"]
    assert event["payload_json"] == {"cleanup_errors": errors}
    assert store.presences[worker]["ended_at"] == event["received_at"]
    assert staging.is_dir() and not tmux.pane_exited("%1")
