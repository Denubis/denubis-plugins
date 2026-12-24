"""Resolve request identity without taking a lock around dispatch or tmux I/O."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Any

from denubis_supervision import mail_text, schema
from denubis_supervision.delivery import caller_gone, stop_deadline
from denubis_supervision.events import hook_deadline
from denubis_supervision.mail_caller import (
    HUMAN,
    calling_process,
    find_caller,
    shares_codex_server,
)
from denubis_supervision.operation import Caller
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.requests import OPERATIONS, UNKNOWN
from denubis_supervision.sessions import HARNESS_ENDPOINT_KIND, Registration
from denubis_supervision.tmux import pane_timeout

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from denubis_supervision.events import Events
    from denubis_supervision.operation import Operation
    from denubis_supervision.process_owner import ProcessOwner
    from denubis_supervision.protocol import Request
    from denubis_supervision.sessions import Sessions
    from denubis_supervision.store import SupervisionStore
    from denubis_supervision.tmux import TmuxController

SUB_AGENT = "a sub-agent's conversation is not its pane's session"
INSIDE_A_SESSION = (
    "a program that runs inside another agent's session cannot register its pane"
)


@dataclass
class CallerContext:
    """One request's identity, including the last candidate on a failed check.

    The human has no registration, so for them `presence_id` stays None.
    """

    presence_id: str | None = None
    is_human: bool = False

    def remember(self, presence_id: str | None) -> str | None:
        self.presence_id = presence_id
        return presence_id


@dataclass
class Callers:
    sessions: Sessions
    store: SupervisionStore
    tmux: TmuxController
    events: Events
    process_owner: ProcessOwner
    # The parent of an Antigravity conversation, "" for none, None for unknown.
    parent_of: Callable[[str], str | None]

    def resolve(
        self,
        supplied: str | None,
        params: Mapping[str, Any],
        row: Operation,
        context: CallerContext,
    ) -> str | None:
        """Choose identity sources before checking permission or forwarding fields."""
        if (
            row.caller is Caller.CALLING_PROCESS
            or params.get("caller_tmux_pane")
            or params.get("tmux_pane")
            or params.get("caller_vendor_session_id")
            or params.get("vendor_session_id")
            or params.get("registration")
        ):
            self._refuse_shared_server()
        if row.caller is Caller.CALLING_PROCESS:
            return self._calling(params, context)
        if row.caller is Caller.BEST_EFFORT and supplied:
            return context.remember(supplied)
        if row.caller is Caller.REGISTER_IF_KNOWN:
            supplied = context.remember(self._register(params, supplied))
            session = params.get("vendor_session_id")
            pane = params.get("tmux_pane")
        else:
            # A target's details must never register or replace the caller.
            session = params.get("caller_vendor_session_id") or params.get(
                "vendor_session_id"
            )
            pane = params.get("caller_tmux_pane") or params.get("tmux_pane")

        if row.caller is Caller.BEST_EFFORT:
            resolved = self._best_effort(session, pane)
        elif row.caller is Caller.CONFIRMED:
            resolved = self._confirmed(supplied, session, pane)
        else:
            resolved = self.resolve_presence_id(
                supplied, session, pane, allow_unverified=row.read_only
            )
        return context.remember(resolved)

    @staticmethod
    def _refuse_shared_server() -> None:
        pid = calling_process.get()
        if pid is not None and shares_codex_server(pid):
            raise ProtocolError(ErrorCode.REFUSED, mail_text.PLAIN_CODEX)

    def _calling(self, params: Mapping[str, Any], context: CallerContext) -> str:
        presence = self.calling_session()
        if presence is None:
            context.is_human = _in_the_humans_terminal()
            if context.is_human:
                return HUMAN
            raise ProtocolError(ErrorCode.REFUSED, mail_text.NO_ADDRESS)
        presence_id = str(presence["presence_id"])
        context.remember(presence_id)
        server = params.get("caller_endpoint_addr")
        if (
            server
            and server != presence["endpoint_addr"]
            and _reports_its_conversation(presence, params)
        ):
            self.store.update_presence(presence_id, endpoint_addr=str(server))
            self.events.resume_wakes(presence_id)
        return presence_id

    def calling_session(self) -> dict[str, Any] | None:
        """Find the session that the calling process runs in. Change nothing.

        That is the nearest session whose pane, or whose Codex server that the service
        started, is among the parents of the process, if no other agent program is
        nearer. A window opened with plain `codex` is no session.
        """
        pid = calling_process.get()
        if pid is None or shares_codex_server(pid):
            return None
        caller = find_caller(pid)
        if caller is None:
            return None
        found = self._session_above(caller.lineage)
        if found is None or found["harness"] != caller.writer:
            return None
        # The number of a caller that has gone may by now be another process's.
        return None if caller_gone.get()() else found

    def speaks_for(
        self, named: Mapping[str, Any] | None, presence_id: str, deadline: float
    ) -> bool:
        """Whether a hook runs in the session that it names, which is this one.

        `named` holds its pane and conversation, or is None when it names no session.
        """
        if named is None:
            return False
        left = max(0.001, deadline - monotonic())
        with pane_timeout.set(min(left, pane_timeout.get())):
            caller = self.calling_session()
        return (
            caller is not None
            and caller["presence_id"] == presence_id
            and caller["vendor_session_id"] == named["vendor_session_id"]
            and named["tmux_pane"] in ("", caller["tmux_pane"])
        )

    def _refuse_inside_a_session(self, told: Registration) -> None:
        """Refuse a pane to a program that runs inside the session of that pane.

        A helper that runs `codexw --version` in its shell would otherwise take the
        pane from its own session.
        """
        pid = calling_process.get()
        caller = None if pid is None else find_caller(pid)
        outside = () if caller is None else caller.started_inside(told.harness)
        session = self._session_above(outside) if outside else None
        if session is not None and session["tmux_pane"] == told.tmux_pane:
            raise ProtocolError(ErrorCode.REFUSED, INSIDE_A_SESSION)

    def _session_above(
        self, lineage: tuple[tuple[int, int], ...]
    ) -> dict[str, Any] | None:
        active = self.store.list_active_presences()
        parents = [pid for pid, _start_time in lineage[1:]]
        for (pid, start_time), parent in zip(lineage, [*parents, 0], strict=True):
            owned = self.process_owner.presence_of(pid, start_time)
            for presence in active:
                # The record has no start time for a pane's process. A process that
                # took its number later does not stand below the pane's tmux server.
                in_pane = (
                    pid == presence["pid"] and parent == presence["tmux_server_pid"]
                )
                if (in_pane or owned == presence["presence_id"]) and self._pane_lives(
                    presence
                ):
                    return presence
        return None

    def _pane_lives(self, presence: Mapping[str, Any]) -> bool:
        """Whether tmux names the recorded process for the pane, in whichever window.

        Under `remain-on-exit` it goes on naming a process that has ended.
        """
        pane = self.sessions.observe_tmux_pane(str(presence["tmux_pane"]), self.tmux)
        return pane is not None and (pane.server_pid, pane.pane_pid) == (
            presence["tmux_server_pid"],
            presence["pid"],
        )

    def keeps_route(self, request: Request, presence_id: str) -> bool:
        """Whether a request may leave its server address and token with a session.

        A sub-agent's shell reports its own conversation, whose route is not its
        session's.
        """
        if OPERATIONS.get(request.method, UNKNOWN).caller is not Caller.CALLING_PROCESS:
            return True
        presence = self.store.get_presence(presence_id)
        return presence is not None and _reports_its_conversation(
            presence, request.params
        )

    def register_presence(
        self,
        *,
        harness: str,
        project_realpath: str,
        tmux_server_pid: int | None = None,
        tmux_window: str | None = None,
        tmux_pane: str,
        pid: int | None = None,
        endpoint_kind: str = "none",
        endpoint_addr: str | None = None,
        vendor_session_id: str | None = None,
        source: str | None = None,
        capabilities: list[str] | None = None,
    ) -> dict[str, Any]:
        """Register the session that a request names.

        `source` is the program's reason for a start: `startup`, `resume`, `clear`,
        `compact` or `fork`. Antigravity gives none. A hook below a server that the
        service started knows no pane and sends an empty one.

        `mail_waiting` in the answer is the text for a conversation that was begun
        before and has open mail. A clear begins a new one, which has none.
        """
        # Older clients also supplied window and pane PID. Always observe both.
        del tmux_window, pid
        clears = source == "clear"
        caller = self.calling_session() if clears or not tmux_pane else None
        if not tmux_pane and caller is not None:
            tmux_pane = str(caller["tmux_pane"])
            if not endpoint_addr:
                # Nor does it know the address of that server.
                endpoint_kind = str(caller["endpoint_kind"])
                endpoint_addr = caller["endpoint_addr"]
        told = Registration(
            harness=harness,
            project_realpath=project_realpath,
            tmux_server_pid=tmux_server_pid,
            tmux_pane=tmux_pane,
            endpoint_kind=endpoint_kind,
            endpoint_addr=endpoint_addr,
            vendor_session_id=vendor_session_id,
            capabilities=capabilities or (),
            server_is_new=harness == "agy",
        )
        self._refuse_inside_a_session(told)
        if harness == "agy" and source is None:
            return self._start_antigravity(told)
        return self.sessions.register_presence(
            told,
            # A clear that comes from elsewhere ends no conversation of this pane.
            cleared=str(caller["presence_id"]) if clears and caller else None,
            answer=None if source is None or clears else self._mail_at_start,
        )

    def _start_antigravity(self, told: Registration) -> dict[str, Any]:
        registered = self._register_unexplained(told)
        if registered is None:
            raise ProtocolError(ErrorCode.REFUSED, SUB_AGENT)
        # A sub-agent's start returns its session, whose conversation goes on.
        if registered["vendor_session_id"] == told.vendor_session_id:
            # The hook adds no text to the conversation, so its next stop tells.
            self.events.delivery.tell_again(
                str(registered["presence_id"]), hook_deadline.get()
            )
        return registered

    def _mail_at_start(
        self, told: Registration, registered: Mapping[str, Any]
    ) -> dict[str, str]:
        """Return what the answer to a start hook holds beside the registration."""
        named = {
            "tmux_pane": told.tmux_pane,
            "vendor_session_id": told.vendor_session_id,
        }
        text = self.events.delivery.collect_at_start(
            str(registered["presence_id"]),
            hook_deadline.get() or stop_deadline(),
            partial(self.speaks_for, named),
        )
        return {"mail_waiting": text} if text else {}

    def _register_unexplained(
        self, told: Registration, *, by_command: bool = False
    ) -> dict[str, Any] | None:
        """Register a conversation of which nobody says why it began.

        Antigravity gives no reason for a start, and a command only names the
        conversation of its shell. One that is new in its pane counts as a clear, if
        the pane's own session names it. A command of an ended one changes nothing.

        For Antigravity, a sub-agent's changes nothing either, so a pane without a
        registration then still has none. An unknown one is taken by a registration
        that has no conversation. Another keeps its own, but this may be a clear:
        until the next stop in the pane tells, nothing is pushed into it.
        """
        conversation = told.vendor_session_id
        kept = self._running_in_pane(told)
        known = None if kept is None else kept["vendor_session_id"]
        if not conversation or conversation == known:
            return self.sessions.register_presence(told)
        if kept and by_command and self._is_over(told.harness, conversation):
            return kept
        if told.harness == "agy":
            parent = self.parent_of(conversation)
            if parent:
                return kept
            if parent is None and kept and known:
                self.events.hold_pushes(str(kept["presence_id"]), conversation)
                return kept
        caller = self.calling_session()
        return self.sessions.register_presence(
            told, cleared=str(caller["presence_id"]) if caller else None
        )

    def _is_over(self, harness: str, conversation: str) -> bool:
        """Whether a conversation that is new in its pane has ended before.

        A stop or a command that names one does not take the pane back: Codex
        completes a turn that ran when its window was given a new conversation, and
        a shell can outlive a clear.
        """
        return self.store.addresses.has_ended(harness, conversation)

    def _running_in_pane(self, told: Registration) -> dict[str, Any] | None:
        """Return the registration of the program that runs in this pane now."""
        seen = self.sessions.require_tmux_pane(told.tmux_pane)
        if told.tmux_server_pid not in (None, seen.server_pid):
            return None
        found = self.store.find_active_presence(
            tmux_pane=seen.pane_id, tmux_server_pid=seen.server_pid
        )
        same = found is not None and (found["harness"], found["pid"]) == (
            told.harness,
            seen.pane_pid,
        )
        return found if same else None

    def take_missed_clear(self, registration: Mapping[str, Any]) -> str | None:
        """Register the conversation that a stop reports, if a clear began it unseen.

        Return the new registration. None when this conversation is the registered
        one, as at nearly every stop, when the stop comes from outside the pane, or
        when this conversation has ended. A sub-agent's stop is refused.
        """
        pane = registration["tmux_pane"]
        conversation = registration["vendor_session_id"]
        if any(
            row["vendor_session_id"] == conversation and pane in ("", row["tmux_pane"])
            for row in self.store.list_active_presences()
        ):
            return None
        caller = self.calling_session()
        if caller is None or pane not in ("", caller["tmux_pane"]):
            return None
        if self._is_over(registration["harness"], conversation):
            return None
        if registration["harness"] == "agy" and self.parent_of(conversation):
            self.events.release_pushes(str(caller["presence_id"]), conversation)
            raise ProtocolError(ErrorCode.REFUSED, SUB_AGENT)
        registered = self.register_presence(**registration, source="clear")
        presence_id = str(registered["presence_id"])
        # Or it was resumed unseen, and nothing told it then of its open mail.
        self.events.delivery.tell_again(presence_id, hook_deadline.get())
        return presence_id

    def _best_effort(self, session: str | None, pane: str | None) -> str | None:
        if session:
            presence = self.store.find_active_presence(vendor_session_id=session)
            if presence:
                return str(presence["presence_id"])
        if not pane:
            return None
        try:
            return self._confirmed(None, None, pane)
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return None

    def _confirmed(
        self, caller: str | None, session: str | None, pane: str | None
    ) -> str | None:
        presence = None
        if caller:
            presence = self.store.get_presence(caller)
        elif session:
            presence = self.store.find_active_presence(vendor_session_id=str(session))
        if not caller and presence is None and pane:
            observed = self.sessions.require_tmux_pane(str(pane))
            presence = self.store.find_active_presence(
                tmux_pane=str(pane), tmux_server_pid=observed.server_pid
            )
        if (
            presence
            and not presence["ended_at"]
            and self.sessions.presence_confirmed(presence, self.tmux)
        ):
            return str(presence["presence_id"])
        return None

    def _register(
        self,
        params: Mapping[str, Any],
        caller_presence_id: str | None,
    ) -> str | None:
        harness = params.get("caller_harness")
        pane = params.get("caller_tmux_pane")
        vendor_id = params.get("caller_vendor_session_id")
        endpoint_addr = params.get("caller_endpoint_addr")
        if not isinstance(harness, str) or harness not in schema.HARNESSES:
            return caller_presence_id
        if not isinstance(pane, str) and not any((vendor_id, endpoint_addr)):
            return caller_presence_id
        endpoint_kind = str(
            params.get("caller_endpoint_kind")
            or HARNESS_ENDPOINT_KIND.get(harness, "none")
        )
        cwd = str(params.get("caller_cwd") or ".")
        told = Registration(
            harness=harness,
            project_realpath=os.path.realpath(cwd) if cwd != "." else ".",
            tmux_pane=pane if isinstance(pane, str) else "",
            endpoint_kind=endpoint_kind,
            endpoint_addr=str(endpoint_addr) if endpoint_addr else None,
            vendor_session_id=str(vendor_id) if vendor_id else None,
        )
        self._refuse_inside_a_session(told)
        try:
            registered = self._register_unexplained(told, by_command=True)
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return caller_presence_id
        return str(registered["presence_id"]) if registered else caller_presence_id

    def resolve_presence_id(
        self,
        presence_id: str | None,
        vendor_session_id: str | None = None,
        tmux_pane: str | None = None,
        *,
        allow_unverified: bool = False,
    ) -> str | None:
        if presence_id:
            presence = self.sessions.require_live_presence(
                presence_id, allow_unverified=allow_unverified
            )
            return str(presence["presence_id"])
        if vendor_session_id:
            session = self.store.find_active_presence(
                vendor_session_id=vendor_session_id
            )
            if session is not None:
                now = self.sessions.registration_now(
                    session, self.tmux, allow_unverified=allow_unverified
                )
                return str(now["presence_id"]) if now is not None else None
        try:
            membership = (
                self.sessions.observe_tmux_pane(tmux_pane, self.tmux)
                if tmux_pane
                else None
            )
        except ProtocolError as exc:
            if not allow_unverified or exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            membership = None
        if membership is None:
            return None
        found = self.store.find_active_presence(
            tmux_pane=membership.pane_id, tmux_server_pid=membership.server_pid
        )
        if found is not None:
            found = self.sessions.registration_now(
                found, self.tmux, allow_unverified=allow_unverified
            )
        return str(found["presence_id"]) if found is not None else None

    def caller_presence(self, caller_presence_id: str | None) -> dict[str, Any] | None:
        if caller_presence_id is None:
            return None
        return self.sessions.require_live_presence(caller_presence_id)

    def ensure_supervisor_presence(
        self,
        *,
        caller_presence_id: str | None,
        params: Mapping[str, Any],
        default_cwd: str,
    ) -> dict[str, Any] | None:
        caller = self.caller_presence(caller_presence_id)
        if caller is not None:
            return caller
        tmux_pane = params.get("tmux_pane")
        if not tmux_pane:
            return None
        raw_harness = str(params.get("caller_harness") or "agy")
        harness = raw_harness if raw_harness in schema.HARNESSES else "agy"
        return self.sessions.register_presence(
            Registration(
                harness=harness,
                project_realpath=default_cwd,
                tmux_pane=str(tmux_pane),
                vendor_session_id=(
                    str(params["vendor_session_id"])
                    if params.get("vendor_session_id")
                    else None
                ),
                endpoint_kind=HARNESS_ENDPOINT_KIND.get(harness, "none"),
            )
        )


def _in_the_humans_terminal() -> bool:
    """Whether the calling process has a terminal and no agent program above it."""
    pid = calling_process.get()
    caller = None if pid is None else find_caller(pid)
    if caller is None or caller.writer != HUMAN:
        return False
    # The number of a caller that has gone may by now be another process's.
    return not caller_gone.get()()


def _reports_its_conversation(
    presence: Mapping[str, Any], params: Mapping[str, Any]
) -> bool:
    """Whether an Antigravity command names the conversation of its session."""
    conversation = params.get("caller_vendor_session_id")
    return (
        presence["harness"] == "agy"
        and bool(conversation)
        and conversation == presence["vendor_session_id"]
    )
