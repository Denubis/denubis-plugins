"""Worker registration, replacement and cleanup at the adapter boundary."""

from types import SimpleNamespace

import pytest
from denubis_supervision.protocol import ProtocolError, Request
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.tmux import TmuxError
from test_supervision_operations import _edge, _tmux


@pytest.mark.parametrize("mode", ["failed", "no_pane", "missing", "opaque"])
def test_spawn_options_and_failed_registration(mode, monkeypatch):
    options = {}

    class Adapter:
        def spawn(self, window, *, socket_path, **kwargs):
            options.update(kwargs, socket_path=socket_path)
            return {
                "ok": mode != "failed",
                "pane_id": "%9" if mode == "missing" else None,
            }

        def retire(self, presence):
            raise RuntimeError("cannot stop")

    adapter = Adapter()
    if mode == "opaque":
        adapter.spawn = lambda *args, **kwargs: {"ok": True}
        monkeypatch.setattr(adapter.spawn, "__signature__", "unknown", raising=False)
    svc = SupervisionService(InMemoryStore(), adapters={"agy": adapter}, tmux=_tmux())
    response = svc.handle_request(
        Request(
            method="spawn_worker",
            params={"harness": "agy", "cwd": "/tmp", "allow_agy_auto": True},
        )
    )
    if mode == "opaque":
        assert response.ok and response.result == {"ok": True, "cwd": "/tmp"}
        return
    assert options["allow_agy_auto"] and options["socket_path"].suffix == ".sock"
    if mode == "missing":
        assert response.error and response.error.details["cleanup_errors"] == [
            "cannot stop"
        ]
    else:
        assert response.result and response.result["ok"] == (mode != "failed")
        assert ("cwd" in response.result) == (mode != "failed")
        assert "instance_id" not in response.result


@pytest.mark.parametrize(
    "mode", ["missing", "refused", "throws", "kill", "observe", "gone"]
)
def test_worker_retirement_failures(mode, monkeypatch):
    panes = _tmux()
    svc = SupervisionService(InMemoryStore(), tmux=panes)
    edge = _edge(svc)

    def fail(*args):
        raise TmuxError("unavailable")

    def retire(presence):
        if mode == "throws":
            raise RuntimeError("cannot retire")
        if mode == "observe":
            monkeypatch.setattr(panes, "query_pane", fail)
            return None
        return SimpleNamespace(ok=False, message="refused")

    if mode == "missing":
        with pytest.raises(ProtocolError, match="not found"):
            svc.retire_edge("absent")
        return
    if mode == "kill":
        monkeypatch.setattr(panes, "kill_pane", fail)
    elif mode != "gone":
        monkeypatch.setattr(retire, "__signature__", "unknown", raising=False)
        svc.adapters["codex"] = SimpleNamespace(retire=retire)
    result = svc.retire_edge(edge["edge_id"])
    assert result["retired"]
    if mode == "gone":
        assert result["ok"] and panes.pane_exited("%2")
    else:
        assert not result["ok"]
        [error] = result["cleanup_errors"]
        assert {
            "kill": "kill_pane",
            "observe": "unavailable",
            "refused": "refused",
            "throws": "cannot retire",
        }[mode] in error


@pytest.mark.parametrize("mode", ["changed", "no_id", "refused", "agy"])
def test_new_session_identity(mode):
    """A pane that left its window during `new` is no longer the worker's."""
    panes = _tmux()

    def new(*args, **kwargs):
        panes.panes["%2"] = ("@2", 203)
        return {
            "ok": mode != "refused",
            "payload": {} if mode == "no_id" else {"thread_id": "next"},
        }

    harness = "agy" if mode == "agy" else "codex"
    svc = SupervisionService(
        InMemoryStore(), tmux=panes, adapters={harness: SimpleNamespace(new=new)}
    )
    edge = _edge(svc, worker=harness)
    params = {"edge_id": edge["edge_id"]}
    with pytest.raises(ProtocolError, match="compact not supported"):
        svc.workers.handle_compact_edge(params)
    if mode == "refused":
        svc.workers.handle_new_session(params | {"cwd": "/tmp"})
    else:
        with pytest.raises(ProtocolError, match="worker pane changed"):
            svc.workers.handle_new_session(params | {"cwd": "/tmp"})
    row = svc.store.get_presence(edge["supervisee_presence_id"])
    assert row is not None
    assert row["vendor_session_id"] is None
