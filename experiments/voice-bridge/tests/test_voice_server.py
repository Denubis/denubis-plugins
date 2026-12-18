"""Exercise the bridge over loopback with fake audio and synthetic credentials."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from ipaddress import IPv4Address
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest
from aiohttp import WSMsgType, WSServerHandshakeError, web
from aiohttp.test_utils import TestClient, TestServer
from denubis_supervision.client import SupervisionClient
from voice_bridge import __main__, server

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

_MEMBER = Path(__file__).resolve().parents[1]
_ORIGIN = "https://bridge.example.test"
_API_KEY = "fixture-key"
_WILDCARD = str(IPv4Address(0))


class _FakeRelay:
    def __init__(
        self,
        api_key: str,
        voice: str,
        client: SupervisionClient,
        output: Callable[[bytes | dict[str, str]], Awaitable[None]],
    ) -> None:
        self.api_key = api_key
        self.voice = voice
        self.client = client
        self.output = output
        self.state = "reconnecting"
        self.starts = 0
        self.stopped = asyncio.Event()
        self.pending = asyncio.Event()
        self.release = asyncio.Event()
        self.discarded = asyncio.Event()
        self.audio_frames: asyncio.Queue[bytes] = asyncio.Queue()

    async def run(self) -> None:
        self.starts += 1
        try:
            await asyncio.Future[None]()
        finally:
            self.stopped.set()

    async def audio(self, data: bytes, current: Callable[[], bool]) -> None:
        if data == b"superseded audio":
            self.pending.set()
            await self.release.wait()
        if current():
            self.audio_frames.put_nowait(data)
        else:
            self.discarded.set()


@pytest.fixture
def relays(monkeypatch: pytest.MonkeyPatch) -> list[_FakeRelay]:
    instances: list[_FakeRelay] = []

    def relay(
        api_key: str,
        voice: str,
        client: SupervisionClient,
        output: Callable[[bytes | dict[str, str]], Awaitable[None]],
    ) -> _FakeRelay:
        instance = _FakeRelay(api_key, voice, client, output)
        instances.append(instance)
        return instance

    monkeypatch.setattr(server, "Relay", relay)
    return instances


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    member = tmp_path / "experiments/voice-bridge"
    member.mkdir(parents=True)
    (member / "pyproject.toml").touch()
    monkeypatch.chdir(member)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("DENUBIS_SUPERVISION_SOCKET", raising=False)
    return tmp_path


def test_process_key_precedes_file_and_empty_key_refuses_fallback(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repository / ".gitignore").write_text("/.env\n", encoding="utf-8")
    (repository / ".env").write_text("GEMINI_API_KEY=file-fixture\n", encoding="utf-8")
    monkeypatch.setenv("GEMINI_API_KEY", _API_KEY)
    assert __main__._read_api_key() == _API_KEY
    monkeypatch.setenv("GEMINI_API_KEY", "  ")
    assert __main__._read_api_key() == ""


def test_dotenv_requires_git_ignore_and_reads_only_the_key(repository: Path) -> None:
    env_file = repository / ".env"
    env_file.write_text(
        "DENUBIS_SUPERVISION_SOCKET=ignored-fixture\n"
        'UNRELATED="unterminated\n'
        'export GEMINI_API_KEY = "file-fixture" # inline comment\n',
        encoding="utf-8",
    )
    (Path.cwd() / ".env").write_text(
        "GEMINI_API_KEY=member-fixture\n", encoding="utf-8"
    )
    assert __main__._read_api_key() == ""
    (repository / ".gitignore").write_text("/.env\n", encoding="utf-8")
    assert __main__._read_api_key() == "file-fixture"
    assert "DENUBIS_SUPERVISION_SOCKET" not in os.environ
    subprocess.run(
        ["git", "add", "-f", "--", env_file.name], cwd=repository, check=True
    )
    assert __main__._read_api_key() == ""


@pytest.mark.parametrize(
    ("args", "error"),
    [([], "GEMINI_API_KEY is required"), (["--host", _WILDCARD], "must be loopback")],
)
@pytest.mark.usefixtures("repository")
def test_refuses_invalid_startup_before_creating_relay(
    args: list[str],
    error: str,
    relays: list[_FakeRelay],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_to_bind(*_args: object, **_kwargs: object) -> None:
        pytest.fail("invalid startup reached the listener")

    monkeypatch.setattr(web, "run_app", fail_to_bind)
    if args:
        monkeypatch.setenv("GEMINI_API_KEY", _API_KEY)
    with pytest.raises(SystemExit, match="2"):
        __main__.main(args)
    message = capsys.readouterr().err
    assert error in message
    assert _API_KEY not in message
    assert not relays


def test_default_listener_is_loopback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relays: list[_FakeRelay]
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", _API_KEY)
    monkeypatch.setenv("DENUBIS_SUPERVISION_SOCKET", str(tmp_path / "fallback.sock"))

    def inspect_listener(app: web.Application, *, host: str, port: int) -> None:
        async def verify() -> None:
            runner = web.AppRunner(app)
            await runner.setup()
            try:
                await web.TCPSite(runner, host=host, port=port).start()
                assert [address[0] for address in runner.addresses] == ["127.0.0.1"]
            finally:
                await runner.cleanup()

        asyncio.run(verify())

    monkeypatch.setattr(web, "run_app", inspect_listener)
    __main__.main(["--port", "0", "--socket", str(tmp_path / "override.sock")])
    assert relays[0].client.socket_path == tmp_path / "override.sock"
    assert relays[0].voice == "Kore"
    assert relays[0].api_key == _API_KEY
    assert relays[0].starts == 0


def test_explicitly_allow_non_loopback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relays: list[_FakeRelay]
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", _API_KEY)
    monkeypatch.setenv("DENUBIS_SUPERVISION_SOCKET", str(tmp_path / "explicit.sock"))
    listeners: list[tuple[str, int]] = []

    def record_listener(app: web.Application, *, host: str, port: int) -> None:
        listeners.append((host, port))

    monkeypatch.setattr(web, "run_app", record_listener)
    __main__.main(["--host", _WILDCARD, "--allow-non-loopback", "--voice", "Puck"])
    assert listeners == [(_WILDCARD, 8765)]
    assert relays[0].client.socket_path == tmp_path / "explicit.sock"
    assert relays[0].voice == "Puck"


def test_routes_and_origin_gate(tmp_path: Path, relays: list[_FakeRelay]) -> None:
    async def verify() -> None:
        app = server.create_app(
            "HTTPS://BRIDGE.EXAMPLE.TEST:443/",
            _API_KEY,
            "Kore",
            SupervisionClient(tmp_path / "unused.sock"),
        )
        async with TestClient(TestServer(app)) as phone:
            async with phone.get("/") as response:
                assert response.status == 200
                assert response.content_type == "text/html"
                assert _API_KEY.encode() not in await response.read()
            async with phone.head("/") as response:
                assert response.status == 405
            async with phone.post("/ws") as response:
                assert response.status == 405
            for path in ("/.env", "/static/index.html", "/pyproject.toml"):
                async with phone.get(path) as response:
                    assert response.status == 404

            for headers in (
                [],
                [("Origin", "null")],
                [("Origin", "https://foreign.example.test")],
                [("Origin", f"{_ORIGIN}/")],
                [("Origin", _ORIGIN), ("Origin", _ORIGIN)],
            ):
                with pytest.raises(WSServerHandshakeError) as rejected:
                    await phone.ws_connect("/ws", headers=headers)
                assert rejected.value.status == 403
            assert relays[0].starts == 0
            async with phone.ws_connect("/ws", origin=_ORIGIN) as browser:
                assert await browser.receive_json(timeout=2) == {
                    "type": "status",
                    "state": "reconnecting",
                }

    asyncio.run(verify())


@pytest.mark.parametrize(
    "failure", [server.LiveConfigurationError("1007"), RuntimeError("unexpected")]
)
def test_fatal_relay_closes_owner_and_refuses_upgrades(
    tmp_path: Path,
    relays: list[_FakeRelay],
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
) -> None:
    async def verify() -> None:
        app = server.create_app(
            _ORIGIN, _API_KEY, "Kore", SupervisionClient(tmp_path / "unused.sock")
        )
        relay = relays[0]

        async def fail() -> None:
            await relay.release.wait()
            raise failure

        monkeypatch.setattr(relay, "run", fail)
        async with (
            TestClient(TestServer(app)) as phone,
            phone.ws_connect("/ws", origin=_ORIGIN) as owner,
        ):
            await owner.receive_json(timeout=2)
            relay.release.set()
            close = await owner.receive(timeout=2)
            assert (close.type, close.data) == (WSMsgType.CLOSE, 4002)
            for origin, status in [(_ORIGIN, 503), ("https://other.example", 403)]:
                with pytest.raises(WSServerHandshakeError) as rejected:
                    await phone.ws_connect("/ws", origin=origin)
                assert rejected.value.status == status

    asyncio.run(verify())


def test_replacement_fences_late_audio_and_close(
    tmp_path: Path, relays: list[_FakeRelay]
) -> None:
    async def verify() -> None:
        app = server.create_app(
            _ORIGIN, _API_KEY, "Kore", SupervisionClient(tmp_path / "unused.sock")
        )
        relay = relays[0]
        async with (
            TestClient(TestServer(app)) as phone,
            phone.ws_connect("/ws", origin=_ORIGIN) as stale,
        ):
            await stale.receive_json(timeout=2)
            await stale.send_bytes(b"superseded audio")
            await asyncio.wait_for(relay.pending.wait(), timeout=2)
            relay.state = "hub_offline"
            try:
                async with phone.ws_connect("/ws", origin=_ORIGIN) as current:
                    assert await current.receive_json(timeout=2) == {
                        "type": "status",
                        "state": "hub_offline",
                    }
                    close = await stale.receive(timeout=2)
                    assert (close.type, close.data) == (WSMsgType.CLOSE, 4001)
                    relay.release.set()
                    await asyncio.wait_for(relay.discarded.wait(), timeout=2)
                    await current.send_bytes(b"current audio")
                    assert await asyncio.wait_for(relay.audio_frames.get(), 2) == (
                        b"current audio"
                    )
                    assert relay.audio_frames.empty()
                    await relay.output(b"playback")
                    assert await current.receive_bytes(timeout=2) == b"playback"
                    assert relay.starts == 1
            finally:
                relay.release.set()
        assert relay.stopped.is_set()

    asyncio.run(verify())


async def _get_page(socket_path: Path) -> bytes:
    app = server.create_app(_ORIGIN, _API_KEY, "Kore", SupervisionClient(socket_path))
    async with TestClient(TestServer(app)) as phone, phone.get("/") as response:
        assert response.status == 200
        return await response.read()


def test_wheel_and_editable_serve_identical_page(tmp_path: Path) -> None:
    expected = (_MEMBER / "static" / "index.html").read_bytes()
    assert Path(server.__file__).resolve().is_relative_to(_MEMBER / "src")
    assert asyncio.run(_get_page(tmp_path / "unused.sock")) == expected

    build = subprocess.run(
        ["uv", "build", "--wheel", "--offline", "--out-dir", str(tmp_path)],
        cwd=_MEMBER,
        capture_output=True,
        text=True,
    )
    assert build.returncode == 0, build.stderr
    (wheel,) = tmp_path.glob("*.whl")
    target = tmp_path / "installed"
    install = subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--offline",
            "--no-deps",
            "--target",
            str(target),
            str(wheel),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert install.returncode == 0, install.stderr
    probe = dedent("""\
        import asyncio
        import runpy
        import sys
        from pathlib import Path
        from voice_bridge import server

        assert Path(server.__file__).is_relative_to(Path(sys.argv[2]))
        get_page = runpy.run_path(sys.argv[1])["_get_page"]
        sys.stdout.buffer.write(asyncio.run(get_page(Path("unused.sock"))))
        """)
    installed = subprocess.run(
        [sys.executable, "-c", probe, __file__, str(target)],
        env={**os.environ, "PYTHONPATH": str(target)},
        cwd=tmp_path,
        capture_output=True,
    )
    assert installed.returncode == 0, installed.stderr.decode()
    assert installed.stdout == expected
