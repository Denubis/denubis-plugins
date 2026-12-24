"""The interactive wrapper owns its server and publishes the observed thread."""

import signal
from unittest.mock import MagicMock, Mock, call

import pytest
from denubis_supervision import codexw
from denubis_supervision.tmux import PaneMembership


@pytest.fixture
def wrapper(tmp_path, monkeypatch):
    owner = Mock()
    owner.shutdown.return_value = []
    monkeypatch.setenv("TMUX_PANE", "%4")
    monkeypatch.setattr(
        codexw, "query_pane", lambda _: PaneMembership(1, "$2", "@3", "%4", 5)
    )
    monkeypatch.setattr(codexw, "private_socket_path", lambda: tmp_path / "server")
    monkeypatch.setattr(codexw, "default_socket_path", lambda: tmp_path / "hub")
    monkeypatch.setattr(codexw, "ProcessOwner", lambda: owner)
    monkeypatch.setattr(codexw, "_wait_for_socket", lambda *a, **kw: True)
    handlers = {}
    monkeypatch.setattr(signal, "signal", lambda sig, fn: handlers.update({sig: fn}))
    tui = Mock()
    tui.return_value.wait.return_value = 17
    monkeypatch.setattr(codexw.subprocess, "Popen", tui)
    return owner, handlers, tui


@pytest.mark.parametrize("registered", [True, False])
def test_register_the_users_conversation(wrapper, tmp_path, monkeypatch, registered):
    """The server may load a helper's conversation after it, or before there is one."""
    owner, handlers, tui = wrapper
    rpc = Mock()
    rpc.loaded_threads.return_value = ["old", "new", "helper"]
    rpc.user_conversations.side_effect = [OSError("busy"), [], ["old", "new"]]
    monkeypatch.setattr(codexw, "CodexRpcClient", lambda _: rpc)
    monkeypatch.setattr(codexw, "CodexRpcWire", Mock())
    monkeypatch.setattr(codexw.socket, "socket", Mock(return_value=MagicMock()))
    register = Mock(
        side_effect=[{"presence_id": "first"}, {"presence_id": "second"}]
        if registered
        else [None, None]
    )
    monkeypatch.setattr(codexw, "call_fail_open", register)
    monkeypatch.setattr(codexw.threading.Thread, "start", lambda thread: thread.run())
    assert codexw.main(["--test"]) == 17
    assert [c.args[2]["vendor_session_id"] for c in register.call_args_list] == [
        None,
        "new",
    ]
    for c in register.call_args_list:
        assert c.args[:2] == (tmp_path / "hub", "register_presence")
        assert c.args[2]["endpoint_addr"] == str(tmp_path / "server")
        assert c.args[2]["tmux_pane"] == "%4"
    assert owner.start.return_value.set_presence.call_args_list == (
        [call("first"), call("second")] if registered else []
    )
    assert tui.call_args.args[0] == [
        "codex",
        "--remote",
        f"unix://{tmp_path / 'server'}",
        "--test",
    ]
    owner.shutdown.assert_called_once_with()
    assert handlers[signal.SIGHUP] is None


@pytest.mark.parametrize("phase", ["timeout", "server", "tui", "cleanup"])
def test_shutdown(wrapper, monkeypatch, phase):
    owner, handlers, tui = wrapper
    monkeypatch.setattr(codexw, "call_fail_open", lambda *a, **kw: None)
    monkeypatch.setattr(codexw.threading.Thread, "start", lambda thread: None)

    def ready(*args, **kwargs):
        if phase == "server":
            handlers[signal.SIGTERM](signal.SIGTERM, None)
        return phase != "timeout"

    monkeypatch.setattr(codexw, "_wait_for_socket", ready)
    if phase == "tui":
        proc = tui.return_value

        def launch(*args, **kwargs):
            handlers[signal.SIGHUP](signal.SIGHUP, None)
            return proc

        tui.side_effect = launch
    if phase == "cleanup":
        owner.shutdown.return_value = ["failed to stop"]
    assert (
        codexw.main([]) == {"timeout": 1, "server": 143, "tui": 17, "cleanup": 1}[phase]
    )
    if phase == "tui":
        tui.return_value.send_signal.assert_called_once_with(signal.SIGHUP)
    if phase in {"timeout", "server"}:
        tui.assert_not_called()
    owner.shutdown.assert_called_once_with()
