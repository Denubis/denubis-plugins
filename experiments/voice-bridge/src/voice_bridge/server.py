"""Serve the phone page and its single-owner audio WebSocket."""

from __future__ import annotations

import asyncio
import logging
from importlib.resources import files
from ipaddress import IPv6Address
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from aiohttp import WSCloseCode, WSMsgType, web

from .live import LiveConfigurationError, Relay

if TYPE_CHECKING:
    from denubis_supervision.client import SupervisionClient

_LOG = logging.getLogger(__name__)
_RELAY_STOPPED = 4002


def _normalised_origin(origin: str) -> str:
    error = "--origin must be an HTTP or HTTPS origin"
    if any(char.isspace() or char in "\\?#" for char in origin):
        raise ValueError(error)
    try:
        parts = urlsplit(origin)
        host, port = parts.hostname, parts.port
        if (
            parts.scheme not in ("http", "https")
            or host is None
            or parts.username is not None
            or parts.path not in ("", "/")
        ):
            raise ValueError(error)
        if ":" in host:
            host = f"[{IPv6Address(host).compressed}]"
        else:
            host = host.encode("idna").decode("ascii").lower()
    except ValueError:
        raise ValueError(error) from None
    default_port = 443 if parts.scheme == "https" else 80
    authority = host if port is None or port == default_port else f"{host}:{port}"
    return f"{parts.scheme}://{authority}"


def _load_page() -> bytes:
    page = files("voice_bridge").joinpath("static", "index.html")
    source = Path(__file__).resolve().parents[1]
    if not page.is_file() and source.name == "src":
        return (source.parent / "static" / "index.html").read_bytes()
    return page.read_bytes()


class _BrowserAudio:
    def __init__(
        self, origin: str, api_key: str, voice: str, client: SupervisionClient
    ) -> None:
        self._origin = origin
        self._active: web.WebSocketResponse | None = None
        self._relay = Relay(api_key, voice, client, self._output)
        self._task: asyncio.Task[None] | None = None
        self._failed = False

    async def _output(self, payload: bytes | dict[str, str]) -> None:
        browser = self._active
        if browser is None or browser.closed:
            return
        try:
            if isinstance(payload, bytes):
                await browser.send_bytes(payload)
            else:
                await browser.send_json(payload)
        except ConnectionResetError:
            _LOG.debug("The browser disconnected during audio delivery")

    async def _run_relay(self) -> None:
        try:
            await self._relay.run()
        except LiveConfigurationError as error:
            _LOG.error("The Live relay stopped. %s", error)
        except Exception:
            _LOG.error("The Live relay stopped after an error")
        self._failed = True
        browser, self._active = self._active, None
        if browser is not None:
            await browser.close(code=_RELAY_STOPPED, drain=False)

    async def websocket(self, request: web.Request) -> web.WebSocketResponse:
        if request.headers.getall("Origin", []) != [self._origin]:
            raise web.HTTPForbidden()
        if self._failed:
            raise web.HTTPServiceUnavailable(text="Voice relay stopped")

        browser = web.WebSocketResponse()
        await browser.prepare(request)
        # The relay can stop while the upgrade is being written.
        if self._failed:
            await browser.close(code=_RELAY_STOPPED, drain=False)
            return browser
        previous, self._active = self._active, browser
        retirement = None
        if previous is not None:
            retirement = asyncio.create_task(previous.close(code=4001, drain=False))

        def current() -> bool:
            return self._active is browser and not browser.closed

        if self._task is None:
            self._task = asyncio.create_task(self._run_relay())
        try:
            await self._output({"type": "status", "state": self._relay.state})
            async for message in browser:
                if not current():
                    break
                if message.type is WSMsgType.BINARY:
                    await self._relay.audio(message.data, current)
        finally:
            if self._active is browser:
                self._active = None
            if retirement is not None:
                await retirement
        return browser

    async def shutdown(self, _app: web.Application) -> None:
        browser, self._active = self._active, None
        if browser is not None:
            await browser.close(code=WSCloseCode.GOING_AWAY)
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)


def create_app(
    origin: str, api_key: str, voice: str, client: SupervisionClient
) -> web.Application:
    browser = _BrowserAudio(_normalised_origin(origin), api_key, voice, client)
    page = _load_page()

    async def index(_request: web.Request) -> web.Response:
        return web.Response(body=page, content_type="text/html", charset="utf-8")

    app = web.Application()
    app.router.add_get("/", index, allow_head=False)
    app.router.add_get("/ws", browser.websocket, allow_head=False)
    app.on_shutdown.append(browser.shutdown)
    return app
