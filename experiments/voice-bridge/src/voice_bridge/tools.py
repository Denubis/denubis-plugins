"""Persistent session routing and approval state at the hub socket boundary."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import PurePath
from typing import TYPE_CHECKING, Any

from denubis_supervision.protocol import ErrorCode

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from typing import Protocol

    from denubis_supervision.client import SupervisionClient

    class Notify(Protocol):
        async def __call__(
            self, data: dict[str, Any], *, valid: Callable[[], bool] | None = None
        ) -> None: ...


type Payload = dict[str, Any]
type ApprovalIdentity = tuple[str, str, str]

POLL_SECONDS = 25.0
IO_TIMEOUT = 30.0
TURN_SECONDS = 600.0
REPLY_PAGE_SIZE = 10


def _windows() -> dict[str, tuple[str, str]]:
    try:
        lines = subprocess.check_output(
            [
                "tmux",
                "list-windows",
                "-a",
                "-F",
                "#{window_id}\t#{window_index}\t#{window_name}",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
    except OSError, subprocess.SubprocessError, UnicodeError:
        return {}
    return {
        key: (index, name)
        for line in lines.splitlines()
        if len(parts := line.split("\t", 2)) == 3
        for key, index, name in [parts]
    }


class HubOffline(Exception):
    """Hub data or outstanding effects can no longer be trusted."""


class RpcFailure(Exception):
    def __init__(self, method: str, code: str) -> None:
        super().__init__(method, code)
        self.method = method
        self.code = code


@dataclass(frozen=True)
class Session:
    presence_id: str
    label: str
    project_path: str
    conversation_id: str
    endpoint: str

    @property
    def project(self) -> str:
        return PurePath(self.project_path).name or self.project_path

    def describe(self) -> Payload:
        return {
            "session_ref": self.label,
            "presence_id": self.presence_id,
            "project": self.project,
        }


@dataclass
class Approval:
    ref: str
    identity: ApprovalIdentity
    row: Payload
    announced: bool = False
    state: str = "open"

    def describe(self) -> Payload:
        return {**self.row, "approval_ref": self.ref}


def _approval_identity(row: Payload) -> ApprovalIdentity:
    return row["harness"], row["presence_id"], row["request_id"]


def _approval_readback(row: Payload) -> Payload:
    return {key: value for key, value in row.items() if key != "age_seconds"}


class ApprovalBook:
    def __init__(self) -> None:
        self.handles: dict[str, Approval] = {}
        self.current: dict[ApprovalIdentity, Approval] = {}
        self.uncertain: set[ApprovalIdentity] = set()

    def invalidate(self) -> None:
        for handle in self.handles.values():
            handle.state = "stale"
        self.current.clear()

    def refresh(self, rows: list[Payload]) -> None:
        current = {}
        for row in rows:
            identity = _approval_identity(row)
            handle = current.get(identity) or self.current.get(identity)
            if handle is None or _approval_readback(handle.row) != _approval_readback(
                row
            ):
                if handle is not None:
                    handle.state = "stale"
                handle = Approval(f"#{len(self.handles) + 1}", identity, row)
                self.handles[handle.ref] = handle
            handle.row = row
            current[identity] = handle
        for identity in self.current.keys() - current.keys():
            self.current[identity].state = "settled"
        self.current = current

    def open_items(self) -> list[Approval]:
        return [
            approval for approval in self.current.values() if approval.state == "open"
        ]

    def describe(self, handle: Approval) -> Payload:
        details = handle.describe()
        if handle.identity in self.uncertain:
            details.update(can_answer=False, voice_answer_status="unconfirmed")
        return details


@dataclass(frozen=True)
class Turn:
    target: Session
    generation: int
    baseline_step: int
    baseline_event: str | None
    deadline: float


def _blank_string(value: object) -> bool:
    return not isinstance(value, str) or not value.strip()


def _latest_excerpt(page: Payload) -> str | None:
    replies = page["replies"]
    return replies[-1]["content"][:240] if replies else None


def _refusal(message: str) -> Payload:
    return {"status": "refused", "message": message}


def _settled() -> Payload:
    return {"settled": False, "status": "already_settled"}


def _interrupted(target: Session) -> Payload:
    return {
        "status": "interrupted",
        "session": target.describe(),
        "message": "Hub connection changed. Check the session before sending again.",
    }


class Tools:
    """Hub state outlives phone and Gemini Live connections."""

    def __init__(
        self,
        client: SupervisionClient,
        notify: Notify,
        output: Callable[[Payload], Awaitable[None]],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._notify = notify
        self._output = output
        self._metadata: dict[str, Payload] = {}
        self._selection_changed = asyncio.Event()
        self._cursor: str | None = None
        self._clock = clock
        self._wait_threads = ThreadPoolExecutor(thread_name_prefix="voice-turn")
        self._approval_lock = asyncio.Lock()
        self._approvals = ApprovalBook()
        self._labels: dict[str, str] = {}
        self._sessions: dict[str, Session] = {}
        self._selected: Session | None = None
        self._in_flight: dict[str, Session] = {}
        self._epoch: int | None = None
        self._generation = 0
        self._offline = False

    def close(self) -> None:
        self._wait_threads.shutdown(wait=False, cancel_futures=True)

    def state(self) -> Payload:
        pid = self._selected.presence_id if self._selected else None
        return {
            "type": "state",
            "selected_id": pid,
            "hub_online": self._epoch is not None and not self._offline,
            "in_flight": pid in self._in_flight,
        }

    def snapshot(self) -> Payload:
        return {
            **self.state(),
            "selected_session": self._selected.describe() if self._selected else None,
        }

    def dispatch(self, name: str, args: Payload) -> Awaitable[Payload]:
        """Capture the selected target and hub generation before yielding to Live."""
        selected, generation = self._selected, self._generation
        actions = {
            "check_session_status": partial(self._check_session, selected, generation),
            "send_to_session": partial(
                self._send, selected, args.get("message"), generation
            ),
        }
        return self._tool_result(actions.get(name))

    async def _tool_result(
        self, action: Callable[[], Awaitable[Payload]] | None
    ) -> Payload:
        if action is None:
            return _refusal("Unknown voice bridge tool.")
        try:
            return await action()
        except HubOffline:
            return {"status": "hub_offline"}
        except RpcFailure as exc:
            return {
                "status": "hub_error",
                "operation": exc.method,
                "error_code": exc.code,
            }

    async def _mark_offline(self) -> None:
        if not self._offline:
            self._offline = True
            self._generation += 1
            self._approvals.invalidate()
            self._sessions.clear()
            await self._output(self.state())
            self._selection_changed.set()

    def _require_current(self, generation: int) -> None:
        if self._offline or generation != self._generation:
            raise HubOffline

    async def _raw_rpc(
        self,
        method: str,
        params: Payload | None = None,
        *,
        io_timeout: float | None = None,
    ) -> Payload:
        call = partial(self._client.call, method, params, io_timeout=io_timeout)
        if method == "wait_presence_event" and params and "presence_id" in params:
            response = await asyncio.get_running_loop().run_in_executor(
                self._wait_threads, call
            )
        else:
            response = await asyncio.to_thread(call)
        if response.ok and response.result is not None:
            return response.result
        code = response.error.code if response.error else ErrorCode.INTERNAL_ERROR
        if code == ErrorCode.SERVICE_UNAVAILABLE:
            raise HubOffline
        raise RpcFailure(method, code)

    async def _rpc(
        self,
        method: str,
        generation: int,
        params: Payload | None = None,
        *,
        io_timeout: float | None = None,
    ) -> Payload:
        self._require_current(generation)
        try:
            result = await self._raw_rpc(method, params, io_timeout=io_timeout)
        except HubOffline:
            if generation == self._generation:
                await self._mark_offline()
            raise
        self._require_current(generation)
        return result

    async def _observe_epoch(self, epoch: int) -> None:
        if self._epoch is not None and self._epoch != epoch:
            await self._mark_offline()
            raise HubOffline
        self._epoch = epoch

    async def _verify_epoch(self, generation: int) -> None:
        health = await self._rpc("ping", generation)
        await self._observe_epoch(health["daemon_epoch"])

    async def _checked_rpc(
        self,
        method: str,
        generation: int,
        params: Payload | None = None,
        *,
        io_timeout: float | None = None,
    ) -> Payload:
        await self._verify_epoch(generation)
        result = await self._rpc(method, generation, params, io_timeout=io_timeout)
        await self._verify_epoch(generation)
        return result

    def _session_rows(self, status: Payload) -> dict[str, Session]:
        sessions = {}
        for row in status["presences"]:
            if (
                row["harness"] == "agy"
                and row.get("ended_at") is None
                and not _blank_string(row.get("vendor_session_id"))
                and not _blank_string(row.get("endpoint_addr"))
            ):
                pid = row["presence_id"]
                label = self._labels.setdefault(pid, f"#{len(self._labels) + 1}")
                sessions[pid] = Session(
                    pid,
                    label,
                    row["project_realpath"],
                    row["vendor_session_id"],
                    row["endpoint_addr"],
                )
        return sessions

    async def _publish_sessions(self) -> list[Payload]:
        rows = [
            {**session.describe(), **self._metadata[pid]}
            for pid, session in self._sessions.items()
        ]
        await self._output(
            {
                "type": "sessions",
                "sessions": rows,
                "selected_id": self.state()["selected_id"],
            }
        )
        await self._output(self.state())
        return rows

    async def select_session(self, pid: object) -> Payload:
        if not self._sessions:
            await self.refresh()
        async with self._approval_lock:
            target = self._sessions.get(pid) if isinstance(pid, str) else None
            self._selected = target
            await self._publish_sessions()
            await self._messages()
            self._selection_changed.set()
            if target is None or self._selected is not target:
                return _refusal("Choose a live pane.")
            return {"session": target.describe()}

    async def _messages(self) -> None:
        target = self._selected
        page: Payload = {}
        if target:
            try:
                page = await self._read(target, self._generation, None, limit=8)
            except RpcFailure:
                if self._selected is target:
                    self._selected = None
                    self._selection_changed.set()
                    await self._publish_sessions()
                target = None
        if self._selected is target:
            self._cursor = page.get("latest_event_id")
            await self._output(
                {
                    "type": "messages",
                    "presence_id": target.presence_id if target else None,
                    "messages": page.get("messages", []),
                    "pending_questions": page.get("pending_questions", []),
                }
            )

    async def _turn_update(self, target: Session) -> None:
        if self._selected == target and not self._offline:
            await self._output(self.state())
            try:
                await self._messages()
            except HubOffline:
                return

    async def _read(
        self,
        target: Session,
        generation: int,
        cursor: int | None,
        *,
        limit: int = REPLY_PAGE_SIZE,
    ) -> Payload:
        page = await self._checked_rpc(
            "read_presence_replies",
            generation,
            {
                "presence_id": target.presence_id,
                "after_step_index": cursor,
                "limit": limit,
            },
        )
        if page["conversation_id"] != target.conversation_id:
            raise RpcFailure("read_presence_replies", ErrorCode.REFUSED)
        return page

    async def _check_session(self, target: Session | None, generation: int) -> Payload:
        if target is None:
            return _refusal("Select an agy session first.")
        page = await self._read(target, generation, None, limit=1)
        return {
            "session": target.describe(),
            "in_flight": target.presence_id in self._in_flight,
            "latest_reply": _latest_excerpt(page),
        }

    async def _send(
        self, target: Session | None, message: object, generation: int
    ) -> Payload:
        self._require_current(generation)
        if target is None:
            return _refusal("Select an agy session first.")
        if not isinstance(message, str) or not message.strip() or "\0" in message:
            return _refusal("Give a non-empty message.")
        if target.presence_id in self._in_flight:
            return _refusal("This session already has a voice turn in progress.")
        self._in_flight[target.presence_id] = target
        try:
            async with asyncio.timeout(TURN_SECONDS):
                return await self._send_and_wait(target, message, generation)
        except HubOffline:
            return _interrupted(target)
        except TimeoutError:
            return {
                "status": "deadline",
                "session": target.describe(),
                "message": (
                    "No confirmed completion within ten minutes. Check the session."
                ),
            }
        finally:
            del self._in_flight[target.presence_id]
            await self._turn_update(target)

    async def _send_and_wait(
        self, target: Session, message: str, generation: int
    ) -> Payload:
        deadline = self._clock() + TURN_SECONDS
        sent = await self._checked_rpc(
            "send_presence_message",
            generation,
            {"presence_id": target.presence_id, "content": message},
            io_timeout=IO_TIMEOUT,
        )
        if sent["conversation_id"] != target.conversation_id:
            return _interrupted(target)
        await self._turn_update(target)
        return await self._wait_turn(
            Turn(
                target,
                generation,
                sent["baseline_step_index"],
                sent["baseline_event_id"],
                deadline,
            )
        )

    async def _wait_turn(self, turn: Turn) -> Payload:
        announced: set[str] = set()
        while (remaining := turn.deadline - self._clock()) > 0:
            outcome = await self._checked_rpc(
                "wait_presence_event",
                turn.generation,
                {
                    "presence_id": turn.target.presence_id,
                    "after_event_id": turn.baseline_event,
                    "timeout": min(POLL_SECONDS, remaining),
                },
                io_timeout=IO_TIMEOUT,
            )
            if self._clock() >= turn.deadline:
                break
            event = outcome["event"]
            if event is not None:
                return await self._finish_turn(turn, event)
            await self._announce_questions(turn, announced)
        raise TimeoutError

    async def _announce_questions(self, turn: Turn, announced: set[str]) -> None:
        page = await self._read(turn.target, turn.generation, turn.baseline_step)
        for question in page["pending_questions"]:
            if question["step_index"] <= turn.baseline_step:
                continue
            question_key = json.dumps(question, sort_keys=True, ensure_ascii=False)
            if question_key not in announced and self._selected == turn.target:
                await self._notify(
                    {
                        "type": "pending_questions",
                        "session": turn.target.describe(),
                        "questions": question["questions"],
                    },
                    valid=lambda: self._selected == turn.target,
                )
                announced.add(question_key)

    async def _finish_turn(self, turn: Turn, event: Payload) -> Payload:
        session = turn.target.describe()
        if event["kind"] != "stop":
            return {
                "status": "turn_error",
                "session": session,
                "message": "The hub reported an error from this session.",
            }
        page = await self._read(turn.target, turn.generation, turn.baseline_step)
        replies = list(page["replies"])
        high_water = page["latest_step_index"]
        truncated = page["truncated"]
        while (
            len(page["replies"]) == REPLY_PAGE_SIZE
            and replies[-1]["step_index"] < high_water
        ):
            page = await self._read(
                turn.target, turn.generation, replies[-1]["step_index"]
            )
            replies.extend(
                reply for reply in page["replies"] if reply["step_index"] <= high_water
            )
            truncated = truncated or page["truncated"]
            if page["replies"] and page["replies"][-1]["step_index"] >= high_water:
                break
        return {
            "status": "replies_observed" if replies else "no_reply",
            "session": session,
            "replies": replies,
            "truncated": truncated,
            "message": (
                "These are new session replies. Concurrent native activity can make "
                "attribution uncertain."
                if replies
                else "The session stopped without a new readable reply."
            ),
        }

    async def _refresh_approvals(self, generation: int) -> str:
        snapshot = await self._checked_rpc("list_human_approvals", generation)
        self._approvals.refresh(snapshot["pending"])
        return snapshot["approval_fingerprint"]

    async def _publish_approvals(self) -> list[Payload]:
        handles = self._approvals.open_items()
        pending = [
            {
                **self._approvals.describe(h),
                **self._metadata.get(
                    h.identity[1], {"window_index": None, "window_name": None}
                ),
            }
            for h in handles
        ]
        await self._output({"type": "approvals", "pending": pending})
        for handle in handles:
            handle.announced = True
        return pending

    async def answer_approval(self, ref: object, decision: object) -> Payload:
        result = await self._tool_result(
            partial(self._answer_approval, ref, decision, self._generation)
        )
        status = result["status"]
        await self._output(
            {
                "type": "approval_result",
                "approval_ref": ref if isinstance(ref, str) else "",
                "status": status,
                "message": result.get("message", status.replace("_", " ").capitalize()),
            }
        )
        async with self._approval_lock:
            await self._publish_approvals()
        return result

    def _answerable(self, handle: Approval) -> Payload | None:
        current = self._approvals.current.get(handle.identity)
        if handle.state == "stale" or (current is not None and current is not handle):
            return _refusal("Approval handle is stale. List current approvals.")
        if handle.state == "settled":
            return _settled()
        if handle.identity in self._approvals.uncertain:
            return _refusal("The prior answer was unconfirmed. Check the session.")
        if handle.row["can_answer"] is not True:
            return _refusal("Use agy web remote control or the tmux pane.")
        return None

    async def _answer_approval(
        self, ref: object, decision: object, generation: int
    ) -> Payload:
        if decision not in ("accept", "decline"):
            return _refusal("Choose accept or decline for this single approval.")
        async with self._approval_lock:
            self._require_current(generation)
            handle = self._approvals.handles.get(ref) if isinstance(ref, str) else None
            if handle is None:
                return _refusal("Unknown approval handle.")
            if not handle.announced:
                return _refusal("Approval handle has not been announced.")
            if handle.state == "stale":
                return _refusal("Approval handle is stale. List current approvals.")
            await self._refresh_approvals(generation)
            if (refusal := self._answerable(handle)) is not None:
                return refusal
            self._approvals.uncertain.add(handle.identity)
        return await self._settle(handle, decision, generation)

    async def _settle(
        self, handle: Approval, decision: object, generation: int
    ) -> Payload:
        harness, presence_id, request_id = handle.identity
        try:
            result = await self._rpc(
                "human_answer_approval",
                generation,
                {
                    "harness": harness,
                    "presence_id": presence_id,
                    "request_id": request_id,
                    "decision": decision,
                },
                io_timeout=IO_TIMEOUT,
            )
            await self._verify_epoch(generation)
        except HubOffline, RpcFailure:
            return {
                "status": "unconfirmed",
                "message": "Check the session before acting on this approval again.",
            }
        if result.get("settled") is True or result.get("status") == "already_settled":
            handle.state = "settled"
            self._approvals.uncertain.discard(handle.identity)
        return result

    async def refresh(self) -> Payload:
        async with self._approval_lock:
            try:
                return await self._recover()
            except HubOffline, RpcFailure:
                await self._mark_offline()
                return {}

    async def _window_metadata(self, status: Payload) -> None:
        windows = await asyncio.to_thread(_windows)
        self._metadata.clear()
        for row in status["presences"]:
            window = row.get("tmux_window")
            index, name = windows.get(window, (None, None))
            self._metadata[row["presence_id"]] = {
                "tmux_window": window,
                "tmux_pane": row.get("tmux_pane"),
                "window_index": index,
                "window_name": name,
            }

    async def _recover(self) -> Payload:
        generation = self._generation
        status = await self._raw_rpc("status")
        epoch = status["daemon_epoch"]
        sessions = self._session_rows(status)
        await self._window_metadata(status)
        approvals = await self._raw_rpc("list_human_approvals")
        health = await self._raw_rpc("ping")
        if generation != self._generation or health["daemon_epoch"] != epoch:
            raise HubOffline
        if not self._offline and self._epoch not in (None, epoch):
            await self._mark_offline()
            raise HubOffline
        self._epoch = epoch
        self._sessions = sessions
        if (
            self._selected
            and sessions.get(self._selected.presence_id) != self._selected
        ):
            self._selected = None
            self._selection_changed.set()
        if self._offline:
            self._generation += 1
        self._offline = False
        self._approvals.refresh(approvals["pending"])
        rows = await self._publish_sessions()
        pending = await self._publish_approvals()
        await self._messages()
        if generation != self._generation:
            self._selection_changed.set()
        return {
            "sessions": rows,
            "pending": pending,
            "approval_fingerprint": approvals["approval_fingerprint"],
        }

    async def _watch_approvals(self) -> None:
        while True:
            data = await self.refresh()
            if not data:
                await asyncio.sleep(1)
                continue
            generation = self._generation
            try:
                await self._checked_rpc(
                    "wait_presence_event",
                    generation,
                    {
                        "approval_fingerprint": data["approval_fingerprint"],
                        "timeout": POLL_SECONDS,
                    },
                    io_timeout=IO_TIMEOUT,
                )
            except HubOffline, RpcFailure:
                if generation == self._generation:
                    await self._mark_offline()

    async def _watch_selected(self) -> None:
        while True:
            self._selection_changed.clear()
            selected = self._selected
            if not selected or self._offline:
                await self._selection_changed.wait()
                continue
            try:
                event = await self._checked_rpc(
                    "wait_presence_event",
                    self._generation,
                    {
                        "presence_id": selected.presence_id,
                        "after_event_id": self._cursor,
                        "timeout": 5.0,
                    },
                    io_timeout=IO_TIMEOUT,
                )
                if event["event"] and self._selected is selected:
                    await self._messages()
            except RpcFailure:
                await self.refresh()
            except HubOffline:
                continue

    async def pump(self) -> None:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self._watch_selected())
            await self._watch_approvals()
