"""Pane observations follow the request that waits for them."""

import os
from threading import Event

import pytest
from denubis_supervision import tmux
from denubis_supervision.protocol import ErrorCode, Request
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import fake_tmux_script
from test_supervision_restart import Inbox, bind, register


@pytest.fixture
def slow_pane(monkeypatch, tmp_path):
    fake_tmux_script(
        tmp_path / "tmux",
        """if [ -f "$0.slow" ] && [ "$4" != "%2" ]; then sleep 1; fi
printf '100\\t$1\\t@1\\t%s\\t20%s\\n' "$4" "${4#%}" """,
    )
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    waits = []
    run = tmux._default_runner

    def observe(cmd, *, timeout=None):
        waits.append((cmd[4], timeout))
        return run(cmd, timeout=timeout)

    monkeypatch.setattr(tmux, "_default_runner", observe)
    return waits


@pytest.mark.parametrize(
    "method",
    [
        "register_presence",
        "record_event",
        "report_agy_pre_tool_use",
        "report_agy_post_tool_use",
    ],
)
def test_hook_times_out_but_next_command_can_confirm_pane(slow_pane, method, tmp_path):
    svc = SupervisionService(InMemoryStore(), tmux=tmux.TmuxController())
    owner = register(svc, tmp_path, 1, "claude")
    slow_pane.clear()
    (tmp_path / "tmux.slow").touch()
    reply = svc.handle_request(Request(method=method, params={"tmux_pane": "%1"}))
    assert reply.error and reply.error.code == ErrorCode.SERVICE_UNAVAILABLE
    assert slow_pane == [("%1", 0.4)]
    reply = svc.handle_request(
        Request(method="list_workers", caller_presence_id=owner, params={})
    )
    assert reply.ok
    assert slow_pane[-1] == ("%1", 2.0)


def test_hook_wake_can_wait_for_slow_supervisor(slow_pane, tmp_path):
    received = Event()

    class Receiver(Inbox):
        def wake(self, presence, *, pointer):
            result = super().wake(presence, pointer=pointer)
            received.set()
            return result

    inbox = Receiver()
    svc = SupervisionService(
        InMemoryStore(), tmux=tmux.TmuxController(), adapters={"claude": inbox}
    )
    try:
        owner = register(
            svc,
            tmp_path,
            3,
            "claude",
            endpoint_kind="claude_inbox",
            endpoint_addr="inbox",
        )
        worker = register(svc, tmp_path, 2, "claude")
        bind(svc, owner, worker)
        slow_pane.clear()
        (tmp_path / "tmux.slow").touch()
        reply = svc.handle_request(
            Request(
                method="record_event",
                params={
                    "kind": "stop",
                    "producer_key": "hook",
                    "presence_id": worker,
                },
            )
        )
        assert reply.ok
        assert received.wait(3)
        assert inbox.calls[0][0] == owner
        assert ("%2", 0.4) in slow_pane
        assert ("%3", 2.0) in slow_pane
    finally:
        svc.events.delivery.close()
