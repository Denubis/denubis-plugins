"""Hook enrollment and the independent watcher process lifecycle."""

import argparse
import fcntl
import json
import os
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path

from .core import ThreadState, check_thread
from .reviewer import TerraReviewer
from .store import StateStore
from .transport import CodexBackend, ProtocolError, Proxy, RequestRefused

EVENTS = (
    "SessionStart",
    "Stop",
    "SubagentStop",
    "Interrupt",
    "SessionEnd",
    "UserPromptSubmit",
)


def endpoint() -> str:
    override = os.environ.get("CARRY_ON_SOCKET")
    if override:
        return override
    result = subprocess.run(
        ["codex", "app-server", "daemon", "version"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if result.returncode:
        raise RuntimeError("Codex daemon is unavailable: " + result.stderr.strip())
    info = json.loads(result.stdout)
    socket = info.get("socketPath")
    if not isinstance(socket, str) or not socket:
        raise RuntimeError("Codex daemon version did not report its control socket")
    return socket


def data_root() -> Path:
    value = os.environ.get("PLUGIN_DATA")
    if not value:
        raise RuntimeError("PLUGIN_DATA is required for carry-on state")
    return Path(value)


def spawn_watch(store: StateStore, socket: str) -> None:
    if (store.root / "disabled").exists():
        return
    entry = Path(__file__).resolve().parents[1] / "carry-on.py"
    with (store.root / "watcher.log").open("ab") as log:
        subprocess.Popen(
            [sys.executable, str(entry), "--watch", "--socket", socket],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
            close_fds=True,
        )


def _check_session(
    store: StateStore,
    state: ThreadState,
    backend: CodexBackend,
    reviewer: TerraReviewer,
) -> str:
    """Check one session; one that the daemon will not read leaves the rest alone."""
    state.read_error = ""
    try:
        return check_thread(
            state,
            backend,
            reviewer,
            now=time.time(),
            still_current=lambda current: (
                store.current(current) and not (store.root / "disabled").exists()
            ),
            reserve=store.reserve,
        )
    except RequestRefused as error:
        state.read_error = str(error)
        return "unreadable"


def check_sessions(
    store: StateStore,
    sessions: dict[str, ThreadState],
    backend: CodexBackend,
    reviewer: TerraReviewer,
) -> None:
    for state in sessions.values():
        if state.ended or (store.root / "disabled").exists():
            continue
        outcome = _check_session(store, state, backend, reviewer)
        if outcome != state.last_outcome and outcome not in {
            "inactive",
            "unchanged",
            "workers_running",
            "retry_limited",
        }:
            print(
                json.dumps(
                    {
                        "thread": state.thread_id,
                        "outcome": outcome,
                        "error": state.read_error or state.last_error,
                    }
                ),
                flush=True,
            )
        state.last_outcome = outcome
        store.save_if_current(state)


class _Connection:
    """The watcher's daemon connection: opened by a check, reopened after a close."""

    def __init__(self, socket: str):
        self.socket = socket
        self.backend: CodexBackend | None = None

    def check(self, store: StateStore, sessions: dict[str, ThreadState]) -> None:
        if self.backend is None:
            self.backend = CodexBackend(Proxy(self.socket))
        reviewer = TerraReviewer(self.backend.proxy)
        check_sessions(store, sessions, self.backend, reviewer)

    def close(self) -> None:
        if self.backend is not None:
            self.backend.proxy.close()
            self.backend = None


def watch(store: StateStore, socket: str) -> None:
    """Check the enrolled sessions until none is left or the daemon stays away."""
    with (store.root / "watcher.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        (store.root / "watcher.pid").write_text(str(os.getpid()))
        connection = _Connection(socket)
        failures = 0
        try:
            while not (store.root / "disabled").exists():
                sessions = store.sessions()
                if all(state.ended for state in sessions.values()):
                    return
                try:
                    connection.check(store, sessions)
                    failures = 0
                except (ProtocolError, OSError) as error:
                    failures += 1
                    print(f"carry-on: daemon error ({failures}/3): {error}", flush=True)
                    connection.close()
                    if failures >= 3:
                        return
                time.sleep(5)
        finally:
            connection.close()
            (store.root / "watcher.pid").unlink(missing_ok=True)


def read_hook_payload(payload: dict | None = None) -> dict:
    if payload is None:
        payload = json.load(sys.stdin)
    if not isinstance(payload, dict):
        raise ValueError("hook input must be a JSON object")
    return payload


def hook(store: StateStore, event: str, payload: dict | None = None) -> None:
    if (store.root / "disabled").exists():
        return
    payload = read_hook_payload(payload)
    if payload.get("agent_id") and event in {
        "SessionStart",
        "Stop",
        "UserPromptSubmit",
    }:
        return
    if event == "UserPromptSubmit":
        prompt = payload.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return
    thread_id = payload.get("session_id")
    cwd = payload.get("cwd")
    if not isinstance(thread_id, str) or not isinstance(cwd, str):
        raise ValueError("hook input is missing session_id or cwd")
    store.signal(thread_id, cwd, event)


def cleanup_hook(root: Path, event: str, payload: dict) -> None:
    """Persist root pause/end signals without discovering or contacting a daemon."""
    if payload.get("agent_id"):
        return
    thread_id, cwd = payload.get("session_id"), payload.get("cwd")
    if not isinstance(thread_id, str) or not isinstance(cwd, str):
        raise ValueError("hook input is missing session_id or cwd")
    for path in root.glob("*/state.json"):
        directory = path.parent
        if directory.is_symlink() or path.is_symlink():
            continue
        if len(directory.name) != 16 or any(
            c not in "0123456789abcdef" for c in directory.name
        ):
            continue
        store = StateStore(directory, None)
        if thread_id in store.sessions():
            store.signal(thread_id, cwd, event)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Codex continuation watcher controls")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--event", choices=EVENTS)
    mode.add_argument("--watch", action="store_true")
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--stop", action="store_true")
    mode.add_argument("--start", action="store_true")
    parser.add_argument("--socket")
    return parser


def _open_store(args: argparse.Namespace) -> tuple[StateStore, str]:
    socket = args.socket or endpoint()
    return StateStore(data_root(), socket), socket


def _run_hook(args: argparse.Namespace) -> None:
    """Handle the event named by ``--event``, or else by the input on stdin."""
    event, payload = args.event, None
    if event is None:
        payload = read_hook_payload()
        event = payload.get("hook_event_name")
        if event not in EVENTS:
            raise ValueError("hook input has an unsupported hook_event_name")
    if event in {"Interrupt", "SessionEnd"}:
        cleanup_hook(data_root(), event, read_hook_payload(payload))
        return
    store, socket = _open_store(args)
    hook(store, event, payload)
    spawn_watch(store, socket)


def print_status(store: StateStore) -> None:
    pid = store.root / "watcher.pid"
    status = {
        "disabled": (store.root / "disabled").exists(),
        "watcher_pid": pid.read_text().strip() if pid.exists() else None,
        "state_directory": str(store.root),
        "sessions": {key: asdict(value) for key, value in store.sessions().items()},
    }
    print(json.dumps(status, indent=2))


def _run_control(args: argparse.Namespace) -> None:
    store, socket = _open_store(args)
    if args.watch:
        watch(store, socket)
    elif args.status:
        print_status(store)
    elif args.stop:
        (store.root / "disabled").touch()
        print("carry-on disabled; watcher exits after its current bounded check")
    else:
        (store.root / "disabled").unlink(missing_ok=True)
        spawn_watch(store, socket)


def main() -> int:
    args = _build_parser().parse_args()
    control = args.watch or args.status or args.stop or args.start
    try:
        if control:
            _run_control(args)
        else:
            _run_hook(args)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"carry-on: {error}", file=sys.stderr)
        return 1 if control else 0
    return 0
