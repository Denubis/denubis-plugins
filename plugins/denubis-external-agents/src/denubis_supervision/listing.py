"""List workers and inspect or tail their links."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future, wait
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from denubis_supervision.adapters.base import safe_adapter_query
from denubis_supervision.grants import inactive_reason
from denubis_supervision.pending_requests import (
    PendingRequests,
    request_answer,
)
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.wake import grant_fields, listing_request

if TYPE_CHECKING:
    from collections.abc import Mapping

    from denubis_supervision.agy_dialogs import AgyDialogs
    from denubis_supervision.binding import Binding
    from denubis_supervision.events import Events
    from denubis_supervision.review_runs import ReviewResults
    from denubis_supervision.sessions import Sessions
    from denubis_supervision.store import Sibling, SupervisionStore
    from denubis_supervision.tmux import TmuxController

_LOGGER = logging.getLogger(__name__)


def _grant_status(grants: list[dict[str, Any]]) -> dict[str, Any]:
    if not grants:
        return {"state": "none"}
    for grant in grants:
        if inactive_reason(grant) is None:
            return {
                "state": "live",
                "expires_at": grant["expires_at"],
                "cwd_root": grant["cwd_root"],
            }
    return {
        "state": "expired"
        if any(g["revoked_at"] is None for g in grants)
        else "revoked"
    }


@dataclass(kw_only=True, eq=False)
class Listing:
    store: SupervisionStore
    sessions: Sessions
    events: Events
    adapters: Mapping[str, Any]
    pending: PendingRequests
    review_results: ReviewResults
    binding: Binding
    agy_dialogs: AgyDialogs
    tmux: TmuxController
    _sibling_slots: threading.BoundedSemaphore = field(
        init=False, default_factory=lambda: threading.BoundedSemaphore(8)
    )

    def _live_supervisee(
        self,
        edge: Mapping[str, Any],
        *,
        include_agy_startup: bool = False,
        include_holds: bool = False,
    ) -> tuple[Any, dict[str, Any]] | None:
        harness = str(edge["supervisee_harness"])
        adapter = self.adapters.get(harness)
        if adapter is None:
            return None
        try:
            presence = self.sessions.live_presence(str(edge["supervisee_presence_id"]))
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return None
        if presence is None:
            return None
        if (
            (include_holds and harness == "claude")
            or str(presence.get("endpoint_addr") or "").strip()
            or (include_agy_startup and harness == "agy" and presence.get("tmux_pane"))
        ):
            return adapter, presence
        return None

    def _query_live_supervisee(
        self, edge: Mapping[str, Any], *, readable: bool = False
    ) -> dict[str, Any]:
        live = self._live_supervisee(
            edge, include_agy_startup=True, include_holds=readable
        )
        if live is None:
            return {}
        adapter, presence = live
        extra: dict[str, Any] = {}
        errors: list[str] = []
        extra.update(
            self.pending.pending_details(adapter, presence, edge, readable=readable)
        )
        if "live_error" in extra:
            errors.append(extra["live_error"])
        check_fn = getattr(adapter, "check_presence", None)
        if callable(check_fn):
            ok, payload, err = safe_adapter_query(check_fn, presence)
            if ok:
                extra["live_status"] = payload
            elif payload.get("startup_blocker") and not readable:
                return {"live_status": payload, "live_error": err}
            elif err:
                if payload:
                    extra["live_status"] = payload
                errors.append(err)
        if errors:
            extra["live_error"] = "; ".join(errors)
        return extra

    def _worker_pending(
        self, worker: dict[str, Any], adapter: Any
    ) -> tuple[list[dict[str, Any]], str | None]:
        try:
            if not self.sessions.presence_confirmed(worker, self.tmux):
                return [], "worker pane missing or replaced"
        except ProtocolError as exc:
            return [], str(exc)
        query = getattr(adapter, "pending_for_listing", None) or getattr(
            adapter, "pending_approvals", None
        )
        if query is None:
            return [], "pending approvals unavailable"
        _, payload, error = safe_adapter_query(query, worker)
        return payload.get("pending", []), error

    def _worker_row(self, edge: dict[str, Any]) -> dict[str, Any]:
        worker = self.store.get_presence(edge["supervisee_presence_id"]) or {}
        harness = edge["supervisee_harness"]
        edge_id = edge["edge_id"]
        grants = self.store.list_active_approval_mandates_for_edge(
            edge_id, include_revoked=True
        )
        row: dict[str, Any] = {
            "approval_mandate": _grant_status(grants),
            "edge_id": edge_id,
            "instance_id": edge["instance_id"],
            "pane": worker.get("tmux_pane"),
            "window": edge["supervisee_tmux_window"],
            "harness": harness,
            "thread_id": worker.get("vendor_session_id"),
            "requests": [],
            "state": "unknown",
        }
        if not worker or worker["ended_at"]:
            return dict(row, error="worker presence unavailable")
        events = self.store.list_events_for_edge(edge_id, limit=20)
        row["last_stop"] = next(
            (
                e["payload_json"]
                for e in events
                if e["kind"] == "stop"
                and e["payload_json"].get("thread_id")
                and e["payload_json"].get("lineage") != "helper"
            ),
            None,
        )
        adapter = self.adapters.get(harness)
        if worker["presence_id"] in self.events.outages:
            return dict(row, state="lost_sight")
        pending, error = self._worker_pending(worker, adapter)
        if error:
            return dict(row, error=error)
        if pending and harness == "codex":
            row["state"] = "waiting"
        pending = [
            req for req in pending if self.pending.request_on_edge(req, worker, edge_id)
        ]
        if pending:
            pending = self.pending.with_request_evidence(edge, worker, pending)
            return dict(
                row,
                state="waiting",
                requests=[
                    listing_request(req, request_answer(req, grants, harness), harness)
                    for req in pending
                ],
            )
        if row["state"] == "waiting":
            return row
        return self._worker_status(row, adapter, worker)

    @staticmethod
    def _worker_status(
        row: dict[str, Any], adapter: Any, worker: dict[str, Any]
    ) -> dict[str, Any]:
        _, info, error = safe_adapter_query(
            getattr(adapter, "check_presence", None), worker
        )
        if error:
            return dict(row, error=error)
        if "waitingOnApproval" in info.get("active_flags", []):
            return dict(row, state="waiting", error="approval details unavailable")
        state = {"active": "running", "idle": "idle"}.get(
            info.get("thread_status"), info.get("state")
        )
        if state:
            return dict(row, state=state)
        return dict(row, error="adapter did not report running or idle")

    def _unlinked_panes(self, caller: str) -> list[dict[str, Any]]:
        supervisor = self.store.get_presence(caller)
        if not supervisor:
            return []
        owner = supervisor["tmux_server_pid"], supervisor["tmux_pane"]
        rows = sorted(
            self.store.linked_panes(), key=lambda r: r["retired_at"] or "infinity"
        )
        latest = {(r["tmux_server_pid"], r["tmux_pane"]): r for r in rows}
        result = []
        active = {
            (p["tmux_server_pid"], p["tmux_pane"]): p
            for p in self.store.list_active_presences()
        }
        for (server, pane), row in latest.items():
            if (server, row["supervisor_pane"]) != owner or not row["retired_at"]:
                continue
            current = active.get((server, pane))
            if current and current["presence_id"] != row["supervisee_presence_id"]:
                continue
            live = self.sessions.observe_tmux_pane(pane, self.tmux)
            worker = row | {"tmux_window": row["supervisee_tmux_window"]}
            if live and live.matches_presence(worker | {"pid": live.pane_pid}):
                result.append(
                    {
                        "pane_id": pane,
                        "harness": row["supervisee_harness"],
                        "reason": row["retire_reason"],
                    }
                )
        return result

    def list_workers(self, caller: str | None) -> dict[str, Any]:
        if not caller:
            raise ProtocolError(ErrorCode.REFUSED, "registered supervisor required")
        instances = {
            i["instance_id"]
            for i in self.store.list_active_supervisor_instances()
            if i["supervisor_presence_id"] == caller
            and int(i["daemon_epoch"]) == self.sessions.daemon_epoch
        }
        return {
            "unlinked_panes": self._unlinked_panes(caller),
            "instance_id": next(iter(instances)) if len(instances) == 1 else None,
            "workers": [
                self._worker_row(edge)
                for edge in self.store.list_active_edges()
                if edge["instance_id"] in instances
            ],
        }

    def siblings_waiting(self, edge_id: str) -> int:
        deadline = time.monotonic() + 0.2
        unknown = []
        recorded = 0
        for sibling in self.store.sibling_workers(edge_id):
            worker = sibling.worker
            adapter = self.adapters.get(worker["harness"])
            pending = getattr(adapter, "recorded_requests", None)
            if sibling.pending_wake or (
                pending
                and any(
                    self.pending.request_on_edge(req, worker, sibling.edge_id)
                    for req in pending(worker)
                )
            ):
                recorded += 1
            else:
                unknown.append(sibling)
        return recorded + self._probe_unknown_siblings(unknown, deadline)

    def _probe_unknown_siblings(self, workers: list[Sibling], deadline: float) -> int:
        probes: list[Future[bool]] = []
        for sibling in workers:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not self._sibling_slots.acquire(timeout=remaining):
                break
            probe: Future[bool] = Future()
            try:
                threading.Thread(
                    target=self._probe_sibling, args=(sibling, probe), daemon=True
                ).start()
            except RuntimeError:
                self._sibling_slots.release()
                break
            probes.append(probe)
        done, _ = wait(probes, timeout=max(0, deadline - time.monotonic()))
        return sum(f.result() for f in done)

    def _probe_sibling(self, sibling: Sibling, result: Future[bool]) -> None:
        try:
            result.set_result(self._sibling_waiting(sibling))
        except Exception:
            _LOGGER.exception("Sibling state unknown for edge %s", sibling.edge_id)
            result.set_result(False)
        finally:
            self._sibling_slots.release()

    def _sibling_waiting(self, sibling: Sibling) -> bool:
        worker = sibling.worker
        harness = worker["harness"]
        adapter = self.adapters.get(harness)
        pending, error = self._worker_pending(worker, adapter)
        if error or pending or harness != "codex":
            return not error and any(
                self.pending.request_on_edge(req, worker, sibling.edge_id)
                for req in pending
            )
        # A status flag alone cannot identify one of several bindings.
        bindings = self.store.list_active_edges_for_supervisee(worker["presence_id"])
        return (
            len(bindings) == 1
            and bindings[0]["edge_id"] == sibling.edge_id
            and self._worker_status({"state": "unknown"}, adapter, worker)["state"]
            == "waiting"
        )

    def _readable_inspection(self, edge: dict[str, Any]) -> dict[str, Any]:
        worker = self.store.get_presence(edge["supervisee_presence_id"]) or {}
        grants = self.store.list_active_approval_mandates_for_edge(
            edge["edge_id"], include_revoked=True
        )
        result = {
            "worker": worker.get("vendor_session_id") or edge["supervisee_presence_id"],
            "pane": worker.get("tmux_pane"),
            "grants": [
                {
                    **grant_fields(g),
                    "cwd_root": g["cwd_root"],
                    "state": inactive_reason(g) or "live",
                }
                for g in grants
            ],
        }
        if edge.get("retired_at"):
            return result
        live = self._query_live_supervisee(edge, readable=True)
        if "pending_approvals" in live:
            live["pending_approvals"] = [
                self.pending.inspection_request(edge["edge_id"], worker, req, grants)
                for req in live["pending_approvals"]
            ]
        return result | live

    def inspect_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        edge_id = params["edge_id"]
        edge = self.store.get_edge(edge_id)
        stored_review = self.review_results.for_inspection(edge_id, edge)
        if edge is None:
            if stored_review is not None:
                return {
                    "edge": None,
                    "events": [],
                    "review_result": dict(stored_review),
                }
            raise ProtocolError(ErrorCode.NOT_FOUND, f"edge not found: {edge_id}")
        result: dict[str, Any] = {
            "edge": edge,
            "events": self.store.list_events_for_edge(
                edge_id, limit=int(params.get("limit", 20))
            ),
        }
        if stored_review is not None:
            result["review_result"] = dict(stored_review)
        if params.get("readable", False):
            result.update(self._readable_inspection(edge))
        elif edge.get("retired_at") is None:
            result.update(self._query_live_supervisee(edge))
            grants = self.store.list_active_approval_mandates_for_edge(edge_id)
            if grants:
                result["approval_mandates"] = [grant_fields(g) for g in grants]
        return result

    def tail_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        edge_id = params["edge_id"]
        limit = int(params.get("limit", 20))
        edge = self.binding.require_active_edge(edge_id, allow_unverified=True)
        result: dict[str, Any] = {
            "events": self.store.list_events_for_edge(edge_id, limit=limit)
        }
        if edge["supervisee_harness"] == "agy":
            result["pending_approvals"] = self.agy_dialogs.list_pending_agy_approvals(
                {"edge_id": edge_id}
            )["pending"]
        live = self._live_supervisee(edge)
        if live is not None:
            adapter, presence = live
            if edge["supervisee_harness"] == "codex":
                result.update(self.pending.pending_details(adapter, presence, edge))
            tail = getattr(adapter, "tail", None)
            if callable(tail):
                ok, payload, error = safe_adapter_query(tail, presence, limit=limit)
                items = payload.get("items")
                if ok and isinstance(items, list):
                    result["items"] = items
                elif error:
                    result["live_error"] = error
        return result
