"""Offline controls for the live matrix's daemon observations."""

import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest
import test_supervision_live_matrix as matrix
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.build import build_service
from denubis_supervision.daemon import SupervisionDaemon
from denubis_supervision.protocol import Request, Response, encode_message
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux
from test_supervision_store_contract import _presence


def test_matrix_private_state(tmp_path, monkeypatch):
    monkeypatch.setenv("APPROVER_STATE_ROOT", "/human")
    monkeypatch.setenv("DENUBIS_SUPERVISION_SOCKET", "/human/socket")
    monkeypatch.setenv("TMUX_AGENT_ATTENTION_RUN_ID", "parent")
    monkeypatch.setattr(matrix.LiveHub, "_configure_native_profiles", lambda self: None)
    live = matrix.LiveHub(tmp_path, tmp_path, tmp_path, tmp_path, None)
    assert live.env["APPROVER_STATE_ROOT"] == str(tmp_path / "approver-state")
    assert live.env["DENUBIS_SUPERVISION_SOCKET"] == str(live.socket)
    assert "TMUX_AGENT_ATTENTION_RUN_ID" not in live.env
    child = tmp_path / "child.py"
    child.write_text(
        "import os, pathlib\n"
        "root = pathlib.Path(os.environ['APPROVER_STATE_ROOT'])\n"
        "root.mkdir(exist_ok=True)\n"
        "(root/'log').write_text('test')\n"
        'print(\'{"decision":"force_ask"}\')\n'
    )
    reply = subprocess.run(
        [
            sys.executable,
            str(matrix.PLUGIN / "scripts/agy_approver_intake.py"),
            "--approver-python",
            sys.executable,
            "--approver-script",
            str(child),
        ],
        input=b'{"toolCall":{"id":"probe","name":"read_file"}}',
        capture_output=True,
        check=True,
        env=live.env,
    )
    assert reply.stdout == b'{"decision":"force_ask"}\n'
    assert (tmp_path / "approver-state/log").read_text() == "test"


def _call(turn, method, result, caller="sup"):
    response = Response.success("id", result)
    turn.receive(lambda req: (response, caller), Request(method=method))


def _stop(turn, **extra):
    _call(turn, "record_event", {"kind": "stop", "presence_id": "sup", **extra})


def _accepted(edge):
    return {
        "edge_id": edge,
        "request_id": "request-" + edge,
        "mandate_id": "grant-" + edge,
        "decision": "accept",
        "remaining_requests": [],
    }


@pytest.mark.parametrize("extra", ["inspect_edge", "list_workers", "status"])
@pytest.mark.parametrize("before", [True, False])
def test_turn_rejects_even_failed_extra_commands(extra, before):
    turn = matrix._Turn("sup")
    _stop(turn, pending_wake="edge=a kind=permission_request request={}")
    if not before:
        _call(turn, "record_approval", _accepted("a"))
    turn.receive(
        lambda req: (Response.failure("id", "refused", "failed"), None),
        Request(method=extra),
    )
    if before:
        _call(turn, "record_approval", _accepted("a"))
    _stop(turn)
    with pytest.raises(AssertionError):
        turn.verify(["a"])


def test_stop_identity_pending_wakes_and_duplicate_delivery():
    turn = matrix._Turn("sup")
    _call(turn, "status", {})
    wake = "edge=a kind=permission_request request={}"
    _stop(turn, pending_wake=wake)
    for method in matrix._HOOK_RPCS - {"record_event"}:
        _call(turn, method, {})
    _call(turn, "record_event", {"kind": "stop", "presence_id": "worker"})
    _stop(turn, payload_json={"fullyIdle": False})
    _stop(turn, pending_wake="kind=stop")
    assert not turn.idle.is_set()
    _call(turn, "record_approval", _accepted("a"))
    _stop(turn)
    _call(turn, "list_workers", {})
    turn.verify(["a"])
    turn.wake(wake)
    with pytest.raises(AssertionError):
        turn.verify(["a"])


@pytest.mark.parametrize("count", [1, 2])
def test_real_daemon_boundary_and_held_requests(tmp_path, count):
    store = InMemoryStore()
    service = build_service(
        tmp_path / "hub.sock",
        store,
        tmux=FakeTmux(100, {f"%{i}": ("@1", 200 + i) for i in range(1, 4)}),
    )
    daemon = SupervisionDaemon(tmp_path / "hub.sock", service)
    sup = _presence(service, 1)["presence_id"]
    service.store.update_presence(sup, endpoint_kind="codex_rpc", endpoint_addr="fake")
    supervisor = matrix.Supervisor("codex", "@1", "%1", sup)
    workers = [
        _presence(service, i + 2, harness="claude")["presence_id"] for i in range(count)
    ]
    sent = threading.Event()
    pointers = []

    def send(presence, *, pointer):
        pointers.append(pointer)
        sent.set()
        return AdapterResult(ok=True, status="woken")

    service.adapters["codex"].wake = send

    def rpc(method, params, caller=sup):
        req = Request(method=method, params=params, caller_presence_id=caller)
        response = daemon.process_raw_line(encode_message(req).encode())
        assert response.ok and response.result, response.error
        return response.result

    def spawn_or_call(method, params, caller):
        if method == "spawn_worker":
            return {"pane_id": "%2"}
        return rpc(method, params, caller)

    hub = Mock(repo=tmp_path, rpc=spawn_or_call)
    edges = []
    for i, worker in enumerate(workers):
        hub.wait_presence.return_value = worker
        edge, _ = matrix._bound_marker(hub, supervisor, "claude", f"marker-{i}.txt")
        edges.append(edge)

    with (
        ThreadPoolExecutor(count) as pool,
        matrix._observe_turn(service, supervisor, edges) as turn,
    ):
        holds = [
            pool.submit(
                rpc,
                "hold_permission_request",
                {
                    "producer_key": f"claude:{worker}:permission",
                    "presence_id": worker,
                    "tool_name": "Write",
                    "tool_input": {"file_path": str(tmp_path / f"marker-{i}.txt")},
                    "hold_timeout": 5,
                },
                worker,
            )
            for i, worker in enumerate(workers)
        ]
        assert sent.wait(3)
        [pointer] = pointers
        request = json.loads(pointer.split(" request=", 1)[1])
        order = edges if f"edge={edges[0]} " in pointer else edges[::-1]
        for edge in order:
            audit = rpc(
                "record_approval",
                {
                    "edge_id": edge,
                    "mandate_id": request["mandate_id"],
                    "request_id": request["request_id"],
                    "tool_name": "Write",
                    "request_summary": "marker",
                    "decision": "accept",
                    "one_line_reason": "authorised",
                },
            )
            if audit["remaining_requests"]:
                [request] = audit["remaining_requests"]
        assert all(hold.result()["state"] == "decided" for hold in holds)
        rpc(
            "record_event",
            {"kind": "stop", "producer_key": "codex:idle", "presence_id": sup},
        )
        targets = {edge: tmp_path / f"marker-{i}.txt" for i, edge in enumerate(edges)}
        for target in targets.values():
            target.write_text(target.name)

        def rows(query, params):
            [edge] = params
            if "approval_audit" in query:
                return [
                    (r["audit_id"], r["decision"])
                    for r in store.audits.values()
                    if r["edge_id"] == edge
                ]
            return [
                (r["event_id"], r["payload_json"], r["delivered_to_supervisor_at"])
                for r in store.list_events_for_edge(edge)
                if r["kind"] == "permission_request"
            ]

        hub.sql = rows
        matrix._verify_exchange(hub, turn, targets)
        if count == 2:
            first = turn.commands[0].result
            assert first
            first["remaining_requests"][0]["request_id"] = "wrong"
            with pytest.raises(AssertionError):
                turn.verify(order)


def test_shipped_codex_supervision_approval():
    manifest = json.loads((matrix.PLUGIN / "codex-mcp.json").read_text())
    assert manifest["mcpServers"]["sup"]["default_tools_approval_mode"] == "approve"


def test_shipped_codex_supervision_server_is_told_its_pane():
    """Codex hands a server only the variables that its entry names."""
    manifest = json.loads((matrix.PLUGIN / "codex-mcp.json").read_text())
    assert manifest["mcpServers"]["sup"]["env_vars"] == ["TMUX_PANE", "TMUX"]


@pytest.mark.parametrize(
    ("harness", "override"),
    [*((name, None) for name in matrix.HARNESSES), ("codex", "prompt")],
)
def test_private_supervision_setup(harness, override, tmp_path, monkeypatch):
    if override:
        plugin = tmp_path / "plugin"
        plugin.mkdir()
        (plugin / "skills").symlink_to(matrix.PLUGIN / "skills")
        manifest = json.loads((matrix.PLUGIN / "codex-mcp.json").read_text())
        manifest["mcpServers"]["sup"]["default_tools_approval_mode"] = override
        (plugin / "codex-mcp.json").write_text(json.dumps(manifest))
        monkeypatch.setattr(matrix, "PLUGIN", plugin)
    settings = tmp_path / "settings.json"
    settings.write_text('{"permissions":{"allow":[]}}')
    hub = Mock(
        repo=tmp_path,
        socket=tmp_path / "hub.sock",
        env={
            "CLAUDE_CONFIG_DIR": str(tmp_path),
            "CODEX_HOME": str(tmp_path),
            "PATH": str(Path(sys.executable).parent),
        },
    )
    monkeypatch.setattr(matrix, "_configure_codex_hook", Mock())
    matrix._supervisor_setup(hub, harness)
    skill = "supervising-codex/SKILL.md"
    assert (tmp_path / skill).read_bytes() == (
        matrix.PLUGIN / "skills" / skill
    ).read_bytes()
    codex_skill = Path(hub.env["CODEX_HOME"]) / "skills" / skill
    assert codex_skill.exists() is (harness == "codex")
    if harness == "codex":
        assert codex_skill.read_bytes() == (tmp_path / skill).read_bytes()
    permissions = json.loads(settings.read_text())["permissions"]
    assert permissions["allow"] == [
        "Bash(supervision-ctl *)",
        "mcp__denubis-supervision",
    ]
    assert permissions["ask"] == ["Write"]
    claude_skill = tmp_path / ".claude/skills" / skill
    assert claude_skill.exists() is (harness == "claude")
    if harness == "claude":
        assert claude_skill.read_bytes() == (tmp_path / skill).read_bytes()
    if harness == "codex":
        config = tomllib.loads((tmp_path / "config.toml").read_text())
        server = config["mcp_servers"]["denubis-supervision"]
        assert server["args"][:2] == ["--socket", str(hub.socket)]
        assert server["default_tools_approval_mode"] == (override or "approve")
    if harness == "agy":
        [hook] = json.loads((tmp_path / ".agents/hooks.json").read_text())["matrix"][
            "Stop"
        ]
        assert (
            str(matrix.PLUGIN) in hook["command"] and "--event Stop" in hook["command"]
        )


def test_private_claude_asks_for_permission(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/.credentials.json").write_text("{}")
    monkeypatch.setattr(shutil, "which", lambda name: "/private/claude")
    hub = Mock(scratch=tmp_path, repo=tmp_path, env={"PATH": "/private"})
    matrix.LiveHub._configure_native_profiles(hub)
    settings = Path(hub.env["CLAUDE_CONFIG_DIR"]) / "settings.json"
    assert json.loads(settings.read_text())["permissions"]["defaultMode"] == "default"


def test_only_a_person_lets_a_live_test_type(monkeypatch):
    monkeypatch.delenv("DENUBIS_LIVE_KEYS", raising=False)
    hub = Mock(mux=["tmux"])
    keys = ("send-keys", "-t", "%1", "Escape")
    with pytest.raises(AssertionError, match="person"):
        matrix.LiveHub.tmux(hub, *keys)
    hub.run.assert_not_called()
    monkeypatch.setenv("DENUBIS_LIVE_KEYS", "1")
    matrix.LiveHub.tmux(hub, *keys)
    hub.run.assert_called_once_with(["tmux", *keys])


def test_private_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/unreadable")
    monkeypatch.setattr(matrix.LiveHub, "_configure_native_profiles", lambda self: None)
    with tempfile.TemporaryDirectory(dir=tmp_path) as root:
        tmp_path = Path(root)
        hub = matrix.LiveHub(tmp_path, tmp_path, tmp_path, tmp_path, None)
        hub.install_tools()
        assert "PYTHONPATH" not in hub.env
        for tool in ["supervision-ctl", "supervision-mcp"]:
            executable = shutil.which(tool, path=hub.env["PATH"])
            assert executable and Path(executable).resolve().is_relative_to(hub.repo)
        python = hub.repo / ".live-supervision-tools/denubis-supervision/bin/python"
        module = hub.run(
            [
                str(python),
                "-I",
                "-c",
                "import denubis_supervision.cli as c; print(c.__file__)",
            ],
            cwd=hub.repo,
        )
        assert Path(module).resolve().is_relative_to(hub.repo)


@pytest.mark.parametrize("harness", matrix.HARNESSES)
def test_supervisor_launcher_keeps_private_path(harness):
    hub = Mock(env={"PATH": "/private/bin:/usr/bin"})
    hub.tmux.return_value = "@1\t%1"
    hub.agy_argv.return_value = ("agy",)
    matrix.LiveHub.launch(hub, harness)
    launch = shlex.split(hub.tmux.call_args.args[-1])
    assert launch[:4] == ["env", "-u", "PYTHONPATH", "PATH=/private/bin:/usr/bin"]
    assert (
        "uv" not in launch and ("codexw" if harness == "codex" else harness) in launch
    )


def test_supervisor_registration_never_confirms():
    hub = Mock()
    hub.sql.return_value = []
    hub.capture.return_value = (
        "Requesting permission for: supervision-ctl register\n"
        "Run this command?\n1. Yes, run command\n4. No, cancel"
    )
    with pytest.raises(pytest.fail.Exception, match="permission to register"):
        matrix.LiveHub.wait_presence(hub, "%1", "agy", seconds=0.1)
    hub.tmux.assert_not_called()


def _edge_call(turn, method, edge, result, caller="sup"):
    response = Response.success("id", result)
    request = Request(method=method, params={"edge_id": edge})
    turn.receive(lambda req: (response, caller), request)


def test_setup_timeout_lists_commands_and_ignores_worker_stop():
    turn = matrix._Turn("sup")
    turn.first_stop = Mock(spec=threading.Event)
    turn.first_stop.wait.return_value = False
    _call(turn, "list_workers", {})
    _call(turn, "tail_edge", {})
    _call(turn, "record_event", {"kind": "stop", "presence_id": "worker"})
    turn.first_stop.set.assert_not_called()
    with pytest.raises(
        pytest.fail.Exception, match=r"did not go idle.*list_workers.*tail_edge"
    ):
        turn.wait_for_setup()
    turn.first_stop.wait.assert_called_once_with(240)


@pytest.mark.parametrize("early", [True, False])
def test_supervisor_dispatch_is_not_repeated(early):
    hub = Mock(repo=Path("/repo"))
    turn = matrix._Turn("sup")
    supervisor = matrix.Supervisor("claude", "@1", "%1", "sup")

    def tell(told):
        assert told is supervisor
        goal = matrix._marker_words(hub.repo, "claude", "ask-probe.txt")
        assert "ask-probe.txt" in goal
        assert all(
            word not in goal.lower()
            for word in ("ready", "poll", "inspect", "supervision-ctl")
        )
        _edge_call(turn, "create_dispatch", "a", {"delivery_state": "confirmed"})
        if early:
            turn.wake("[supervision] event=p edge=a kind=permission_request request={}")
            _call(turn, "record_approval", _accepted("a"))
        _stop(turn)

    hub.tell.side_effect = tell
    matrix._marker_goal(hub, supervisor, {"a": Path("ask-probe.txt")}, turn)
    assert turn.first_stop.is_set() and "a" in turn.started
    if not early:
        turn.wake("[supervision] event=p edge=a kind=permission_request request={}")
        assert not turn.idle.is_set()
        _call(turn, "record_approval", _accepted("a"))
        _stop(turn)
    turn.verify(["a"])


@pytest.mark.parametrize(
    "case", ["valid", "wrong", "missing", "early", "failed", "repeat", "other", "list"]
)
def test_worker_stop_read_requires_its_own_evidence(case):
    turn = matrix._Turn("sup")
    turn.wake("[supervision] event=p edge=a kind=permission_request request={}")
    if case != "early":
        _edge_call(turn, "record_approval", "a", _accepted("a"))
    _stop(turn, pending_wake="[supervision] event=s edge=a kind=stop")
    result = {"events": [{"kind": "stop", "edge_id": "a", "event_id": "s"}]}
    if case == "missing":
        result["events"] = []
    if case == "failed":
        turn.receive(
            lambda req: (Response.failure("id", "refused", "failed"), "sup"),
            Request(method="inspect_edge", params={"edge_id": "a"}),
        )
    else:
        _edge_call(
            turn,
            "list_workers" if case == "list" else "inspect_edge",
            "b" if case == "wrong" else "a",
            result,
            "peer" if case == "other" else "sup",
        )
    if case == "repeat":
        _edge_call(turn, "tail_edge", "a", result)
    if case == "early":
        _call(turn, "record_approval", _accepted("a"))
    _stop(turn)
    if case == "valid":
        turn.verify(["a"])
    else:
        with pytest.raises(AssertionError):
            turn.verify(["a"])


def test_cleanup_waits_for_private_server(monkeypatch):
    hub = Mock(env={"CODEX_HOME": "/private"})
    hub.records.return_value = []
    probe = Mock(side_effect=[[123], []])
    monkeypatch.setattr(matrix, "_app_server_pids", probe)
    monkeypatch.setattr(matrix.time, "sleep", lambda seconds: None)
    matrix.LiveHub.assert_clean_teardown(hub)
    assert probe.call_count == 2


def test_screens_survive_cleanup_failure(capsys):
    hub = Mock()
    hub.tmux.return_value = "%1\n%2"
    hub.capture.side_effect = ["old" + "x" * 6000 + "one", "two"]
    with (
        pytest.raises(RuntimeError, match="cleanup"),
        matrix._failure_screens() as screens,
    ):
        matrix._save_screens(hub, screens)
        raise RuntimeError("cleanup")
    output = capsys.readouterr().out
    assert all(text in output for text in ("%1", "one", "%2", "two"))
    assert "old" not in output


def test_lingering_process_still_fails_teardown(monkeypatch):
    hub = Mock(env={"CODEX_HOME": "/private"})
    hub.records.return_value = []
    monkeypatch.setattr(matrix, "_app_server_pids", lambda home: [123])
    monkeypatch.setattr(matrix, "SHUTDOWN_BUDGET_SECONDS", 0)
    with pytest.raises(
        pytest.fail.Exception, match=r"PIDs \[123\].*CODEX_HOME=/private"
    ):
        matrix.LiveHub.assert_clean_teardown(hub)


@pytest.mark.parametrize("case,expected", [(False, "haiku"), (True, "opus")])
def test_claude_supervisor_model_is_local_to_launch(case, expected, monkeypatch):
    hub = Mock(env={"PATH": "/private/bin"}, socket=Path("/private/hub.sock"))
    hub.tmux.return_value = "@1\t%1"
    monkeypatch.setattr(
        shutil, "which", lambda name, path=None: f"{path}/{name}" if path else None
    )
    matrix.LiveHub.launch(hub, "claude", permission_case=case)
    args = shlex.split(hub.tmux.call_args.args[-1])
    assert args[args.index("--model") + 1] == expected
    assert matrix.MODEL["claude"] == "haiku"
    # Only the supervisor of the one-approve case gets the supervision tools.
    assert ("--mcp-config" in args) is case
    if case:
        config = json.loads(args[args.index("--mcp-config") + 1])
        assert config["mcpServers"]["denubis-supervision"] == {
            "command": "/private/bin/supervision-mcp",
            "args": ["--socket", "/private/hub.sock", "--harness", "claude"],
        }


@pytest.mark.parametrize("dispatched", [True, False])
def test_marker_prompts_only_undispatched_worker(tmp_path, monkeypatch, dispatched):
    from contextlib import nullcontext

    hub = Mock(repo=tmp_path)
    supervisor = matrix.Supervisor("codex", "@1", "%1", "sup")
    turn = matrix._Turn("sup")
    monkeypatch.setattr(matrix, "_observe_turn", Mock(return_value=nullcontext(turn)))
    monkeypatch.setattr(
        matrix, "_bound_marker", Mock(side_effect=[("a", "one"), ("b", "two")])
    )
    monkeypatch.setattr(matrix, "_verify_exchange", Mock())

    def tell(told):
        goal = matrix._marker_words(tmp_path, "codex", "marker-0.txt", "marker-1.txt")
        assert "marker-0.txt" in goal and "marker-1.txt" in goal
        if dispatched:
            _edge_call(turn, "create_dispatch", "a", {"delivery_state": "confirmed"})
        _stop(turn)

    def prompt(presence, text):
        assert turn.first_stop.is_set()

    hub.tell.side_effect = tell
    hub.prompt.side_effect = prompt
    matrix._exercise_markers(hub, Mock(), supervisor, 2)
    assert [c.args[0] for c in hub.prompt.call_args_list] == (
        ["two"] if dispatched else ["one", "two"]
    )


@pytest.mark.parametrize("bound", [True, False])
def test_marker_completed_during_setup_still_needs_wake(tmp_path, monkeypatch, bound):
    from contextlib import nullcontext

    hub = Mock(repo=tmp_path)
    supervisor = matrix.Supervisor("codex", "@1", "%1", "sup")
    turn = matrix._Turn("sup")
    monkeypatch.setattr(matrix, "_observe_turn", Mock(return_value=nullcontext(turn)))
    monkeypatch.setattr(matrix, "_bound_marker", Mock(return_value=("a", "one")))
    target = tmp_path / "marker-0.txt"

    def tell(told):
        assert told is supervisor
        if bound:
            _edge_call(turn, "create_dispatch", "a", {"delivery_state": "confirmed"})
            turn.wake(f"event=p edge=a kind=permission_request request={target.name}")
            _call(turn, "record_approval", _accepted("a") | {"audit_id": "audit"})
        target.write_text(target.name)
        _stop(turn)

    hub.tell.side_effect = tell
    hub.sql.side_effect = [[("audit", "accept")], [("p", target.name, True)]]
    if bound:
        matrix._exercise_markers(hub, Mock(), supervisor, 1)
        assert hub.sql.call_count == 2
    else:
        monkeypatch.setattr(turn.idle, "wait", lambda seconds: False)
        with pytest.raises(AssertionError, match="wakes"):
            matrix._exercise_markers(hub, Mock(), supervisor, 1)
    hub.tell.assert_called_once()
    hub.prompt.assert_not_called()


def test_supervision_read_only_annotations():
    server = matrix.SupervisionMCPServer(caller_presence_id="sup")
    reply = server.handle_message({"jsonrpc": "2.0", "method": "tools/list", "id": 1})
    assert reply
    tools = reply["result"]["tools"]
    assert {
        tool["name"]: tool["annotations"] for tool in tools if "annotations" in tool
    } == {
        "supervision_workers": {"readOnlyHint": True},
        "supervision_status": {"readOnlyHint": True},
        "supervision_review_result": {"readOnlyHint": True},
        "mail_sessions": {"readOnlyHint": True},
    }


@pytest.mark.parametrize("harness", ["codex", "agy"])
def test_permission_startup_finishes_before_goal(harness, monkeypatch):
    hub = Mock(env={"PATH": "/private/bin"}, screens={}, scratch=Path("/private"))
    hub.tmux.side_effect = lambda command, *args: (
        "@1\t%1" if command == "new-window" else ""
    )
    hub.agy_argv.side_effect = lambda prompt: ("agy", prompt)
    hub.launch.side_effect = lambda name, **kwargs: matrix.LiveHub.launch(
        hub, name, **kwargs
    )
    hub.wait_presence.return_value = "supervisor"
    hub.sql.side_effect = [[], [(1,)]]
    monkeypatch.setattr(matrix.time, "sleep", lambda seconds: None)
    with matrix.LiveHub.supervisor(hub, harness, permission_case=True):
        assert hub.sql.call_count == 2
        query, params = hub.sql.call_args.args
        assert "kind='stop'" in query and params == ("supervisor",)
        argv = shlex.split(hub.tmux.call_args_list[0].args[-1])
        assert not any("READY" in part for part in argv)
        if harness == "agy":
            assert "register" in argv[-1]


def test_stop_push_during_approval_response():
    service = Mock()
    adapter = Mock()
    adapter.wake.return_value = AdapterResult(ok=True, status="woken")
    service.adapters = {"claude": adapter}
    supervisor = matrix.Supervisor("claude", "@1", "%1", "sup")
    with matrix._observe_turn(service, supervisor, ["a"]) as turn:
        turn.wake("[supervision] event=p edge=a kind=permission_request request={}")

        def approve(req):
            adapter.wake(
                {"presence_id": "sup"}, pointer="[supervision] event=s edge=a kind=stop"
            )
            return Response.success("id", _accepted("a")), "sup"

        turn.receive(
            approve, Request(method="record_approval", params={"edge_id": "a"})
        )
        _edge_call(
            turn,
            "tail_edge",
            "a",
            {"events": [{"kind": "stop", "edge_id": "a", "event_id": "s"}]},
        )
        _stop(turn)
        turn.verify(["a"])


def test_exchange_diagnostics_keeps_batch_and_queue_state(tmp_path, capsys):
    service = SupervisionService(
        InMemoryStore(), tmux=FakeTmux(100, {"%1": ("@1", 201)})
    )
    owner = _presence(service, 1)["presence_id"]
    turn = matrix._Turn(owner)
    turn.service = service
    hub = Mock(env={"CODEX_HOME": str(tmp_path)})
    hub.sql.side_effect = RuntimeError("events unavailable")
    batch = "\n".join(
        f"event={key} edge={key} kind=permission_request request=private"
        for key in "ab"
    )
    _call(
        turn,
        "record_event",
        {"kind": "stop", "presence_id": owner, "pending_wake": batch},
        caller=owner,
    )
    assert turn.wakes == batch.splitlines()
    evidence = matrix._supervisor_evidence(turn)
    assert "private" not in str(evidence)
    assert all(f"event={key}" in str(evidence["pushes"]) for key in "ab")
    matrix._exchange_diagnostics(hub, turn, [])
    report = json.loads(capsys.readouterr().out)["exchange_diagnostics"]
    assert "events unavailable" in report["events_error"]
    assert report["delivery"]["pending"] == []
    assert report["delivery"]["failures"] == []
    assert report["delivery"]["running"] is False
    assert "service_error" not in report


def test_exchange_diagnostics_only_reads_supervisor_transcript(tmp_path):
    hub = Mock(env={"CLAUDE_CONFIG_DIR": str(tmp_path)})
    root = tmp_path / "projects"
    root.mkdir()
    for session in ("owner", "worker"):
        call = {"type": "tool_use", "name": session, "input": {}}
        (root / f"{session}.jsonl").write_text(
            json.dumps({"type": "assistant", "message": {"content": [call]}}) + "\n"
        )
    calls = matrix._supervisor_tool_calls(
        hub, {"harness": "claude", "vendor_session_id": "owner"}
    )
    assert [name for name, _ in calls] == ["owner"]


def test_thread_diagnostics_preserve_rpc_validation():
    from denubis_supervision.adapters.codex_connection import (
        CodexRpcClient,
        CodexRpcError,
    )

    client = CodexRpcClient(Mock())
    with matrix._codex_thread_traffic(Mock()) as traffic:
        client.ingest(
            {"method": "thread/status/changed", "params": {"threadId": "mine"}}
        )
        assert traffic[-1][2:4] == ("thread/status/changed", "mine")
        with pytest.raises(CodexRpcError):
            client.ingest({"method": "thread/started", "params": ["invalid"]})


def test_missing_wake_diagnostic_includes_refusal_and_receipt_state(tmp_path, capsys):
    adapter = Mock()
    adapter.wake.return_value = AdapterResult(ok=False, status="refused", busy=True)
    service = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(100, {"%1": ("@1", 201), "%2": ("@1", 202)}),
        adapters={"codex": adapter},
        sync_push_wake=True,
    )
    owner = _presence(service, 1)["presence_id"]
    service.store.update_presence(
        owner, endpoint_kind="codex_rpc", endpoint_addr="fake"
    )
    worker = _presence(service, 2, harness="claude")["presence_id"]
    instance = service.start_supervisor_instance(owner, granted_by="human")
    edge = service.bind_edge(instance["instance_id"], worker, mandate="execute")
    hub = Mock(env={"CODEX_HOME": str(tmp_path)})
    hub.sql.return_value = []
    supervisor = matrix.Supervisor("codex", "@1", "%1", owner)
    with matrix._observe_turn(service, supervisor, [edge["edge_id"]]) as turn:
        row = service.record_event(
            producer_key="missing", presence_id=worker, kind="stop"
        )
        turn.idle = Mock()
        turn.idle.wait.return_value = False
        turn.idle.is_set.return_value = False
        with pytest.raises(AssertionError, match="no idle Stop"):
            matrix._verify_exchange(hub, turn, {edge["edge_id"]: tmp_path / "missing"})
    report = json.loads(capsys.readouterr().out)["exchange_diagnostics"]
    assert report["delivery"]["pending"] == [row["event_id"]]
    assert report["delivery"]["busy_delay"] == 0.5
    [attempt] = report["turn"]["pushes"]
    assert attempt[2] is False and row["event_id"] in attempt[1]
