"""Connecting to the local Zotero: its address and the calls its scripts share.

A script passes in its own `httpx.get` or `httpx.post`, with the wait it wants.
This module therefore needs no dependency of its own, and whatever replaces a
script's httpx in a test replaces it here too.
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    import httpx

    HttpCall = Callable[..., httpx.Response]

ZOTERO = "http://localhost:23119"
LOCAL_API = f"{ZOTERO}/api"
PLUS_API = f"{LOCAL_API}/plus"  # zotero-api-plus; also the path that shows its banner
PLUS_BANNER = "Zotero Local API Plus is running"
PING_ENDPOINT = f"{ZOTERO}/connector/ping"
BBT_ENDPOINT = f"{ZOTERO}/better-bibtex/json-rpc"

CONFIG_PATH = Path.home() / ".config" / "denubis-academic-research" / "config.toml"

# A probe asks an app on this machine that is either running or not.
PROBE_WAIT = 3


class BbtError(RuntimeError):
    """Better BibTeX answered a call with an error."""


def call_bbt(post: HttpCall, method: str, params: list, *, timeout: float) -> Any:
    """The result of one Better BibTeX JSON-RPC call; BbtError if it reports one."""
    reply = post(
        BBT_ENDPOINT,
        json={"jsonrpc": "2.0", "method": method, "params": params, "id": 1},
        timeout=timeout,
    )
    reply.raise_for_status()
    payload = reply.json()
    if "error" in payload:
        raise BbtError(payload["error"])
    return payload.get("result")


def read_banner(
    get: HttpCall, url: str, *, name: str, hint: str, require_ok: bool = False
) -> str:
    """What `url` says when asked if it is running; exit with `hint` if it is not.

    `require_ok` also treats an HTTP error status as not running.
    """
    try:
        reply = get(url, timeout=PROBE_WAIT)
        if require_ok:
            reply.raise_for_status()
    except Exception as e:
        sys.exit(f"{name} not reachable on {url} ({e}).\n{hint}")
    return reply.text


def require_zotero(get: HttpCall) -> None:
    """Exit with a clear message unless Zotero itself is running."""
    banner = read_banner(
        get,
        PING_ENDPOINT,
        name="Zotero local API",
        hint="Start Zotero (e.g. `flatpak run org.zotero.Zotero`) and retry.",
    )
    if "Zotero is running" not in banner:
        sys.exit(f"Zotero ping returned unexpected body: {banner[:200]}")


def list_libraries(get: HttpCall, *, timeout: float) -> list[dict]:
    """Every library, with its ids and collections, as zotero-api-plus lists them."""
    reply = get(f"{PLUS_API}/libraries", timeout=timeout)
    reply.raise_for_status()
    return reply.json().get("libraries", [])


def load_config(path: Path = CONFIG_PATH) -> dict:
    """The user's settings, with `zettelkasten_root` as a directory that exists.

    Exits with a clear message when the file or that directory is missing.
    """
    if not path.exists():
        sys.exit(
            f"Config missing: {path}\n"
            "Create it with at minimum:\n"
            '    zettelkasten_root = "~/zettelkasten"'
        )
    with path.open("rb") as f:
        settings = tomllib.load(f)
    root = Path(settings["zettelkasten_root"]).expanduser()
    if not root.is_dir():
        sys.exit(
            f"zettelkasten_root does not exist on disk: {root}\n"
            "Create the directory first; this script will not create it silently."
        )
    return {**settings, "zettelkasten_root": root}
