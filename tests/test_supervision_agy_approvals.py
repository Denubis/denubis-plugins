"""Decisions about pending Antigravity calls across presences and reused IDs."""

import pytest
from denubis_supervision.adapters.agy import AgyApprovalCoordinator, AgyPendingToolCall
from denubis_supervision.adapters.agy_input_guard import InputGuardError


def _open(
    coordinator: AgyApprovalCoordinator, call_id: str, presence: str
) -> AgyPendingToolCall:
    return coordinator.open_call(
        tool_call_id=call_id,
        presence_id=presence,
        edge_id=None,
        pane_id="%1",
        tool_name="read_file",
        tool_args={},
        effective_decision="ask",
    )


def test_stop_only_clears_native_calls_for_its_presence() -> None:
    coordinator = AgyApprovalCoordinator()
    first = _open(coordinator, "one", "worker")
    other = _open(coordinator, "two", "other")
    assert coordinator.moved_on("worker")
    assert first.cleared.is_set()
    assert not other.cleared.is_set()
    assert not coordinator.moved_on("worker")


def test_clear_respects_presence_for_named_and_bulk_requests() -> None:
    coordinator = AgyApprovalCoordinator()
    first = _open(coordinator, "one", "worker")
    other = _open(coordinator, "two", "other")
    assert coordinator.clear_call("two", presence_id="worker") == []
    assert coordinator.clear_call(presence_id="worker") == ["one"]
    assert first.cleared.is_set()
    assert not other.cleared.is_set()
    assert coordinator.clear_call("one") == []


def test_late_decisions_cannot_reach_a_reused_id() -> None:
    coordinator = AgyApprovalCoordinator()
    old = _open(coordinator, "same", "first")
    assert coordinator.human_occurrence(old.producer_key) is None
    assert coordinator.mark_escalated("same")
    current = _open(coordinator, "same", "second")
    assert coordinator.human_occurrence(old.producer_key) == ("first", None)
    operations: list[str] = []
    assert not coordinator.apply_to_current(old, lambda: operations.append("apply"))
    assert (
        coordinator.send_to_current(old, lambda: operations.append("send"))
        == "already_settled"
    )
    assert operations == []
    coordinator.mark_settled("same", expected=old)
    assert current.state == "open"
    assert not current.cleared.is_set()


def test_closed_call_cannot_be_escalated_or_answered() -> None:
    coordinator = AgyApprovalCoordinator()
    call = _open(coordinator, "one", "worker")
    coordinator.mark_settled("one")
    assert not coordinator.mark_escalated("one")
    assert coordinator.human_occurrence(call.producer_key) is None
    assert not coordinator.apply_to_current(call, lambda: None)
    assert coordinator.send_to_current(call, lambda: None) == "already_settled"


def test_guard_refusal_releases_the_input_reservation() -> None:
    coordinator = AgyApprovalCoordinator()
    call = _open(coordinator, "one", "worker")

    def refuse() -> None:
        raise InputGuardError("dialog closed")

    with pytest.raises(InputGuardError, match="dialog closed"):
        coordinator.send_to_current(call, refuse)
    assert coordinator.send_to_current(call, lambda: None) == "sent"
    assert coordinator.send_to_current(call, refuse) == "reserved"
