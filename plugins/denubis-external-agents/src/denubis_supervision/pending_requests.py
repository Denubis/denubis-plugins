"""Resolve waiting requests, their evidence and the authority to answer them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from denubis_supervision.adapters.base import is_within_cwd_root, safe_adapter_query
from denubis_supervision.adapters.claude import _approval_mandate_error_reason
from denubis_supervision.adapters.codex_approvals import (
    FILE_CHANGE_METHOD,
    check_affirmable,
    command_outside_paths,
)
from denubis_supervision.binding import inactive_reason
from denubis_supervision.event_keys import Key, offer_key, pointer_kind, reminder_source
from denubis_supervision.store import parse_dt
from denubis_supervision.wake import bounded_request, grant_fields, permission_details

if TYPE_CHECKING:
    from collections.abc import Callable

    from denubis_supervision.binding import Binding
    from denubis_supervision.store import SupervisionStore


def extract_target_path(tool_input: Mapping[str, Any] | None) -> str | None:
    if not isinstance(tool_input, Mapping):
        return None
    for key in ("Path", "file_path", "notebook_path", "path", "Cwd", "cwd"):
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _codex_request_evidence(req: dict[str, Any]) -> dict[str, Any]:
    if req.get("method") != FILE_CHANGE_METHOD:
        return dict(req)
    changes = req.get("changes")
    complete = changes and all(
        isinstance(change, dict) and isinstance(change.get("diff"), str)
        for change in changes
    )
    return {**req, "change_source": "watcher" if complete else "unavailable"}


def _match_hook_evidence(
    requests: list[dict[str, Any]], events: list[dict[str, Any]], session: str
) -> None:
    """Only attach a solitary hook to a solitary offer in this turn."""
    if len(requests) != 1:
        return
    hooks = [
        e["payload_json"]
        for e in events
        if Key.CODEX.matches(e["producer_key"])
        and e["payload_json"].get("session_id") == session
    ]
    offers = [e["payload_json"] for e in events if Key.OFFER.matches(e["producer_key"])]
    if (
        len(hooks) != 1
        or len(offers) != 1
        or offers[0]["request_id"] != requests[0]["request_id"]
    ):
        return
    tool = hooks[0].get("tool_input")
    if not isinstance(tool, dict):
        return
    req = requests[0]
    patch = tool.get("command")
    if (
        req.get("change_source") == "unavailable"
        and hooks[0].get("tool_name") == "apply_patch"
        and isinstance(patch, str)
        and patch.strip()
    ):
        req.update(change_source="apply_patch", patch=patch)
    description = tool.get("description")
    if isinstance(description, str) and description.strip():
        req["description"] = description


def _covered_answer(
    req: Mapping[str, Any], grant: Mapping[str, Any], harness: str
) -> dict[str, Any]:
    """A covered request, naming any paths in a Codex command for the supervisor."""
    answer = {
        "can_answer": True,
        "reason": "covered",
        "mandate_id": grant["mandate_id"],
    }
    outside = (
        command_outside_paths(req, grant["cwd_root"]) if harness == "codex" else None
    )
    return answer | ({"outside_paths": outside} if outside else {})


def request_answer(
    req: dict[str, Any], grants: list[dict[str, Any]], harness: str
) -> dict[str, Any]:
    if req.get("not_visible"):
        return {"can_answer": False, "reason": req["not_visible"]}
    if req.get("method") == "item/tool/requestUserInput":
        return {
            "can_answer": False,
            "reason": "A human must answer the question in the worker pane",
        }
    if req.get("escalate_to_human"):
        return {"can_answer": False, "reason": "pass to human"}
    reasons = set()
    for grant in grants:
        if reason := inactive_reason(grant):
            reasons.add(reason)
            continue
        refusal = _approval_mandate_error_reason(
            grant, target_path=req.get("target_path"), now=datetime.now(UTC)
        )
        if harness == "codex" and not refusal:
            refusal = check_affirmable(
                req, grant["cwd_root"], changes=req.get("changes", [])
            )
        if not refusal:
            return _covered_answer(req, grant, harness)
        if "cwd_root" not in refusal:
            return {"can_answer": False, "reason": refusal}
        reasons.add("outside rails")
    reason = next(
        (r for r in ("outside rails", "expired", "revoked") if r in reasons),
        "no mandate",
    )
    return {"can_answer": False, "reason": reason}


def _mandate_covers_path(
    mandate: Mapping[str, Any], target_path: str | None, now: datetime
) -> bool:
    expires_raw = mandate.get("expires_at")
    cwd_root = mandate.get("cwd_root")
    valid = (
        mandate.get("revoked_at") is None
        and mandate.get("supervisor_harness") != mandate.get("supervisee_harness")
        and bool(str(mandate.get("task_statement") or "").strip())
        and isinstance(expires_raw, datetime | str)
        and parse_dt(expires_raw) > now
        and isinstance(cwd_root, str)
        and bool(cwd_root.strip())
    )
    if not valid or target_path is None:
        return valid
    return is_within_cwd_root(target_path, str(cwd_root))


@dataclass(kw_only=True, eq=False)
class PendingRequests:
    store: SupervisionStore
    adapters: Mapping[str, Any]
    binding: Binding
    outages: Mapping[str, str]
    watch_result: Callable[[dict[str, Any], bool], bool]
    get_coordinator: Callable[[], Any]

    def has_covering_approval_mandate(
        self, edge_id: str, target_path: str | None
    ) -> bool:
        now = datetime.now(UTC)
        mandates = self.store.list_active_approval_mandates_for_edge(edge_id)
        return any(_mandate_covers_path(m, target_path, now) for m in mandates)

    def request_on_edge(
        self, req: dict[str, Any], worker: Mapping[str, Any], edge_id: str
    ) -> bool:
        if worker["harness"] == "codex":
            return self.binding.codex_permission_edge(worker, req) == edge_id
        return req.get("edge_id", edge_id) == edge_id

    def with_request_evidence(
        self,
        edge: Mapping[str, Any],
        worker: Mapping[str, Any],
        pending: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if worker["harness"] != "codex":
            return pending
        result = [_codex_request_evidence(req) for req in pending]
        session = worker.get("vendor_session_id")
        if not session:
            return result
        owned = [
            req
            for req in result
            if req.get("turn_id")
            and req.get("thread_id") == session
            and self.request_on_edge(req, worker, edge["edge_id"])
        ]
        for turn in {r["turn_id"] for r in owned}:
            events = self.store.list_events_for_edge(
                edge["edge_id"], limit=None, permission_turn=turn
            )
            observed = [e for e in events if e["presence_id"] == worker["presence_id"]]
            _match_hook_evidence(
                [r for r in owned if r["turn_id"] == turn], observed, session
            )
        return result

    def pending_details(
        self,
        adapter: Any,
        presence: dict[str, Any],
        edge: Mapping[str, Any],
        *,
        readable: bool = False,
    ) -> dict[str, Any]:
        if presence["presence_id"] in self.outages:
            adapter.watch_bound_worker(presence)
            if not adapter.has_live_subscription(presence):
                return {"lost_sight": True, "pending_approvals": []}
            self.watch_result(presence, True)
        query = getattr(adapter, "pending_approvals", None)
        if readable:
            query = getattr(adapter, "pending_for_listing", query)
        if not callable(query):
            return {}
        ok, payload, error = safe_adapter_query(query, presence)
        if not ok:
            return {"live_error": error} if error else {}
        return {
            "pending_approvals": self.with_request_evidence(
                edge,
                presence,
                [
                    req
                    for req in payload.get("pending", [])
                    if self.request_on_edge(req, presence, edge["edge_id"])
                ],
            )
        }

    def _cached_offer(
        self, worker: dict[str, Any], edge_id: str, producer_key: str
    ) -> dict[str, Any] | None:
        """Use only watcher memory, matching the same typed identity as publication."""
        recorded = getattr(self.adapters.get("codex"), "recorded_requests", None)
        if recorded:
            for req in recorded(worker):
                if offer_key(worker, req, edge_id) == producer_key:
                    return req
        return None

    def _claude_hold_status(
        self, request_id: str, pane: str, *, reminder: bool
    ) -> dict[str, Any]:
        # The original wake may still be queued when its hold ends.
        coordinator = self.get_coordinator()
        held = coordinator.get(request_id) if coordinator else None
        if reminder or (held and held.state == "expired"):
            return {
                "can_answer": False,
                "reason": (
                    "Claude hold ended. Request no longer waiting for remote approval. "
                    "Ask the human to answer in the pane."
                ),
                "pane": pane,
            }
        if not held or held.state != "pending":
            return {
                "can_answer": False,
                "reason": "request no longer waiting: no pending Claude hold",
            }
        return {}

    def _reminder_request(self, event: Mapping[str, Any]) -> dict[str, Any]:
        """The original event owns the tool input, including large edits."""
        key = reminder_source(event["producer_key"])
        source = self.store.get_event_by_producer_key(key)
        reference = event["payload_json"]
        if (
            source
            and source["payload_json"].get("request_id") == reference["request_id"]
        ):
            return source["payload_json"]
        return reference

    def permission_details(
        self, event: Mapping[str, Any], edge_id: str
    ) -> dict[str, Any]:
        reminder = pointer_kind(event) == "hold_ended"
        req = self._reminder_request(event) if reminder else event["payload_json"]
        worker = self.store.get_presence(event["presence_id"])
        if not worker or req.get("request_id") is None:
            return permission_details(
                req, {"can_answer": False, "reason": "no pending request id"}
            )
        harness = worker["harness"]
        if harness == "codex":
            if not Key.OFFER.matches(event["producer_key"]):
                return permission_details(
                    req, {"can_answer": False, "reason": "hook evidence only"}
                )
            current = self._cached_offer(worker, edge_id, event["producer_key"])
            [req] = self.with_request_evidence(
                {"edge_id": edge_id}, worker, [current or req]
            )
            if current is None:
                return permission_details(
                    req, {"can_answer": False, "reason": "request no longer waiting"}
                )
        grants = self.store.list_active_approval_mandates_for_edge(
            edge_id, include_revoked=True
        )
        return self.pending_permission(req, worker, grants, reminder=reminder)

    def pending_permission(
        self,
        req: dict[str, Any],
        worker: dict[str, Any],
        grants: list[dict[str, Any]],
        *,
        reminder: bool = False,
    ) -> dict[str, Any]:
        harness = worker["harness"]
        answer = request_answer(req, grants, harness)
        if answer["can_answer"]:
            grant = next(g for g in grants if g["mandate_id"] == answer["mandate_id"])
            answer.update(grant_fields(grant))
        if harness == "claude":
            answer.update(
                self._claude_hold_status(
                    req["request_id"], worker["tmux_pane"], reminder=reminder
                )
            )
        return permission_details(req, answer)

    def inspection_request(
        self,
        edge_id: str,
        worker: dict[str, Any],
        req: dict[str, Any],
        grants: list[dict[str, Any]],
    ) -> dict[str, Any]:
        details = self.pending_permission(req, worker, grants)
        if worker["harness"] == "codex":
            event = self.store.get_event_by_producer_key(
                offer_key(worker, req, edge_id)
            )
        elif worker["harness"] == "agy":
            key = req.get("agy_key")
            if key is None:
                call = self.adapters["agy"].approval_coordinator.get(req["request_id"])
                key = call.producer_key if call else None
            event = self.store.get_event_by_producer_key(key) if key else None
        else:
            events = self.store.list_events_for_edge(
                edge_id, limit=1, permission_id=req["request_id"]
            )
            event = next(iter(events), None)
        if event:
            details["event_id"] = event["event_id"]
        return details

    def waiting_on_edge(
        self,
        edge: dict[str, Any],
        worker: dict[str, Any] | None,
        answered: int | str | None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        if not worker or worker["ended_at"]:
            return [], "worker presence unavailable"
        if worker["presence_id"] in self.outages:
            return [], "lost sight of worker"
        adapter = self.adapters.get(worker["harness"])
        recorded = getattr(adapter, "recorded_requests", None)
        if adapter is None or not recorded:
            return [], "daemon cannot list this worker's requests"
        pending = [
            req
            for req in recorded(worker)
            if req.get("agy_key", req["request_id"]) != answered
            and self.request_on_edge(req, worker, edge["edge_id"])
        ]
        if not pending:
            if worker["harness"] == "codex" and not adapter.has_live_subscription(
                worker
            ):
                return (
                    [],
                    "daemon cannot list requests without a live Codex subscription",
                )
            return [], None
        grants = self.store.list_active_approval_mandates_for_edge(
            edge["edge_id"], include_revoked=True
        )
        requests = []
        for req in self.with_request_evidence(edge, worker, pending):
            details = self.inspection_request(edge["edge_id"], worker, req, grants)
            details["edge_id"] = edge["edge_id"]
            event = details.get("event_id", "")
            requests.append(
                bounded_request(details, event_id=event, edge_id=edge["edge_id"])
            )
        return requests, None
