"""What supervision does when it finds that a pane was moved to another window.

The session is registered in its new window. Its links end, because supervision holds
within one window (ADR 0039), and nothing that the session runs is stopped.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.process_owner import ProcessOwner
from denubis_supervision.review_pass import BoundReviewer
from denubis_supervision.service import SupervisionService
from supervision_fake_tmux import FakeTmux
from test_supervision_restart import Inbox, bind
from test_supervision_store_contract import store

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from denubis_supervision.process_owner import OwnedProcess
    from denubis_supervision.service import SupervisionStore

__all__ = ["store"]


@pytest.fixture
def tmux() -> FakeTmux:
    return FakeTmux(100, {f"%{pane}": ("@1", 200 + pane) for pane in (1, 2, 3)})


@pytest.fixture
def inbox() -> Inbox:
    """A supervisor that is told by push."""
    return Inbox()


@pytest.fixture
def service(
    store: SupervisionStore, tmux: FakeTmux, inbox: Inbox, tmp_path: Path
) -> SupervisionService:
    owner = ProcessOwner(tmp_path / "processes")
    codex = CodexAdapter(tmux=tmux, process_owner=owner, runtime_dir=tmp_path)
    return SupervisionService(
        store,
        tmux=tmux,
        adapters={"claude": inbox, "codex": codex},
        process_owner=owner,
        sync_push_wake=True,
        review_staging_root=tmp_path,
        bound_reviewer_spawner=lambda *_args, **_options: BoundReviewer(
            "%3", tmp_path / "denubis-review-output-fixture"
        ),
    )


type Register = Callable[..., dict[str, Any]]


@pytest.fixture
def register(service: SupervisionService, tmp_path: Path) -> Register:
    def register(pane: str, harness: str, **options: Any) -> dict[str, Any]:
        return service.register_presence(
            harness=harness, project_realpath=str(tmp_path), tmux_pane=pane, **options
        )

    return register


@pytest.fixture
def supervisor(register: Register) -> dict[str, Any]:
    return register(
        "%1", "claude", endpoint_kind="claude_inbox", endpoint_addr="/inbox.sock"
    )


@pytest.fixture
def server(service: SupervisionService, tmp_path: Path) -> Iterator[OwnedProcess]:
    """The server of a Codex worker, which the service started and may stop."""
    process = service.process_owner.start(
        ["sleep", "600"], kind="codex_app_server", sockets=(tmp_path / "codex.sock",)
    )
    yield process
    if not process.exited():
        service.process_owner.stop(process)


@pytest.fixture
def worker(register: Register, server: OwnedProcess, tmp_path: Path) -> dict[str, Any]:
    return register(
        "%2",
        "codex",
        endpoint_kind="codex_rpc",
        endpoint_addr=str(tmp_path / "codex.sock"),
        vendor_session_id="one",
    )


def retire_reason(service: SupervisionService, edge_id: str) -> str | None:
    edge = service.store.get_edge(edge_id)
    assert edge is not None
    return edge["retire_reason"]


def registered(service: SupervisionService, pane: str) -> dict[str, Any] | None:
    return service.store.find_active_presence(tmux_pane=pane, tmux_server_pid=100)


@pytest.mark.parametrize("moved", ["%1", "%2"], ids=["supervisor", "worker"])
def test_a_move_ends_the_link_and_stops_nothing(
    service: SupervisionService,
    supervisor: dict[str, Any],
    worker: dict[str, Any],
    server: OwnedProcess,
    *,
    tmux: FakeTmux,
    inbox: Inbox,
    moved: str,
) -> None:
    edge = bind(service, supervisor["presence_id"], worker["presence_id"])
    before = {"%1": supervisor, "%2": worker}[moved]
    tmux.panes[moved] = ("@7", before["pid"])

    assert service.reconcile_live_panes() == {"retired_edges": [edge]}

    now = registered(service, moved)
    assert now is not None and now["presence_id"] != before["presence_id"]
    follows = ("address", "harness", "vendor_session_id", "project_realpath")
    route = ("endpoint_kind", "endpoint_addr", "capabilities", "pid", "tmux_pane")
    assert {key: now[key] for key in follows + route} == {
        key: before[key] for key in follows + route
    }
    assert now["tmux_window"] == "@7"
    assert now["seen_at"] != before["seen_at"]
    assert not service.store.list_active_edges()
    assert not server.exited()
    running = registered(service, "%2")
    assert running is not None
    assert server.record.presence_id == running["presence_id"]
    told = [pointer for owner, pointer in inbox.calls]
    if moved == "%2":
        assert [f"edge={edge} kind=link_ended" in pointer for pointer in told] == [True]
        assert inbox.calls[0][0] == supervisor["presence_id"]
    else:
        assert told == []
        assert not service.store.list_active_supervisor_instances()
    # It is noticed once.
    assert service.reconcile_live_panes() == {"retired_edges": []}
    assert registered(service, moved) == now
    assert len(inbox.calls) == len(told)


@pytest.mark.parametrize("named_by", ["its conversation", "its pane"])
def test_a_moved_session_is_still_found_by_what_its_hooks_name(
    service: SupervisionService, worker: dict[str, Any], tmux: FakeTmux, named_by: str
) -> None:
    tmux.panes["%2"] = ("@7", worker["pid"])
    names: dict[str, Any] = {"tmux_pane": "%2"}
    if named_by == "its conversation":
        names = {"vendor_session_id": "one"}
    stopped = service.record_event(producer_key="k", kind="stop", **names)
    now = registered(service, "%2")
    assert now is not None and now["tmux_window"] == "@7"
    assert stopped["presence_id"] == now["presence_id"]


def test_two_looks_at_one_move_register_the_session_once(
    service: SupervisionService,
    worker: dict[str, Any],
    tmux: FakeTmux,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    look = tmux.query_pane

    def look_while_another_look_registers_it(pane: str) -> Any:
        monkeypatch.setattr(tmux, "query_pane", look)
        service.reconcile_live_panes()
        return look(pane)

    tmux.panes["%2"] = ("@7", worker["pid"])
    monkeypatch.setattr(tmux, "query_pane", look_while_another_look_registers_it)
    found = service.callers.resolve_presence_id(None, "one")
    [active] = service.store.list_active_presences()
    assert found == active["presence_id"]


def test_the_doctor_names_a_moved_pane_and_repairs_its_registration(
    service: SupervisionService,
    supervisor: dict[str, Any],
    worker: dict[str, Any],
    tmux: FakeTmux,
) -> None:
    edge = bind(service, supervisor["presence_id"], worker["presence_id"])
    tmux.panes["%2"] = ("@7", worker["pid"])

    def rows(report: dict[str, Any]) -> dict[str, tuple[str, str]]:
        return {
            row["tmux_pane"]: (row["status"], row["tmux_window"])
            for row in report["servers"]["100"]
        }

    looked = service.doctor()
    assert rows(looked) == {"%1": ("live", "@1"), "%2": ("moved", "@1")}
    assert not looked["ok"]
    assert (looked["ended_presences"], looked["retired_edges"]) == ([], [])
    repaired = service.doctor(repair=True)
    assert rows(repaired) == {"%1": ("live", "@1"), "%2": ("live", "@7")}
    assert repaired["ended_presences"] == [worker["presence_id"]]
    assert repaired["retired_edges"] == [edge]
    assert repaired["cleanup_errors"] == []


def test_retiring_a_worker_that_was_moved_leaves_its_session_alone(
    service: SupervisionService,
    supervisor: dict[str, Any],
    worker: dict[str, Any],
    server: OwnedProcess,
    *,
    tmux: FakeTmux,
    inbox: Inbox,
) -> None:
    """Its supervisor reaches one window only, and knows that this link has ended."""
    owner = supervisor["presence_id"]
    asked = bind(service, owner, worker["presence_id"])
    [instance] = service.store.list_active_supervisor_instances()
    other = service.bind_edge(
        instance["instance_id"], worker["presence_id"], mandate="verify"
    )["edge_id"]
    tmux.panes["%2"] = ("@7", worker["pid"])
    result = service.retire_edge(asked)
    assert result["retired"]
    assert result["cleanup_errors"] == ["pane %2 is still open"]
    assert "%2" in tmux.panes and not server.exited()
    now = registered(service, "%2")
    assert now is not None and now["tmux_window"] == "@7"
    assert retire_reason(service, asked) == "human_retired"
    assert retire_reason(service, other) == "pane_gone"
    [(told, pointer)] = inbox.calls
    assert told == owner and f"edge={other} kind=link_ended" in pointer


def test_a_read_only_review_ends_when_its_pane_is_moved(
    service: SupervisionService,
    supervisor: dict[str, Any],
    tmux: FakeTmux,
    inbox: Inbox,
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The service started its program for this one link, so nobody goes on with it."""
    (tmp_path / "denubis-review-output-fixture").mkdir()
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.setattr(
        service.review_runs,
        "_launch_bound_review",
        lambda start, _reviewer, *, timeout: start["payload_json"]["review"],
    )
    review = service.review_runs.review_pass(
        {"target_harness": "codex", "prompt": "check", "cwd": str(source)},
        caller_presence_id=supervisor["presence_id"],
    )
    tmux.panes["%3"] = ("@7", 203)
    assert service.reconcile_live_panes() == {"retired_edges": [review["edge_id"]]}
    ended = service.get_review_result(dispatch_id=review["dispatch_id"])
    assert (ended["failure"], ended["review_output"]) == (
        "crash",
        {"error": "pane_gone"},
    )
    assert "cleanup_errors" not in ended
    assert "%3" not in tmux.panes
    [active] = service.store.list_active_presences()
    assert active["presence_id"] == supervisor["presence_id"]
    [(told, _pointer)] = inbox.calls
    assert told == supervisor["presence_id"]
