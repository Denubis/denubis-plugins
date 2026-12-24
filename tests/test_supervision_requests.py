"""Exercise caller resolution up to dispatch and both clients up to transport."""

import argparse

from denubis_supervision import cli
from denubis_supervision.client import SupervisionClient
from denubis_supervision.mcp_server import SupervisionMCPServer
from denubis_supervision.protocol import Request, Response
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux
from supervision_wire_contract import _minimal_argument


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
    [commands] = [
        a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
    ]
    for name, sub in commands.choices.items():
        args = [
            "--no-auto-caller",
            name,
            *(v for action in sub._actions for v in _minimal_argument(action)),
        ]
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
    "ping": ("register", True, (), 5.0, None),
    "status": ("register", True, (), 5.0, 5.0),
    "register_presence": ("register", False, IDENTITY, 5.0, None),
    "start_supervisor": ("register", False, (), None, None),
    "restart_supervisor": ("register", False, (), None, None),
    "restart_daemon": ("register", False, (), None, None),
    "bind_edge": ("register", False, IDENTITY, 5.0, 5.0),
    "grant_approval_mandate": ("register", False, (), None, None),
    "record_approval": ("register", False, (), 25.0, 30.0),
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
    "tail_edge": ("register", True, (), 25.0, 5.0),
    "doctor": ("trust", False, (), 30.0, 30.0),
    "list_workers": ("confirm", True, (), 5.0, 30.0),
    "inspect_edge": ("register", True, (), 5.0, 30.0),
    "spawn_worker": ("register", False, IDENTITY, 30.0, 30.0),
    "new_session": ("register", False, (), 30.0, 30.0),
    "steer_edge": ("register", False, (), 5.0, 5.0),
    "interrupt_edge": ("register", False, (), 5.0, 5.0),
    "compact_edge": ("register", False, (), 285.0, 285.0),
    "retire_edge": ("register", False, (), 5.0, 5.0),
    "review_pass": ("register", False, (), 60.0, 600.0),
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
