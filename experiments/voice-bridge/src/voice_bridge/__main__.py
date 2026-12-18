"""Start the loopback voice bridge."""

from __future__ import annotations

import argparse
import ipaddress
import logging
import os
import shlex
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from aiohttp import web
from denubis_supervision.client import SupervisionClient

from .server import create_app

if TYPE_CHECKING:
    from collections.abc import Sequence

_API_KEY = "GEMINI_API_KEY"


def _ignored_env_file() -> Path | None:
    try:
        top_level = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
        if top_level.returncode != 0:
            return None
        root = Path(top_level.stdout.strip())
        if not (root / "experiments/voice-bridge/pyproject.toml").is_file():
            return None
        env_file = root / ".env"
        ignored = subprocess.run(
            ["git", "check-ignore", "-q", "--", env_file.name],
            cwd=root,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    return env_file if ignored.returncode == 0 and env_file.is_file() else None


def _read_api_key() -> str:
    if _API_KEY in os.environ:
        return os.environ[_API_KEY].strip()
    env_file = _ignored_env_file()
    if env_file is None:
        return ""
    try:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, separator, value = line.strip().removeprefix("export ").partition("=")
            if separator and name.strip() == _API_KEY:
                parts = shlex.split(value, comments=True)
                return parts[0].strip() if len(parts) == 1 else ""
    except OSError, ValueError:
        raise ValueError(
            "Could not read GEMINI_API_KEY from the repository .env"
        ) from None
    return ""


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--origin", default="http://127.0.0.1:8765")
    parser.add_argument(
        "--socket", type=Path, help="Override DENUBIS_SUPERVISION_SOCKET"
    )
    parser.add_argument(
        "--language", default="en-AU", help="Speech language code (empty to omit)"
    )
    parser.add_argument("--voice", default="Kore")
    parser.add_argument("--allow-non-loopback", action="store_true")
    args = parser.parse_args(argv)

    host = "127.0.0.1" if args.host.lower() == "localhost" else args.host
    if not args.allow_non_loopback and not _loopback(host):
        parser.error("--host must be loopback unless --allow-non-loopback is supplied")
    try:
        key = _read_api_key()
        if not key:
            parser.error("GEMINI_API_KEY is required")
        app = create_app(
            args.origin,
            key,
            args.voice,
            SupervisionClient(args.socket),
            language=args.language,
        )
    except ValueError as exc:
        parser.error(str(exc))
    logging.getLogger(__name__).info(
        "Starting voice bridge on %s port %d", host, args.port
    )
    web.run_app(app, host=host, port=args.port)


if __name__ == "__main__":
    main()
