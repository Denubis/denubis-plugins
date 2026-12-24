"""Resolve Codex command paths and correlate file changes with patches."""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.adapters.base import is_within_cwd_root

if TYPE_CHECKING:
    from collections.abc import Sequence

_SHELL_WRAPPERS = frozenset({"sh", "bash", "zsh", "dash", "fish"})
_EMBEDDED_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.:-])(?:/[A-Za-z0-9._+/-]+|~/[A-Za-z0-9._+/-]+|\.\.(?:/[A-Za-z0-9._+/-]*)?)"
)
_SHELL_SPLIT_RE = re.compile(
    r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|(?P<separator>&&|\|\||[;|\n])""",
    re.DOTALL,
)
_BENIGN_DEVICE_PATHS = frozenset({"/dev/null"})


_MAX_SHELL_DEPTH = 3


def _unwrap_shell_script(tokens: list[str]) -> str | None:
    if not tokens or Path(tokens[0]).name not in _SHELL_WRAPPERS:
        return None
    for idx, tok in enumerate(tokens[1:], start=1):
        if tok.startswith("-") and "c" in tok[1:] and idx + 1 < len(tokens):
            return tokens[idx + 1]
    return None


def _scan_embedded_paths(text: str) -> list[str]:
    found: list[str] = []
    for match in _EMBEDDED_PATH_RE.findall(text):
        cleaned = match.rstrip(".,;:)'\"`")
        if cleaned and cleaned not in _BENIGN_DEVICE_PATHS:
            found.append(cleaned)
    return found


def _extract_paths_from_arg(raw: str) -> list[str]:
    token = raw.split("=", 1)[1] if raw.startswith("-") and "=" in raw else raw
    token = token.lstrip("<>")
    if not token or token.startswith("-") or token in _BENIGN_DEVICE_PATHS:
        return []
    is_path_like = (
        token.startswith(("/", "~")) or ".." in Path(token).parts or "/" in token
    )
    if not is_path_like:
        return []
    if " " in token or "'" in token or '"' in token:
        return _scan_embedded_paths(token)
    return [] if "://" in token else [token]


def _collect_tokens_from_subcommand(sub: str, depth: int) -> list[str]:
    tokens = shlex.split(sub)
    if not tokens:
        return []
    inner = _unwrap_shell_script(tokens) if depth < _MAX_SHELL_DEPTH else None
    if inner is not None:
        return _extract_command_path_tokens(inner, _depth=depth + 1)
    candidates: list[str] = []
    for raw in tokens[1:]:
        candidates.extend(_extract_paths_from_arg(raw))
    return candidates


def _extract_command_path_tokens(command: str, *, _depth: int = 0) -> list[str]:
    """Paths named in a command; ValueError when the shell text cannot be split."""
    top_tokens = shlex.split(command)
    inner = _unwrap_shell_script(top_tokens) if _depth < _MAX_SHELL_DEPTH else None
    if inner is not None:
        return _extract_command_path_tokens(inner, _depth=_depth + 1)
    candidates: list[str] = []
    start = 0
    for match in _SHELL_SPLIT_RE.finditer(command):
        if match.group("separator"):
            candidates.extend(
                _collect_tokens_from_subcommand(command[start : match.start()], _depth)
            )
            start = match.end()
    candidates.extend(_collect_tokens_from_subcommand(command[start:], _depth))
    return candidates


def command_paths_outside(
    command: str, req_cwd: str, cwd_root: str
) -> tuple[list[str], bool]:
    """Each named path outside the grant, and whether any path could not be read."""
    base = Path(req_cwd).expanduser().resolve()
    outside: list[str] = []
    unreadable = False
    for token in _extract_command_path_tokens(command):
        try:
            resolved = str((base / Path(token).expanduser()).resolve())
        except RuntimeError, ValueError, OSError:
            unreadable = True
            continue
        shown = token if resolved == token else f"{token} ({resolved})"
        if not is_within_cwd_root(resolved, cwd_root) and shown not in outside:
            outside.append(shown)
    return outside, unreadable


def _extract_item_path(item: Any) -> str | None:
    if isinstance(item, str) and item.strip():
        return item.strip()
    if isinstance(item, Mapping):
        raw = item.get("path") or item.get("filePath")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return None


def _extract_file_change_raw_paths(params: Mapping[str, Any]) -> list[str]:
    raw_paths: list[str] = []
    for key in ("path", "filePath", "file_path"):
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            raw_paths.append(val.strip())
    for key in ("paths", "files"):
        items = params.get(key)
        if isinstance(items, list):
            raw_paths.extend(
                path for item in items if (path := _extract_item_path(item)) is not None
            )
    return raw_paths


def file_change_identity(params: Mapping[str, Any]) -> tuple[Any, ...] | None:
    identity = tuple(params.get(key) for key in ("threadId", "turnId", "itemId"))
    return (
        identity
        if all(isinstance(value, str) and value for value in identity)
        else None
    )


def file_change_events(
    events: Sequence[Mapping[str, Any]], params: Mapping[str, Any]
) -> list[Any]:
    identity = file_change_identity(params)
    if identity is None:
        return []
    for event in reversed(events):
        changes = matching_file_change(event, identity)
        if changes is not None:
            return changes
    return []


def matching_file_change(
    event: Mapping[str, Any], identity: tuple[Any, ...]
) -> list[Any] | None:
    thread, turn, item_id = identity
    data = event.get("params")
    if not isinstance(data, Mapping) or (data.get("threadId"), data.get("turnId")) != (
        thread,
        turn,
    ):
        return None
    method = event.get("method")
    if method == "item/fileChange/patchUpdated" and data.get("itemId") == item_id:
        changes = data.get("changes")
        return changes if isinstance(changes, list) else []
    item = data.get("item")
    if (
        method in {"item/started", "item/completed"}
        and isinstance(item, Mapping)
        and item.get("id") == item_id
        and item.get("type") == "fileChange"
    ):
        changes = item.get("changes")
        return changes if isinstance(changes, list) else []
    return None


def _patch_target_paths(changes: Sequence[Any]) -> list[str] | None:
    paths = []
    for change in changes:
        path = _extract_item_path(change)
        if path is None:
            return None
        paths.append(path)
        kind = change.get("kind") if isinstance(change, Mapping) else None
        move = kind.get("move_path") if isinstance(kind, Mapping) else None
        if move is not None:
            if not isinstance(move, str) or not move.strip():
                return None
            paths.append(move)
    return paths


def file_change_targets(
    params: Mapping[str, Any], changes: Sequence[Any]
) -> list[str] | None:
    """Every path a file change writes, move targets included; None if unresolved."""
    reported_changes = params.get("changes", [])
    native_paths = (
        _patch_target_paths([*changes, *reported_changes])
        if isinstance(reported_changes, list)
        else None
    )
    if native_paths is None:
        return None
    return [*_extract_file_change_raw_paths(params), *native_paths]


def check_file_change_paths(
    params: Mapping[str, Any], cwd_root: str, changes: Sequence[Any]
) -> str | None:
    paths = file_change_targets(params, changes)
    if paths is None:
        return "file approval has an unresolved target path"
    if not paths:
        return "file approval has no verified target paths"
    cwd = params.get("cwd")
    base = (
        Path(cwd).resolve()
        if isinstance(cwd, str) and Path(cwd).is_absolute()
        else None
    )
    if base is not None and not is_within_cwd_root(str(base), cwd_root):
        return f"approval cwd {cwd!r} is outside mandate cwd_root {cwd_root!r}"
    for raw in paths:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            if base is None:
                return "file approval has a relative target without a verified cwd"
            path = base / path
        resolved = path.resolve()
        if not is_within_cwd_root(str(resolved), cwd_root):
            return f"file change path {raw!r} is outside mandate cwd_root {cwd_root!r}"
    return None
