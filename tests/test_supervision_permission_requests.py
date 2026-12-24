"""Permission evidence, decisions and changes during a request."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from denubis_supervision.adapters.base import AdapterResult, Capability
from denubis_supervision.adapters.claude import HeldPermissionCoordinator
from denubis_supervision.event_keys import Key
from denubis_supervision.pending_requests import _match_hook_evidence
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.service import InMemoryStore, SupervisionService
from test_supervision_service import _pair_tmux, _setup_pair


def test_hook_without_structured_input_cannot_supply_a_patch():
    request = {"request_id": 1, "change_source": "unavailable"}
    hook = {"session_id": "thread", "tool_name": "apply_patch", "tool_input": "patch"}
    events = [
        {"producer_key": Key.CODEX.build("hook"), "payload_json": hook},
        {"producer_key": Key.OFFER.build(1), "payload_json": {"request_id": 1}},
    ]
    _match_hook_evidence([request], events, "thread")
    assert request == {"request_id": 1, "change_source": "unavailable"}


def test_missing_worker_cannot_be_reported_as_idle():
    service = SupervisionService(InMemoryStore())
    assert service.pending.waiting_on_edge({}, None, None) == (
        [],
        "worker presence unavailable",
    )


def test_reminder_without_original_keeps_its_request_id():
    service = SupervisionService(InMemoryStore())
    event = {
        "kind": "error",
        "producer_key": Key.HOLD_ENDED.build("missing"),
        "presence_id": "absent",
        "payload_json": {"request_id": "held"},
    }
    details = service.pending.permission_details(event, "edge")
    assert details["request_id"] == "held"
    assert details["can_answer"] is False


@pytest.fixture
def pair():
    service = SupervisionService(InMemoryStore(), tmux=_pair_tmux())
    _, worker, _, edge = _setup_pair(service, worker_harness="claude")
    return service, worker["presence_id"], edge["edge_id"]


@pytest.mark.parametrize(
    ("harness", "reason"),
    [
        ("codex", "approval harness does not match presence"),
        ("claude", "Claude holds unavailable"),
    ],
)
def test_wrong_harness_or_missing_holds(pair, harness, reason):
    service, pid, _ = pair
    with pytest.raises(ProtocolError) as exc:
        service.human_answer_approval(
            harness=harness, presence_id=pid, request_id="rid", decision="accept"
        )
    assert exc.value.code is ErrorCode.REFUSED
    assert str(exc.value) == reason
    assert service.list_human_approvals()["pending"] == []


def test_unbound_codex_cannot_answer():
    service = SupervisionService(InMemoryStore(), tmux=_pair_tmux())
    _, worker, _, edge = _setup_pair(service)
    service.store.retire_edge(edge["edge_id"], datetime.now(UTC).isoformat(), "done")
    with pytest.raises(ProtocolError, match="expected a bound Codex worker") as exc:
        service.human_answer_approval(
            harness="codex",
            presence_id=worker["presence_id"],
            request_id="1",
            decision="accept",
        )
    assert exc.value.code is ErrorCode.REFUSED


def test_claude_binding_and_racing_withdrawal(monkeypatch):
    holds = HeldPermissionCoordinator()
    service = SupervisionService(
        InMemoryStore(), tmux=_pair_tmux(), permission_coordinator=holds
    )
    _, worker, _, edge = _setup_pair(service, worker_harness="claude")
    pid, eid = worker["presence_id"], edge["edge_id"]
    holds.register_pending("old", presence_id=pid, edge_id="old", tool_name="Read")
    with pytest.raises(ProtocolError, match="Claude binding changed") as exc:
        service.human_answer_approval(
            harness="claude", presence_id=pid, request_id="old", decision="accept"
        )
    assert exc.value.code is ErrorCode.REFUSED
    entry = holds.register_pending(
        "current", presence_id=pid, edge_id=eid, tool_name="Read"
    )
    resolve = holds.resolve

    def withdraw(request_id, **kwargs):
        holds.withdraw(request_id)
        return resolve(request_id, **kwargs)

    monkeypatch.setattr(holds, "resolve", withdraw)
    assert service.human_answer_approval(
        harness="claude", presence_id=pid, request_id="current", decision="accept"
    ) == {"settled": False, "status": "already_settled", "message": "Claude hold ended"}
    assert entry.decision is None


def test_approval_refusals_precede_audit_and_caller_message_wins(pair):
    service, _, eid = pair
    grant = service.grant_approval_mandate(
        eid,
        task_statement="read",
        cwd_root="/repo",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        granted_by="human",
    )

    def approve(**details):
        return service.record_approval_decision(
            grant["mandate_id"],
            eid,
            decision="accept",
            one_line_reason="covered",
            **details,
        )

    with pytest.raises(
        ProtocolError, match="permission event does not match edge"
    ) as exc:
        approve(event_id="missing")
    assert exc.value.code is ErrorCode.REFUSED
    details = {
        "request_id": "rid",
        "tool_name": "Read",
        "request_summary": "read",
        "post_approval_message": "caller",
    }
    adapter = service.adapters["claude"] = SimpleNamespace()
    with pytest.raises(
        ProtocolError, match="approve unsupported for harness: claude"
    ) as exc:
        approve(**details)
    assert exc.value.code is ErrorCode.UNSUPPORTED_CAPABILITY
    assert not service.store.audits
    adapter.capabilities = {Capability.APPROVE}
    adapter.approve = lambda *args, **kwargs: AdapterResult(
        ok=True, status="ok", payload={"post_approval_message": "adapter"}
    )
    result = approve(**details)
    assert service.store.audits[result["audit_id"]]["post_approval_message"] == "caller"


def test_missing_request_owners_and_stale_agy_event():
    service = SupervisionService(InMemoryStore())
    assert service.approvals._codex_decision_edge("absent", 1) is None
    assert (
        service.approvals._approval_request_edge(
            {"supervisee_harness": "agy"}, "rid", None
        )
        is None
    )
    service.adapters["agy"] = SimpleNamespace(approval_coordinator={})
    with pytest.raises(ProtocolError, match="request no longer waiting") as exc:
        service.approvals._agy_approval_call("rid", "event")
    assert exc.value.code is ErrorCode.REFUSED


def test_missing_offer_ignores_hook_when_checking_prior_decision():
    store = InMemoryStore()
    service = SupervisionService(store)
    event = {
        "edge_id": "edge",
        "kind": "permission_request",
        "payload_json": {"request_id": 7},
        "received_at": "2026-01-01",
        "producer_key": Key.OFFER.build(7),
        "event_id": "old",
    }
    store.events["hook"] = dict(
        event, event_id="hook", producer_key=Key.CODEX.build("hook")
    )
    from denubis_supervision.approvals import normalize_audit_request_ids

    rid, vendor = normalize_audit_request_ids("edge", "7", "7")
    store.create_approval_audit(
        {
            "audit_id": "audit",
            "edge_id": "edge",
            "request_id": rid,
            "vendor_request_id": vendor,
            "created_at": "2026-01-02",
            "decision": "decline",
        }
    )
    assert service.approvals.event_decision(event) == "decline"
