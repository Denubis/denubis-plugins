"""Resolve request identity without taking a lock around dispatch or tmux I/O."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from denubis_supervision import schema
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.requests import Caller
from denubis_supervision.sessions import HARNESS_ENDPOINT_KIND

if TYPE_CHECKING:
    from collections.abc import Mapping

    from denubis_supervision.requests import Operation
    from denubis_supervision.sessions import Sessions
    from denubis_supervision.store import SupervisionStore
    from denubis_supervision.tmux import TmuxController


@dataclass
class CallerContext:
    """One request's identity, including the last candidate on a failed check."""

    presence_id: str | None = None

    def remember(self, presence_id: str | None) -> str | None:
        self.presence_id = presence_id
        return presence_id


@dataclass
class Callers:
    sessions: Sessions
    store: SupervisionStore
    tmux: TmuxController

    def resolve(
        self,
        supplied: str | None,
        params: Mapping[str, Any],
        row: Operation,
        context: CallerContext,
    ) -> str | None:
        """Choose identity sources before checking permission or forwarding fields."""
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
        try:
            upserted = self.sessions.register_presence(
                harness=harness,
                project_realpath=os.path.realpath(cwd) if cwd != "." else ".",
                tmux_pane=pane if isinstance(pane, str) else "",
                endpoint_kind=endpoint_kind,
                endpoint_addr=str(endpoint_addr) if endpoint_addr else None,
                vendor_session_id=str(vendor_id) if vendor_id else None,
            )
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return caller_presence_id
        return str(upserted["presence_id"])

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
                row = self.sessions.live_presence(
                    str(session["presence_id"]), allow_unverified=allow_unverified
                )
                return str(row["presence_id"]) if row is not None else None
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
        if found is None:
            return None
        if not membership.matches_presence(found):
            self.sessions.expire_presence(found, self.tmux)
            return None
        return str(found["presence_id"])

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
