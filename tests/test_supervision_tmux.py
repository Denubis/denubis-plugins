from __future__ import annotations

from pathlib import Path

import pytest
from denubis_supervision.tmux import (
    PaneMembership,
    SpawnPolicyError,
    TmuxController,
    same_window_and_server,
    scrub_antigravity_env,
    validate_spawn_args,
)


def test_same_window_and_server_membership() -> None:
    a = PaneMembership(
        server_pid=100, session_id="$1", window_id="@1", pane_id="%1", pane_pid=200
    )
    b = PaneMembership(
        server_pid=100, session_id="$1", window_id="@1", pane_id="%2", pane_pid=201
    )
    c_win = PaneMembership(
        server_pid=100, session_id="$1", window_id="@2", pane_id="%3", pane_pid=202
    )
    c_srv = PaneMembership(
        server_pid=999, session_id="$1", window_id="@1", pane_id="%4", pane_pid=203
    )
    assert same_window_and_server(a, b) is True
    assert same_window_and_server(a, c_win) is False
    assert same_window_and_server(a, c_srv) is False


@pytest.mark.parametrize(
    ("harness", "argv"),
    [
        ("claude", ["claude", "--dangerously-skip-permissions"]),
        ("codex", ["codex", "--dangerously-bypass-approvals-and-sandbox"]),
        ("codex", ["codex", "-a", "never"]),
        ("codex", ["codex", "--ask-for-approval=never"]),
        ("codex", ["codex", "-s", "danger-full-access"]),
        ("codex", ["codex", "--sandbox", "danger-full-access"]),
        ("agy", ["agy", "--mode", "auto"]),
        ("agy", ["agy", "--mode=auto"]),
    ],
)
def test_bypass_flags_refused_across_all_harnesses(
    harness: str, argv: list[str]
) -> None:
    with pytest.raises(SpawnPolicyError):
        validate_spawn_args(harness, argv)


def test_safe_spawn_args_and_explicit_agy_auto_allowed() -> None:
    validate_spawn_args("claude", ["claude", "--disallowed-tools", "AskUserQuestion"])
    validate_spawn_args("codex", ["codex", "-s", "workspace-write", "-a", "on-request"])
    validate_spawn_args("agy", ["agy", "--mode", "plan"])
    validate_spawn_args("agy", ["agy", "--mode", "auto"], allow_agy_auto=True)


def test_scrub_antigravity_env() -> None:
    env = {
        "PATH": "/usr/bin",
        "ANTIGRAVITY_CSRF_TOKEN": "secret",
        "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9999",
        "ANTIGRAVITY_CONVERSATION_ID": "conv-1",
        "HOME": "/home/brian",
    }
    scrubbed = scrub_antigravity_env(env)
    assert scrubbed == {"PATH": "/usr/bin", "HOME": "/home/brian"}


def test_tmux_controller_refuses_bypass_before_running_tmux() -> None:
    called: list[tuple[str, ...]] = []

    def fake_runner(cmd: tuple[str, ...]) -> str:
        called.append(cmd)
        return "%99"

    ctrl = TmuxController(runner=fake_runner)
    with pytest.raises(SpawnPolicyError):
        ctrl.split_window(
            "@1",
            "/tmp",
            ["claude", "--dangerously-skip-permissions"],
            harness="claude",
        )
    assert called == []


def test_split_window_defaults_to_horizontal_side_by_side() -> None:
    called: list[tuple[str, ...]] = []

    def fake_runner(cmd: tuple[str, ...]) -> str:
        called.append(cmd)
        return "%77\n"

    ctrl = TmuxController(runner=fake_runner)
    pane = ctrl.split_window(
        "@1", "/tmp", ["codex", "-s", "read-only"], harness="codex"
    )
    assert pane == "%77"
    assert len(called) == 1
    assert called[0][:3] == ("tmux", "split-window", "-h")


def test_execute_in_pane_passes_the_literal_command_arguments_to_tmux() -> None:
    called: list[tuple[str, ...]] = []

    def run(command: tuple[str, ...]) -> str:
        called.append(command)
        return "%2"

    prompt = r"Review \\this path\\ and 'these quotes'"
    tmux = TmuxController(run)
    tmux.split_window(
        "@1", "/tmp", ["claude", prompt], harness="claude", exec_in_pane=True
    )
    [command] = called
    assert command[-2:] == ("claude", prompt)


def test_zero_capture_pane_in_denubis_supervision_source() -> None:
    pkg_root = (
        Path(__file__).resolve().parent.parent
        / "plugins"
        / "denubis-external-agents"
        / "src"
        / "denubis_supervision"
    )
    py_files = list(pkg_root.rglob("*.py"))
    assert py_files, "expected denubis_supervision source files"
    allowed_capture = {pkg_root / "adapters" / "agy_input_guard.py"}
    allowed_guard_importers = {pkg_root / "adapters" / "agy.py"}
    for path in py_files:
        text = path.read_text(encoding="utf-8")
        if path not in allowed_capture:
            assert "capture-pane" not in text, f"capture-pane found in {path}"
        if path not in allowed_guard_importers:
            assert "agy_input_guard" not in text, (
                f"unauthorised agy_input_guard reference: {path}"
            )


def test_closing_bound_reviewer_pane_stops_review_process_group(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    import time

    from denubis_supervision.process_owner import ProcessOwner, read_owner_record
    from denubis_supervision.review_pass import (
        spawn_bound_reviewer,
        stop_bound_reviewer,
    )
    from denubis_supervision.tmux import TmuxPaneGone
    from supervision_fake_tmux import ReviewPane

    executable = tmp_path / "codex"
    staging = tmp_path / "stage"
    staging.mkdir()
    started = staging / "started"
    # The pane's leader exits without waiting for a reviewer's background process.
    executable.write_text(
        "#!/bin/sh\n"
        "(trap 'sleep 0.3; exit' HUP; : >started; sleep 30 & wait) >/dev/null 2>&1 &\n"
        "exec sleep 30\n"
    )
    executable.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    owner = ProcessOwner(tmp_path / "records")
    tmux = ReviewPane(tmp_path / "pane-output")
    try:
        reviewer = spawn_bound_reviewer(
            tmux,
            "@1",
            "codex",
            staging,
            "Review staging",
            model="sol",
            effort=None,
            process_owner=owner,
        )
        [record] = owner.records()
        pgid = read_owner_record(record).pgid
        reviewer.release()
        deadline = time.monotonic() + 2
        while not started.is_file():
            assert time.monotonic() < deadline
            time.sleep(0.01)
        os.killpg(pgid, 0)
        tmux.kill_pane(reviewer.pane_id)
        with pytest.raises(TmuxPaneGone, match="reviewer pane exited"):
            reviewer.wait(tmux, timeout=2)
        stop_bound_reviewer(owner, reviewer.output_dir)
        assert owner.records() == []
        with pytest.raises(ProcessLookupError):
            os.killpg(pgid, 0)
    finally:
        tmux.close()
        assert owner.shutdown() == []
