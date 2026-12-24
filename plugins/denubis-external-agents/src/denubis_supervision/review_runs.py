"""Run review passes and retain bound results across restarts."""

from __future__ import annotations

import hashlib
import logging
import shutil
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.adapters.base import require_adapter
from denubis_supervision.codex_defaults import LaunchSettingsError
from denubis_supervision.event_keys import Key
from denubis_supervision.process_owner import ProcessCleanupError, ProcessOwner
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.review_gate import compute_artifact_manifest_sha256
from denubis_supervision.review_pass import (
    DEFAULT_REVIEW_TIMEOUT,
    BoundReviewer,
    ReviewPassResult,
    evaluate_review_output,
    execute_review_process,
    parse_review_timeout,
    run_review_pass,
    stop_bound_reviewer,
)
from denubis_supervision.review_staging import (
    ReviewFolder,
    ReviewPassError,
    stage_review_tree_with_map,
)
from denubis_supervision.sessions import (
    Registration,
    Sessions,
    pane_changes,
    presence_status,
)
from denubis_supervision.store import SupervisionStore, now_iso
from denubis_supervision.tmux import TmuxController, TmuxError, TmuxPaneGone

if TYPE_CHECKING:
    from collections.abc import Callable

    from denubis_supervision.binding import Binding
    from denubis_supervision.callers import Callers
    from denubis_supervision.dispatches import Dispatches
    from denubis_supervision.events import Events


_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class _ReviewRequest:
    """Resolved inputs shared by all three review routes."""

    reviewer_harness: str
    source_root: str
    prompt: str
    model: str | None
    effort: str | None
    include: tuple[str, ...]
    include_confirmed: bool
    timeout: float


def _review_origin(
    params: Mapping[str, Any], caller: Mapping[str, Any] | None
) -> tuple[str, str, str]:
    if caller is None:
        caller = {"harness": None, "project_realpath": ".", "tmux_window": ""}
    supervisor = params.get("supervisor_harness") or caller["harness"]
    if not supervisor or str(supervisor) == "unknown":
        raise ProtocolError(
            ErrorCode.REFUSED,
            "supervisor_harness could not be resolved; register presence "
            "or provide supervisor_harness",
        )
    return (
        str(supervisor),
        str(params.get("cwd") or caller["project_realpath"]),
        str(params.get("target_window") or caller["tmux_window"]),
    )


def _serialize_review_pass_result(result: Any) -> dict[str, Any]:
    if isinstance(result, Mapping):
        return dict(result)
    provenance = getattr(result, "provenance", None)
    prov_dict: dict[str, Any] | None = None
    if provenance is not None:
        prov_dict = {
            "ok": bool(provenance.ok),
            "status": str(getattr(provenance, "status", "verified")),
            "verified": [
                {
                    "quote": q.quote,
                    "path": q.path,
                    "line": q.line,
                    **(
                        {"source_path": q.source_path}
                        if getattr(q, "source_path", None)
                        else {}
                    ),
                }
                for q in provenance.verified
            ],
            "unverified": list(provenance.unverified),
        }
    locator_map = getattr(result, "locator_map", None)
    return {
        "ok": bool(result.ok),
        "mandate": str(result.mandate),
        "supervisor_harness": str(result.supervisor_harness),
        "reviewer_harness": str(result.reviewer_harness),
        "pane_id": str(result.pane_id) if result.pane_id is not None else None,
        "staging_dir": str(result.staging_dir),
        "edge_id": result.edge_id,
        "review_output": dict(result.review_output),
        "provenance": prov_dict,
        "locator_map": dict(locator_map) if isinstance(locator_map, Mapping) else {},
    }


@dataclass(kw_only=True, eq=False)
class ReviewResults:
    """Serialise terminal events and cleanup with review starts and restarts."""

    store: SupervisionStore
    events: Events
    process_owner: ProcessOwner
    tmux: TmuxController
    lock: threading.RLock = field(init=False, default_factory=threading.RLock)
    _review_results_lock: threading.Lock = field(
        init=False, default_factory=threading.Lock
    )
    _review_results: dict[str, dict[str, Any]] = field(init=False, default_factory=dict)

    def for_inspection(
        self, edge_id: str, edge: Mapping[str, Any] | None
    ) -> dict[str, Any] | None:
        with self._review_results_lock:
            stored_review = self._review_results.get(edge_id)
        if stored_review is None and edge is not None and edge["mandate"] == "review":
            stored_review = self._read_bound_review(edge_id)
        return stored_review

    def store_review_result(self, record: dict[str, Any]) -> None:
        with self._review_results_lock:
            for key in ("pass_id", "dispatch_id", "edge_id"):
                val = record.get(key)
                if isinstance(val, str) and val:
                    self._review_results[val] = dict(record)

    def _read_bound_review(self, edge_id: str) -> dict[str, Any] | None:
        start = self.events.bound_review_start(edge_id)
        if start is None:
            return None
        end = self.events.matching_bound_review_event(edge_id)
        if end is not None:
            result = dict(end["payload_json"])
            cleanup = self.store.get_event_by_producer_key(
                Key.REVIEW_CLEANUP.build(edge_id)
            )
            if cleanup is not None:
                result["cleanup_errors"] = cleanup["payload_json"]["cleanup_errors"]
            return result
        return dict(start["payload_json"]["review"])

    def get_review_result(
        self,
        *,
        dispatch_id: str | None = None,
        edge_id: str | None = None,
        pass_id: str | None = None,
    ) -> dict[str, Any]:
        """Read durable review-pass result by dispatch_id, edge_id, or pass_id."""
        lookup = dispatch_id or pass_id
        dispatch = self.store.get_dispatch(lookup) if lookup else None
        resolved_edge = edge_id or (
            dispatch["edge_id"] if dispatch is not None else None
        )
        if resolved_edge:
            durable = self._read_bound_review(str(resolved_edge))
            if durable is not None and (
                lookup is None or lookup == durable["dispatch_id"]
            ):
                return durable
        with self._review_results_lock:
            for lookup in (dispatch_id, edge_id, pass_id):
                if lookup and lookup in self._review_results:
                    return dict(self._review_results[lookup])
        raise ProtocolError(
            ErrorCode.NOT_FOUND,
            "review-pass result not found for given dispatch_id/edge_id/pass_id",
        )

    @staticmethod
    def failed_bound_review(failure: str, message: str) -> dict[str, Any]:
        return {
            "ok": False,
            "status": "failed",
            "failure": failure,
            "review_output": {"error": message},
            "provenance": {
                "ok": False,
                "status": "unverified",
                "verified": [],
                "unverified": [],
            },
        }

    def kill_review_pane(self, pane_id: str) -> None:
        """Close a reviewer's pane, which may already have finished by itself."""
        try:
            self.tmux.kill_pane(pane_id)
        except TmuxError:
            try:
                self.tmux.query_pane(pane_id)
            except TmuxPaneGone:
                return
            raise

    def _close_review_pane(self, worker: Mapping[str, Any]) -> None:
        # In whichever window, it is still the pane that the service opened.
        if presence_status(worker, self.tmux) in {"live", "moved"}:
            self.kill_review_pane(str(worker["tmux_pane"]))

    def _stop_bound_review(
        self, worker: Mapping[str, Any], payload: Mapping[str, Any]
    ) -> list[str]:
        parent = Path(worker["project_realpath"]).parent
        output = Path(payload["output_dir"])
        staging = Path(payload["review"]["staging_dir"])
        try:
            output_matches = ReviewFolder.OUTPUT.matches(output, parent)
            if payload.get("owns_pane_group"):
                if not output_matches:
                    raise ProcessCleanupError(
                        f"invalid bound reviewer output: {output}"
                    )
                stop_bound_reviewer(
                    self.process_owner,
                    output,
                    close_confirmed=lambda: self._close_review_pane(worker),
                )
            else:
                self._close_review_pane(worker)
        except (ProcessCleanupError, ProtocolError, TmuxError, OSError) as exc:
            return [str(exc)]
        if output_matches:
            shutil.rmtree(output, ignore_errors=True)
        if ReviewFolder.STAGING.matches(staging, parent):
            shutil.rmtree(staging, ignore_errors=True)
        return []

    def _cleanup_bound_review(self, start: Mapping[str, Any]) -> list[str]:
        worker_id = str(start["presence_id"])
        worker = self.store.get_presence(worker_id)
        if worker is None:
            return []
        cleanup_errors = self._stop_bound_review(worker, start["payload_json"])
        now = now_iso()
        edge_id = str(start["edge_id"])
        if cleanup_errors:
            self.store.create_event_or_get(
                {
                    "event_id": str(uuid.uuid7()),
                    "producer_key": Key.REVIEW_CLEANUP.build(edge_id),
                    "presence_id": worker_id,
                    "edge_id": edge_id,
                    "kind": "error",
                    "payload_json": {"cleanup_errors": cleanup_errors},
                    "received_at": now,
                    "delivered_to_supervisor_at": now,
                }
            )
        self.store.end_review_presence(worker_id, now)
        self.store.retire_edge(edge_id, now, "review_pass_finished")
        if changes := pane_changes.get():
            if worker["ended_at"] is None:
                changes.ended[worker_id] = None
            changes.retired[edge_id] = None
        self.events.notify_change()
        return cleanup_errors

    def finish_bound_review(
        self, start: Mapping[str, Any], outcome: Mapping[str, Any], *, wake: bool = True
    ) -> list[str]:
        with self.lock:
            stored = dict(start["payload_json"]["review"])
            stored.update(outcome)
            edge_id = str(start["edge_id"])
            dispatch_id = str(stored["dispatch_id"])
            review_output = stored["review_output"]
            returned = None
            if isinstance(review_output.get("findings"), list):
                refs = sorted(
                    {item["path"] for item in stored["provenance"]["verified"]}
                )
                staged_root = str(stored["staging_dir"])
                digest = compute_artifact_manifest_sha256(refs, staged_root)
                returned = {
                    "return_id": dispatch_id,
                    "dispatch_id": dispatch_id,
                    "review_round": 1,
                    "summary": review_output.get("summary") or review_output["text"],
                    "artifact_refs": refs,
                    "artifact_manifest_sha256": digest
                    or hashlib.sha256(b"").hexdigest(),
                    "review_disposition": "accepted" if stored["ok"] else "halted",
                    "created_at": now_iso(),
                }
                stored["return_id"] = dispatch_id
            event_id = str(uuid.uuid7())
            event = {
                "event_id": event_id,
                "producer_key": Key.REVIEW_END.build(edge_id),
                "presence_id": start["presence_id"],
                "edge_id": edge_id,
                "kind": "completion" if stored["ok"] else "error",
                "payload_json": stored,
                "wake_suppressed": not wake,
                "received_at": now_iso(),
                "delivered_to_supervisor_at": None,
            }
            created = self.store.finish_review_event(event, returned)
            cleanup_errors = self._cleanup_bound_review(start)
        for error in cleanup_errors:
            _LOGGER.warning("bound review %s cleanup: %s", edge_id, error)
        if created and wake:
            self.events.schedule_push_wake(event)
        return cleanup_errors

    def expire_bound_reviews(
        self, supervisor_presence_id: str | None = None
    ) -> list[str]:
        retired = []
        with self.lock:
            for edge in self.store.list_active_edges():
                if (
                    supervisor_presence_id
                    and edge["supervisor_presence_id"] != supervisor_presence_id
                ):
                    continue
                start = self.events.bound_review_start(str(edge["edge_id"]))
                if start is not None:
                    self.finish_bound_review(
                        start,
                        self.failed_bound_review(
                            "restart",
                            "supervisor restarted"
                            if supervisor_presence_id
                            else "daemon restarted",
                        ),
                        wake=False,
                    )
                    retired.append(str(edge["edge_id"]))
        return retired


def _review_outcome(
    raw: dict[str, Any], initial: Mapping[str, Any], staging: Path, pane_id: str | None
) -> dict[str, Any]:
    ok, output, provenance = evaluate_review_output(
        raw, staging, locator_map=initial["locator_map"]
    )
    outcome = _serialize_review_pass_result(
        ReviewPassResult(
            ok=ok,
            mandate="review",
            supervisor_harness=initial["supervisor_harness"],
            reviewer_harness=initial["reviewer_harness"],
            pane_id=pane_id,
            staging_dir=staging,
            edge_id=initial["edge_id"],
            review_output=output,
            provenance=provenance,
            locator_map=initial["locator_map"],
        )
    )
    outcome["status"] = "completed" if ok else "failed"
    return outcome


@dataclass(kw_only=True, eq=False)
class ReviewRuns:
    store: SupervisionStore
    results: ReviewResults
    tmux: TmuxController
    process_owner: ProcessOwner
    sessions: Sessions
    callers: Callers
    binding: Binding
    dispatches: Dispatches
    adapters: Mapping[str, Any]
    review_pass_runner: Callable[..., Any] | None
    spawner: Callable[..., BoundReviewer]
    staging_root: Path | None

    def _run_bound_review(
        self, start: Mapping[str, Any], reviewer: BoundReviewer, *, timeout: float
    ) -> None:
        initial = start["payload_json"]["review"]
        staging = Path(initial["staging_dir"])
        try:
            reviewer.release()
            raw = reviewer.wait(self.tmux, timeout=timeout)
            outcome = _review_outcome(raw, initial, staging, reviewer.pane_id)
            if not outcome["ok"]:
                outcome["failure"] = outcome["review_output"].get(
                    "failure", "unverified_findings"
                )
        except ReviewPassError as exc:
            outcome = self.results.failed_bound_review("missing_return", str(exc))
        except Exception as exc:
            outcome = self.results.failed_bound_review("crash", str(exc))
        self.results.finish_bound_review(start, outcome)

    def _start_bound_review(
        self, caller: Mapping[str, Any], request: _ReviewRequest
    ) -> dict[str, Any]:
        supervisor_harness = str(caller["harness"])
        if supervisor_harness == request.reviewer_harness:
            raise ReviewPassError(
                f"same-harness review-pass is refused ({request.reviewer_harness})"
            )
        if not request.prompt.strip():
            raise ReviewPassError("review-pass requires a non-empty prompt")
        tmux = self.tmux
        try:
            owner = tmux.query_pane(str(caller["tmux_pane"]))
        except (TmuxError, OSError) as exc:
            raise ReviewPassError("registered supervisor pane is unavailable") from exc
        if caller.get("ended_at") is not None or (
            owner.server_pid,
            owner.window_id,
            owner.pane_id,
        ) != (
            caller["tmux_server_pid"],
            caller["tmux_window"],
            caller["tmux_pane"],
        ):
            raise ReviewPassError("registered supervisor pane identity changed")
        staging, locators = stage_review_tree_with_map(
            request.source_root,
            include=request.include,
            include_confirmed=request.include_confirmed,
            staging_parent=self.staging_root,
        )
        staging = staging.resolve()
        review_prompt = (
            request.prompt
            + "\n\nReturn only one JSON object with keys summary and findings. "
            "Each finding has a relative path, a 1-based integer line, and a verbatim "
            "quote from that exact line. Use an empty findings list if there are no "
            "findings. If you must refuse the review, also set status to refused "
            "and explain the refusal in summary. Do not change any files."
        )
        if locators:
            review_prompt += "\nStaged external files: " + ", ".join(locators)
        reviewer = None
        worker = None
        edge = None
        try:
            model, effort = request.model, request.effort
            reviewer = self.spawner(
                tmux,
                str(caller["tmux_window"]),
                request.reviewer_harness,
                staging,
                review_prompt,
                model=model,
                effort=effort,
                process_owner=self.process_owner,
            )
            member = tmux.query_pane(reviewer.pane_id)
            instance = self.sessions.ensure_supervisor_instance(
                str(caller["presence_id"])
            )
            worker = self.sessions.register_presence(
                Registration(
                    harness=request.reviewer_harness,
                    project_realpath=str(staging),
                    tmux_server_pid=member.server_pid,
                    tmux_pane=member.pane_id,
                )
            )
            if reviewer.owner_record is not None:
                self.process_owner.set_external_presence(
                    reviewer.owner_record,
                    str(worker["presence_id"]),
                    pid=member.pane_pid,
                )
            edge = self.binding.bind_edge(
                str(instance["instance_id"]),
                str(worker["presence_id"]),
                mandate="review",
                allowed_scope=str(staging),
            )
            edge_id = str(edge["edge_id"])
            dispatch = self.dispatches.create_dispatch(
                edge_id,
                mandate="review",
                subject="Bound review pass",
                prompt_text=review_prompt,
                deliver=False,
            )
            dispatch_id = str(dispatch["dispatch_id"])
            self.dispatches.settle_dispatch(dispatch_id, "confirmed")
            initial = {
                "ok": True,
                "status": "running",
                "pass_id": dispatch_id,
                "edge_id": edge_id,
                "dispatch_id": dispatch_id,
                "mandate": "review",
                "pane_id": reviewer.pane_id,
                "supervisor_harness": supervisor_harness,
                "reviewer_harness": request.reviewer_harness,
                "staging_dir": str(staging),
                "locator_map": locators,
            }
            now = now_iso()
            start, _ = self.store.create_event_or_get(
                {
                    "event_id": str(uuid.uuid7()),
                    "producer_key": Key.REVIEW_START.build(edge_id),
                    "presence_id": worker["presence_id"],
                    "edge_id": edge_id,
                    "kind": "session_start",
                    "received_at": now,
                    "delivered_to_supervisor_at": now,
                    "payload_json": {
                        "review": initial,
                        "output_dir": str(reviewer.output_dir.resolve()),
                        "owns_pane_group": reviewer.owner_record is not None,
                    },
                }
            )
        except BaseException:
            self._cleanup_unstarted_review(reviewer, staging)
            if worker is not None:
                self.store.end_review_presence(str(worker["presence_id"]), now_iso())
            if edge is not None:
                self.store.retire_edge(
                    str(edge["edge_id"]), now_iso(), "review_start_failed"
                )
            raise
        return self._launch_bound_review(start, reviewer, timeout=request.timeout)

    def _cleanup_unstarted_review(
        self, reviewer: BoundReviewer | None, staging: Path
    ) -> None:
        if reviewer is not None:
            try:
                if reviewer.owner_record is not None:
                    stop_bound_reviewer(self.process_owner, reviewer.output_dir)
                else:
                    self.results.kill_review_pane(reviewer.pane_id)
            except (ProcessCleanupError, TmuxError, OSError) as exc:
                _LOGGER.warning("bound review %s cleanup: %s", reviewer.pane_id, exc)
                return
            shutil.rmtree(reviewer.output_dir, ignore_errors=True)
        shutil.rmtree(staging, ignore_errors=True)

    def _launch_bound_review(
        self, start: dict[str, Any], reviewer: BoundReviewer, *, timeout: float
    ) -> dict[str, Any]:
        try:
            threading.Thread(
                target=self._run_bound_review,
                args=(start, reviewer),
                kwargs={"timeout": timeout},
                daemon=True,
            ).start()
        except BaseException as exc:
            self.results.finish_bound_review(
                start,
                self.results.failed_bound_review(
                    "crash", f"review could not start: {exc}"
                ),
                wake=False,
            )
            if isinstance(exc, Exception):
                return self.results.get_review_result(edge_id=str(start["edge_id"]))
            raise
        return dict(start["payload_json"]["review"])

    def _run_async_review_worker(
        self, request: _ReviewRequest, initial: dict[str, Any], staging_dir: Path
    ) -> None:
        try:
            output = execute_review_process(
                request.reviewer_harness,
                staging_dir,
                request.prompt,
                model=request.model,
                effort=request.effort,
                timeout=request.timeout,
                process_owner=self.process_owner,
            )
            serialized = initial | _review_outcome(output, initial, staging_dir, None)
        except Exception as exc:
            serialized = initial | {
                "ok": False,
                "status": "failed",
                "review_output": {"error": str(exc)},
                "provenance": {
                    "ok": False,
                    "status": "unverified",
                    "verified": [],
                    "unverified": [],
                },
            }
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)
        self.results.store_review_result(serialized)

    def _start_async_review_pass(
        self,
        request: _ReviewRequest,
        *,
        supervisor_harness: str,
    ) -> dict[str, Any]:
        if supervisor_harness == request.reviewer_harness:
            raise ReviewPassError(
                f"same-harness review-pass is refused "
                f"({supervisor_harness} -> {request.reviewer_harness})"
            )
        if not request.prompt.strip():
            raise ReviewPassError("review-pass requires a non-empty prompt")
        staging_dir, locator_map = stage_review_tree_with_map(
            request.source_root,
            include=request.include,
            include_confirmed=request.include_confirmed,
            staging_parent=self.staging_root,
        )
        pass_id = str(uuid.uuid7())
        edge_id = str(uuid.uuid7())
        dispatch_id = str(uuid.uuid7())
        initial: dict[str, Any] = {
            "ok": True,
            "status": "running",
            "pass_id": pass_id,
            "edge_id": edge_id,
            "dispatch_id": dispatch_id,
            "mandate": "review",
            "supervisor_harness": supervisor_harness,
            "reviewer_harness": request.reviewer_harness,
            "locator_map": dict(locator_map),
        }
        self.results.store_review_result(initial)
        threading.Thread(
            target=self._run_async_review_worker,
            args=(request, initial | {"locator_map": locator_map}, staging_dir),
            daemon=True,
        ).start()
        return initial

    @staticmethod
    def _review_settings(
        reviewer_harness: str, adapter: Any, params: Mapping[str, Any]
    ) -> tuple[str | None, str | None]:
        """The reviewer's model and effort; None leaves the harness's own setting."""
        model = params.get("target_model") or params.get("model")
        effort = params.get("effort")
        if reviewer_harness != "codex":
            return model, effort
        try:
            return adapter.launch_settings(model, effort)
        except LaunchSettingsError as exc:
            raise ProtocolError(ErrorCode.REFUSED, str(exc)) from exc

    def review_pass(
        self, params: dict[str, Any], *, caller_presence_id: str | None = None
    ) -> dict[str, Any]:
        try:
            raw_timeout = params.get("timeout", DEFAULT_REVIEW_TIMEOUT)
            timeout = parse_review_timeout(raw_timeout)
        except ValueError as exc:
            raise ProtocolError(ErrorCode.INVALID_REQUEST, str(exc)) from exc
        reviewer_harness = str(
            params.get("target_harness") or params["reviewer_harness"]
        )
        adapter = require_adapter(self.adapters, reviewer_harness)
        caller = self.callers.caller_presence(caller_presence_id)
        supervisor_harness, source_root, target_window = _review_origin(params, caller)
        wait_sync = bool(params.get("wait", False))
        model, effort = self._review_settings(reviewer_harness, adapter, params)

        request = _ReviewRequest(
            reviewer_harness=reviewer_harness,
            source_root=source_root,
            prompt=str(params.get("prompt", "")),
            model=model,
            effort=effort,
            include=tuple(params.get("paths") or ()),
            include_confirmed=bool(params.get("include_confirmed", False)),
            timeout=timeout,
        )

        try:
            if self.review_pass_runner is None and not wait_sync:
                if caller is not None:
                    with self.results.lock:
                        return self._start_bound_review(caller, request)
                return self._start_async_review_pass(
                    request,
                    supervisor_harness=supervisor_harness,
                )
            runner = self.review_pass_runner or partial(
                run_review_pass,
                staging_parent=self.staging_root,
                process_owner=self.process_owner,
            )
            result = runner(
                supervisor_harness=supervisor_harness,
                target_window=target_window,
                **vars(request),
            )
        except ReviewPassError as exc:
            raise ProtocolError(ErrorCode.REFUSED, str(exc)) from exc
        reply = _serialize_review_pass_result(result)
        reply.setdefault("pass_id", str(uuid.uuid7()))
        reply.setdefault("dispatch_id", str(uuid.uuid7()))
        reply.setdefault("status", "completed" if reply.get("ok") else "failed")
        self.results.store_review_result(reply)
        return reply
