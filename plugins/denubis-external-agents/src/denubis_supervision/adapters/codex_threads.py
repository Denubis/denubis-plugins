"""Resolve Codex thread ancestry on a watcher or a direct connection."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from denubis_supervision.adapters.codex_connection import CodexRpcClient, CodexRpcError

_MAX_LINEAGE_DEPTH = 64


def _recorded_parent(thread: Mapping[str, Any]) -> str | None:
    """Return the one parent Codex's thread record names, else None.

    Codex sets `parentThreadId` only on a subagent thread and also names the
    parent in `source.subAgent.thread_spawn`. A record naming no parent, two
    different parents, or a subagent without a parent ends the chain.
    """
    source = thread.get("source")
    agent = source.get("subAgent") if isinstance(source, Mapping) else None
    spawn = agent.get("thread_spawn") if isinstance(agent, Mapping) else None
    named = [
        parent
        for parent in (
            thread.get("parentThreadId"),
            spawn.get("parent_thread_id") if isinstance(spawn, Mapping) else None,
        )
        if parent is not None
    ]
    if not named or any(not isinstance(p, str) or p != named[0] for p in named):
        return None
    return named[0] or None


class ThreadLineage:
    """Which threads belong to a worker, from Codex's own thread records.

    A thread belongs to a bound worker thread when it is that thread, or when
    its recorded parent chain reaches that thread at any depth. A thread Codex
    has not yet described leaves the answer open; a record naming no parent,
    an unreadable record, or a cycle ends the chain and the answer is no.
    """

    def __init__(self) -> None:
        self._parents: dict[str, str | None] = {}

    def remember(self, thread: Any) -> None:
        if isinstance(thread, Mapping) and isinstance(thread.get("id"), str):
            self._parents[thread["id"]] = _recorded_parent(thread)

    def record(self, thread_id: str, thread: Any) -> None:
        """Store Codex's answer to reading `thread_id`; no record ends the chain."""
        if isinstance(thread, Mapping) and thread.get("id") == thread_id:
            self.remember(thread)
        else:
            self._parents[thread_id] = None

    def parent(self, thread_id: str) -> str | None:
        return self._parents.get(thread_id)

    def _walk(self, thread_id: Any, bound: str) -> tuple[bool | None, str | None]:
        current, seen = thread_id, set()
        while current != bound:
            if not isinstance(current, str) or not current:
                return False, None
            if current in seen or len(seen) >= _MAX_LINEAGE_DEPTH:
                return False, None
            seen.add(current)
            if current not in self._parents:
                return None, current
            current = self._parents[current]
        return True, None

    def belongs(self, thread_id: Any, bound: str) -> bool | None:
        """True if shown to belong, False if not, None while a link is unread."""
        return self._walk(thread_id, bound)[0]

    def unread_link(self, thread_id: Any, bound: str) -> str | None:
        """The next thread whose record the answer still needs."""
        return self._walk(thread_id, bound)[1]


def read_thread(client: CodexRpcClient, thread_id: str) -> Any:
    """Codex's record of one thread; None when the app-server has none."""
    try:
        return client.call("thread/read", {"threadId": thread_id}).get("thread")
    except CodexRpcError as exc:
        if exc.status != "rpc_error":
            raise
        return None


def belongs_on_connection(
    client: CodexRpcClient, lineage: ThreadLineage, thread_id: Any, bound: str
) -> bool:
    """Read every missing link on a direct connection, then answer."""
    while (link := lineage.unread_link(thread_id, bound)) is not None:
        lineage.record(link, read_thread(client, link))
    return lineage.belongs(thread_id, bound) is True
