"""Degraded observations must not hide recorded worker or review state."""

import threading
import time
from types import SimpleNamespace

import pytest
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.store import Sibling
from test_supervision_operations import _edge, _tmux


@pytest.mark.parametrize("shell", ["", "/missing/supervision-test-shell"])
def test_environment_failures(monkeypatch, shell):
    monkeypatch.setenv("SHELL", shell)

    class Store(InMemoryStore):
        def effective_role(self):
            raise RuntimeError("no role")

    result = SupervisionService(Store()).check_environment()
    assert not result["login_shell_ok"]
    assert any(f.startswith("login shell:") for f in result["failures"])
    assert "SELECT current_user: no role" in result["failures"]


@pytest.fixture
def linked():
    svc = SupervisionService(
        InMemoryStore(), tmux=_tmux(), adapters={"codex": SimpleNamespace()}
    )
    edge = _edge(svc)
    svc.store.update_presence(
        edge["supervisee_presence_id"],
        endpoint_kind="codex_rpc",
        endpoint_addr="/tmp/test.sock",
    )
    return svc, edge


@pytest.mark.parametrize("state", ["missing", "offline", "refused"])
def test_live_lookup(linked, monkeypatch, state):
    svc, edge = linked

    def observe(_):
        if state == "missing":
            return None
        raise ProtocolError(
            ErrorCode.SERVICE_UNAVAILABLE if state == "offline" else ErrorCode.REFUSED,
            "failed",
        )

    monkeypatch.setattr(svc.sessions, "live_presence", observe)
    if state == "refused":
        with pytest.raises(ProtocolError, match="failed"):
            svc.listing._query_live_supervisee(edge)
    else:
        assert svc.listing._query_live_supervisee(edge) == {}


def test_inspect_and_tail_failures(linked):
    svc, edge = linked
    adapter = svc.adapters["codex"]
    adapter.check_presence = lambda _: AdapterResult(
        ok=False,
        status="failed",
        message="starting",
        payload={"startup_blocker": "login"},
    )
    adapter.tail = lambda *a, **kw: AdapterResult(
        ok=False, status="failed", message="no output"
    )
    params = {"edge_id": edge["edge_id"], "readable": True}
    reply = svc.listing.inspect_edge(params)
    assert reply["live_status"] == {"startup_blocker": "login"}
    assert reply["live_error"] == "starting"
    assert svc.listing.tail_edge(params)["live_error"] == "no output"
    svc.retire_edge(edge["edge_id"], kill_pane=False)
    assert "live_status" not in svc.listing.inspect_edge(params)


def test_review_without_link():
    svc = SupervisionService(
        InMemoryStore(),
        adapters={"agy": object()},
        review_pass_runner=lambda **kwargs: {"ok": True, "edge_id": "test"},
    )
    result = svc.review_runs.review_pass(
        {"target_harness": "agy", "supervisor_harness": "claude"}
    )
    assert svc.listing.inspect_edge({"edge_id": "test"}) == {
        "edge": None,
        "events": [],
        "review_result": result,
    }


def test_no_worker_identity(linked):
    svc, edge = linked
    with pytest.raises(ProtocolError, match="registered supervisor"):
        svc.list_workers(None)
    assert svc.list_workers("unknown")["unlinked_panes"] == []
    svc._tmux.kill_pane("%2")
    assert svc.listing._worker_row(edge)["error"] == "worker pane missing or replaced"
    svc.store.end_review_presence(
        edge["supervisee_presence_id"], "2026-01-01T00:00:00Z"
    )
    assert svc.listing._worker_row(edge)["error"] == "worker presence unavailable"


def test_reused_pane_is_not_unlinked(linked):
    svc, edge = linked
    svc.retire_edge(edge["edge_id"])
    svc._tmux.panes["%2"] = ("@1", 302)
    svc.register_presence(
        harness="agy", project_realpath="/tmp", tmux_pane="%2", pid=302
    )
    assert svc.list_workers(edge["supervisor_presence_id"])["unlinked_panes"] == []


@pytest.mark.parametrize("mode", ["expired", "start", "query"])
def test_probe_failures_release_slots(linked, mode, monkeypatch):
    svc, edge = linked
    sibling = Sibling(edge["edge_id"], {"harness": "codex"}, False)

    def fail(*args):
        raise RuntimeError("probe failed")

    if mode == "start":
        monkeypatch.setattr(threading.Thread, "start", fail)
    monkeypatch.setattr(svc.listing, "_sibling_waiting", fail)
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(svc.listing, "_sibling_slots", slots)

    assert (
        svc.listing._probe_unknown_siblings(
            [sibling], time.monotonic() + (-1 if mode == "expired" else 1)
        )
        == 0
    )
    assert slots.acquire(timeout=1)
    slots.release()
