"""Exercise caller resolution up to dispatch and both clients up to transport."""

from denubis_supervision import cli, mail_text
from denubis_supervision.client import SupervisionClient
from denubis_supervision.mcp_server import SupervisionMCPServer
from denubis_supervision.protocol import Request, Response
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux
from supervision_wire_contract import cli_commands, minimal_arguments


class Router(SupervisionService):
    def _dispatch_rpc(self, method, params, *, caller_presence_id=None):
        return {"caller": caller_presence_id, "params": params, "presence_id": "reply"}


class PaneServer(FakeTmux):
    offline = False

    def query_pane(self, pane_id):
        if self.offline:
            raise OSError("offline")
        return super().query_pane(pane_id)


def _route(method):
    panes = PaneServer(50, {"%1": ("@1", 21), "%2": ("@1", 22)})
    store = InMemoryStore()
    service = Router(store, tmux=panes)
    owner = service.register_presence(
        harness="claude",
        project_realpath=".",
        tmux_pane="%1",
        vendor_session_id="first",
    )["presence_id"]
    params = {
        "caller_harness": "claude",
        "caller_tmux_pane": "%2",
        "caller_vendor_session_id": "second",
        "caller_endpoint_kind": "claude_inbox",
        "caller_endpoint_addr": "/tmp/socket",
        "caller_cwd": ".",
        "caller_pid": 22,
        "tmux_pane": "%1",
        "vendor_session_id": "first",
        "payload": 1,
    }
    response, context = service.handle_request_with_context(
        Request(method=method, params=params)
    )
    if response.error and response.error.message == mail_text.NO_ADDRESS:
        # The calling process decides, whatever session the request names.
        assert store.find_active_presence(vendor_session_id="second") is None
        return "process", False, ()
    assert response.ok and response.result
    caller = response.result["caller"]
    kept = response.result["params"]
    assert kept.pop("payload") == 1
    assert kept.items() <= params.items()
    registered = store.find_active_presence(vendor_session_id="second")
    if registered:
        assert caller == registered["presence_id"]
        source = "register"
    else:
        assert caller is None
        source = "existing" if context is None else "confirm"
    assert context == (caller if source == "existing" else "reply")

    panes.offline = True
    offline = service.handle_request(Request(method=method, caller_presence_id=owner))
    if offline.ok:
        assert offline.result and offline.result["caller"] == owner
    else:
        assert offline.error and offline.error.code == "service_unavailable"
    panes.offline = False
    panes.kill_pane("%1")
    gone = service.handle_request(Request(method=method, caller_presence_id=owner))
    row = store.get_presence(owner)
    assert row
    if gone.ok:
        assert row["ended_at"] is None and gone.result
        if gone.result["caller"] == owner:
            source = "trust"
        else:
            assert gone.result["caller"] is None
    else:
        assert gone.error and gone.error.message == f"no live presence: {owner}"
        assert row["ended_at"] is not None
    # Listing confirms without repair even on loss. Diagnostics can run repairs.
    read_only = source == "confirm" or (offline.ok and source != "trust")
    return source, read_only, tuple(sorted(kept))


def _client_waits(monkeypatch):
    waits = {}

    def capture(client, method, params, *, caller_presence_id, io_timeout):
        key = method + (" wait" if params.get("wait") else "")
        assert key not in waits
        waits[key] = client.io_timeout if io_timeout is None else io_timeout
        return Response.success("id", {"ok": True})

    monkeypatch.setattr(SupervisionClient, "call", capture)
    parser = cli.build_parser()
    for name, sub in cli_commands(parser).items():
        args = ["--no-auto-caller", *name.split(), *minimal_arguments(sub)]
        if name == "approve":
            args.extend(["--event-id", "event"])
        if name in {"wait", "review-pass"}:
            args.extend(["--timeout", "123"])
        if name == "inspect":
            args.append("--json")
        assert cli.main(args) == 0
        if name == "review-pass":
            assert cli.main([*args, "--wait"]) == 0
    command_waits = waits
    waits = {}
    server = SupervisionMCPServer(caller_presence_id="id")
    listing = server.handle_message({"id": 1, "jsonrpc": "2.0", "method": "tools/list"})
    assert listing
    for tool in listing["result"]["tools"]:
        name = tool["name"]
        for wait in [False, True] if name == "supervision_review_pass" else [False]:
            reply = server.handle_message(
                {
                    "id": 2,
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "params": {
                        "name": name,
                        "arguments": {
                            "event_id": "event",
                            "wait": wait,
                            "timeout": 123,
                        },
                    },
                }
            )
            assert reply and not reply["result"]["isError"]
    return command_waits, waits


def _observations(monkeypatch):
    commands, tools = _client_waits(monkeypatch)
    result = {}
    for method in Router(InMemoryStore()).rpc_verbs:
        route = _route(method)
        for key in [method, method + " wait"] if method == "review_pass" else [method]:
            result[key] = (*route, commands.pop(key, None), tools.pop(key, None))
    assert not commands and not tools
    return result


# Route, read-only lookup, forwarded identity, CLI seconds, MCP seconds.
# None means no command/tool. Timed requests ask for 123 seconds.
IDENTITY = ("caller_harness", "tmux_pane", "vendor_session_id")
EXPECTED = {
    "mail_sessions": ("process", False, (), 30.0, 30.0),
    "list_mail": ("process", False, (), 30.0, None),
    "show_mail": ("process", False, (), 30.0, None),
    "send_mail": ("process", False, (), 5.0, 5.0),
    "read_mail": ("process", False, (), 5.0, 5.0),
    "confirm_mail": ("process", False, (), None, None),
    "withdraw_mail": ("process", False, (), 5.0, 5.0),
    "change_mail_list": ("process", False, (), 30.0, 30.0),
    "ping": ("register", True, (), 5.0, None),
    "status": ("register", True, (), 5.0, 5.0),
    "register_presence": ("register", False, IDENTITY, 5.0, None),
    "start_supervisor": ("register", False, (), None, None),
    "restart_supervisor": ("register", False, (), None, None),
    "restart_daemon": ("register", False, (), None, None),
    "bind_edge": ("register", False, IDENTITY, 5.0, 5.0),
    "grant_approval_mandate": ("register", False, (), None, None),
    "record_approval": ("register", False, (), 30.0, 30.0),
    "create_dispatch": ("register", False, (), 30.0, 30.0),
    "settle_dispatch": ("register", False, (), None, None),
    "replay_dispatch": ("register", False, (), None, None),
    "record_return": ("register", False, (), 5.0, 5.0),
    "review_return": ("register", False, (), 5.0, 5.0),
    "review_result": ("register", True, (), 5.0, 5.0),
    "reconcile_live_panes": ("register", False, (), None, None),
    "record_event": ("register", False, IDENTITY, None, None),
    "hold_permission_request": ("register", False, IDENTITY, None, None),
    "retire_held_permission": ("register", False, (), None, None),
    "report_agy_pre_tool_use": ("register", False, IDENTITY, None, None),
    "report_agy_post_tool_use": ("register", False, IDENTITY, None, None),
    "list_pending_agy_approvals": ("register", True, (), None, None),
    "human_answer_agy_approval": ("register", False, (), None, None),
    "send_presence_message": ("existing", False, (), None, None),
    "read_presence_replies": ("existing", True, (), None, None),
    "wait_presence_event": ("existing", True, (), None, None),
    "list_human_approvals": ("existing", True, (), None, None),
    "human_answer_approval": ("existing", False, (), None, None),
    "wait_event": ("register", True, (), 133.0, None),
    "tail_edge": ("register", True, (), 25.0, 25.0),
    "doctor": ("trust", False, (), 30.0, 30.0),
    "list_workers": ("confirm", True, (), 30.0, 30.0),
    "inspect_edge": ("register", True, (), 30.0, 30.0),
    "spawn_worker": ("register", False, IDENTITY, 30.0, 30.0),
    "new_session": ("register", False, (), 30.0, 30.0),
    "steer_edge": ("register", False, (), 5.0, 5.0),
    "interrupt_edge": ("register", False, (), 5.0, 5.0),
    "compact_edge": ("register", False, (), 285.0, 285.0),
    "retire_edge": ("register", False, (), 5.0, 5.0),
    "review_pass": ("register", False, (), 600.0, 600.0),
    "review_pass wait": ("register", False, (), 183.0, 183.0),
}


def test_request_behaviour(monkeypatch):
    assert _observations(monkeypatch) == EXPECTED


def test_router_errors():
    service = SupervisionService(InMemoryStore())
    for request, message in [
        (Request(method="absent"), "unknown method: absent"),
        (Request(method="ping", caller_presence_id="gone"), "no live presence: gone"),
        (Request(method="doctor", params={"repair": 1}), "repair must be a boolean"),
        (
            Request(method="doctor", params={"invalid": 1}),
            "invalid parameters for doctor: SupervisionService.doctor() got "
            "an unexpected keyword argument 'invalid'",
        ),
    ]:
        response = service.handle_request(request)
        assert response.error and response.error.message == message


def test_clients_leave_service_unloaded():
    import subprocess
    import sys

    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from denubis_supervision import requests, cli, mcp_server
assert requests.OPERATIONS and cli.build_parser() and mcp_server.EXPECTED_TOOL_NAMES
assert 'denubis_supervision.service' not in sys.modules
""",
        ],
        check=True,
    )


def test_read_only_settings_match_observations():
    from denubis_supervision.requests import OPERATIONS

    for method, row in OPERATIONS.items():
        assert row.read_only == EXPECTED[method][1], method


def test_one_row_one_handler(monkeypatch, tmp_path, capsys):
    import json
    import threading

    from denubis_supervision.daemon import SupervisionDaemon
    from denubis_supervision.operation import Command, Operation, option
    from denubis_supervision.requests import OPERATIONS

    class EchoService(SupervisionService):
        def echo(self, *, text, caller_presence_id):
            return {"heard": text, "from": caller_presence_id}

    row = Operation(
        "echo",
        pass_caller=True,
        command=Command("echo", "Echo text", (option("--text", required=True),)),
        tool={
            "name": "supervision_echo",
            "description": "Echo text",
            "inputSchema": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    )
    monkeypatch.setitem(OPERATIONS, "echo_text", row)
    service = EchoService(InMemoryStore(), tmux=FakeTmux(50, {"%1": ("@1", 21)}))
    path = tmp_path / "run" / "hub.sock"
    daemon = SupervisionDaemon(path, service, adapters={})
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    try:
        assert daemon.wait_until_ready()
        owner = service.register_presence(
            harness="claude", project_realpath=".", tmux_pane="%1"
        )["presence_id"]
        params = {"text": "hello"}
        expected = {"heard": "hello", "from": owner}
        response = service.handle_request(
            Request(method="echo_text", params=params, caller_presence_id=owner)
        )
        assert response.ok and response.result == expected

        server = SupervisionMCPServer(path, caller_presence_id=owner)
        listing = server.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        )
        assert listing and row.tool in listing["result"]["tools"]
        reply = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "supervision_echo", "arguments": params},
            }
        )
        assert reply and not reply["result"]["isError"]
        assert json.loads(reply["result"]["content"][0]["text"]) == expected

        assert (
            cli.main(
                [
                    "--socket",
                    str(path),
                    "--no-auto-caller",
                    "--caller-presence-id",
                    owner,
                    "echo",
                    "--text",
                    "hello",
                ]
            )
            == 0
        )
        assert json.loads(capsys.readouterr().out)["result"] == expected
    finally:
        daemon.shutdown()
        thread.join(timeout=2)
        assert not thread.is_alive()


def test_failed_lookup_retains_only_registration_candidate():
    service = SupervisionService(InMemoryStore())
    for method, expected in [("ping", "missing"), ("send_presence_message", None)]:
        response, caller = service.handle_request_with_context(
            Request(method=method, caller_presence_id="missing")
        )
        assert response.error and response.error.message == "no live presence: missing"
        assert caller == expected


def test_vendor_and_pane_precedence_at_dispatch():
    service = Router(
        InMemoryStore(), tmux=FakeTmux(50, {"%1": ("@1", 21), "%2": ("@1", 22)})
    )
    first, second = [
        service.register_presence(
            harness="claude",
            project_realpath=".",
            tmux_pane=pane,
            vendor_session_id=vendor,
        )["presence_id"]
        for pane, vendor in [("%1", "one"), ("%2", "two")]
    ]
    for method, (source, *_) in EXPECTED.items():
        if method.endswith(" wait") or source == "process":
            continue
        params = {
            "caller_vendor_session_id": "two",
            "vendor_session_id": "one",
            "caller_tmux_pane": "%1",
            "tmux_pane": "%2",
        }
        expected = first if source == "register" else second
        reply = service.handle_request(Request(method=method, params=params))
        assert reply.result and reply.result["caller"] == expected, method
        params = {"caller_tmux_pane": "%1", "tmux_pane": "%2"}
        expected = second if source == "register" else first
        reply = service.handle_request(Request(method=method, params=params))
        assert reply.result and reply.result["caller"] == expected, method
