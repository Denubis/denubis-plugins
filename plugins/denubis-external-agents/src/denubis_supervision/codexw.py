"""codexw: hand-launched Codex wrapper publishing app-server endpoint for idle wakes."""

from __future__ import annotations

import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from denubis_supervision.adapters.codex_connection import (
    CodexRpcClient,
    CodexRpcError,
    CodexRpcWire,
)
from denubis_supervision.client import call_fail_open, default_socket_path
from denubis_supervision.process_owner import (
    OwnedProcess,
    ProcessCleanupError,
    ProcessOwner,
)
from denubis_supervision.tmux import TmuxError, TmuxPaneGone, query_pane

if TYPE_CHECKING:
    from collections.abc import Sequence

_CODEX_CAPABILITIES: list[str] = [
    "presence",
    "send",
    "wake",
    "status",
    "tail",
    "new",
    "steer",
    "interrupt",
    "compact",
    "approve",
    "quota",
]


def _private_socket_path() -> Path:
    sock_dir = Path(tempfile.gettempdir()) / f"denubis-codexw-{os.getuid()}"
    sock_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    sock_dir.chmod(0o700)
    token = secrets.token_hex(6)
    return sock_dir / f"codexw-{os.getpid()}-{token}.sock"


def _wait_for_socket(
    sock_path: Path, stop_event: threading.Event, timeout: float = 5.0
) -> bool:
    deadline = time.monotonic() + timeout
    while not stop_event.is_set() and time.monotonic() < deadline:
        if sock_path.exists():
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                    conn.settimeout(0.2)
                    conn.connect(str(sock_path))
                return True
            except OSError:
                pass
        stop_event.wait(0.05)
    return False


def _register_presence(
    *,
    hub_socket: Path,
    codex_socket: Path,
    cwd: str,
    pane_id: str,
    thread_id: str | None = None,
) -> str | None:
    try:
        membership = query_pane(pane_id)
    except TmuxError:
        return None
    reply = call_fail_open(
        hub_socket,
        "register_presence",
        {
            "harness": "codex",
            "project_realpath": os.path.realpath(cwd),
            "tmux_server_pid": membership.server_pid,
            "tmux_window": membership.window_id,
            "tmux_pane": membership.pane_id,
            "pid": membership.pane_pid,
            "endpoint_kind": "codex_rpc",
            "endpoint_addr": str(codex_socket),
            "vendor_session_id": thread_id,
            "capabilities": list(_CODEX_CAPABILITIES),
        },
        connect_timeout=0.4,
        io_timeout=0.5,
    )
    presence_id = reply.get("presence_id") if reply is not None else None
    return presence_id if isinstance(presence_id, str) else None


def _poll_and_register_thread(
    *,
    hub_socket: Path,
    codex_socket: Path,
    cwd: str,
    pane_id: str,
    stop_event: threading.Event,
    server: OwnedProcess,
    timeout: float = 20.0,
) -> None:
    presence_id = _register_presence(
        hub_socket=hub_socket,
        codex_socket=codex_socket,
        cwd=cwd,
        pane_id=pane_id,
    )
    if presence_id is not None:
        server.set_presence(presence_id)
    deadline = time.monotonic() + timeout
    while not stop_event.is_set() and time.monotonic() < deadline:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as raw:
                wire = CodexRpcWire(raw, deadline=time.monotonic() + 1.5)
                raw.connect(str(codex_socket))
                wire.handshake()
                client = CodexRpcClient(wire)
                client.initialize()
                threads = client.loaded_threads()
                wire.close()
            if threads:
                presence_id = _register_presence(
                    hub_socket=hub_socket,
                    codex_socket=codex_socket,
                    cwd=cwd,
                    pane_id=pane_id,
                    thread_id=threads[-1],
                )
                if presence_id is not None:
                    server.set_presence(presence_id)
                return
        except OSError, CodexRpcError:
            stop_event.wait(0.25)
            continue
        stop_event.wait(0.25)


def main(argv: Sequence[str] | None = None) -> int:
    """Launch a private codex app-server + interactive codex --remote TUI."""
    try:
        pane = os.environ.get("TMUX_PANE")
        if not pane:
            raise TmuxPaneGone("no current pane")
        pane_id = query_pane(pane).pane_id
    except TmuxPaneGone:
        print("codexw must run inside tmux. Nothing started.", file=sys.stderr)
        return 0
    except TmuxError as exc:
        print(
            f"codexw: {' '.join(str(exc).splitlines())}. Nothing started.",
            file=sys.stderr,
        )
        return 0
    user_args = list(sys.argv[1:] if argv is None else argv)
    codex_socket = _private_socket_path()
    hub_socket = default_socket_path()
    cwd = str(Path.cwd())

    owner = ProcessOwner()
    try:
        return _launch_in_pane(
            owner,
            codex_socket,
            hub_socket,
            pane_id=pane_id,
            cwd=cwd,
            user_args=user_args,
        )
    except ProcessCleanupError as exc:
        print(f"codexw: {exc}", file=sys.stderr)
        return 1


def _launch_in_pane(
    owner: ProcessOwner,
    codex_socket: Path,
    hub_socket: Path,
    *,
    pane_id: str,
    cwd: str,
    user_args: list[str],
) -> int:
    tui_proc: subprocess.Popen[bytes] | None = None
    exit_signal: int | None = None
    stop_event = threading.Event()

    def _forward_signal(signum: int, _frame: object) -> None:
        nonlocal exit_signal
        exit_signal = signum
        stop_event.set()
        if tui_proc is not None:
            tui_proc.send_signal(signum)

    signals = (signal.SIGTERM, signal.SIGHUP)
    handlers = {signum: signal.signal(signum, _forward_signal) for signum in signals}
    try:
        server_proc = _start_server(owner, codex_socket, stop_event)
        if exit_signal is not None:
            return 128 + exit_signal
        if server_proc is None:
            return 1
        watcher = threading.Thread(
            target=_poll_and_register_thread,
            kwargs={
                "hub_socket": hub_socket,
                "codex_socket": codex_socket,
                "cwd": cwd,
                "pane_id": pane_id,
                "stop_event": stop_event,
                "server": server_proc,
            },
            daemon=True,
        )
        watcher.start()
        env = dict(os.environ)
        env["DENUBIS_CODEX_SOCKET"] = str(codex_socket)
        tui_cmd = ["codex", "--remote", f"unix://{codex_socket}", *user_args]
        tui_proc = subprocess.Popen(tui_cmd, env=env)
        if exit_signal is not None:
            tui_proc.send_signal(exit_signal)
        return tui_proc.wait()
    finally:
        stop_event.set()
        try:
            failures = owner.shutdown()
        finally:
            for signum, handler in handlers.items():
                signal.signal(signum, handler)
        if failures:
            raise ProcessCleanupError("; ".join(failures))


def _start_server(
    owner: ProcessOwner, socket: Path, stop_event: threading.Event
) -> OwnedProcess | None:
    with tempfile.TemporaryFile() as errors:
        child = owner.start(
            ["codex", "app-server", "--listen", f"unix://{socket}"],
            kind="codexw_app_server",
            sockets=(socket,),
            stdout=subprocess.DEVNULL,
            stderr=errors,
        )
        if _wait_for_socket(socket, stop_event, timeout=8.0):
            return child
        owner.stop(child)
        if not stop_event.is_set():
            errors.seek(0)
            detail = errors.read(2000).decode("utf-8", errors="replace").strip()
            message = f"timed out waiting for app-server socket {socket}"
            print(
                f"codexw: {message}: {detail}" if detail else f"codexw: {message}",
                file=sys.stderr,
            )
    return None


if __name__ == "__main__":
    raise SystemExit(main())
