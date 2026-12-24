"""Exercise the grant rule through each caller."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision.adapters.agy import AgyAdapter
from denubis_supervision.adapters.claude import ClaudeAdapter, HeldPermissionCoordinator
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.daemon import EphemeralSecretStore
from denubis_supervision.protocol import ErrorCode, Request
from denubis_supervision.service import InMemoryStore, SupervisionService
from supervision_fake_tmux import FakeTmux

if TYPE_CHECKING:
    from pathlib import Path

ACCEPTED = "accepted"
REFUSED = ErrorCode.MANDATE_VIOLATION.value
INVALID = ErrorCode.INVALID_REQUEST.value
COVERED = "supervisor_wake"
ESCALATE = "escalate_human"


def _edge(service: SupervisionService, path: Path, *, same_family: bool) -> dict:
    supervisor, worker = [
        service.register_presence(
            harness=harness,
            project_realpath=str(path),
            tmux_server_pid=100,
            tmux_window="@1",
            tmux_pane=f"%{pane}",
            pid=200 + pane,
        )
        for pane, harness in ((1, "agy" if same_family else "claude"), (2, "agy"))
    ]
    instance = service.start_supervisor_instance(
        supervisor["presence_id"], granted_by="human"
    )
    return service.bind_edge(
        instance["instance_id"], worker["presence_id"], mandate="execute"
    )


def _record(edge: dict, case: str, root: Path) -> tuple[dict[str, Any], str | None]:
    now = datetime.now(UTC)
    future = now + timedelta(hours=1)
    mandate = {
        "mandate_id": "stored-mandate",
        "edge_id": edge["edge_id"],
        "supervisor_harness": edge["supervisor_harness"],
        "supervisee_harness": edge["supervisee_harness"],
        "task_statement": "Edit files in the review scope",
        "cwd_root": str(root),
        "expires_at": future.isoformat(),
        "revoked_at": None,
        "granted_by": "human",
    }
    target = str(root / "target.py")
    match case:
        case "datetime":
            mandate["expires_at"] = future
        case "expired":
            mandate["expires_at"] = (now - timedelta(hours=1)).isoformat()
        case "missing_expiry":
            mandate["expires_at"] = None
        case "outside_scope":
            target = "/elsewhere/target.py"
        case "blank_task":
            mandate["task_statement"] = " "
        case "blank_root_no_target":
            mandate["cwd_root"] = " "
            target = None
        case "revoked":
            mandate["revoked_at"] = now.isoformat()
    return mandate, target


def _grant(service: SupervisionService, mandate: dict[str, Any]) -> str:
    response = service.handle_request(
        Request(
            method="grant_approval_mandate",
            params={
                key: mandate[key]
                for key in (
                    "edge_id",
                    "task_statement",
                    "cwd_root",
                    "expires_at",
                    "granted_by",
                )
            },
        )
    )
    if response.ok:
        assert response.result is not None
        assert response.result["edge_id"] == mandate["edge_id"]
        assert response.result["revoked_at"] is None
        return ACCEPTED
    assert response.error is not None
    if mandate["expires_at"] is None:
        assert response.error.message == "expires_at is required"
    return response.error.code


def _audit(service: SupervisionService, mandate: dict[str, Any]) -> str:
    response = service.handle_request(
        Request(
            method="record_approval",
            params={
                "mandate_id": mandate["mandate_id"],
                "edge_id": mandate["edge_id"],
                "request_id": "request",
                "tool_name": "write_file",
                "request_summary": "Edit the file",
                "decision": "escalate",
                "one_line_reason": "Review requested",
            },
        )
    )
    if response.ok:
        assert response.result is not None and response.result["decision"] == "escalate"
        return ACCEPTED
    assert response.error is not None
    if mandate["expires_at"] is None:
        assert response.error.message == "expires_at is required"
    return response.error.code


def _coverage(service: SupervisionService, edge: dict, target: str | None) -> str:
    response = service.handle_request(
        Request(
            method="report_agy_pre_tool_use",
            params={
                "tool_call_id": "route",
                "tool_name": "write_file",
                "effective_decision": "ask",
                "presence_id": edge["supervisee_presence_id"],
                "tool_args": {"path": target} if target else {},
                "approver_output": {"decision": "force_ask"},
                "wait_for_dialog": False,
            },
        )
    )
    assert response.ok and response.result is not None, response.error
    assert response.result["bound"]
    return str(response.result["action"])


def _claude(mandate: dict, target: str | None) -> str:
    coordinator = HeldPermissionCoordinator()
    pending = coordinator.register_pending(
        "request",
        presence_id="worker",
        edge_id=mandate["edge_id"],
        tool_name="Write",
        target_path=target,
    )
    result = ClaudeAdapter(permission_coordinator=coordinator).approve(
        {"presence_id": "worker"},
        request_id="request",
        decision="accept",
        approval_mandate=mandate,
    )
    if result.ok:
        assert pending.decision == "allow"
        return ACCEPTED
    assert pending.state == "pending"
    return str(result.error_code)


def _agy(mandate: dict, target: str | None) -> str:
    sends = []

    def send(pane: str, decision: str) -> None:
        sends.append((pane, decision))
        call.cleared.set()

    adapter = AgyAdapter(
        secret_store=EphemeralSecretStore(), guarded_decision_sender=send
    )
    call = adapter.approval_coordinator.open_call(
        tool_call_id="request",
        presence_id="worker",
        edge_id=mandate["edge_id"],
        pane_id="%2",
        tool_name="write_file",
        tool_args={},
        target_path=target,
        effective_decision="ask",
    )
    result = adapter.approve(
        {"presence_id": "worker"},
        request_id="request",
        decision="accept",
        approval_mandate=mandate,
    )
    if result.ok:
        assert sends == [("%2", "accept")] and call.state == "settled"
        return ACCEPTED
    assert sends == [] and call.state == "open"
    return str(result.error_code)


def _codex(mandate: dict) -> str:
    result = CodexAdapter().approve(
        {"presence_id": "worker", "vendor_session_id": "thread"},
        request_id="request",
        decision="accept",
        approval_mandate=mandate,
    )
    # The missing socket distinguishes passing the validator from acting on an approval.
    if result.error_code == ErrorCode.SERVICE_UNAVAILABLE.value:
        assert result.message is not None and "endpoint" in result.message.lower()
        return ACCEPTED
    return str(result.error_code)


@pytest.mark.parametrize(
    ("case", "coverage", "grant", "audit", "claude_agy", "codex"),
    [
        ("valid_iso", COVERED, ACCEPTED, ACCEPTED, ACCEPTED, ACCEPTED),
        ("datetime", COVERED, ACCEPTED, ACCEPTED, ACCEPTED, ACCEPTED),
        ("expired", ESCALATE, REFUSED, REFUSED, REFUSED, REFUSED),
        ("missing_expiry", ESCALATE, REFUSED, INVALID, REFUSED, REFUSED),
        ("outside_scope", ESCALATE, ACCEPTED, ACCEPTED, REFUSED, ACCEPTED),
        ("blank_task", ESCALATE, REFUSED, REFUSED, REFUSED, REFUSED),
        ("blank_root_no_target", ESCALATE, REFUSED, REFUSED, REFUSED, REFUSED),
        ("revoked", ESCALATE, ACCEPTED, REFUSED, REFUSED, REFUSED),
        ("same_family", ESCALATE, REFUSED, REFUSED, REFUSED, REFUSED),
    ],
    ids=lambda value: value,
)
@pytest.mark.parametrize(
    "caller", ["listing", "coverage", "audit", "grant", "claude", "agy", "codex"]
)
def test_mandate_verdicts(
    caller: str,
    tmp_path: Path,
    case: str,
    *,
    coverage: str,
    grant: str,
    audit: str,
    claude_agy: str,
    codex: str,
) -> None:
    store = InMemoryStore()
    service = SupervisionService(
        store,
        tmux=FakeTmux(100, {"%1": ("@1", 201), "%2": ("@1", 202)}),
        adapters={"agy": AgyAdapter(secret_store=EphemeralSecretStore())},
    )
    edge = _edge(service, tmp_path, same_family=case == "same_family")
    mandate, target = _record(edge, case, tmp_path / "scope")
    # The stored case is independent of the grant request.
    store.create_approval_mandate(mandate)
    match caller:
        case "listing":
            expected = {
                "valid_iso": "live",
                "datetime": "live",
                "outside_scope": "live",
                "revoked": "revoked",
            }.get(case, "expired")
            listing = service.handle_request(
                Request(
                    method="list_workers",
                    caller_presence_id=edge["supervisor_presence_id"],
                )
            )
            assert listing.ok and listing.result, listing
            [worker] = listing.result["workers"]
            assert worker["approval_mandate"]["state"] == expected
            inspected = service.handle_request(
                Request(
                    method="inspect_edge",
                    params={"edge_id": edge["edge_id"], "readable": True},
                )
            )
            assert inspected.ok and inspected.result, inspected
            [shown] = inspected.result["grants"]
            assert shown["state"] == expected
        case "coverage":
            assert _coverage(service, edge, target) == coverage
        case "audit":
            assert _audit(service, mandate) == audit
        case "grant":
            assert _grant(service, mandate) == grant
        case "claude":
            assert _claude(mandate, target) == claude_agy
        case "agy":
            assert _agy(mandate, target) == claude_agy
        case "codex":
            assert _codex(mandate) == codex


def test_wrong_edge_does_not_resolve_a_held_request():
    coordinator = HeldPermissionCoordinator()
    pending = coordinator.register_pending(
        "request", presence_id="worker", edge_id="original", tool_name="Write"
    )
    result = ClaudeAdapter(permission_coordinator=coordinator).approve(
        {"presence_id": "worker"},
        request_id="request",
        decision="accept",
        approval_mandate={"edge_id": "other"},
    )
    assert result.error_code == REFUSED
    assert result.message == "approval request belongs to another edge"
    assert pending.state == "pending"


def test_codex_reports_expired_datetime(tmp_path: Path):
    mandate, _ = _record(
        {"edge_id": "edge", "supervisor_harness": "agy", "supervisee_harness": "codex"},
        "expired",
        tmp_path,
    )
    mandate["expires_at"] = datetime.fromisoformat(mandate["expires_at"])
    result = CodexAdapter().approve(
        {"presence_id": "worker", "vendor_session_id": "thread"},
        request_id="request",
        decision="accept",
        approval_mandate=mandate,
    )
    assert result.error_code == REFUSED
    assert result.message == "approval_mandate has expired"
