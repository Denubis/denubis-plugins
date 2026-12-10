"""Tests for ephemeral cross-model review-pass orchestrator (AC-08)."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from denubis_supervision.review_pass import (
    CLAUDE_READONLY_DISALLOWED_TOOLS,
    BoundReviewer,
    ReviewPassError,
    _build_review_exec_argv,
    _default_execute_review,
    readonly_spawn_args,
    run_review_pass,
    stage_review_tree,
    stage_review_tree_with_map,
    verify_quote_provenance,
)
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.tmux import PaneMembership, TmuxController, TmuxError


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

    staged = stage_review_tree(repo, staging_parent=tmp_path)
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
        stage_review_tree(
            repo,
            include=(".env",),
            include_confirmed=False,
            staging_parent=tmp_path,
        )

    # Explicitly including a gitignored path WITH include_confirmed=True succeeds
    staged_confirmed = stage_review_tree(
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
        stage_review_tree(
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
    staged = stage_review_tree(source, staging_parent=tmp_path)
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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, return_at: float
) -> None:
    from types import SimpleNamespace

    from denubis_supervision import review_pass

    elapsed = 0.0

    def sleep(seconds: float) -> None:
        nonlocal elapsed
        elapsed += seconds
        if elapsed >= return_at:
            (tmp_path / "status").write_text("0\n")
            (tmp_path / "stderr").write_text("")
            (tmp_path / "stdout").write_text('{"summary": "Reviewed", "findings": []}')

    monkeypatch.setattr(
        review_pass, "time", SimpleNamespace(monotonic=lambda: elapsed, sleep=sleep)
    )
    tmux = TmuxController(runner=lambda _cmd: "123\t$0\t@1\t%8\t201\n")
    reviewer = BoundReviewer("%8", tmp_path)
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
    from denubis_supervision import service as implementation

    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(implementation.tempfile, "tempdir", str(tmp_path))
    source = tmp_path / "source"
    source.mkdir()
    (source / "fixture").write_text("header\nverified review line\n")
    output = tmp_path / "denubis-review-output-fixture"
    output.mkdir()
    started = threading.Event()
    proceed = threading.Event()
    killed = []
    store = InMemoryStore()

    class Terminal:
        def query_pane(self, pane):
            if pane in killed:
                raise TmuxError("pane exited")
            return PaneMembership(123, "$0", "@1", pane, 200 + int(pane[1:]))

        def kill_pane(self, pane):
            assert any(
                event["kind"] in {"completion", "error"}
                for event in store.events.values()
            )
            killed.append(pane)

    class Reviewer:
        pane_id = "%2"
        output_dir = output

        def release(self):
            started.set()

        def wait(self, terminal, *, timeout=300.0):
            assert isinstance(terminal, Terminal)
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

    monkeypatch.setattr(implementation, "TmuxController", Terminal)
    monkeypatch.setattr(
        implementation, "spawn_bound_reviewer", lambda *args, **kwargs: Reviewer()
    )
    if mode == "launch_failure":
        monkeypatch.setattr(threading.Thread, "start", _fail_thread_start)
    service = SupervisionService(store, adapters={"codex": object()})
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
    fresh = SupervisionService(store)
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
    assert not Path(initial["staging_dir"]).exists()
    assert killed == ["%2"]
    if mode != "complete":
        assert result["failure"] == ("restart" if mode == "restart" else "crash")
        assert store.count_returns_for_dispatch(dispatch_id) == 0
    else:
        assert result["provenance"]["status"] == "verified"
        assert store.count_returns_for_dispatch(dispatch_id) == 1


def _fail_thread_start(_thread: threading.Thread) -> None:
    raise RuntimeError("worker thread unavailable")


@pytest.mark.parametrize("wait", [True, False])
@pytest.mark.parametrize("timeout", [None, 12.5])
def test_review_pass_timeout_reaches_reviewer_process(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    wait: bool,
    timeout: float | None,
) -> None:
    observed: list[float] = []
    run = subprocess.run

    def run_process(argv, **kwargs):
        if argv[0] != "codex":
            return run(argv, **kwargs)
        observed.append(kwargs["timeout"])
        return subprocess.CompletedProcess(
            argv, 0, stdout='{"summary": "Reviewed", "findings": []}', stderr=""
        )

    monkeypatch.setattr(subprocess, "run", run_process)
    service = SupervisionService(InMemoryStore(), adapters={"codex": object()})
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
    from denubis_supervision.protocol import ErrorCode, ProtocolError

    def unexpected_review(**kwargs: Any) -> Any:
        pytest.fail("invalid timeout reached a reviewer")

    service = SupervisionService(
        InMemoryStore(),
        adapters={"codex": object()},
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


def test_cli_review_pass_parses_and_dispatches() -> None:
    from denubis_supervision.cli import _build_parser, _command_to_rpc

    parser = _build_parser()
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
    method, params = _command_to_rpc(args)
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
    _, alias_params = _command_to_rpc(alias_args)
    assert alias_params["paths"] == ["src/other.py"]


def test_cli_review_pass_wait_timeout() -> None:
    from denubis_supervision.cli import (
        _build_parser,
        _command_to_rpc,
        _io_timeout_for_method,
    )

    parser = _build_parser()
    command = [
        "review-pass",
        "--target-harness",
        "codex",
        "--prompt",
        "Review",
        "--wait",
    ]
    method, params = _command_to_rpc(parser.parse_args(command))
    assert _io_timeout_for_method(method, params) == 1860.0

    method, params = _command_to_rpc(parser.parse_args([*command, "--timeout", "12.5"]))
    assert params["timeout"] == 12.5
    assert _io_timeout_for_method(method, params) == 72.5
    with pytest.raises(SystemExit, match="2"):
        parser.parse_args([*command, "--timeout", "0"])


def test_cli_review_result_can_select_pass_id() -> None:
    from denubis_supervision.cli import _build_parser, _command_to_rpc

    method, params = _command_to_rpc(
        _build_parser().parse_args(["review-result", "--pass-id", "review-123"])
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

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        recorded.append({"cmd": list(cmd), "kwargs": dict(kwargs)})
        if cmd[0] == "codex":
            out_path = Path(cmd[cmd.index("-o") + 1])
            out_path.write_text("Codex review findings\n", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(
            cmd, 0, stdout=f"{cmd[0]} review findings\n", stderr=""
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    # 1. codex
    codex_out = _default_execute_review(
        "codex",
        staging,
        "Audit security",
        model="gpt-5.4",
        effort="medium",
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

    real_run = subprocess.run

    def fake_run(cmd: Any, **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "claude":
            return subprocess.CompletedProcess(
                cmd, 0, stdout="Looks clean, no regressions.", stderr=""
            )
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)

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
