"""Launch workers, control their sessions and retire their links."""

from __future__ import annotations

import inspect
import logging
import os
import tempfile
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.adapters.base import (
    adapter_result_to_dict,
    require_adapter,
)
from denubis_supervision.protocol import ErrorCode, ProtocolError
from denubis_supervision.sessions import (
    HARNESS_ENDPOINT_KIND,
    Registration,
    Sessions,
    presence_status,
)
from denubis_supervision.store import SupervisionStore, now_iso
from denubis_supervision.tmux import TmuxController, TmuxError

if TYPE_CHECKING:
    from denubis_supervision.binding import Binding
    from denubis_supervision.callers import Callers
    from denubis_supervision.events import Events
    from denubis_supervision.review_runs import ReviewResults


_LOGGER = logging.getLogger(__name__)


def _requires_keyword_param(fn: Any, name: str) -> bool:
    try:
        param = inspect.signature(fn).parameters.get(name)
    except TypeError, ValueError:
        return False
    return param is not None and param.default is inspect.Parameter.empty


@dataclass(frozen=True)
class _Spawn:
    harness: str
    cwd: str
    adapter: Any
    caller: Mapping[str, Any] | None
    instance: Mapping[str, Any] | None


@dataclass(kw_only=True, eq=False)
class Workers:
    store: SupervisionStore
    sessions: Sessions
    binding: Binding
    callers: Callers
    events: Events
    review_results: ReviewResults
    adapters: Mapping[str, Any]
    tmux: TmuxController

    def retire_vanished(self, edge_id: str) -> None:
        try:
            self.retire_edge(edge_id, kill_pane=False, reason="pane_gone")
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            # The binding is stale even when the other pane is unobservable.
            self._record_edge_retirement(edge_id, "pane_gone")

    def _require_edge_and_supervisee(
        self, edge_id: str
    ) -> tuple[dict[str, Any], dict[str, Any], Any]:
        edge = self.binding.require_active_edge(edge_id)
        presence = self.sessions.require_live_presence(
            str(edge["supervisee_presence_id"])
        )
        adapter = require_adapter(self.adapters, str(presence["harness"]))
        return edge, presence, adapter

    def _register_spawned_worker(
        self,
        *,
        spawn: _Spawn,
        pane_id: str,
        socket_path: Path | str | None,
        vendor_session_id: str | None = None,
    ) -> dict[str, Any]:
        harness, cwd, adapter = spawn.harness, spawn.cwd, spawn.adapter
        endpoint_addr = (
            str(socket_path) if harness == "codex" and socket_path is not None else None
        )
        raw_caps = getattr(adapter, "capabilities", ())
        capabilities = sorted(
            c.value if hasattr(c, "value") else str(c) for c in raw_caps
        )
        return self.sessions.register_presence(
            Registration(
                harness=harness,
                project_realpath=cwd,
                tmux_pane=pane_id,
                endpoint_kind=HARNESS_ENDPOINT_KIND.get(harness, "none"),
                endpoint_addr=endpoint_addr,
                vendor_session_id=vendor_session_id,
                capabilities=capabilities,
            )
        )

    def _build_spawn_kwargs(
        self,
        params: Mapping[str, Any],
        *,
        harness: str,
        cwd: str,
        allow_agy_auto: bool,
        adapter: Any,
    ) -> dict[str, Any]:
        spawn_kwargs: dict[str, Any] = {
            "cwd": cwd,
            "model": params.get("model"),
            "effort": params.get("effort"),
        }
        for opt_key in ("env", "sandbox", "socket_path"):
            if opt_key in params and params[opt_key] is not None:
                spawn_kwargs[opt_key] = params[opt_key]
        if allow_agy_auto and harness == "agy":
            spawn_kwargs["allow_agy_auto"] = True
        if "socket_path" not in spawn_kwargs and _requires_keyword_param(
            adapter.spawn, "socket_path"
        ):
            spawn_kwargs["socket_path"] = (
                Path(tempfile.gettempdir())
                / "denubis-codex-sockets"
                / f"codex-{uuid.uuid7()}.sock"
            )
        return spawn_kwargs

    def handle_spawn_worker(
        self,
        params: dict[str, Any],
        *,
        caller_presence_id: str | None = None,
    ) -> dict[str, Any]:
        harness = str(params["harness"])
        cwd = str(params["cwd"])
        allow_agy_auto = bool(params.get("allow_agy_auto", False))
        adapter = require_adapter(self.adapters, harness)
        caller = self.callers.ensure_supervisor_presence(
            caller_presence_id=caller_presence_id, params=params, default_cwd=cwd
        )
        instance = (
            self.sessions.ensure_supervisor_instance(str(caller["presence_id"]))
            if caller is not None
            else None
        )
        target_window = str(
            params.get("target_window")
            or (caller["tmux_window"] if caller is not None else "")
        )
        spawn_kwargs = self._build_spawn_kwargs(
            params,
            harness=harness,
            cwd=cwd,
            allow_agy_auto=allow_agy_auto,
            adapter=adapter,
        )
        result_dict = adapter_result_to_dict(
            adapter.spawn(target_window, **spawn_kwargs)
        )
        if result_dict.get("ok"):
            self._attach_spawn_presence(
                result_dict,
                spawn=_Spawn(harness, cwd, adapter, caller, instance),
                params=params,
                spawn_kwargs=spawn_kwargs,
            )
            if (
                caller
                and result_dict.get("pane_id")
                and target_window == caller["tmux_window"]
            ):
                try:
                    if self.sessions.presence_confirmed(caller, self.tmux):
                        self.tmux.layout_workers(
                            target_window, caller["tmux_pane"], result_dict["pane_id"]
                        )
                except (ProtocolError, TmuxError, OSError) as exc:
                    _LOGGER.warning("worker layout failed: %s", exc)
        return result_dict

    def _attach_spawn_presence(
        self,
        result_dict: dict[str, Any],
        *,
        spawn: _Spawn,
        params: Mapping[str, Any],
        spawn_kwargs: Mapping[str, Any],
    ) -> None:
        harness, cwd, caller, instance = (
            spawn.harness,
            spawn.cwd,
            spawn.caller,
            spawn.instance,
        )
        raw_payload = result_dict.get("payload")
        payload = raw_payload if isinstance(raw_payload, Mapping) else {}
        pane_id = payload.get("pane_id") or result_dict.get("pane_id")
        socket_path = payload.get("socket_path") or spawn_kwargs.get("socket_path")
        raw_thread_id = payload.get("thread_id")
        vendor_session_id = str(raw_thread_id) if raw_thread_id else None
        if pane_id:
            try:
                worker = self._register_spawned_worker(
                    spawn=spawn,
                    pane_id=str(pane_id),
                    socket_path=socket_path,
                    vendor_session_id=vendor_session_id,
                )
            except ProtocolError as exc:
                cleanup_errors = self._retire_supervisee_runtime(
                    {
                        "harness": harness,
                        "tmux_pane": str(pane_id),
                        "endpoint_addr": socket_path,
                    },
                    kill_pane=True,
                )
                if cleanup_errors:
                    exc.details["cleanup_errors"] = cleanup_errors
                raise
            result_dict["pane_id"] = str(pane_id)
            result_dict["supervisee_presence_id"] = str(worker["presence_id"])
        if socket_path is not None:
            result_dict["socket_path"] = str(socket_path)
        result_dict["cwd"] = cwd
        if params.get("model") is not None:
            result_dict["model"] = params.get("model")
        if params.get("effort") is not None:
            result_dict["effort"] = params.get("effort")
        if caller is not None:
            result_dict["supervisor_presence_id"] = str(caller["presence_id"])
        if instance is not None:
            result_dict["instance_id"] = str(instance["instance_id"])

    def handle_new_session(self, params: dict[str, Any]) -> dict[str, Any]:
        _edge, presence, adapter = self._require_edge_and_supervisee(params["edge_id"])
        result = adapter.new(
            presence,
            cwd=str(params["cwd"]),
            model=params.get("model"),
            effort=params.get("effort"),
        )
        res_dict = adapter_result_to_dict(result)
        payload = res_dict.get("payload")
        if res_dict.get("ok"):
            named = payload if isinstance(payload, Mapping) else {}
            new_tid = named.get("thread_id") or named.get("vendor_session_id")
            pane = self.sessions.require_tmux_pane(presence["tmux_pane"])
            if not pane.matches_presence(presence | {"pid": pane.pane_pid}):
                raise ProtocolError(ErrorCode.EDGE_EXPIRED, "worker pane changed")
            # A Codex server outlives its window. The others end with their program.
            keeps_server = presence["harness"] == "codex"
            self.sessions.begin_conversation(
                str(presence["presence_id"]),
                new_tid or None,
                pid=pane.pane_pid,
                project_realpath=os.path.realpath(str(params["cwd"])),
                endpoint_addr=presence["endpoint_addr"] if keeps_server else None,
            )
        return res_dict

    def handle_steer_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        _edge, presence, adapter = self._require_edge_and_supervisee(params["edge_id"])
        result = adapter.steer(presence, message=str(params["message"]))
        return adapter_result_to_dict(result)

    def _retire_via_adapter(
        self, retire_fn: Any, presence: dict[str, Any], *, kill_pane: bool
    ) -> list[str]:
        try:
            sig = inspect.signature(retire_fn)
            accepts_kill = "kill_pane" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            )
        except TypeError, ValueError:
            accepts_kill = False
        try:
            res = (
                retire_fn(presence, kill_pane=kill_pane)
                if accepts_kill
                else retire_fn(presence)
            )
        except Exception as exc:
            return [str(exc)]
        payload = getattr(res, "payload", None)
        if isinstance(payload, Mapping) and isinstance(
            payload.get("cleanup_errors"), list
        ):
            return [str(e) for e in payload["cleanup_errors"]]
        if not getattr(res, "ok", True):
            return [str(getattr(res, "message", None) or "retire cleanup failed")]
        return []

    def _retire_supervisee_runtime(
        self, presence: dict[str, Any] | None, *, kill_pane: bool
    ) -> list[str]:
        if presence is None:
            return []
        adapter = self.adapters.get(str(presence["harness"]))
        retire_fn = getattr(adapter, "retire", None)
        if callable(retire_fn):
            return self._retire_via_adapter(retire_fn, presence, kill_pane=kill_pane)
        pane_id = presence.get("tmux_pane")
        if kill_pane and isinstance(pane_id, str) and pane_id:
            try:
                self.tmux.kill_pane(pane_id)
            except (TmuxError, OSError) as exc:
                return [f"kill_pane {pane_id} failed: {exc}"]
        return []

    def _confirm_retiring_pane(
        self, presence: Mapping[str, Any] | None, edge_id: str
    ) -> bool:
        if presence is None or presence["ended_at"] is not None:
            return False
        now = self.sessions.registration_now(presence, self.tmux, keep_edge=edge_id)
        return now is not None and now["presence_id"] == presence["presence_id"]

    def _is_taken_over(self, presence: Mapping[str, Any] | None) -> bool:
        """Whether another registration has the pane now, and with it what runs there.

        That is the same session after a move or a clear, or another one.
        """
        if presence is None:
            return False
        now = self.store.find_active_presence(
            tmux_server_pid=presence["tmux_server_pid"], tmux_pane=presence["tmux_pane"]
        )
        return now is not None and now["presence_id"] != presence["presence_id"]

    def _end_presence_after_pane_close(self, presence: Mapping[str, Any]) -> list[str]:
        try:
            status = presence_status(presence, self.tmux)
        except ProtocolError as exc:
            if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
                raise
            return [exc.message]
        if status in {"live", "moved", "identity-mismatch"}:
            return [f"pane {presence['tmux_pane']} is still open"]
        if not presence["ended_at"]:
            self.store.end_review_presence(str(presence["presence_id"]), now_iso())
        return []

    def _record_edge_retirement(self, edge_id: str, reason: str) -> None:
        self.store.retire_edge(edge_id, now_iso(), reason)
        self.events.notify_change()

    def retire_edge(
        self,
        edge_id: str,
        *,
        kill_pane: bool = True,
        reason: str = "human_retired",
    ) -> dict[str, Any]:
        """Retire an edge, stop its watcher/server, and optionally kill its pane."""
        edge = self.store.get_edge(edge_id)
        if edge is None:
            raise ProtocolError(ErrorCode.NOT_FOUND, f"edge not found: {edge_id}")
        start = (
            self.events.bound_review_start(edge_id)
            if edge["mandate"] == "review"
            else None
        )
        if start is not None:
            cleanup_errors = self.review_results.finish_bound_review(
                start,
                self.review_results.failed_bound_review(
                    "crash" if reason == "pane_gone" else "refused", reason
                ),
            )
            result = {
                "ok": not cleanup_errors,
                "edge_id": edge_id,
                "retired": True,
                "pane_id": start["payload_json"]["review"]["pane_id"],
            }
            if cleanup_errors:
                result["cleanup_errors"] = cleanup_errors
            return result
        presence = self.store.get_presence(str(edge["supervisee_presence_id"]))
        confirmed = self._confirm_retiring_pane(presence, edge_id)
        with self.binding.binding_lock(edge["supervisee_presence_id"]):
            self._record_edge_retirement(edge_id, reason)
        pane_id = (
            str(presence["tmux_pane"])
            if presence is not None and presence.get("tmux_pane")
            else None
        )
        remaining = self.store.list_active_edges_for_supervisee(
            str(edge["supervisee_presence_id"])
        )
        if remaining:
            self.binding.watch_binding(remaining[0])
            return {
                "ok": True,
                "edge_id": edge_id,
                "retired": True,
                "pane_id": pane_id,
                "runtime_retained": True,
            }
        closing_pane = kill_pane and confirmed
        cleanup_errors = (
            []
            if self._is_taken_over(presence)
            else self._retire_supervisee_runtime(presence, kill_pane=closing_pane)
        )
        if kill_pane and presence is not None and not cleanup_errors:
            cleanup_errors.extend(self._end_presence_after_pane_close(presence))
        result: dict[str, Any] = {
            "ok": len(cleanup_errors) == 0,
            "edge_id": edge_id,
            "retired": True,
            "pane_id": pane_id,
        }
        if cleanup_errors:
            result["cleanup_errors"] = cleanup_errors
        return result

    def handle_retire_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.retire_edge(
            str(params["edge_id"]),
            kill_pane=bool(params.get("kill_pane", True)),
            reason=str(params.get("reason") or "human_retired"),
        )

    def handle_interrupt_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        _edge, presence, adapter = self._require_edge_and_supervisee(params["edge_id"])
        result = adapter.interrupt(presence)
        return adapter_result_to_dict(result)

    def handle_compact_edge(self, params: dict[str, Any]) -> dict[str, Any]:
        _edge, presence, adapter = self._require_edge_and_supervisee(params["edge_id"])
        compact_fn = getattr(adapter, "compact", None)
        if not callable(compact_fn):
            raise ProtocolError(
                ErrorCode.UNSUPPORTED_CAPABILITY,
                f"compact not supported for harness: {presence['harness']}",
            )
        result = adapter_result_to_dict(compact_fn(presence))
        if presence["harness"] == "agy" and result.get("ok", True):
            # The others report a compaction with their start hook.
            self.events.delivery.tell_again(str(presence["presence_id"]))
        return result
