"""Assemble the socket daemon's service and shared resources."""

from __future__ import annotations

import tempfile
import threading
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.adapters.agy import AgyAdapter
from denubis_supervision.adapters.claude import ClaudeAdapter
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.agy_transcript import parent_of
from denubis_supervision.client import default_socket_path
from denubis_supervision.process_owner import ProcessOwner
from denubis_supervision.service import SupervisionService

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from denubis_supervision.store import SupervisionStore
    from denubis_supervision.tmux import TmuxController


class EphemeralSecretStore:
    """Thread-safe RAM-only secret store; never persisted or logged."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._secrets: dict[str, dict[str, str]] = {}

    def set(self, presence_id: str, key: str, value: str) -> None:
        with self._lock:
            self._secrets.setdefault(presence_id, {})[key] = value

    def get(self, presence_id: str, key: str) -> str | None:
        with self._lock:
            return self._secrets.get(presence_id, {}).get(key)

    def forget(self, presence_id: str) -> None:
        with self._lock:
            self._secrets.pop(presence_id, None)

    def pass_on(self, presence_id: str, successor: str) -> None:
        with self._lock:
            if held := self._secrets.pop(presence_id, None):
                self._secrets[successor] = held

    def clear_all(self) -> None:
        with self._lock:
            self._secrets.clear()

    def __repr__(self) -> str:
        with self._lock:
            count = len(self._secrets)
        return f"EphemeralSecretStore(presences={count}, secrets=<redacted>)"


def build_service(
    socket_path: Path | str,
    store: SupervisionStore,
    *,
    claude_state_checker: Callable[[Mapping[str, Any]], str | None] | None = None,
    tmux: TmuxController | None = None,
    secret_store: EphemeralSecretStore | None = None,
) -> SupervisionService:
    """Share one coordinator, secret store and process inventory across the daemon."""
    path = Path(socket_path)
    agy = AgyAdapter(secret_store=secret_store or EphemeralSecretStore())
    claude = ClaudeAdapter(state_checker=claude_state_checker)
    coordinator = claude.permission_coordinator
    owner = ProcessOwner(
        path.with_name(path.name + ".processes"),
        legacy_directory=Path(tempfile.gettempdir()) / "denubis-codex-sockets"
        if path == default_socket_path({})
        else None,
    )
    codex = CodexAdapter(process_owner=owner)
    return SupervisionService(
        store,
        socket_path=path,
        adapters={"codex": codex, "agy": agy, "claude": claude},
        permission_coordinator=coordinator,
        process_owner=owner,
        tmux=tmux,
        agy_parent_of=partial(
            parent_of,
            summaries=Path.home() / ".gemini/antigravity-cli/conversation_summaries.db",
        ),
    )
