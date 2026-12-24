"""Assemble the supervision components and route socket requests."""

from __future__ import annotations

from collections.abc import Mapping
from operator import attrgetter
from typing import TYPE_CHECKING, Any

from denubis_supervision import mail_text
from denubis_supervision.agy_dialogs import AgyDialogs
from denubis_supervision.approvals import Approvals, normalize_audit_request_ids
from denubis_supervision.binding import Binding
from denubis_supervision.callers import CallerContext, Callers
from denubis_supervision.delivery import stop_deadline
from denubis_supervision.dispatches import Dispatches
from denubis_supervision.events import EventContext, Events, hook_deadline
from denubis_supervision.health import Health
from denubis_supervision.listing import Listing
from denubis_supervision.mail import Mail, MailSource
from denubis_supervision.operation import Caller
from denubis_supervision.pending_requests import PendingRequests
from denubis_supervision.permission_holds import PermissionHolds
from denubis_supervision.process_owner import ProcessOwner
from denubis_supervision.protocol import ErrorCode, ProtocolError, Request, Response
from denubis_supervision.requests import OPERATIONS, UNKNOWN, reviewer_allowed
from denubis_supervision.review_pass import (
    BoundReviewer,
    spawn_bound_reviewer,
)
from denubis_supervision.review_runs import ReviewResults, ReviewRuns
from denubis_supervision.session_messages import SessionMessages
from denubis_supervision.sessions import (
    Sessions,
    generate_address,
)
from denubis_supervision.store import SupervisionStore
from denubis_supervision.store_memory import InMemoryStore
from denubis_supervision.store_postgres import PostgresStore
from denubis_supervision.tmux import TmuxController, pane_timeout
from denubis_supervision.workers import Workers

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path


__all__ = [
    "InMemoryStore",
    "PostgresStore",
    "SupervisionService",
    "SupervisionStore",
    "generate_address",
]

_AUTO_CALLER_KEYS = frozenset(
    {
        "caller_tmux_pane",
        "caller_vendor_session_id",
        "caller_endpoint_kind",
        "caller_endpoint_addr",
        "caller_cwd",
        "caller_pid",
    }
)
_CALLER_METADATA_KEYS = _AUTO_CALLER_KEYS | {
    "vendor_session_id",
    "tmux_pane",
    "caller_harness",
}
# The command then prints text, and never a sender's words as if they were its own.
_FOR_THE_HUMAN = {"reader": mail_text.HUMAN.address}


def _failure(request: Request, exc: Exception, context: CallerContext) -> Response:
    """Say why a request failed, to the human in a sentence without its name."""
    code, message, details = ErrorCode.INVALID_REQUEST, str(exc), {}
    if isinstance(exc, ProtocolError):
        code, message, details = exc.code, exc.message, exc.details
    elif not isinstance(exc, (KeyError, ValueError, TypeError)):
        code = ErrorCode.INTERNAL_ERROR
        message = f"internal error handling {request.method}: {exc}"
    elif not context.is_human:
        message = f"invalid parameters for {request.method}: {exc}"
    if context.is_human:
        details = {**details, **_FOR_THE_HUMAN}
    return Response.failure(request.request_id, code, message, details=details)


def _open_mail(
    store: SupervisionStore,
    adapters: dict[str, Any],
    events: Events,
    tmux: TmuxController,
) -> Mail | None:
    """Return mail, whose pings join the delivery of events, if there is a record."""
    if not isinstance(store, PostgresStore):
        return None
    source = MailSource(
        store=store.mail,
        adapters=adapters,
        can_wake=events.has_push_wake_endpoint,
        notify=events.delivery.notify,
        read_errors=store.read_errors,
    )
    events.delivery.also_tell(source)
    return Mail(store=store.mail, adapters=adapters, source=source, places=tmux.places)


class SupervisionService:
    """Resolve callers and dispatch requests to the components sharing this store."""

    def __init__(
        self,
        store: SupervisionStore,
        *,
        process_owner: ProcessOwner | None = None,
        socket_path: Path | None = None,
        daemon_epoch: int = 1,
        default_review_cap: int = 2,
        adapters: Mapping[str, Any] | None = None,
        review_pass_runner: Callable[..., Any] | None = None,
        permission_coordinator: Any | None = None,
        sync_push_wake: bool = False,
        tmux: TmuxController | None = None,
        bound_reviewer_spawner: Callable[..., BoundReviewer] = spawn_bound_reviewer,
        review_staging_root: Path | None = None,
        brain_root: Path | None = None,
        agy_parent_of: Callable[[str], str | None] = lambda _conversation: None,
    ) -> None:
        self.store = store
        self.adapters: dict[str, Any] = dict(adapters) if adapters is not None else {}
        self.permission_coordinator = permission_coordinator
        self._tmux = tmux if tmux is not None else TmuxController()
        self.process_owner = process_owner or ProcessOwner()
        self.socket_path = socket_path

        # Sessions and binding publish events. Delivery uses their completed context.
        self.events = Events(
            store=store,
            sync_push_wake=sync_push_wake,
            get_context=lambda: context,
            adapters=self.adapters,
            permission_coordinator=permission_coordinator,
        )

        self._mail = _open_mail(store, self.adapters, self.events, self._tmux)

        self.review_results = ReviewResults(
            store=store,
            events=self.events,
            tmux=self._tmux,
            process_owner=self.process_owner,
        )
        self.get_review_result = self.review_results.get_review_result

        self.sessions = Sessions(
            store=store,
            tmux=self._tmux,
            daemon_epoch=daemon_epoch,
            events=self.events,
            adapters=self.adapters,
            process_owner=self.process_owner,
            review_results=self.review_results,
            retire_vanished=self._retire_vanished,
            tell_of_mail=self._tell_of_mail,
        )
        self.start_supervisor_instance = self.sessions.start_supervisor_instance
        self.restart_supervisor = self.sessions.restart_supervisor
        self.reconcile_live_panes = self.sessions.reconcile_live_panes
        self.callers = Callers(
            sessions=self.sessions,
            store=store,
            tmux=self._tmux,
            events=self.events,
            process_owner=self.process_owner,
            parent_of=agy_parent_of,
        )
        self.register_presence = self.callers.register_presence
        self.binding = Binding(
            tmux=self._tmux,
            callers=self.callers,
            store=store,
            sessions=self.sessions,
            events=self.events,
            adapters=self.adapters,
            review_results=self.review_results,
        )
        self.workers = Workers(
            store=store,
            sessions=self.sessions,
            binding=self.binding,
            callers=self.callers,
            events=self.events,
            review_results=self.review_results,
            adapters=self.adapters,
            tmux=self._tmux,
        )
        self.retire_edge = self.workers.retire_edge
        self.start_daemon_epoch = self.binding.start_daemon_epoch
        self.restart_daemon = self.binding.restart_daemon
        self.bind_edge = self.binding.bind_edge
        self.grant_approval_mandate = self.binding.grant_approval_mandate
        self.session_messages = SessionMessages(
            store=store,
            sessions=self.sessions,
            adapters=self.adapters,
            brain_root=brain_root,
        )
        self.dispatches = Dispatches(
            store=store,
            binding=self.binding,
            sessions=self.sessions,
            events=self.events,
            adapters=self.adapters,
            default_review_cap=default_review_cap,
        )
        self.create_dispatch = self.dispatches.create_dispatch
        self.settle_dispatch = self.dispatches.settle_dispatch
        self.replay_dispatch = self.dispatches.replay_dispatch
        self.record_return = self.dispatches.record_return
        self.review_return = self.dispatches.review_return
        self.review_runs = ReviewRuns(
            store=store,
            results=self.review_results,
            tmux=self._tmux,
            process_owner=self.process_owner,
            sessions=self.sessions,
            callers=self.callers,
            binding=self.binding,
            dispatches=self.dispatches,
            adapters=self.adapters,
            review_pass_runner=review_pass_runner,
            spawner=bound_reviewer_spawner,
            staging_root=review_staging_root,
        )
        self.pending = PendingRequests(
            store=store,
            adapters=self.adapters,
            binding=self.binding,
            outages=self.events.outages,
            watch_result=self.events.watch_result,
            permission_coordinator=permission_coordinator,
        )
        self.permission_holds = PermissionHolds(
            permission_coordinator=permission_coordinator,
            callers=self.callers,
            binding=self.binding,
            sessions=self.sessions,
            events=self.events,
        )
        self.hold_permission_request = self.permission_holds.hold_permission_request
        self.agy_dialogs = AgyDialogs(
            callers=self.callers,
            binding=self.binding,
            sessions=self.sessions,
            events=self.events,
            adapters=self.adapters,
            pending=self.pending,
        )
        self.report_agy_pre_tool_use = self.agy_dialogs.report_agy_pre_tool_use
        self.report_agy_post_tool_use = self.agy_dialogs.report_agy_post_tool_use
        self.approvals = Approvals(
            permission_coordinator=permission_coordinator,
            store=store,
            binding=self.binding,
            sessions=self.sessions,
            events=self.events,
            adapters=self.adapters,
            pending=self.pending,
            answer_agy=self.agy_dialogs.answer_occurrence,
        )
        self.record_approval_decision = self.approvals.record_approval_decision
        self.list_human_approvals = self.approvals.list_human_approvals
        self.human_answer_approval = self.approvals.human_answer_approval
        self.health = Health(
            store=store,
            sessions=self.sessions,
            events=self.events,
            process_owner=self.process_owner,
            tmux=self._tmux,
        )
        self.check_environment = self.health.check_environment
        self.listing = Listing(
            store=store,
            sessions=self.sessions,
            events=self.events,
            adapters=self.adapters,
            pending=self.pending,
            review_results=self.review_results,
            binding=self.binding,
            agy_dialogs=self.agy_dialogs,
            tmux=self._tmux,
        )
        self.list_workers = self.listing.list_workers
        context = EventContext(
            approvals=self.approvals.list_human_approvals,
            audit_ids=normalize_audit_request_ids,
            pending=self.pending,
            callers=self.callers,
            siblings_waiting=self.listing.siblings_waiting,
            sessions=self.sessions,
            binding=self.binding,
            event_decision=self.approvals.event_decision,
            validate_presence_filter=self.approvals.validate_presence_filter,
        )
        self.events.connect()
        self.record_event = self.events.record_event
        self.wait_event = self.events.wait_event

    def _retire_vanished(self, edge_id: str) -> None:
        # Pane loss can trigger retirement only after the workers are built.
        self.workers.retire_vanished(edge_id)

    def _tell_of_mail(self, addresses: Sequence[str]) -> None:
        if self._mail is not None:
            self._mail.source.ping(addresses)

    @property
    def daemon_epoch(self) -> int:
        return self.sessions.daemon_epoch

    @property
    def mail(self) -> Mail:
        """Mail, or the refusal of its requests where there is no PostgreSQL record."""
        if self._mail is None:
            raise ProtocolError(ErrorCode.REFUSED, mail_text.NO_RECORD)
        return self._mail

    def doctor(self, *, repair: bool = False) -> dict[str, Any]:
        """Keep the RPC signature used in invalid-parameter replies."""
        return self.health.doctor(repair=repair)

    def check_mcp_permission(
        self, caller_presence_id: str | None, tool_name: str
    ) -> None:
        """Restrict mandate=review workers to supervision_return only."""
        if caller_presence_id is None:
            return
        active_edges = self.store.list_active_edges_for_supervisee(caller_presence_id)
        if any(edge["mandate"] == "review" for edge in active_edges) and (
            not reviewer_allowed(tool_name)
        ):
            raise ProtocolError(
                ErrorCode.MANDATE_VIOLATION,
                f"review-mandate worker may call only supervision_return, "
                f"not {tool_name}",
            )

    @property
    def rpc_verbs(self) -> tuple[str, ...]:
        """Return the verbs accepted by the request dispatcher."""
        return tuple(OPERATIONS)

    def _handle_ping(self) -> dict[str, Any]:
        return {"daemon_epoch": self.daemon_epoch, "status": "ok"}

    def _handle_status(self) -> dict[str, Any]:
        return {
            "daemon_epoch": self.daemon_epoch,
            "presences": self.store.list_active_presences(),
            "supervisor_instances": self.store.list_active_supervisor_instances(),
            "active_edges": self.store.list_active_edges(),
            "wake_failures": self.events.delivery.failures(),
        }

    def _handle_restart_daemon(self) -> dict[str, Any]:
        return {"daemon_epoch": self.restart_daemon()}

    def _dispatch_rpc(
        self,
        method: str,
        params: dict[str, Any],
        *,
        caller_presence_id: str | None = None,
    ) -> dict[str, Any]:
        row = OPERATIONS.get(method)
        if row is None:
            raise ProtocolError(ErrorCode.INVALID_REQUEST, f"unknown method: {method}")
        handler = attrgetter(row.handler)(self)
        if row.arguments == "none":
            return handler()
        if row.arguments == "caller":
            return handler(caller_presence_id)
        if row.arguments == "mapping":
            if row.pass_caller:
                return handler(params, caller_presence_id=caller_presence_id)
            return handler(params)
        if row.pass_caller:
            return handler(**params, caller_presence_id=caller_presence_id)
        return handler(**params)

    def handle_request_with_context(
        self, request: Request
    ) -> tuple[Response, str | None]:
        """Handle one decoded Request and return (Response, resolved_presence_id)."""
        context = CallerContext()
        token = hook_deadline.set(stop_deadline())
        row = OPERATIONS.get(request.method, UNKNOWN)
        budget = pane_timeout.set(row.pane_timeout)
        try:
            caller_id = self.callers.resolve(
                request.caller_presence_id, request.params, row, context
            )
            self.check_mcp_permission(context.presence_id, request.method)
            excluded = (
                _AUTO_CALLER_KEYS if row.forward_identity else _CALLER_METADATA_KEYS
            )
            dispatch_params = {
                key: value
                for key, value in request.params.items()
                if key not in excluded
            }
            pane = request.params.get("caller_tmux_pane")
            if pane and caller_id is None and row.fallback_pane:
                dispatch_params.setdefault("tmux_pane", pane)
            result = self._dispatch_rpc(
                request.method, dispatch_params, caller_presence_id=caller_id
            )
            resolved_out = (
                str(result["presence_id"])
                if row.caller is not Caller.EXISTING_TARGET
                and isinstance(result, Mapping)
                and isinstance(result.get("presence_id"), str)
                else context.presence_id
            )
            if context.is_human:
                result = {**result, **_FOR_THE_HUMAN}
            return Response.success(request.request_id, result), resolved_out
        except Exception as exc:
            return _failure(request, exc, context), context.presence_id
        finally:
            pane_timeout.reset(budget)
            hook_deadline.reset(token)

    def handle_request(self, request: Request) -> Response:
        """Handle one decoded protocol Request and return a Response."""
        return self.handle_request_with_context(request)[0]
