"""Permission evidence, decisions and changes during a request."""

from denubis_supervision.event_keys import Key
from denubis_supervision.pending_requests import _match_hook_evidence
from denubis_supervision.service import InMemoryStore, SupervisionService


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
