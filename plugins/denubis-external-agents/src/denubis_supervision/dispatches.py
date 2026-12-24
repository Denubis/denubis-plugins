"""Dispatch delivery, worker returns and review decisions."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision import schema
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.review_gate import (
    ReviewHalt,
    append_ac13_open_question,
    compute_artifact_manifest_sha256,
    is_concrete_demonstrated_gap,
)
from denubis_supervision.store import now_iso

if TYPE_CHECKING:
    from denubis_supervision.binding import Binding
    from denubis_supervision.events import Events
    from denubis_supervision.sessions import Sessions
    from denubis_supervision.store import SupervisionStore


@dataclass(kw_only=True, eq=False)
class Dispatches:
    store: SupervisionStore
    binding: Binding
    sessions: Sessions
    events: Events
    adapters: Mapping[str, Any]
    default_review_cap: int
    _verified_disk_manifests: dict[str, tuple[str, list[str]]] = field(
        init=False, default_factory=dict
    )

    def create_dispatch(
        self,
        edge_id: str,
        *,
        mandate: str,
        subject: str,
        prompt_text: str,
        predecessor_dispatch_id: str | None = None,
        vendor_turn_id: str | None = None,
        delivery_state: str = "intended",
        deliver: bool = True,
    ) -> dict[str, Any]:
        """Store an immutable bounded dispatch on an active edge."""
        edge = self.binding.require_active_edge(edge_id)
        if self.store.has_pending_return(edge_id):
            raise ProtocolError(
                ErrorCode.REFUSED,
                f"cannot dispatch on edge {edge_id} while an unreviewed "
                "return is pending",
            )
        if mandate not in schema.MANDATES:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid mandate: {mandate}"
            )
        if mandate == "execute" and edge["mandate"] in {"plan", "review", "verify"}:
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION,
                f"cannot dispatch mandate 'execute' on {edge['mandate']!r} edge",
            )
        if delivery_state not in schema.DELIVERY_STATES:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid delivery_state: {delivery_state}"
            )
        record = {
            "dispatch_id": str(uuid.uuid7()),
            "edge_id": edge_id,
            "mandate": mandate,
            "subject": subject,
            "prompt_text": prompt_text,
            "predecessor_dispatch_id": predecessor_dispatch_id,
            "vendor_turn_id": vendor_turn_id,
            "delivery_state": delivery_state,
            "settled_at": None,
        }
        stored = self.store.create_dispatch(record)
        if deliver:
            settled = self._deliver_dispatch_if_capable(
                stored, edge=edge, mandate=mandate, prompt_text=prompt_text
            )
        else:
            settled = stored
        settled["wake_delivery"] = self.events.supervisor_wake_delivery(edge)
        return settled

    def _deliver_dispatch_if_capable(
        self,
        dispatch: dict[str, Any],
        *,
        edge: Mapping[str, Any],
        mandate: str,
        prompt_text: str,
    ) -> dict[str, Any]:
        adapter = self.adapters.get(str(edge["supervisee_harness"]))
        if adapter is None:
            return dispatch
        presence = self.sessions.live_presence(str(edge["supervisee_presence_id"]))
        if presence is None or not str(presence.get("endpoint_addr") or "").strip():
            return dispatch
        result = adapter.send(
            presence,
            dispatch_id=str(dispatch["dispatch_id"]),
            prompt_text=prompt_text,
            mandate=mandate,
        )
        raw_status = getattr(result, "status", None)
        if raw_status in {"confirmed", "refused", "uncertain"}:
            settled_state = str(raw_status)
        else:
            settled_state = "confirmed" if getattr(result, "ok", False) else "refused"
        payload = getattr(result, "payload", None)
        raw_turn = payload.get("turn_id") if isinstance(payload, Mapping) else None
        turn_id = str(raw_turn) if raw_turn else None
        settled = self.settle_dispatch(
            str(dispatch["dispatch_id"]), settled_state, vendor_turn_id=turn_id
        )
        if not getattr(result, "ok", False):
            settled["delivery_error"] = getattr(result, "message", None)
            settled["delivery_error_code"] = getattr(result, "error_code", None)
        elif isinstance(payload, Mapping) and payload.get("thread_id"):
            thread_id = str(payload["thread_id"])
            settled["thread_id"] = thread_id
            if not presence.get("vendor_session_id"):
                self.store.update_presence_vendor_session_id(
                    str(presence["presence_id"]), thread_id
                )
        return settled

    def settle_dispatch(
        self,
        dispatch_id: str,
        delivery_state: str,
        *,
        vendor_turn_id: str | None = None,
    ) -> dict[str, Any]:
        """Settle a dispatch delivery state (confirmed, refused, or uncertain)."""
        if delivery_state not in schema.DELIVERY_STATES:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid delivery_state: {delivery_state}"
            )
        if self.store.get_dispatch(dispatch_id) is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"dispatch not found: {dispatch_id}"
            )
        return self.store.update_dispatch_state(
            dispatch_id, delivery_state, now_iso(), vendor_turn_id
        )

    def replay_dispatch(self, dispatch_id: str) -> dict[str, Any]:
        """Explicitly refuse auto-replay of any uncertain dispatch (AC-11)."""
        disp = self.store.get_dispatch(dispatch_id)
        if disp is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"dispatch not found: {dispatch_id}"
            )
        if disp["delivery_state"] == "uncertain":
            raise ProtocolError(
                ErrorCode.REFUSED,
                "uncertain dispatches are never auto-replayed; inspect worker first",
                details={"dispatch_id": dispatch_id},
            )
        return self.create_dispatch(
            disp["edge_id"],
            mandate=disp["mandate"],
            subject=disp["subject"],
            prompt_text=disp["prompt_text"],
            predecessor_dispatch_id=dispatch_id,
        )

    def _enforce_review_worker_dispatch_scope(
        self, caller_presence_id: str | None, dispatch: Mapping[str, Any]
    ) -> None:
        if caller_presence_id is None:
            return
        active_edges = self.store.list_active_edges_for_supervisee(caller_presence_id)
        review_edge_ids = {
            str(e["edge_id"]) for e in active_edges if e.get("mandate") == "review"
        }
        if review_edge_ids and str(dispatch["edge_id"]) not in review_edge_ids:
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION,
                "review-mandate worker may only return for its own dispatch",
            )

    def _edge_project_root(self, dispatch_id: str) -> str | None:
        disp = self.store.get_dispatch(dispatch_id)
        if disp is None:
            return None
        edge = self.store.get_edge(str(disp["edge_id"]))
        if edge is None:
            return None
        pres = self.store.get_presence(str(edge["supervisee_presence_id"]))
        if pres is None:
            return None
        root = pres.get("project_realpath")
        return str(root) if isinstance(root, str) and root else None

    def record_return(
        self,
        dispatch_id: str,
        *,
        summary: str,
        artifact_manifest_sha256: str,
        artifact_refs: list[str] | None = None,
        vendor_turn_id: str | None = None,
        findings: list[dict[str, Any]] | None = None,
        caller_presence_id: str | None = None,
    ) -> dict[str, Any]:
        """Record a worker return bound to artifact_manifest_sha256."""
        disp = self.store.get_dispatch(dispatch_id)
        if disp is None:
            raise ProtocolError(
                ErrorCode.NOT_FOUND, f"dispatch not found: {dispatch_id}"
            )
        if self.events.bound_review_start(str(disp["edge_id"])) is not None:
            raise ProtocolError(
                ErrorCode.REFUSED,
                "bound review returns are collected from its reviewer",
            )
        self._enforce_review_worker_dispatch_scope(caller_presence_id, disp)
        if not artifact_manifest_sha256.strip():
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, "artifact_manifest_sha256 is required"
            )
        review_round = self.store.count_returns_for_dispatch(dispatch_id) + 1
        refs_list = list(artifact_refs or [])
        return_id = str(uuid.uuid7())
        digest_clean = artifact_manifest_sha256.strip()
        record: dict[str, Any] = {
            "return_id": return_id,
            "dispatch_id": dispatch_id,
            "vendor_turn_id": vendor_turn_id,
            "review_round": review_round,
            "summary": summary,
            "artifact_refs": refs_list,
            "artifact_manifest_sha256": digest_clean,
            "review_disposition": "pending",
            "demonstrated_gap": None,
            "created_at": now_iso(),
        }
        stored = self.store.create_return(record)
        if findings is not None:
            stored["findings"] = list(findings)
        root = self._edge_project_root(dispatch_id)
        if root and refs_list:
            computed = compute_artifact_manifest_sha256(refs_list, root)
            if computed is not None and computed == digest_clean:
                self._verified_disk_manifests[return_id] = (root, refs_list)
        return stored

    def _verify_disk_manifest_unchanged(
        self,
        return_id: str,
        ret: Mapping[str, Any],
        *,
        expected_sha: str,
        verify_root: str | None,
    ) -> None:
        tracked = self._verified_disk_manifests.get(return_id)
        root = verify_root or (tracked[0] if tracked is not None else None)
        refs = (
            tracked[1] if tracked is not None else list(ret.get("artifact_refs") or [])
        )
        if not root or not refs:
            return
        current = compute_artifact_manifest_sha256(refs, root)
        if current != expected_sha:
            raise ProtocolError(
                ErrorCode.REFUSED,
                "artifact_manifest_sha256 mismatch; on-disk files changed since Stop",
            )

    def _escalate_ac13_halt(
        self,
        ret: Mapping[str, Any],
        *,
        rejection_count: int,
        gap_text: str,
        open_questions_root: str | None,
    ) -> tuple[str | None, str]:
        dispatch_id = str(ret["dispatch_id"])
        disp = self.store.get_dispatch(dispatch_id)
        edge_id = str(disp["edge_id"]) if disp is not None else ""
        root = open_questions_root or self._edge_project_root(dispatch_id)
        written_path: str | None = None
        if root and Path(root).is_dir():
            ticket_path = append_ac13_open_question(
                root,
                halt=ReviewHalt(
                    edge_id=edge_id,
                    dispatch_id=dispatch_id,
                    return_id=str(ret["return_id"]),
                    rejection_count=rejection_count,
                    demonstrated_gap=gap_text,
                ),
            )
            if ticket_path is not None:
                written_path = str(ticket_path)
        notice = (
            f"[supervision] AC-13 review cap halted edge={edge_id} "
            f"dispatch={dispatch_id} rejections={rejection_count}; "
            f"escalated to human" + (f" ({written_path})" if written_path else "")
        )
        return written_path, notice

    def review_return(
        self,
        return_id: str,
        *,
        artifact_manifest_sha256: str,
        disposition: str,
        demonstrated_gap: str | None = None,
        review_cap: int | None = None,
        verify_root: str | None = None,
        open_questions_root: str | None = None,
    ) -> dict[str, Any]:
        """Record review disposition bound to (return_id, artifact_manifest_sha256)."""
        ret = self.store.get_return(return_id)
        if ret is None:
            raise ProtocolError(ErrorCode.NOT_FOUND, f"return not found: {return_id}")
        if disposition not in schema.REVIEW_DISPOSITIONS:
            raise ProtocolError(
                ErrorCode.INVALID_REQUEST, f"invalid disposition: {disposition}"
            )
        if ret["artifact_manifest_sha256"] != artifact_manifest_sha256:
            raise ProtocolError(
                ErrorCode.REFUSED,
                "artifact_manifest_sha256 mismatch; deliverable changed since Stop",
            )
        self._verify_disk_manifest_unchanged(
            return_id,
            ret,
            expected_sha=artifact_manifest_sha256,
            verify_root=verify_root,
        )
        cap = self.default_review_cap if review_cap is None else review_cap
        escalated = False
        final_disposition = disposition
        gap_text = demonstrated_gap.strip() if demonstrated_gap else None
        open_q_path: str | None = None
        notice: str | None = None

        if disposition == "changes_requested":
            if not is_concrete_demonstrated_gap(gap_text):
                raise ProtocolError(
                    ErrorCode.MANDATE_VIOLATION,
                    "changes_requested requires concrete demonstrated_gap evidence",
                )
            lineage_rejects = self.store.count_lineage_rejections(
                str(ret["dispatch_id"])
            )
            rejection_count = max(int(ret["review_round"]), lineage_rejects + 1)
            if rejection_count > cap:
                final_disposition = "halted"
                escalated = True
                open_q_path, notice = self._escalate_ac13_halt(
                    ret,
                    rejection_count=rejection_count,
                    gap_text=str(gap_text),
                    open_questions_root=open_questions_root,
                )

        updated = self.store.update_return_review(
            return_id, final_disposition, gap_text
        )
        updated["escalated"] = escalated
        if open_q_path is not None:
            updated["open_question_path"] = open_q_path
        if notice is not None:
            updated["escalation_notice"] = notice
        return updated
