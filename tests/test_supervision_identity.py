"""Registration requires the daemon to observe the caller's tmux pane."""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.build import build_service
from denubis_supervision.daemon import SupervisionDaemon
from denubis_supervision.protocol import ErrorCode, Request
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.tmux import TmuxController, TmuxError
from supervision_fake_codex import codex_reviewer_adapter
from supervision_fake_tmux import FakeTmux, fake_tmux_script

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "denubis-external-agents"


def _unreachable(_command: tuple[str, ...]) -> str:
    raise TmuxError("test tmux is unreachable")


def _request(service: SupervisionService, method: str, **params: Any):
    return service.handle_request(Request(method=method, params=params))


def test_register_requires_observation_even_with_complete_request() -> None:
    store = InMemoryStore()
    service = SupervisionService(store, tmux=TmuxController(_unreachable))
    result = _request(
        service,
        "register_presence",
        harness="codex",
        project_realpath="/tmp",
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%1",
        pid=123,
    )
    assert result.error is not None
    assert result.error.code == ErrorCode.SERVICE_UNAVAILABLE.value
    assert "tmux" in result.error.message
    assert store.list_active_presences() == []


def test_register_records_the_observed_pane_pid() -> None:
    service = SupervisionService(
        InMemoryStore(), tmux=TmuxController(lambda _argv: "100\t$1\t@1\t%1\t222\n")
    )
    result = _request(
        service,
        "register_presence",
        harness="codex",
        project_realpath="/tmp",
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%1",
        pid=123,
    )
    assert result.ok and result.result is not None
    assert result.result["pid"] == 222


def test_status_skips_caller_upsert_when_tmux_is_unreachable() -> None:
    store = InMemoryStore()
    service = SupervisionService(store, tmux=TmuxController(_unreachable))
    result = _request(
        service, "status", caller_harness="codex", caller_tmux_pane="%1", caller_pid=123
    )
    assert result.ok and result.result is not None
    assert result.result["presences"] == []
    assert store.list_active_presences() == []


@pytest.fixture
def observing_tmux(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    executable = tmp_path / "tmux"
    # ProcessOwner uses ps when /proc is unavailable.
    if ps := shutil.which("ps"):
        (tmp_path / "ps").symlink_to(ps)
    fake_tmux_script(
        executable,
        """case "$4" in
    %1) printf '100\t$1\t@1\t%%1\t222\n' ;;
    %2) printf '100\t$1\t@1\t%%2\t223\n' ;;
esac""",
    )
    monkeypatch.setenv("PATH", str(tmp_path))
    return executable


@pytest.fixture(params=["missing", "timeout"])
def tmux_failure(request: pytest.FixtureRequest) -> str:
    return str(request.param)


def _set_tmux_failure(executable: Path, failure: str) -> None:
    if failure == "missing":
        executable.unlink()
    else:
        fake_tmux_script(executable, "exec /bin/sleep 30")


def _register(service: SupervisionService, harness: str, pane: str) -> dict[str, Any]:
    response = _request(
        service,
        "register_presence",
        harness=harness,
        project_realpath="/tmp",
        tmux_pane=pane,
        tmux_server_pid=100,
        tmux_window="@1",
        pid=200,
    )
    assert response.ok and response.result is not None
    return response.result


def _registered_edge(service: SupervisionService) -> dict[str, Any]:
    supervisor = _register(service, "claude", "%1")
    worker = _register(service, "codex", "%2")
    instance = service.start_supervisor_instance(
        supervisor["presence_id"], granted_by="human"
    )
    return service.bind_edge(
        instance["instance_id"], worker["presence_id"], mandate="execute"
    )


def test_daemon_start_preserves_presence_and_group_when_tmux_cannot_answer(
    tmp_path: Path, observing_tmux: Path, tmux_failure: str
) -> None:
    store = InMemoryStore()
    service = build_service(tmp_path / "hub.sock", store)
    presence = _register(service, "codex", "%1")
    daemon = SupervisionDaemon(tmp_path / "hub.sock", service)
    child = daemon.process_owner.start(
        ["/bin/sleep", "30"],
        kind="codex-app-server",
        presence_id=presence["presence_id"],
    )
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    try:
        _set_tmux_failure(observing_tmux, tmux_failure)
        thread.start()
        assert daemon.wait_until_ready()
        assert not child.exited()
        assert child.path.exists()
        assert store.get_presence(presence["presence_id"]) == presence
    finally:
        daemon.process_owner.stop(child)
        if thread.is_alive():
            daemon.shutdown()
            thread.join(timeout=6)
            assert not thread.is_alive()


def test_daemon_start_checks_remaining_panes_after_a_timeout(
    observing_tmux: Path,
) -> None:
    store = InMemoryStore()
    service = SupervisionService(store)
    gone = _register(service, "claude", "%1")
    unobservable = _register(service, "codex", "%2")
    fake_tmux_script(
        observing_tmux,
        """case "$4" in
    %1) printf '100\t\t\t\t\n' ;;
    %2) exec /bin/sleep 30 ;;
esac""",
    )

    service.start_daemon_epoch()

    assert store.list_active_presences() == [unobservable]
    ended = store.get_presence(gone["presence_id"])
    assert ended is not None and ended["ended_at"] is not None


@pytest.mark.parametrize(
    "method", ["interrupt_edge", "retire_edge", "reconcile_live_panes"]
)
def test_on_use_verification_refuses_without_expiring_presence(
    observing_tmux: Path, tmux_failure: str, method: str
) -> None:
    service = SupervisionService(InMemoryStore())
    edge = _registered_edge(service)
    _set_tmux_failure(observing_tmux, tmux_failure)

    response = _request(service, method, edge_id=edge["edge_id"])

    assert response.error is not None
    assert response.error.code == ErrorCode.SERVICE_UNAVAILABLE.value
    assert "tmux" in response.error.message
    assert service.store.get_edge(edge["edge_id"]) == edge
    assert len(service.store.list_active_presences()) == 2
    assert service.store.list_events_for_edge(edge["edge_id"], limit=10) == []


@pytest.mark.parametrize("method", ["status", "tail_edge"])
def test_read_with_caller_id_proceeds_when_tmux_cannot_answer(
    observing_tmux: Path, tmux_failure: str, method: str
) -> None:
    service = SupervisionService(InMemoryStore())
    edge = _registered_edge(service)
    _set_tmux_failure(observing_tmux, tmux_failure)

    response = service.handle_request(
        Request(
            method=method,
            params={"edge_id": edge["edge_id"]} if method == "tail_edge" else {},
            caller_presence_id=edge["supervisor_presence_id"],
        )
    )

    assert response.ok, response.error
    assert service.store.get_edge(edge["edge_id"]) == edge
    assert len(service.store.list_active_presences()) == 2
    assert service.store.list_events_for_edge(edge["edge_id"], limit=10) == []


@pytest.mark.parametrize(
    "missing_pane",
    [
        "printf '100\t\t\t\t\n'",
        'printf "can\'t find pane: %%2\\n" >&2; exit 1',
    ],
)
def test_on_use_expires_pane_that_tmux_reports_missing(
    observing_tmux: Path, missing_pane: str
) -> None:
    service = SupervisionService(InMemoryStore(), sync_push_wake=True)
    edge = _registered_edge(service)
    fake_tmux_script(
        observing_tmux,
        f"""case "$4" in
    %1) printf '100\t$1\t@1\t%%1\t222\n' ;;
    %2) {missing_pane} ;;
esac""",
    )

    response = _request(service, "interrupt_edge", edge_id=edge["edge_id"])

    assert response.error is not None
    assert response.error.code == ErrorCode.EDGE_EXPIRED.value
    retired = service.store.get_edge(edge["edge_id"])
    assert retired is not None and retired["retire_reason"] == "pane_gone"
    worker = service.store.get_presence(edge["supervisee_presence_id"])
    assert worker is not None and worker["ended_at"] is not None
    [event] = service.store.list_events_for_edge(edge["edge_id"], limit=10)
    assert event["kind"] == "crash"


def test_supervisor_loss_retires_edge_without_stopping_unobservable_worker(
    observing_tmux: Path,
) -> None:
    retired_workers = []

    class WorkerAdapter:
        def retire(self, presence: dict[str, Any], *, kill_pane: bool) -> AdapterResult:
            retired_workers.append(presence["presence_id"])
            return AdapterResult(ok=True, status="retired")

    store = InMemoryStore()
    service = SupervisionService(store, adapters={"codex": WorkerAdapter()})
    edge = _registered_edge(service)
    fake_tmux_script(
        observing_tmux,
        """case "$4" in
    %1) printf '100\t\t\t\t\n' ;;
    %2) exec /bin/sleep 30 ;;
esac""",
    )

    response = _request(service, "interrupt_edge", edge_id=edge["edge_id"])

    retired = store.get_edge(edge["edge_id"])
    assert retired is not None and retired["retire_reason"] == "pane_gone"
    assert response.error is not None
    assert response.error.code == ErrorCode.EDGE_EXPIRED.value
    supervisor = store.get_presence(edge["supervisor_presence_id"])
    assert supervisor is not None and supervisor["ended_at"] is not None
    worker = store.get_presence(edge["supervisee_presence_id"])
    assert worker is not None and worker["ended_at"] is None
    assert retired_workers == []
    assert store.list_events_for_edge(edge["edge_id"], limit=10) == []


@pytest.mark.parametrize("supervisor_timeout", [True, False], ids=["timeout", "gone"])
def test_worker_loss_records_crash_for_an_unobservable_supervisor(
    observing_tmux: Path, supervisor_timeout: bool
) -> None:
    wake_pointers = []

    class SupervisorAdapter:
        def wake(self, _presence: dict[str, Any], *, pointer: str) -> AdapterResult:
            wake_pointers.append(pointer)
            return AdapterResult(ok=True, status="woken")

    store = InMemoryStore()
    service = SupervisionService(
        store, adapters={"claude": SupervisorAdapter()}, sync_push_wake=True
    )
    edge = _registered_edge(service)
    store.update_presence(
        edge["supervisor_presence_id"],
        endpoint_kind="claude_inbox",
        endpoint_addr="/tmp/test.sock",
    )
    gone = "printf '100\t\t\t\t\n'"
    supervisor_reply = "exec /bin/sleep 30" if supervisor_timeout else gone
    fake_tmux_script(
        observing_tmux,
        f"""case "$4" in
    %1) {supervisor_reply} ;;
    %2) {gone} ;;
esac""",
    )

    response = _request(
        service,
        "record_event",
        producer_key="worker-stop",
        kind="stop",
        presence_id=edge["supervisee_presence_id"],
        edge_id=edge["edge_id"],
    )

    assert response.error is not None
    assert response.error.code == ErrorCode.NOT_FOUND.value
    retired = store.get_edge(edge["edge_id"])
    assert retired is not None and retired["retire_reason"] == "pane_gone"
    worker = store.get_presence(edge["supervisee_presence_id"])
    assert worker is not None and worker["ended_at"] is not None
    events = store.list_events_for_edge(edge["edge_id"], limit=10)
    assert [event["kind"] for event in events] == (
        ["crash"] if supervisor_timeout else []
    )
    assert wake_pointers == []


class SpawnAdapter:
    def spawn(self, _window: str, **_kwargs: Any) -> AdapterResult:
        return AdapterResult(ok=True, status="spawned", payload={"pane_id": "%2"})

    def retire(self, _presence: dict[str, Any], *, kill_pane: bool) -> AdapterResult:
        assert kill_pane
        return AdapterResult(ok=True, status="retired")


@pytest.mark.parametrize("unobservable_pane", ["%1", "%2"])
def test_spawn_requires_observation_of_both_panes(unobservable_pane: str) -> None:
    def run(argv: tuple[str, ...]) -> str:
        pane = argv[4]
        if pane == unobservable_pane:
            return _unreachable(argv)
        return f"100\t$1\t@1\t{pane}\t222\n"

    store = InMemoryStore()
    service = SupervisionService(
        store, adapters={"codex": SpawnAdapter()}, tmux=TmuxController(run)
    )
    result = _request(
        service,
        "spawn_worker",
        harness="codex",
        cwd="/tmp",
        tmux_pane="%1",
        target_window="@1",
    )
    assert result.error is not None
    assert result.error.code == ErrorCode.SERVICE_UNAVAILABLE.value
    assert "tmux" in result.error.message
    assert all(
        row["tmux_pane"] != unobservable_pane for row in store.list_active_presences()
    )


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("spawn_worker", {"harness": "codex", "cwd": "/tmp"}),
        ("bind_edge", {"supervisee_pane": "%2", "mandate": "execute"}),
    ],
)
def test_a_plain_shells_pane_becomes_the_supervisor(
    method: str, params: dict[str, Any]
) -> None:
    # A person's shell names no program, so the request has only its pane.
    store = InMemoryStore()
    service = SupervisionService(
        store,
        adapters={"codex": SpawnAdapter()},
        tmux=FakeTmux(100, {"%1": ("@1", 201), "%2": ("@1", 202)}),
    )
    if method == "bind_edge":
        _register(service, "codex", "%2")
    reply = _request(service, method, caller_tmux_pane="%1", **params)
    assert reply.ok and reply.result, reply.error
    supervisor = store.get_presence(reply.result["supervisor_presence_id"])
    assert supervisor and supervisor["tmux_pane"] == "%1"
    instance = store.get_supervisor_instance(reply.result["instance_id"])
    assert instance
    assert instance["supervisor_presence_id"] == supervisor["presence_id"]


def _run_hook(
    tmp_path: Path,
    script: str,
    *,
    pane: str = "%1",
    tmux: str = "/tmp/a,b,100,0",
    payload: dict[str, Any] | None = None,
    env_extra: dict[str, str] | None = None,
) -> tuple[str, dict[str, Any] | None]:
    # PEP 723 hooks use only the stdlib and the bundled source tree.
    args = [sys.executable, "-S", str(PLUGIN / script)]
    if script.endswith("agy_hook.py"):
        args.extend(("--event", "SessionStart"))
    sock_path = tmp_path / "hub.sock"
    env = {
        "PATH": str(tmp_path),
        "DENUBIS_SUPERVISION_SOCKET": str(sock_path),
        "TMUX_PANE": pane,
        "TMUX": tmux,
        "DENUBIS_SUPERVISION_TMUX_SERVER_PID": "999",
        "DENUBIS_SUPERVISION_TMUX_WINDOW": "@9",
        **(env_extra or {}),
    }
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(sock_path))
        listener.listen()
        proc = subprocess.run(
            args,
            input=json.dumps(
                payload or {"hook_event_name": "SessionStart", "session_id": "session"}
            ),
            env=env,
            text=True,
            capture_output=True,
            timeout=3,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert proc.stderr == ""
        listener.setblocking(False)
        try:
            conn, _ = listener.accept()
        except BlockingIOError:
            return proc.stdout, None
        with pytest.raises(BlockingIOError):
            listener.accept()
        with conn, conn.makefile() as reader:
            return proc.stdout, json.loads(reader.readline())


HOOKS = [
    ("hooks/supervision-claude.py", ""),
    ("hooks/supervision-codex.py", ""),
    ("scripts/agy_hook.py", "{}\n"),
]


@pytest.mark.parametrize(("script", "expected_stdout"), HOOKS)
@pytest.mark.parametrize("tmux", ["/tmp/a,b,100,0", ""])
def test_hook_registration_uses_daemon_observation(
    tmp_path: Path, script: str, expected_stdout: str, tmux: str
) -> None:
    stdout, request = _run_hook(tmp_path, script, tmux=tmux)
    assert stdout == expected_stdout
    assert request is not None and request["method"] == "register_presence"
    params = request["params"]
    assert params["tmux_pane"] == "%1"
    assert params.get("tmux_server_pid") == (100 if tmux else None)
    assert "tmux_window" not in params and "pid" not in params
    store = InMemoryStore()
    service = SupervisionService(store, tmux=TmuxController(_unreachable))
    result = _request(service, "register_presence", **params)
    assert result.error is not None
    assert result.error.code == ErrorCode.SERVICE_UNAVAILABLE.value
    assert store.list_active_presences() == []


@pytest.mark.parametrize(("script", "expected_stdout"), HOOKS)
def test_hook_skips_registration_outside_tmux(
    tmp_path: Path, script: str, expected_stdout: str
) -> None:
    stdout, request = _run_hook(tmp_path, script, pane="")
    assert stdout == expected_stdout
    assert request is None


# What Claude Code 2.1.354 gives its hooks and shell commands, observed 2026-12-24.
CLAUDE_SESSIONS = {
    "headless": ("sdk-cli", "0"),
    "interactive": ("cli", "1"),
    "interactive, started from a headless run": ("sdk-cli", "1"),
    "teammate in its own pane": ("cli", "0"),
}


def _claude_env(session: str) -> dict[str, str]:
    entrypoint, attended = CLAUDE_SESSIONS[session]
    return {
        "CLAUDE_CODE_ENTRYPOINT": entrypoint,
        "CLAUDE_CODE_SESSION_ATTENDED": attended,
    }


@pytest.fixture
def supervising():
    """A Claude session in pane %1 with a worker and a running review."""
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(100, {f"%{n}": ("@1", 200 + n) for n in (1, 2, 3)}),
    )
    parent, worker, reviewer = (
        service.register_presence(
            harness="claude",
            project_realpath="/repo",
            tmux_pane=f"%{n}",
            vendor_session_id=f"session-{n}",
            endpoint_kind="claude_inbox",
            endpoint_addr=f"/inbox/{n}",
        )["presence_id"]
        for n in (1, 2, 3)
    )
    instance = service.start_supervisor_instance(parent, granted_by="human")
    for presence, mandate in ((worker, "execute"), (reviewer, "review")):
        service.bind_edge(instance["instance_id"], presence, mandate=mandate)
    return service, parent


def _assert_replaced(
    service: SupervisionService, request: dict | None, parent: str, replaced: bool
) -> None:
    if request is not None:
        assert _request(service, request["method"], **request["params"]).ok
    [current] = [
        row for row in service.store.list_active_presences() if row["tmux_pane"] == "%1"
    ]
    assert (current["presence_id"] != parent) == replaced
    assert len(service.store.list_active_edges()) == (0 if replaced else 2)


@pytest.mark.parametrize("session", CLAUDE_SESSIONS)
def test_only_a_headless_claude_leaves_the_panes_session_alone(
    tmp_path: Path, supervising, session: str
) -> None:
    service, parent = supervising
    _, request = _run_hook(
        tmp_path, "hooks/supervision-claude.py", env_extra=_claude_env(session)
    )
    _assert_replaced(service, request, parent, replaced=session != "headless")


@pytest.mark.parametrize("source", ["exec", "ephemeral", "cli", "vscode", None])
def test_only_codex_exec_leaves_the_panes_session_alone(
    tmp_path: Path, supervising, source: str | None
) -> None:
    """An ephemeral run has no transcript path; `None` is a file never written."""
    service, parent = supervising
    transcript = tmp_path / "rollout.jsonl"
    if source:
        first = {"type": "session_meta", "payload": {"source": source}}
        transcript.write_text(json.dumps(first) + "\n{}\n")
    _, request = _run_hook(
        tmp_path,
        "hooks/supervision-codex.py",
        payload={
            "hook_event_name": "SessionStart",
            "session_id": "session",
            "transcript_path": None if source == "ephemeral" else str(transcript),
        },
    )
    replaced = source not in {"exec", "ephemeral"}
    _assert_replaced(service, request, parent, replaced)


@pytest.mark.parametrize("session", CLAUDE_SESSIONS)
def test_a_headless_claudes_command_keeps_the_panes_inbox(
    supervising, session: str
) -> None:
    from denubis_supervision import cli

    service, parent = supervising
    found = cli._automatic_caller(
        {
            "TMUX_PANE": "%1",
            "CLAUDECODE": "1",
            "CLAUDE_CODE_MESSAGING_SOCKET": "/inbox/other",
            # A headless run has a conversation of its own.
            "CLAUDE_CODE_SESSION_ID": "run" if session == "headless" else "session-1",
            **_claude_env(session),
        }
    )
    response, caller = service.handle_request_with_context(
        Request(method="reconcile_live_panes", params=found)
    )
    assert caller == parent, response
    inbox = service.store.get_presence(parent)["endpoint_addr"]
    assert inbox == ("/inbox/1" if session == "headless" else "/inbox/other")


@pytest.mark.parametrize("moved", [False, True])
def test_a_claude_command_names_its_conversation(supervising, moved: bool) -> None:
    """The service may have ended the registration of a pane that was moved."""
    from denubis_supervision import cli

    service, parent = supervising
    before = service.store.get_presence(parent)
    if moved:
        service._tmux.panes["%1"] = ("@7", 201)
        service.reconcile_live_panes()
        assert service.store.get_presence(parent)["ended_at"] is not None
    found = cli._automatic_caller(
        {
            "TMUX_PANE": "%1",
            "CLAUDECODE": "1",
            "CLAUDE_CODE_SESSION_ID": "session-1",
            "CLAUDE_CODE_MESSAGING_SOCKET": "/inbox/1",
        }
    )
    response, caller = service.handle_request_with_context(
        Request(method="reconcile_live_panes", params=found)
    )
    assert response.ok
    assert (caller == parent) == (not moved)
    after = service.store.get_presence(caller)
    assert after["vendor_session_id"] == "session-1"
    assert after["address"] == before["address"]


@pytest.mark.parametrize(
    ("source", "replaced"),
    [
        ("exec", False),
        ("mcp", False),
        ({"subagent": {"thread_spawn": {"depth": 1}}}, False),
        ("cli", True),
        (None, True),
    ],
)
def test_a_codex_childs_command_leaves_the_panes_session_alone(
    tmp_path: Path, supervising, source: Any, replaced: bool
) -> None:
    from denubis_supervision import cli

    service, parent = supervising
    day = tmp_path / "sessions/2026/12/24"
    day.mkdir(parents=True)
    if source:
        first = {"type": "session_meta", "payload": {"source": source}}
        transcript = day / "rollout-2026-12-24T08-00-00-child.jsonl"
        transcript.write_text(json.dumps(first) + "\n{}\n")
    found = cli._automatic_caller(
        {"TMUX_PANE": "%1", "CODEX_THREAD_ID": "child", "CODEX_HOME": str(tmp_path)}
    )
    response, caller = service.handle_request_with_context(
        Request(method="reconcile_live_panes", params=found)
    )
    assert response.ok
    assert (caller != parent) == replaced
    _assert_replaced(service, None, parent, replaced)


def test_claude_hook_forwards_compacting_stop(tmp_path: Path) -> None:
    payload = {"hook_event_name": "Stop", "session_id": "session", "compacting": True}
    stdout, request = _run_hook(
        tmp_path, "hooks/supervision-claude.py", payload=payload
    )
    assert stdout == ""
    assert request is not None and request["method"] == "record_event"
    assert request["params"]["payload_json"]["compacting"] is True


def test_review_result_skips_unobservable_caller_upsert() -> None:
    store = InMemoryStore()
    service = SupervisionService(
        store,
        tmux=TmuxController(_unreachable),
        adapters={"codex": codex_reviewer_adapter()},
        review_pass_runner=lambda **_kwargs: {"ok": True, "pass_id": "review-id"},
    )
    review = _request(
        service,
        "review_pass",
        supervisor_harness="claude",
        reviewer_harness="codex",
        prompt="Review fixture",
    )
    assert review.ok and review.result is not None
    retrieved = _request(
        service,
        "review_result",
        pass_id=review.result["pass_id"],
        caller_harness="claude",
        caller_tmux_pane="%1",
    )
    assert retrieved.ok and retrieved.result == review.result
    assert store.list_active_presences() == []


def test_cli_register_without_client_tmux(tmp_path, monkeypatch, capsys):
    from denubis_supervision import cli

    service = SupervisionService(
        InMemoryStore(), tmux=FakeTmux(100, {"%1": ("@1", 222)})
    )

    def call(self, method, params, **kwargs):
        return _request(service, method, **params)

    monkeypatch.setattr(cli.SupervisionClient, "call", call)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TMUX", "/tmp/private,100,0")
    monkeypatch.setenv("TMUX_PANE", "%1")
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "test-session")
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_PROJECT_ID", raising=False)
    assert cli.main(["register"]) == 0
    registered = json.loads(capsys.readouterr().out)["result"]
    assert registered["harness"] == "agy" and registered["pid"] == 222
    assert cli.main(["register", "--pane", "%99"]) == 1
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == ErrorCode.SERVICE_UNAVAILABLE.value
    assert "no pane '%99'" in error["message"]


def test_codexw_without_observable_tmux_exits_before_launch(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "denubis_supervision.codexw"],
        env={"PATH": str(tmp_path), "TMPDIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stderr == "codexw must run inside tmux. Nothing started.\n"
    assert list(tmp_path.iterdir()) == []


def test_codexw_missing_binary(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "denubis_supervision.codexw"],
        env={"TMUX_PANE": "%3", "PATH": str(tmp_path), "TMPDIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert len(proc.stderr.splitlines()) == 1
    assert "No such file" in proc.stderr and "Nothing started." in proc.stderr
    assert list(tmp_path.iterdir()) == []
