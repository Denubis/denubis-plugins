"""Behaviour of the supervision RPC operations at the request boundary."""

from __future__ import annotations

from typing import Any

from denubis_supervision.adapters.agy import (
    AgyAdapter,
    AgyApprovalCoordinator,
)
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.adapters.claude import HeldPermissionCoordinator
from denubis_supervision.daemon import EphemeralSecretStore
from denubis_supervision.protocol import ErrorCode, Request
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux


def _tmux() -> FakeTmux:
    return FakeTmux(100, {f"%{pane}": ("@1", 200 + pane) for pane in range(1, 5)})


def _rpc(service: SupervisionService, method: str, **params: Any) -> dict[str, Any]:
    response = service.handle_request(Request(method=method, params=params))
    assert response.ok and response.result is not None, response.error
    return response.result


def _edge(
    service: SupervisionService, *, pane: int = 1, worker: str = "codex"
) -> dict[str, Any]:
    supervisor, supervisee = [
        service.register_presence(
            harness=harness,
            project_realpath="/tmp",
            tmux_server_pid=100,
            tmux_window="@1",
            tmux_pane=f"%{number}",
            pid=200 + number,
        )
        for number, harness in ((pane, "claude"), (pane + 1, worker))
    ]
    instance = service.start_supervisor_instance(
        supervisor["presence_id"], granted_by="human"
    )
    return service.bind_edge(
        instance["instance_id"], supervisee["presence_id"], mandate="execute"
    )


def _dispatch(service: SupervisionService) -> dict[str, Any]:
    return service.create_dispatch(
        _edge(service)["edge_id"],
        mandate="execute",
        subject="Run tests",
        prompt_text="Run pytest",
        deliver=False,
    )


def test_compact_edge_routes_to_the_bound_worker() -> None:
    calls: list[str] = []

    class Adapter:
        def compact(self, presence: dict[str, Any]) -> AdapterResult:
            calls.append(presence["presence_id"])
            return AdapterResult(
                ok=True, status="compacted", payload={"turn_id": "compact-turn"}
            )

    service = SupervisionService(
        InMemoryStore(), tmux=_tmux(), adapters={"codex": Adapter()}
    )
    edge = _edge(service)
    reply = _rpc(service, "compact_edge", edge_id=edge["edge_id"])
    assert calls == [edge["supervisee_presence_id"]]
    assert reply["status"] == "compacted"
    assert reply["payload"] == {"turn_id": "compact-turn"}


def test_retire_held_permission_releases_only_matching_request() -> None:
    coordinator = HeldPermissionCoordinator()
    service = SupervisionService(InMemoryStore(), permission_coordinator=coordinator)
    pending = coordinator.register_pending(
        "req-1", presence_id="worker", edge_id="edge", tool_name="Bash"
    )
    other = coordinator.register_pending(
        "req-2", presence_id="worker", edge_id="edge", tool_name="Read"
    )
    params = {"presence_id": "worker", "request_id": "req-1"}
    assert _rpc(
        service, "retire_held_permission", claude_state="blocked", **params
    ) == {"retired": []}
    assert not pending.resolved.is_set()
    assert _rpc(
        service, "retire_held_permission", claude_state="running", **params
    ) == {"retired": ["req-1"]}
    assert pending.resolved.is_set() and pending.state == "retired"
    assert not other.resolved.is_set() and other.state == "pending"


def test_human_answer_agy_approval_matches_the_escalated_call() -> None:
    coordinator = AgyApprovalCoordinator()
    sent: list[tuple[str, str]] = []

    def send(pane: str, decision: str) -> None:
        sent.append((pane, decision))
        coordinator.clear_call("call")

    adapter = AgyAdapter(
        secret_store=EphemeralSecretStore(),
        approval_coordinator=coordinator,
        guarded_decision_sender=send,
    )
    service = SupervisionService(
        InMemoryStore(), tmux=_tmux(), adapters={"agy": adapter}
    )
    edge = _edge(service, worker="agy")
    presence_id = edge["supervisee_presence_id"]
    call = coordinator.open_call(
        tool_call_id="call",
        presence_id=presence_id,
        edge_id=edge["edge_id"],
        pane_id="%2",
        tool_name="write_file",
        tool_args={},
        effective_decision="ask",
    )
    params = {"tool_call_id": "call", "decision": "accept", "edge_id": edge["edge_id"]}
    refused = service.handle_request(
        Request(method="human_answer_agy_approval", params=params)
    )
    assert not refused.ok and refused.error is not None
    assert refused.error.code == ErrorCode.REFUSED.value
    assert sent == [] and call.state == "open"
    assert coordinator.mark_escalated("call")
    accepted = _rpc(
        service, "human_answer_agy_approval", presence_id=presence_id, **params
    )
    assert accepted["ok"]
    assert sent == [("%2", "accept")]
    assert call.state == "settled"


def test_restart_supervisor_leaves_other_supervisors_active() -> None:
    service = SupervisionService(InMemoryStore(), tmux=_tmux())
    target = _edge(service)
    unrelated = _edge(service, pane=3)
    sup = target["supervisor_presence_id"]
    result = _rpc(service, "restart_supervisor", supervisor_presence_id=sup)
    assert result == {
        "supervisor_presence_id": sup,
        "retired_instances": 1,
        "retired_edges": 1,
    }
    status = _rpc(service, "status")
    assert [edge["edge_id"] for edge in status["active_edges"]] == [
        unrelated["edge_id"]
    ]
    assert [item["instance_id"] for item in status["supervisor_instances"]] == [
        unrelated["instance_id"]
    ]


def test_replay_dispatch_preserves_content_and_lineage() -> None:
    service = SupervisionService(InMemoryStore(), tmux=_tmux())
    original = _dispatch(service)
    replay = _rpc(service, "replay_dispatch", dispatch_id=original["dispatch_id"])
    assert replay["dispatch_id"] != original["dispatch_id"]
    assert replay["predecessor_dispatch_id"] == original["dispatch_id"]
    for key in ("edge_id", "mandate", "subject", "prompt_text", "prompt_sha256"):
        assert replay[key] == original[key]
    service.settle_dispatch(original["dispatch_id"], "uncertain")
    rejected = service.handle_request(
        Request(
            method="replay_dispatch", params={"dispatch_id": original["dispatch_id"]}
        )
    )
    assert not rejected.ok and rejected.error is not None
    assert rejected.error.code == ErrorCode.REFUSED.value


def test_restart_daemon_retires_edges_and_advances_epoch() -> None:
    service = SupervisionService(InMemoryStore(), tmux=_tmux(), daemon_epoch=5)
    _edge(service)
    _edge(service, pane=3)
    assert _rpc(service, "restart_daemon") == {"daemon_epoch": 6}
    status = _rpc(service, "status")
    assert status["daemon_epoch"] == 6
    assert status["supervisor_instances"] == []
    assert status["active_edges"] == []
    assert _rpc(service, "restart_daemon") == {"daemon_epoch": 7}


def test_reconcile_live_panes_retires_only_missing_worker_and_records_crash() -> None:
    tmux = _tmux()
    service = SupervisionService(InMemoryStore(), tmux=tmux)
    missing = _edge(service)
    live = _edge(service, pane=3)
    tmux.kill_pane("%2")
    assert _rpc(service, "reconcile_live_panes") == {
        "retired_edges": [missing["edge_id"]]
    }
    inspected = _rpc(service, "inspect_edge", edge_id=missing["edge_id"])
    assert inspected["edge"]["retire_reason"] == "pane_gone"
    assert [(event["kind"], event["presence_id"]) for event in inspected["events"]] == [
        ("crash", missing["supervisee_presence_id"])
    ]
    assert [edge["edge_id"] for edge in _rpc(service, "status")["active_edges"]] == [
        live["edge_id"]
    ]


def test_settle_dispatch_persists_confirmed_vendor_turn() -> None:
    service = SupervisionService(InMemoryStore(), tmux=_tmux())
    original = _dispatch(service)
    dispatch_id = original["dispatch_id"]
    settled = _rpc(
        service,
        "settle_dispatch",
        dispatch_id=dispatch_id,
        delivery_state="confirmed",
        vendor_turn_id="turn-42",
    )
    assert settled["settled_at"]
    assert (settled["delivery_state"], settled["vendor_turn_id"]) == (
        "confirmed",
        "turn-42",
    )
    rejected = service.handle_request(
        Request(
            method="settle_dispatch",
            params={"dispatch_id": dispatch_id, "delivery_state": "wrong"},
        )
    )
    assert not rejected.ok and rejected.error is not None
    assert rejected.error.code == ErrorCode.INVALID_REQUEST.value
    assert service.store.get_dispatch(dispatch_id) == settled


def test_retire_with_closed_pane_ends_presence() -> None:
    terminal = _tmux()
    service = SupervisionService(InMemoryStore(), tmux=terminal)
    edge = _edge(service)
    terminal.kill_pane("%2")
    result = _rpc(service, "retire_edge", edge_id=edge["edge_id"])
    assert result["ok"]
    row = service.store.get_presence(edge["supervisee_presence_id"])
    assert row is not None and row["ended_at"] is not None


def test_pane_loss_retires_edge_and_pushes_the_crash_pointer() -> None:
    terminal = _tmux()
    pointers: list[str] = []

    class Supervisor:
        def wake(self, _presence: dict[str, Any], *, pointer: str) -> AdapterResult:
            pointers.append(pointer)
            return AdapterResult(ok=True, status="woken")

    service = SupervisionService(
        InMemoryStore(),
        tmux=terminal,
        adapters={"claude": Supervisor()},
        sync_push_wake=True,
    )
    edge = _edge(service)
    edge_id = edge["edge_id"]
    service.store.update_presence(
        edge["supervisor_presence_id"],
        endpoint_kind="claude_inbox",
        endpoint_addr="/tmp/test.sock",
    )
    terminal.kill_pane("%2")
    for _ in range(2):
        response = service.handle_request(
            Request(method="tail_edge", params={"edge_id": edge_id})
        )
        assert not response.ok and response.error is not None
        assert response.error.code == ErrorCode.EDGE_EXPIRED.value
    inspected = _rpc(service, "inspect_edge", edge_id=edge_id)
    assert inspected["edge"]["retire_reason"] == "pane_gone"
    [event] = inspected["events"]
    assert event["kind"] == "crash"
    assert pointers == [
        f"[supervision] event={event['event_id']} edge={edge_id} kind=crash"
    ]
    row = service.store.get_presence(edge["supervisee_presence_id"])
    assert row is not None and row["ended_at"] is not None


def test_daemon_epoch_ends_all_presences_on_dead_server() -> None:
    service = SupervisionService(InMemoryStore(), tmux=_tmux())
    _edge(service)
    still_live = FakeTmux(101, {"%1": ("@1", 301), "%2": ("@1", 302)})
    restarted = SupervisionService(service.store, tmux=still_live)
    restarted.start_daemon_epoch()
    assert service.store.list_active_presences() == []


def test_binding_refuses_a_worker_moved_to_another_live_window() -> None:
    terminal = _tmux()
    service = SupervisionService(InMemoryStore(), tmux=terminal)
    edge = _edge(service)
    params = {
        "instance_id": edge["instance_id"],
        "supervisee_presence_id": edge["supervisee_presence_id"],
        "mandate": "execute",
    }
    passed = service.handle_request(Request(method="bind_edge", params=params))
    assert passed.ok
    terminal.panes["%2"] = ("@2", 202)
    refused = service.handle_request(Request(method="bind_edge", params=params))
    assert not refused.ok


def test_retire_with_closed_pane_expires_other_worker_edges() -> None:
    terminal = _tmux()
    service = SupervisionService(InMemoryStore(), tmux=terminal)
    first = _edge(service)
    second = service.bind_edge(
        first["instance_id"], first["supervisee_presence_id"], mandate="verify"
    )
    terminal.kill_pane("%2")
    retired = _rpc(service, "retire_edge", edge_id=first["edge_id"])
    assert retired["ok"]
    worker = service.store.get_presence(first["supervisee_presence_id"])
    assert worker is not None and worker["ended_at"] is not None
    other = service.store.get_edge(second["edge_id"])
    assert other is not None and other["retire_reason"] == "pane_gone"


def test_retire_rpc_reports_unconfirmed_group_cleanup(tmp_path, monkeypatch) -> None:
    import os

    from denubis_supervision.adapters.codex import CodexAdapter
    from denubis_supervision.process_owner import ProcessOwner

    terminal = _tmux()
    owner = ProcessOwner(tmp_path / "records")
    codex = CodexAdapter(tmux=terminal, process_owner=owner)
    service = SupervisionService(
        InMemoryStore(), tmux=terminal, adapters={"codex": codex}
    )
    edge = _edge(service)
    endpoint = tmp_path / "worker.sock"
    endpoint.touch()
    child = owner.start(["sleep", "30"], kind="codex_app_server", sockets=(endpoint,))
    service.store.update_presence(
        edge["supervisee_presence_id"], endpoint_addr=str(endpoint)
    )

    def deny_signal(_group, _signum):
        raise PermissionError("group signal denied")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(os, "killpg", deny_signal)
            response = _rpc(service, "retire_edge", edge_id=edge["edge_id"])
        assert not response["ok"]
        assert any(
            "group signal denied" in message for message in response["cleanup_errors"]
        )
        assert endpoint.exists() and child.path.is_file()
    finally:
        owner.stop(child)
