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

from denubis_supervision.adapters.codex import (
    CodexRpcClient,
    CodexRpcError,
    CodexRpcWire,
)
from denubis_supervision.client import call_fail_open, default_socket_path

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


def _wait_for_socket(sock_path: Path, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if sock_path.exists():
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                    conn.settimeout(0.2)
                    conn.connect(str(sock_path))
                return True
            except OSError:
                pass
        time.sleep(0.05)
    return False


def _query_tmux_identity(pane_id: str) -> tuple[int, str, str, int]:
    if pane_id:
        try:
            proc = subprocess.run(
                [
                    "tmux",
                    "display-message",
                    "-p",
                    "-t",
                    pane_id,
                    "#{pid}\t#{window_id}\t#{pane_id}\t#{pane_pid}",
                ],
                capture_output=True,
                text=True,
                timeout=0.4,
                check=False,
            )
            if proc.returncode == 0:
                parts = proc.stdout.strip().split("\t")
                if len(parts) == 4:
                    return int(parts[0]), parts[1], parts[2], int(parts[3])
        except OSError, ValueError, subprocess.SubprocessError:
            pass
    return max(os.getppid(), 1), "@0", pane_id or "%0", os.getpid()


def _register_presence(
    *,
    hub_socket: Path,
    codex_socket: Path,
    cwd: str,
    pane_id: str,
    thread_id: str | None = None,
) -> None:
    server_pid, window_id, final_pane, pane_pid = _query_tmux_identity(pane_id)
    call_fail_open(
        hub_socket,
        "register_presence",
        {
            "harness": "codex",
            "project_realpath": os.path.realpath(cwd),
            "tmux_server_pid": server_pid,
            "tmux_window": window_id,
            "tmux_pane": final_pane,
            "pid": pane_pid,
            "endpoint_kind": "codex_rpc",
            "endpoint_addr": str(codex_socket),
            "vendor_session_id": thread_id,
            "capabilities": list(_CODEX_CAPABILITIES),
        },
        connect_timeout=0.4,
        io_timeout=0.5,
    )


def _poll_and_register_thread(
    *,
    hub_socket: Path,
    codex_socket: Path,
    cwd: str,
    pane_id: str,
    stop_event: threading.Event,
    timeout: float = 20.0,
) -> None:
    _register_presence(
        hub_socket=hub_socket,
        codex_socket=codex_socket,
        cwd=cwd,
        pane_id=pane_id,
    )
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
                _register_presence(
                    hub_socket=hub_socket,
                    codex_socket=codex_socket,
                    cwd=cwd,
                    pane_id=pane_id,
                    thread_id=threads[-1],
                )
                return
        except OSError, CodexRpcError:
            stop_event.wait(0.25)
            continue
        stop_event.wait(0.25)


def _terminate_server(proc: subprocess.Popen[bytes], sock_path: Path) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)
    try:
        if sock_path.exists():
            sock_path.unlink()
    except OSError:
        pass


def main(argv: Sequence[str] | None = None) -> int:
    """Launch a private codex app-server + interactive codex --remote TUI."""
    user_args = list(sys.argv[1:] if argv is None else argv)
    codex_socket = _private_socket_path()
    hub_socket = default_socket_path()
    cwd = str(Path.cwd())
    pane_id = os.environ.get("TMUX_PANE", "")

    server_proc = subprocess.Popen(
        ["codex", "app-server", "--listen", f"unix://{codex_socket}"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    stop_event = threading.Event()
    try:
        if not _wait_for_socket(codex_socket, timeout=8.0):
            sys.stderr.write(
                f"codexw: timed out waiting for app-server socket {codex_socket}\n"
            )
            return 1
        watcher = threading.Thread(
            target=_poll_and_register_thread,
            kwargs={
                "hub_socket": hub_socket,
                "codex_socket": codex_socket,
                "cwd": cwd,
                "pane_id": pane_id,
                "stop_event": stop_event,
            },
            daemon=True,
        )
        watcher.start()
        env = dict(os.environ)
        env["DENUBIS_CODEX_SOCKET"] = str(codex_socket)
        tui_cmd = ["codex", "--remote", f"unix://{codex_socket}", *user_args]
        tui_proc = subprocess.Popen(tui_cmd, env=env)

        def _forward_signal(signum: int, _frame: object) -> None:
            if tui_proc.poll() is None:
                tui_proc.send_signal(signum)

        signal.signal(signal.SIGTERM, _forward_signal)
        return tui_proc.wait()
    finally:
        stop_event.set()
        _terminate_server(server_proc, codex_socket)


if __name__ == "__main__":
    raise SystemExit(main())
