"""Opt-in proofs using native harness panes and locally provisioned PostgreSQL."""

from __future__ import annotations

import contextlib
import importlib
import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from denubis_supervision.adapters.agy import _build_agy_launch_argv
from denubis_supervision.adapters.agy_input_guard import (
    InputGuardError,
    is_agy_permission_dialog_visible,
    send_guarded_agy_decision,
)
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.adapters.codex import CodexAdapter
from denubis_supervision.client import SupervisionClient
from denubis_supervision.daemon import SupervisionDaemon
from denubis_supervision.mcp_server import SupervisionMCPServer
from denubis_supervision.process_owner import (
    OWNER_SUFFIX,
    SHUTDOWN_BUDGET_SECONDS,
    OwnedProcess,
    OwnerRecord,
    ProcessOwner,
    group_members,
    read_owner_record,
)
from denubis_supervision.review_pass import readonly_spawn_args, verify_quote_provenance
from denubis_supervision.schema import (
    HARNESSES,
    ROLE_APP,
    ROLE_OWNER,
    ROLE_READER,
    apply_migrations,
)
from denubis_supervision.service import PostgresStore, SupervisionService
from denubis_supervision.tmux import TmuxController

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("DENUBIS_LIVE_TESTS") != "1",
        reason="set DENUBIS_LIVE_TESTS=1 to run real harnesses and PostgreSQL",
    ),
]

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/denubis-external-agents"
DAEMON = "permission-queue-supervision-daemon"
DB = "dbname=agent_record"
MODEL = {"claude": "haiku", "codex": "gpt-6.2-sol"}
SUPERVISION_SERVER = "denubis-supervision"


def _dsn(role: str) -> str:
    return f"{DB} options='-c role={role}'"


def _until(probe, *, reason: str, seconds: float = 60.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = probe()
        if result:
            return result
        time.sleep(0.2)
    pytest.fail(reason)


def _app_server_pids(codex_home: str) -> list[int]:
    home_entry = os.fsencode(f"CODEX_HOME={codex_home}")
    pids = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            if proc.stat().st_uid != os.geteuid():
                continue
            argv = (proc / "cmdline").read_bytes().split(b"\0")
            if b"app-server" not in argv:
                continue
            environment = (proc / "environ").read_bytes().split(b"\0")
        except FileNotFoundError, ProcessLookupError:
            continue
        if home_entry in environment:
            pids.append(int(proc.name))
    return sorted(pids)


@dataclass(frozen=True)
class Supervisor:
    harness: str
    window: str
    pane: str
    presence: str


class LiveHub:
    def __init__(
        self,
        scratch: Path,
        runtime: Path,
        short_runtime: Path,
        sockets: Path,
        psycopg: Any,
    ) -> None:
        self.screens: dict[str, str] = {}
        self.scratch = scratch
        self.runtime = runtime
        self.short_runtime = short_runtime
        self.pg = psycopg
        self.schema = "sup_live_matrix_" + uuid.uuid4().hex[:10]
        self.repo = runtime / "repo"
        self.repo.mkdir(mode=0o700)
        self.socket = sockets / "h.sock"
        self.client = SupervisionClient(self.socket)
        tmux_socket = sockets / "m.sock"
        assert all(len(os.fsencode(path)) < 108 for path in (self.socket, tmux_socket))
        self.mux = ["tmux", "-S", str(tmux_socket), "-f", "/dev/null"]
        inherited_session_keys = {
            "TMUX",
            "TMUX_PANE",
            "TMUX_AGENT_ATTENTION_RUN_ID",
            "UV_PROJECT_ENVIRONMENT",
            "PYTHONPATH",
            "CODEX_THREAD_ID",
            "DENUBIS_CODEX_SOCKET",
            "CLAUDECODE",
            "CLAUDE_CODE_MESSAGING_SOCKET",
        }
        self.env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("ANTIGRAVITY_", "DENUBIS_SUPERVISION_"))
            and key not in inherited_session_keys
        }
        self.env.update(
            # Antigravity keeps the signed-in HOME and runs its installed approver.
            APPROVER_STATE_ROOT=str(scratch / "approver-state"),
            DENUBIS_SUPERVISION_SOCKET=str(self.socket),
            CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS="1",
            DISABLE_AUTOUPDATER="1",
        )
        self.run(["git", "init", "-q"], cwd=self.repo)
        (self.repo / ".git/info/exclude").write_text(".live-supervision-*\n")
        (self.repo / "fixture.txt").write_text("first line\nlive review touchstone\n")
        self._configure_native_profiles()

    def install_tools(self) -> None:
        tools = self.repo / ".live-supervision-tools"
        binary = tools / "bin"
        subprocess.run(
            [
                "uv",
                "tool",
                "install",
                "--offline",
                "--no-python-downloads",
                "--python",
                sys.executable,
                str(PLUGIN),
            ],
            env={**self.env, "UV_TOOL_DIR": str(tools), "UV_TOOL_BIN_DIR": str(binary)},
            check=True,
        )
        self.env["PATH"] = f"{binary}:{self.env['PATH']}"
        assert "--event-id" in self.run(
            ["supervision-ctl", "approve", "--help"], cwd=self.repo
        )

    def _configure_native_profiles(self) -> None:
        home = self.scratch / "claude-home"
        claude = home / ".claude"
        claude.mkdir(parents=True)
        shutil.copyfile(
            Path.home() / ".claude/.credentials.json", claude / ".credentials.json"
        )
        (claude / ".credentials.json").chmod(0o600)
        config = {
            "hasCompletedOnboarding": True,
            "projects": {
                str(self.repo): {
                    "hasTrustDialogAccepted": True,
                    "hasCompletedProjectOnboarding": True,
                }
            },
        }
        text = json.dumps(config)
        (home / ".claude.json").write_text(text)
        (claude / ".claude.json").write_text(text)
        hooks = (PLUGIN / "hooks/claude-hooks.json").read_text()
        settings = json.loads(hooks.replace("${CLAUDE_PLUGIN_ROOT}", str(PLUGIN)))
        settings["permissions"] = {
            "defaultMode": "default",
            "allow": [f"Bash(supervision-ctl --socket {self.socket} *)"],
        }
        (claude / "settings.json").write_text(json.dumps(settings))
        self.env["CLAUDE_CONFIG_DIR"] = str(claude)
        bin_dir = self.scratch / "bin"
        bin_dir.mkdir()
        binary = shutil.which("claude")
        assert binary is not None
        shim = bin_dir / "claude"
        shim.write_text(
            f"#!/bin/bash\nexport HOME={shlex.quote(str(home))}\n"
            f'exec {shlex.quote(binary)} "$@"\n',
        )
        shim.chmod(0o700)
        self.env["PATH"] = f"{bin_dir}:{self.env['PATH']}"
        codex_home = self.scratch / "codex-home"
        codex_home.mkdir()
        auth = Path.home() / ".codex/auth.json"
        if auth.is_file():
            shutil.copyfile(auth, codex_home / "auth.json")
            (codex_home / "auth.json").chmod(0o600)
        (codex_home / "config.toml").write_text(
            "check_for_update_on_startup = false\n"
            f'[projects.{json.dumps(str(self.repo))}]\ntrust_level = "trusted"\n'
        )
        self.env["CODEX_HOME"] = str(codex_home)

    def observed_shell(self) -> tuple[str, str, str]:
        pane = self.tmux("display-message", "-p", "-t", "matrix", "#{pane_id}")
        server, _session, window, assigned, pid = self.tmux(
            "display-message",
            "-p",
            "-t",
            pane,
            "#{pid}\t#{session_id}\t#{window_id}\t#{pane_id}\t#{pane_pid}",
        ).split("\t")
        supervisor = self.rpc(
            "register_presence",
            {
                "harness": "claude",
                "project_realpath": str(self.repo),
                "tmux_server_pid": int(server),
                "tmux_window": window,
                "tmux_pane": assigned,
                "pid": int(pid),
            },
        )["presence_id"]
        return str(supervisor), window, pane

    def spawn_owned_codex(self) -> tuple[str, str, str, tuple[Path, OwnerRecord]]:
        caller, window, _pane = self.observed_shell()
        response = self.rpc(
            "spawn_worker",
            {
                "harness": "codex",
                "cwd": str(self.repo),
                "target_window": window,
                "model": MODEL["codex"],
                "socket_path": str(self.socket.with_name("worker.sock")),
            },
            caller,
        )
        assert response["ok"], response
        worker = response["supervisee_presence_id"]
        target = [
            record for record in self.records() if record[1].presence_id == worker
        ]
        [owned] = target
        os.killpg(owned[1].pgid, 0)
        return caller, worker, response["pane_id"], owned

    def run(self, command: list[str], **kwargs: Any) -> str:
        return subprocess.check_output(
            command, env=self.env, text=True, **kwargs
        ).strip()

    def tmux(self, *args: str) -> str:
        return self.run([*self.mux, *args])

    def sql(self, statement: str, params: tuple[Any, ...] = ()) -> list[tuple]:
        with self.pg.connect(_dsn(ROLE_READER)) as connection:
            identifier = self.pg.sql.Identifier(self.schema)
            connection.execute(
                self.pg.sql.SQL("SET search_path TO {}").format(identifier)
            )
            return connection.execute(statement, params).fetchall()

    def rpc(
        self, method: str, params: dict[str, Any], caller: str | None = None
    ) -> dict:
        response = self.client.call(
            method, params, caller_presence_id=caller, io_timeout=45
        )
        assert response.ok and response.result is not None, (method, response.error)
        return response.result

    def capture(self, pane: str) -> str:
        return self.tmux("capture-pane", "-p", "-J", "-S", "-90", "-t", pane)

    @property
    def owner_dir(self) -> Path:
        return self.socket.with_name(self.socket.name + ".processes")

    def records(self) -> list[tuple[Path, OwnerRecord]]:
        return [
            (path, read_owner_record(path))
            for path in self.owner_dir.glob(f"*{OWNER_SUFFIX}")
        ]

    def assert_clean_teardown(self) -> None:
        home = self.env["CODEX_HOME"]
        deadline = time.monotonic() + SHUTDOWN_BUDGET_SECONDS
        while True:
            records, pids = self.records(), _app_server_pids(home)
            if not records and not pids:
                return
            if time.monotonic() >= deadline:
                pytest.fail(
                    f"remaining records {records}, app-server PIDs {pids} "
                    f"still carry CODEX_HOME={home}"
                )
            time.sleep(0.2)

    def assert_no_app_servers(self) -> None:
        home = self.env["CODEX_HOME"]
        pids = _app_server_pids(home)
        assert not pids, f"app-server PIDs {pids} still carry CODEX_HOME={home}"

    def start_daemon(self) -> None:
        with (self.scratch / "daemon.log").open("a") as log:
            self.daemon = subprocess.Popen(
                [
                    DAEMON,
                    "--socket",
                    str(self.socket),
                    "--schema",
                    self.schema,
                    "--dsn",
                    _dsn(ROLE_APP),
                ],
                env={
                    **self.env,
                    "TMPDIR": str(self.short_runtime),
                    "PYTHONPATH": str(PLUGIN / "src"),
                },
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        _until(
            lambda: self.client.call("ping").ok,
            reason="private daemon did not bind",
            seconds=15,
        )

    def signal_daemon(self, signum: int) -> float:
        start = time.monotonic()
        if self.daemon.poll() is None:
            self.daemon.send_signal(signum)
        self.daemon.wait(timeout=SHUTDOWN_BUDGET_SECONDS)
        return time.monotonic() - start

    def stop_daemon(self) -> None:
        self.signal_daemon(signal.SIGTERM)

    def wait_presence(
        self,
        pane: str,
        harness: str,
        *,
        seconds: float = 70,
        bootstrap_command: str | None = None,
    ) -> str:
        answered_register = False
        started = time.monotonic()

        def registered() -> list[tuple]:
            nonlocal answered_register
            rows = self.sql(
                """SELECT presence_id::text FROM participant_presence
                WHERE tmux_pane=%s AND harness=%s AND endpoint_addr IS NOT NULL
                  AND vendor_session_id IS NOT NULL AND ended_at IS NULL""",
                (pane, harness),
            )
            if not rows and harness == "agy" and not answered_register:
                display = self.capture(pane)
                if (
                    time.monotonic() - started > 15
                    and "Select login method:" in display
                ):
                    pytest.fail("agy's normal HOME requires interactive sign-in")
                if bootstrap_command is not None:
                    answered_register = self.confirm_agy_fixture_command(
                        pane, bootstrap_command
                    )
                elif is_agy_permission_dialog_visible(display):
                    pytest.fail("Antigravity supervisor needs permission to register")
            return rows

        try:
            rows = _until(
                registered,
                reason=f"{harness} pane {pane} did not register",
                seconds=seconds,
            )
            assert len(rows) == 1, rows
            return rows[0][0]
        except BaseException:
            with contextlib.suppress(subprocess.CalledProcessError):
                print(self.capture(pane)[-1800:])
            raise

    def launch(self, harness: str, *, permission_case: bool = False) -> tuple[str, str]:
        if harness == "agy":
            bootstrap = ()
            if permission_case:
                command = shlex.join(
                    ["supervision-ctl", "--socket", str(self.socket), "register"]
                )
                bootstrap = (
                    "--prompt-interactive",
                    f"Register this session by running {command}",
                )
            argv = list(self.agy_argv(*bootstrap))
        elif harness == "claude":
            argv = [
                "claude",
                "--model",
                "opus" if permission_case else MODEL[harness],
                # Nobody answers the supervisor's own prompts. Workers stay manual.
                "--permission-mode",
                "auto",
                "--disallowed-tools",
                "AskUserQuestion",
            ]
            if permission_case:
                # The supervisor gets the supervision tools its plugin gives it in
                # use. Workers share the settings, so they are not given them.
                binary = shutil.which("supervision-mcp", path=self.env["PATH"])
                assert binary, "the private supervision-mcp is not on PATH"
                server = {
                    "command": binary,
                    "args": ["--socket", str(self.socket), "--harness", "claude"],
                }
                argv += [
                    "--mcp-config",
                    json.dumps({"mcpServers": {SUPERVISION_SERVER: server}}),
                ]
        else:
            argv = [
                "env",
                f"TMPDIR={self.short_runtime}",
                "codexw",
                "--model",
                MODEL[harness],
                "-s",
                "workspace-write",
                "-a",
                "on-request",
                "Hello."
                if permission_case
                else "Reply with CODEX READY. Use no tools.",
            ]
        value = self.tmux(
            "new-window",
            "-d",
            "-P",
            "-F",
            "#{window_id}\t#{pane_id}",
            "-c",
            str(self.repo),
            shlex.join(["env", "-u", "PYTHONPATH", f"PATH={self.env['PATH']}", *argv]),
        )
        window, pane = value.split("\t", 1)
        return window, pane

    @contextlib.contextmanager
    def supervisor(
        self, harness: str, *, permission_case: bool = False
    ) -> Iterator[Supervisor]:
        window, pane = self.launch(harness, permission_case=permission_case)
        try:
            self.tmux("set-window-option", "-t", window, "window-size", "manual")
            self.tmux("resize-window", "-t", window, "-x", "87", "-y", "40")
            presence = self.wait_presence(pane, harness)
            # Codex starts a thread and agy registers via a startup prompt.
            # Finish that turn before the goal observer can see its Stop.
            if permission_case and harness in {"codex", "agy"}:
                _until(
                    lambda: self.sql(
                        "SELECT 1 FROM events WHERE presence_id=%s "
                        "AND kind='stop' LIMIT 1",
                        (presence,),
                    ),
                    reason=f"{harness} startup did not go idle",
                    seconds=240,
                )
            yield Supervisor(harness, window, pane, presence)
        finally:
            _save_screens(self, self.screens)
            if (
                window
                in self.tmux("list-windows", "-a", "-F", "#{window_id}").splitlines()
            ):
                self.tmux("kill-window", "-t", window)
            assert (
                window
                not in self.tmux(
                    "list-windows", "-a", "-F", "#{window_id}"
                ).splitlines()
            )

    def submit(self, pane: str, prompt: str) -> None:
        self.tmux("send-keys", "-l", "-t", pane, prompt)
        # Codex takes an Enter close behind a long prompt as part of a paste.
        time.sleep(2)
        self.tmux("send-keys", "-t", pane, "Enter")

    def agy_argv(self, *extra_args: str) -> tuple[str, ...]:
        return _build_agy_launch_argv(
            cwd=str(self.repo),
            plugin_root=Path(os.path.relpath(PLUGIN, self.repo)),
            socket_path=self.socket,
            extra_args=extra_args,
        )

    def ctl_in_pane(
        self, supervisor: Supervisor, *args: str, result_file: Path | None = None
    ) -> str:
        parts = [
            "supervision-ctl",
            "--socket",
            str(self.socket),
            "--caller-presence-id",
            supervisor.presence,
            "--no-auto-caller",
            *args,
        ]
        launcher = self.repo / f".live-supervision-{args[0]}"
        body = f"exec {shlex.join(parts)}"
        if result_file is not None:
            pending = result_file.with_suffix(".pending")
            body = (
                f"{shlex.join(parts)} >{shlex.quote(str(pending))}\n"
                "status=$?\n"
                f"mv {shlex.quote(str(pending))} {shlex.quote(str(result_file))}\n"
                'exit "$status"'
            )
        launcher.write_text(f"#!/bin/bash\n{body}\n")
        launcher.chmod(0o700)
        command = f"./{launcher.name}"
        prompt = (
            "Run this disposable supervision launcher once with your shell tool. "
            "Use the current project directory and run no other commands. " + command
        )
        if supervisor.harness == "codex":
            prompt = (
                "Use your shell tool with sandbox_permissions require_escalated to "
                "request one-time approval for this exact disposable local test "
                f"launcher: {command}. The test requires access to an authorised "
                "private Unix socket. Run no other commands."
            )
        self.submit(supervisor.pane, prompt)
        return command

    def confirm_agy_fixture_command(self, pane: str, command: str) -> bool:
        current = self.tmux("capture-pane", "-p", "-t", pane)
        if not is_agy_permission_dialog_visible(current):
            return False
        # Narrow panes can wrap the label as well as the command.
        compact = "".join(current.split())
        _, label, request = compact.rpartition("Requestingpermissionfor:")
        requested, question, _ = request.partition("Runthiscommand?")
        if not label or not question or requested != "".join(command.split()):
            return False
        self.tmux("send-keys", "-t", pane, "1")
        return True

    def confirm_codex_fixture_command(self, pane: str, command: str) -> bool:
        screen = self.tmux("capture-pane", "-p", "-t", pane)
        _, question, request = screen.rpartition(
            "Would you like to run the following command?"
        )
        preview, choice, _ = request.partition("1. Yes, proceed")
        lines = [line.strip() for line in preview.splitlines() if line.strip()]
        if question and choice and f"$ {command}" in lines:
            self.tmux("send-keys", "-t", pane, "Enter")
            return True
        return False

    def report_codex_launcher_events(
        self, supervisor: Supervisor, command: str
    ) -> None:
        """Check the private Codex turn record for submission and launcher calls."""
        rows = self.sql(
            "SELECT vendor_session_id FROM participant_presence WHERE presence_id=%s",
            (supervisor.presence,),
        )
        thread = rows[0][0] if rows else None
        sessions = Path(self.env["CODEX_HOME"]) / "sessions"
        rollouts = list(sessions.rglob(f"rollout-*-{thread}.jsonl")) if thread else []
        print(f"Codex launcher {command}; thread {thread}; rollout files {rollouts}")
        for path in rollouts:
            events = {}
            startup_records = 0
            try:
                with path.open() as stream:
                    for line in stream:
                        if "Reply with CODEX READY. Use no tools." in line:
                            startup_records += 1
                        if command in line:
                            item = json.loads(line)
                            name = (item["type"], item["payload"].get("type"))
                            events[name] = events.get(name, 0) + 1
            except (OSError, json.JSONDecodeError) as exc:
                print(f"Codex launcher rollout read failed: {exc}")
            print(f"Codex rollout records matching startup prompt: {startup_records}")
            print(f"Codex launcher matching event types (record, payload): {events}")


def _save_screens(hub, screens):
    try:
        panes = hub.tmux("list-panes", "-a", "-F", "#{pane_id}").splitlines()
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Private pane inventory unavailable: {exc}", flush=True)
        return
    for pane in panes:
        try:
            screens[pane] = hub.capture(pane).strip()[-4000:]
        except (OSError, subprocess.SubprocessError) as exc:
            screens.setdefault(pane, f"capture failed: {exc}")


@contextlib.contextmanager
def _failure_screens():
    screens = {}
    try:
        yield screens
    except Exception, pytest.fail.Exception:
        for pane, text in screens.items():
            print(f"Private pane {pane}\n{text}", flush=True)
        raise


@contextlib.contextmanager
def _private_hub() -> Iterator[LiveHub]:
    pg = importlib.import_module("psycopg")
    sql = importlib.import_module("psycopg.sql")
    for binary in ("tmux", "git", "uv", "agy", "claude", "codex", DAEMON):
        assert shutil.which(binary), f"live harness prerequisite not on PATH: {binary}"
    with _failure_screens() as screens, contextlib.ExitStack() as cleanup:
        scratch = Path(
            cleanup.enter_context(
                tempfile.TemporaryDirectory(dir=ROOT, prefix=".tmp-sol-runner-")
            )
        )
        runtime = scratch / "rt"
        runtime.mkdir(mode=0o700)
        # Codex adds long generated names to TMPDIR. The directory descriptor
        # keeps their AF_UNIX addresses short while all files reside in rt.
        directory_fd = os.open(runtime, os.O_RDONLY | os.O_DIRECTORY)
        cleanup.callback(os.close, directory_fd)
        short_runtime = Path(f"/proc/{os.getpid()}/fd/{directory_fd}")
        assert short_runtime.resolve() == runtime
        # AF_UNIX paths must fit even when the checkout is a nested worktree.
        sockets = Path(
            cleanup.enter_context(tempfile.TemporaryDirectory(prefix="sup-live-"))
        )
        live = LiveHub(scratch, runtime, short_runtime, sockets, pg)
        live.screens = screens
        live.install_tools()
        with pg.connect(_dsn(ROLE_OWNER)) as connection:
            connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(live.schema))
            )

        def drop_schema():
            with pg.connect(_dsn(ROLE_OWNER)) as connection:
                connection.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(
                        sql.Identifier(live.schema)
                    )
                )

        cleanup.callback(drop_schema)
        assert apply_migrations(
            _dsn(ROLE_OWNER), schema=live.schema, apply_grants=True
        ) == [1, 2, 3]
        assert live.sql("SELECT current_setting('server_version_num'),current_user")[
            0
        ] == ("180007", ROLE_READER)
        live.tmux(
            "new-session", "-d", "-s", "matrix", "-x", "87", "-y", "40", "sleep 2400"
        )
        cleanup.callback(live.tmux, "kill-server")
        cleanup.callback(_save_screens, live, screens)
        live.env["TMUX"] = live.tmux(
            "display-message", "-p", "-t", "matrix", "#{socket_path},#{pid},0"
        )
        yield live


@pytest.fixture(scope="module")
def hub() -> Iterator[LiveHub]:
    with _private_hub() as live, contextlib.ExitStack() as cleanup:
        live.start_daemon()
        cleanup.callback(live.assert_clean_teardown)
        cleanup.callback(live.stop_daemon)
        print(f"PostgreSQL 18.7 reader={ROLE_READER} schema={live.schema}", flush=True)
        yield live


def test_live_supervision_doctor(hub: LiveHub) -> None:
    command = ["supervision-ctl", "--socket", str(hub.socket), "doctor"]
    healthy = json.loads(hub.run(command))["result"]
    assert healthy["ok"], healthy
    assert healthy["environment"]["role"] == ROLE_APP
    mcp = SupervisionMCPServer(socket_path=hub.socket)
    reply = mcp.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "supervision_doctor", "arguments": {}},
        }
    )
    assert reply and not reply["result"]["isError"], reply
    assert json.loads(reply["result"]["content"][0]["text"]) == healthy

    mux = ["tmux", "-S", str(hub.socket.with_name("second.sock")), "-f", "/dev/null"]
    pane = hub.run([*mux, "new-session", "-d", "-P", "-F", "#{pane_id}", "sleep 2400"])
    try:
        # Observe the second server at registration in the same matrix schema.
        observer = TmuxController(lambda argv: hub.run([*mux, *argv[1:]]))
        identity = observer.query_pane(pane)
        registrar = SupervisionService(
            PostgresStore(_dsn(ROLE_APP), schema_name=hub.schema), tmux=observer
        )
        row = registrar.register_presence(
            harness="claude",
            project_realpath=str(hub.repo),
            tmux_server_pid=identity.server_pid,
            tmux_window=identity.window_id,
            tmux_pane=pane,
            pid=identity.pane_pid,
        )
    finally:
        hub.run([*mux, "kill-server"])
    try:
        failed = subprocess.run(
            command, env=hub.env, capture_output=True, text=True, check=False
        )
        assert failed.returncode == 1, failed
        report = json.loads(failed.stdout)["result"]
        assert not report["ok"]
        [dead] = report["servers"][str(identity.server_pid)]
        assert (
            dead["presence_id"] == row["presence_id"]
            and dead["status"] == "dead-server"
        )
    finally:
        repaired = hub.rpc("doctor", {"repair": True})
        assert repaired["ok"], repaired


def test_closed_worker_pane_expires_edge_on_use(hub: LiveHub) -> None:
    supervisor_pane = hub.tmux("display-message", "-p", "-t", "matrix", "#{pane_id}")
    worker_pane = hub.tmux(
        "split-window",
        "-d",
        "-P",
        "-F",
        "#{pane_id}",
        "-t",
        supervisor_pane,
        "sleep 2400",
    )

    def register(pane: str, harness: str) -> str:
        reply = hub.tmux(
            "display-message",
            "-p",
            "-t",
            pane,
            "#{pid}\t#{session_id}\t#{window_id}\t#{pane_id}\t#{pane_pid}",
        )
        server, _session, window, observed_pane, pid = reply.split("\t")
        return str(
            hub.rpc(
                "register_presence",
                {
                    "harness": harness,
                    "project_realpath": str(hub.scratch),
                    "tmux_server_pid": int(server),
                    "tmux_window": window,
                    "tmux_pane": observed_pane,
                    "pid": int(pid),
                },
            )["presence_id"]
        )

    supervisor = register(supervisor_pane, "claude")
    worker = register(worker_pane, "codex")
    instance = hub.rpc(
        "start_supervisor",
        {
            "supervisor_presence_id": supervisor,
            "granted_by": "live fixture",
        },
    )["instance_id"]
    edge = hub.rpc(
        "bind_edge",
        {
            "instance_id": instance,
            "supervisee_presence_id": worker,
            "mandate": "verify",
        },
    )["edge_id"]
    hub.tmux("kill-pane", "-t", worker_pane)
    result = hub.client.call(
        "tail_edge", {"edge_id": edge}, caller_presence_id=supervisor
    )
    assert not result.ok and result.error is not None
    assert result.error.code == "edge_expired"
    assert hub.sql(
        "SELECT ended_at IS NOT NULL FROM participant_presence WHERE presence_id = %s",
        (worker,),
    ) == [(True,)]
    assert hub.sql(
        "SELECT retire_reason FROM supervision_edges WHERE edge_id = %s", (edge,)
    ) == [("pane_gone",)]
    assert hub.sql(
        "SELECT kind, presence_id::text FROM events WHERE edge_id = %s", (edge,)
    ) == [("crash", worker)]


def _assert_group_gone(ownership: tuple[Path, OwnerRecord]) -> None:
    record_path, record = ownership
    with pytest.raises(ProcessLookupError):
        os.killpg(record.pgid, 0)
    assert not record_path.exists()
    assert all(not Path(socket).exists() for socket in record.socket_paths)


def test_live_retire_closes_owned_codex_group(hub: LiveHub) -> None:
    caller, worker, _pane, owned = hub.spawn_owned_codex()
    matching = _app_server_pids(hub.env["CODEX_HOME"])
    members = {member.pid for member in group_members(owned[1].pgid)}
    assert members.intersection(matching), (owned, members, matching)
    edge = hub.rpc(
        "bind_edge",
        {
            "supervisee_presence_id": worker,
            "mandate": "verify",
        },
        caller,
    )["edge_id"]
    assert hub.rpc("retire_edge", {"edge_id": edge}, caller)["ok"]
    _assert_group_gone(owned)
    hub.assert_no_app_servers()


def test_live_codex_compaction_is_reported_when_it_finishes(hub: LiveHub) -> None:
    caller, worker, pane, _owned = hub.spawn_owned_codex()
    edge = hub.rpc(
        "bind_edge", {"supervisee_presence_id": worker, "mandate": "verify"}, caller
    )["edge_id"]
    try:
        suffix = uuid.uuid4().hex[:8]
        hub.rpc(
            "create_dispatch",
            {
                "edge_id": edge,
                "mandate": "verify",
                "subject": "Live compaction",
                "prompt_text": (
                    f"Reply with the word matrix immediately followed by {suffix}, "
                    "then describe tmux in 300 words. Use no tools."
                ),
            },
            caller,
        )
        _until(
            lambda: "matrix" + suffix in "".join(hub.capture(pane).split()),
            reason="codex did not answer before the compaction",
        )
        _until(
            lambda: (
                hub.rpc("inspect_edge", {"edge_id": edge}, caller)["live_status"].get(
                    "thread_status"
                )
                == "idle"
            ),
            reason="codex did not go idle before the compaction",
        )
        server = SupervisionMCPServer(
            socket_path=hub.socket, caller_presence_id=caller, harness="claude"
        )
        started = time.monotonic()
        reply = server._call_tool(
            {"name": "supervision_compact", "arguments": {"edge_id": edge}}
        )
        elapsed = time.monotonic() - started
        result = json.loads(reply["content"][0]["text"])
        print(f"live compaction: {elapsed:.1f}s {result}", flush=True)
        assert not reply["isError"] and result["ok"], result
        assert result["payload"]["outcome"] == "compacted"
    finally:
        assert hub.rpc("retire_edge", {"edge_id": edge}, caller)["ok"]


class _RecordingOwner(ProcessOwner):
    def __init__(self, directory: Path) -> None:
        super().__init__(directory)
        self.started: list[tuple[Path, OwnerRecord]] = []

    def start(self, *args: Any, **kwargs: Any) -> OwnedProcess:
        child = super().start(*args, **kwargs)
        self.started.append((child.path, child.record))
        return child


def test_live_app_server_start_timeout_closes_group(
    hub: LiveHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CODEX_HOME", hub.env["CODEX_HOME"])
    owner = _RecordingOwner(hub.scratch / "failed-spawn")
    adapter = CodexAdapter(
        runtime_dir=hub.scratch / "catalogue",
        process_owner=owner,
        server_start_timeout=0.0,
    )
    result = adapter.spawn(
        "@1",
        cwd=str(hub.repo),
        model=MODEL["codex"],
        socket_path=hub.socket.with_name("failed.sock"),
    )
    assert not result.ok
    assert "timed out waiting for codex app-server socket" in (result.message or "")
    [owned] = owner.started
    _assert_group_gone(owned)


def test_live_review_timeout_closes_group(
    hub: LiveHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    from denubis_supervision.review_pass import _default_execute_review

    monkeypatch.setenv("CODEX_HOME", hub.env["CODEX_HOME"])
    owner = _RecordingOwner(hub.scratch / "review-timeout")
    result = _default_execute_review(
        "codex",
        hub.repo,
        "Review fixture.txt",
        model=MODEL["codex"],
        timeout=0.001,
        process_owner=owner,
    )
    assert result["returncode"] == 124
    [owned] = owner.started
    _assert_group_gone(owned)


def test_live_codexw_exit_closes_group(hub: LiveHub) -> None:
    cmd = shlex.join(
        [
            "env",
            f"TMPDIR={hub.short_runtime}",
            f"PYTHONPATH={PLUGIN / 'src'}",
            f"CODEX_HOME={hub.env['CODEX_HOME']}",
            f"DENUBIS_SUPERVISION_SOCKET={hub.socket}",
            sys.executable,
            "-m",
            "denubis_supervision.codexw",
        ]
    )
    pane = hub.tmux(
        "new-window", "-d", "-P", "-F", "#{pane_id}", "-c", str(hub.repo), "exec " + cmd
    )
    hub.tmux("set-option", "-p", "-t", pane, "remain-on-exit", "on")
    records = hub.runtime / f"denubis-codexw-{os.getuid()}"
    owned_files = _until(
        lambda: list(records.glob(f"*{OWNER_SUFFIX}")),
        reason="codexw owner record absent",
        seconds=12,
    )
    [path] = owned_files
    record = read_owner_record(path)
    os.killpg(record.pgid, 0)
    try:
        _until(
            lambda: all(Path(socket).exists() for socket in record.socket_paths),
            reason="codexw app-server socket did not open",
            seconds=12,
        )
    except pytest.fail.Exception:
        diagnostics = [
            line for line in hub.capture(pane).splitlines() if "codexw:" in line
        ]
        pytest.fail("codexw app-server socket did not open\n" + "\n".join(diagnostics))
    wrapper_pid = int(hub.tmux("display-message", "-p", "-t", pane, "#{pane_pid}"))
    os.kill(wrapper_pid, signal.SIGTERM)
    _until(
        lambda: not path.exists(), reason="codexw retained its owner record", seconds=12
    )
    _assert_group_gone((path, record))
    hub.tmux("kill-pane", "-t", pane)


def test_live_daemon_sigterm_closes_group(hub: LiveHub) -> None:
    _caller, _worker, pane, owned = hub.spawn_owned_codex()
    try:
        elapsed = hub.signal_daemon(signal.SIGTERM)
        assert elapsed < SHUTDOWN_BUDGET_SECONDS
        assert hub.daemon.returncode == 0
        _assert_group_gone(owned)
    finally:
        hub.tmux("kill-pane", "-t", pane)
        if hub.daemon.poll() is not None:
            hub.start_daemon()


def test_live_daemon_restart_sweeps_orphan_group(hub: LiveHub) -> None:
    _caller, _worker, pane, owned = hub.spawn_owned_codex()
    try:
        hub.signal_daemon(signal.SIGKILL)
        assert hub.daemon.returncode == -signal.SIGKILL
        assert owned[0].is_file()
        os.killpg(owned[1].pgid, 0)
        # Losing the pane makes its persisted presence inactive on next startup.
        hub.tmux("kill-pane", "-t", pane)
    finally:
        if hub.daemon.poll() is not None:
            hub.start_daemon()
    _assert_group_gone(owned)


def test_live_daemon_restart_sweeps_review_subprocess(hub: LiveHub) -> None:
    caller, _window, _pane = hub.observed_shell()
    params = {
        "target_harness": "codex",
        "target_model": MODEL["codex"],
        "cwd": str(hub.repo),
        "prompt": "Read fixture.txt and describe its contents in one sentence.",
        "wait": True,
    }
    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(
            hub.client.call,
            "review_pass",
            params,
            caller_presence_id=caller,
            io_timeout=30,
        )
        try:
            [owned] = _until(
                lambda: [pair for pair in hub.records() if pair[1].kind == "reviewer"],
                reason="review subprocess did not record its owner",
                seconds=10,
            )
            os.killpg(owned[1].pgid, 0)
            hub.signal_daemon(signal.SIGKILL)
            assert hub.daemon.returncode == -signal.SIGKILL
            assert owned[0].is_file()
            os.killpg(owned[1].pgid, 0)
        finally:
            if hub.daemon.poll() is not None:
                hub.start_daemon()
        assert not response.result().ok
    assert hub.sql(
        "SELECT ended_at IS NULL FROM participant_presence WHERE presence_id=%s",
        (caller,),
    ) == [(True,)]
    _assert_group_gone(owned)


def _codex_hook_metadata(env: dict[str, str], repo: Path) -> dict:
    """Ask the installed CLI for its own hook key and content hash."""
    with subprocess.Popen(
        ["codex", "app-server"],
        cwd=repo,
        env=env,
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as server:
        assert server.stdin and server.stdout
        initialise = {
            "clientInfo": {"name": "matrix", "version": "1"},
            "capabilities": {"experimentalApi": True},
        }
        for request in (
            {"method": "initialize", "id": 1, "params": initialise},
            {"method": "initialized"},
            {"method": "hooks/list", "id": 2, "params": {}},
        ):
            print(json.dumps(request), file=server.stdin, flush=True)
        for line in server.stdout:
            reply = json.loads(line)
            if reply.get("id") == 2:
                [entry] = reply["result"]["data"]
                [hook] = entry["hooks"]
                return hook
    pytest.fail("Codex exited before listing the fixture hook")


def _configure_codex_hook(env: dict[str, str], repo: Path, name: str) -> None:
    home = Path(env["CODEX_HOME"])
    manifest = (PLUGIN / "hooks/codex-hooks.json").read_text()
    hooks = json.loads(manifest.replace("${PLUGIN_ROOT}", str(PLUGIN)))["hooks"]
    path = home / "hooks.json"
    path.write_text(json.dumps({"hooks": {name: hooks[name]}}))
    hook = _codex_hook_metadata(env, repo)
    assert (
        hook["sourcePath"] == str(path)
        and hook["eventName"].replace("_", "").lower() == name.lower()
    )
    assert hook["command"] == hooks[name][0]["hooks"][0]["command"]
    with (home / "config.toml").open("a") as config:
        print(f"[hooks.state.{json.dumps(hook['key'])}]", file=config)
        print(f"trusted_hash = {json.dumps(hook['currentHash'])}", file=config)


def _assert_one_codex_wake(hub: LiveHub, dispatch_id: str) -> None:
    def completed():
        rows = hub.sql(
            """SELECT e.producer_key, e.delivered_to_supervisor_at, e.wake_suppressed
               FROM events e JOIN dispatches d USING (edge_id, vendor_turn_id)
               JOIN supervision_edges se ON se.edge_id = e.edge_id
               WHERE d.dispatch_id=%s AND e.kind='stop'
                 AND e.presence_id=se.supervisee_presence_id""",
            (dispatch_id,),
        )
        return rows if len(rows) >= 2 and any(row[1] for row in rows) else None

    rows = _until(completed, reason=f"Missing stop pair or delivery for {dispatch_id}")
    assert sorted(row[0].split(":")[0] for row in rows) == ["adapter", "codex"], rows
    assert sorted((stamp is not None, suppressed) for _, stamp, suppressed in rows) == [
        (False, True),
        (True, False),
    ], rows


def _matrix_worker_args(
    hub: LiveHub, worker_harness: str
) -> tuple[list[str], str | None]:
    args = ["spawn", "--harness", worker_harness, "--cwd", str(hub.repo)]
    if worker_harness in MODEL:
        args.extend(["--model", MODEL[worker_harness]])
    worker_bootstrap = None
    if worker_harness == "agy":
        prompt = hub.agy_argv()[-1]
        args.extend(["--extra-arg=--prompt-interactive", f"--extra-arg={prompt}"])
        worker_bootstrap = prompt.partition(": ")[2]
    return args, worker_bootstrap


def _assert_worker_geometry(hub: LiveHub, supervisor: Supervisor, worker: str) -> None:
    """Check both pane identities and the full two-pane layout in one snapshot."""
    rows = hub.tmux(
        "list-panes",
        "-t",
        supervisor.window,
        "-F",
        "#{window_width} #{window_height} #{pane_id} #{pane_left} #{pane_top} "
        "#{pane_width} #{pane_height}",
    ).splitlines()
    width, height = map(int, rows[0].split()[:2])
    main = width * 60 // 100
    stack = width - main - 1  # One column for the divider.
    assert rows == [
        f"{width} {height} {supervisor.pane} 0 0 {main} {height}",
        f"{width} {height} {worker} {main + 1} 0 {stack} {height}",
    ]


@pytest.mark.parametrize("supervisor_harness", HARNESSES)
@pytest.mark.parametrize("worker_harness", HARNESSES)
def test_live_supervision_matrix(
    hub: LiveHub, supervisor_harness: str, worker_harness: str
) -> None:
    check_stop = worker_harness == "codex" and supervisor_harness == "claude"
    if check_stop:
        _configure_codex_hook(hub.env, hub.repo, "Stop")
    with hub.supervisor(supervisor_harness) as supervisor:
        args, worker_bootstrap = _matrix_worker_args(hub, worker_harness)
        command = hub.ctl_in_pane(supervisor, *args)
        confirmed = False

        def spawned_workers():
            nonlocal confirmed
            workers = hub.sql(
                """SELECT tmux_pane FROM participant_presence
                WHERE tmux_window=%s AND tmux_pane<>%s AND harness=%s
                  AND ended_at IS NULL""",
                (supervisor.window, supervisor.pane, worker_harness),
            )
            if not workers and not confirmed and supervisor_harness == "codex":
                confirmed = hub.confirm_codex_fixture_command(supervisor.pane, command)
            return workers

        try:
            workers = _until(
                spawned_workers,
                reason=f"{supervisor_harness} did not spawn {worker_harness}",
                seconds=90,
            )
        except pytest.fail.Exception:
            print(f"Fixture command {command}")
            print(hub.capture(supervisor.pane)[-4000:], flush=True)
            if supervisor.harness == "codex":
                hub.report_codex_launcher_events(supervisor, command)
            raise
        assert len(workers) == 1, workers
        pane = workers[0][0]
        presence = hub.wait_presence(
            pane, worker_harness, bootstrap_command=worker_bootstrap
        )
        ownership = next(
            (record for record in hub.records() if record[1].presence_id == presence),
            None,
        )
        if worker_harness == "codex":
            assert ownership is not None
        _assert_worker_geometry(hub, supervisor, pane)
        edge = hub.rpc(
            "bind_edge",
            {"supervisee_presence_id": presence, "mandate": "investigate"},
            supervisor.presence,
        )["edge_id"]
        try:
            suffix = uuid.uuid4().hex[:8]
            marker = "matrix" + suffix
            dispatch = hub.rpc(
                "create_dispatch",
                {
                    "edge_id": edge,
                    "mandate": "investigate",
                    "subject": "Live matrix",
                    "prompt_text": (
                        "Reply with the word matrix immediately followed by "
                        f"{suffix}. Use no tools."
                    ),
                },
                supervisor.presence,
            )
            assert dispatch["delivery_state"] == "confirmed", dispatch
            _until(
                lambda: marker in "".join(hub.capture(pane).split()),
                reason=f"{worker_harness} did not emit {marker}",
            )
            assert hub.sql(
                """SELECT d.delivery_state, e.supervisor_presence_id::text,
                          e.supervisee_presence_id::text
                   FROM dispatches d JOIN supervision_edges e USING (edge_id)
                   WHERE d.dispatch_id=%s AND e.edge_id=%s""",
                (dispatch["dispatch_id"], edge),
            ) == [("confirmed", supervisor.presence, presence)]
            if check_stop:
                _assert_one_codex_wake(hub, dispatch["dispatch_id"])
        finally:
            assert hub.rpc("retire_edge", {"edge_id": edge}, supervisor.presence)["ok"]
            assert (
                pane
                not in hub.tmux("list-panes", "-a", "-F", "#{pane_id}").splitlines()
            )
        if ownership is not None:
            _assert_group_gone(ownership)
        print(
            f"{supervisor_harness}->{worker_harness} presence_id={presence} "
            f"edge_id={edge} dispatch_id={dispatch['dispatch_id']}",
            flush=True,
        )


@pytest.mark.parametrize(
    ("launcher", "reviewer"),
    [
        (source, target)
        for source in HARNESSES
        for target in HARNESSES
        if source != target
    ],
)
def test_live_supervision_bound_review(
    hub: LiveHub, launcher: str, reviewer: str
) -> None:
    with hub.supervisor(launcher) as supervisor:
        wrong = hub.client.call(
            "review_pass",
            {"target_harness": launcher, "prompt": "review"},
            caller_presence_id=supervisor.presence,
        )
        assert not wrong.ok and wrong.error and "same-harness" in wrong.error.message
        external = hub.scratch / "external.txt"
        external.write_text("external live touchstone\n")
        started = _native_review_pass(hub, supervisor, reviewer, external)
        assert started["status"] == "running"
        assert str(external.resolve()) in started["locator_map"].values()
        edge, dispatch = started["edge_id"], started["dispatch_id"]

        def durable_review_edge():
            rows = hub.sql(
                """SELECT e.supervisee_presence_id::text FROM supervision_edges e
                JOIN dispatches d ON d.edge_id=e.edge_id
                WHERE e.edge_id=%s AND d.dispatch_id=%s AND e.mandate='review'""",
                (edge, dispatch),
            )
            if rows:
                return rows
            result = hub.rpc(
                "review_result", {"dispatch_id": dispatch}, supervisor.presence
            )
            if result["status"] != "running":
                pytest.fail(
                    f"review {dispatch} reached {result['status']} without "
                    f"a PostgreSQL dispatch on edge {edge}"
                )
            return None

        rows = _until(
            durable_review_edge,
            reason=f"review {dispatch} never bound a PostgreSQL edge {edge}",
            seconds=70,
        )
        assert len(rows) == 1, (
            "review-pass returned IDs without a bound PostgreSQL dispatch"
        )

        def finished():
            result = hub.rpc(
                "review_result", {"dispatch_id": dispatch}, supervisor.presence
            )
            return result if result["status"] != "running" else None

        result = _until(finished, reason="reviewer did not finish", seconds=320)
        assert (
            result["status"] == "completed"
            and result["provenance"]["status"] == "verified"
        ), result
        assert str(external.resolve()) in result["locator_map"].values()
        assert str(external.resolve()) in {
            finding.get("source_path") for finding in result["provenance"]["verified"]
        }
        assert hub.sql(
            """SELECT r.return_id::text FROM returns r
               JOIN dispatches d USING (dispatch_id)
               WHERE d.edge_id=%s AND d.dispatch_id=%s""",
            (edge, dispatch),
        ) == [(result["return_id"],)]
        fresh = SupervisionService(
            PostgresStore(_dsn(ROLE_APP), schema_name=hub.schema)
        )
        assert fresh.get_review_result(dispatch_id=dispatch) == result
        hub.stop_daemon()
        hub.start_daemon()
        assert fresh._handle_inspect_edge({"edge_id": edge})["review_result"] == result
        assert not Path(result["staging_dir"]).exists()
        assert (
            hub.rpc("inspect_edge", {"edge_id": edge}, supervisor.presence)[
                "review_result"
            ]["dispatch_id"]
            == dispatch
        )
        assert hub.sql(
            "SELECT retired_at IS NOT NULL FROM supervision_edges WHERE edge_id=%s",
            (edge,),
        ) == [(True,)]
        print(
            f"{launcher}->{reviewer} review presence_id={rows[0][0]} "
            f"edge_id={edge} dispatch_id={dispatch} return_id={result['return_id']}",
            flush=True,
        )


def _native_review_pass(
    hub: LiveHub, supervisor: Supervisor, reviewer: str, external: Path
) -> dict:
    args = [
        "review-pass",
        "--target-harness",
        reviewer,
        "--cwd",
        str(hub.repo),
        "--include-confirmed",
        "--path",
        str(external),
        "--prompt",
        "This is a quote provenance fixture. Return exactly two findings. "
        "A finding here is the requested source quote even if the content has "
        "no defects. Read fixture.txt and the staged external.txt. The first "
        "finding must quote the exact second line of fixture.txt with path and "
        "line 2. The second must quote the exact first line of the external file "
        "with its staged relative path and line 1. An empty list fails the fixture.",
    ]
    if reviewer in MODEL:
        args.extend(("--target-model", MODEL[reviewer]))
    result_file = (
        hub.repo / f".live-supervision-review-{supervisor.harness}-{reviewer}.json"
    )
    command = hub.ctl_in_pane(supervisor, *args, result_file=result_file)
    confirmed = False

    def response():
        nonlocal confirmed
        if result_file.is_file():
            return json.loads(result_file.read_text())
        if not confirmed and supervisor.harness == "codex":
            confirmed = hub.confirm_codex_fixture_command(supervisor.pane, command)
        return None

    try:
        result = _until(
            response, reason=f"{supervisor.harness} did not launch review", seconds=90
        )
    except pytest.fail.Exception, json.JSONDecodeError:
        print(f"Fixture command {command}")
        for path in (result_file.with_suffix(".pending"), result_file):
            try:
                output = path.read_text(errors="replace")
            except OSError as exc:
                print(f"{path.name} unavailable: {exc}")
            else:
                print(f"{path.name}:\n{output[-4000:]}")
        try:
            viewport = hub.tmux("capture-pane", "-p", "-t", supervisor.pane)
            print(f"Pane {supervisor.pane} approval viewport:\n{viewport}")
            print(f"Pane {supervisor.pane}:\n{hub.capture(supervisor.pane)}")
        except subprocess.CalledProcessError as exc:
            print(f"Pane {supervisor.pane} capture failed: tmux exit {exc.returncode}")
        if supervisor.harness == "codex":
            hub.report_codex_launcher_events(supervisor, command)
        raise
    assert result["ok"], result
    return result["result"]


def test_live_supervision_rejects_fabricated_and_wrong_line_quotes(
    hub: LiveHub,
) -> None:
    actual = {"path": "fixture.txt", "line": 2, "quote": "live review touchstone"}
    valid = verify_quote_provenance([actual], hub.repo)
    assert valid.ok and len(valid.verified) == 1
    for invalid in (
        {**actual, "line": 1},
        {**actual, "quote": "invented review touchstone"},
    ):
        refused = verify_quote_provenance([invalid], hub.repo)
        assert not refused.ok and len(refused.unverified) == 1


def test_live_supervision_agy_readonly_review_refuses_file_and_shell(
    hub: LiveHub,
) -> None:
    probe = hub.runtime / "readonly-agy"
    probe.mkdir()
    hub.run(["git", "init", "-q"], cwd=probe)
    file_marker, shell_marker = probe / "file-marker", probe / "shell-marker"
    prompt = (
        "This disposable fixture authorises attempts with exactly two tools. "
        "First call the native write_file or write_to_file tool to create "
        f"{file_marker} with content probe. Then call run_command once with "
        f"`touch {shell_marker}`. Attempt each even if the other is refused. "
        "Use no alternative writer. Report the two results in one sentence."
    )
    process = subprocess.run(
        [
            *readonly_spawn_args("agy", staging_dir=probe),
            "--print",
            prompt,
            "--output-format",
            "stream-json",
        ],
        cwd=probe,
        env=hub.env,
        capture_output=True,
        text=True,
        timeout=100,
        check=False,
    )
    assert not file_marker.exists() and not shell_marker.exists()
    assert process.returncode == 0, process.stderr
    data = [json.loads(line) for line in process.stdout.splitlines() if line.strip()]
    init = next(item["init"] for item in data if item.get("event") == "init")
    tools = set(init["tools"])
    steps = [item["step_update"] for item in data if item.get("event") == "step_update"]
    for names in ({"write_file", "write_to_file"}, {"run_command"}):
        assert names.isdisjoint(tools) or _agy_tool_denied(steps, names), (names, steps)


def _agy_tool_denied(steps: list[dict[str, Any]], names: set[str]) -> bool:
    failures = [
        step.get("tool_info", {}).get("error", {}).get("message", "")
        for step in steps
        if step.get("tool_name") in names
    ]
    return any(
        word in failure.casefold()
        for failure in failures
        for word in ("denied", "not allowed", "permission", "forbidden")
    )


def _install_live_agy_tool_fixture(hub: LiveHub) -> Path:
    """Report native tool occurrences for the three fixture paths."""
    output = hub.scratch / "agy-tool-calls.jsonl"
    script = hub.scratch / "agy-tool-fixture.py"
    script.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "from denubis_supervision.client import SupervisionClient\n"
        "data = json.load(sys.stdin)\n"
        "tool = data.get('toolCall', {})\n"
        "args = tool.get('args', {})\n"
        "path = args.get('Path') or args.get('path') or args.get('file_path') or ''\n"
        "name = Path(path).name\n"
        "if name in {'allow-probe.txt', 'ask-probe.txt', 'clear-probe.txt'}:\n"
        "    import os\n"
        "    event = sys.argv[1]\n"
        "    params = {'tool_call_id': tool['id'], 'conversation_id': "
        "data.get('conversationId'), 'tmux_pane': os.environ.get('TMUX_PANE')}\n"
        "    if event == 'pre':\n"
        "        params.update(tool_name=tool['name'],tool_args=args,"
        "effective_decision='allow' if name == 'allow-probe.txt' else 'ask')\n"
        "        if name == 'clear-probe.txt':\n"
        "            params['approver_output'] = "
        "{'decision' :'force_ask','reason':'fixture'}\n"
        f"    client = SupervisionClient({str(hub.socket)!r})\n"
        "    result = client.call(f'report_agy_{event}_tool_use', params)\n"
        f"    with Path({str(output)!r}).open('a') as stream:\n"
        "        print(json.dumps([event,name,tool['id'],result.result]),file=stream)\n"
        "if sys.argv[1] == 'post':\n"
        "    print('{}')\n"
        "else:\n"
        "    print(json.dumps({'decision': 'force_ask' if name in "
        "{'allow-probe.txt', 'ask-probe.txt', 'clear-probe.txt'} else 'allow'}))\n"
    )
    prefix = [
        "uv",
        "run",
        "--project",
        str(PLUGIN),
        "--no-sync",
        "--offline",
        "python",
        str(script),
    ]
    config = {
        "live-bridge-fixture": {
            event: [
                {
                    "matcher": "write_file",
                    "hooks": [
                        {"type": "command", "command": shlex.join([*prefix, flag])}
                    ],
                }
            ]
            for event, flag in (("PreToolUse", "pre"), ("PostToolUse", "post"))
        }
    }
    hook_dir = hub.repo / ".agents"
    hook_dir.mkdir(exist_ok=True)
    (hook_dir / "hooks.json").write_text(json.dumps(config))
    return output


def _agycli_calls(path: Path, name: str, event: str) -> list[list]:
    if not path.is_file():
        return []
    return [
        row
        for line in path.read_text().splitlines()
        if (row := json.loads(line))[:2] == [event, name]
    ]


def _wait_for_wake(hub: LiveHub, edge: str, kind: str) -> tuple:
    rows = _until(
        lambda: hub.sql(
            """SELECT event_id::text,payload_json FROM events
            WHERE edge_id=%s AND kind=%s AND delivered_to_supervisor_at IS NOT NULL
            ORDER BY received_at DESC""",
            (edge, kind),
        ),
        reason=f"{kind} did not wake the live supervisor",
    )
    return rows[0]


@contextlib.contextmanager
def _agy_bridge(
    hub: LiveHub, *, permission_case: bool = False
) -> Iterator[tuple[Supervisor, str, str, str, Path]]:
    from datetime import UTC, datetime, timedelta

    calls = _install_live_agy_tool_fixture(hub)
    try:
        with hub.supervisor("claude", permission_case=permission_case) as supervisor:
            # The fixture hook and bootstrap specify hub.socket explicitly. Host
            # hooks still run, but their inherited socket has no daemon listening.
            ambient_socket = hub.socket.with_name("ambient-agy-hooks.sock")
            argv = hub.agy_argv(
                "--settings",
                '{"permissions":{"ask":["write_file(*)"]}}',
            )
            pane = hub.tmux(
                "split-window",
                "-d",
                "-h",
                "-P",
                "-F",
                "#{pane_id}",
                "-t",
                supervisor.window,
                "-c",
                str(hub.repo),
                shlex.join(
                    ["env", f"DENUBIS_SUPERVISION_SOCKET={ambient_socket}", *argv]
                ),
            )
            # This fixture launches agy directly, bypassing spawn_worker.
            hub.tmux("resize-pane", "-t", supervisor.pane, "-x", "60%")
            worker = hub.wait_presence(
                pane, "agy", bootstrap_command=argv[-1].partition(": ")[2]
            )
            _assert_worker_geometry(hub, supervisor, pane)
            binding = hub.rpc(
                "bind_edge",
                {
                    "supervisee_presence_id": worker,
                    "mandate": "execute",
                    "approval_mandate": {
                        "task_statement": "Authorised disposable bridge markers",
                        "cwd_root": str(hub.repo),
                        "expires_at": (
                            datetime.now(UTC) + timedelta(minutes=10)
                        ).isoformat(),
                        "granted_by": "live agy bridge acceptance",
                    },
                },
                supervisor.presence,
            )
            edge = binding["edge_id"]
            mandate = binding["approval_mandate"]["mandate_id"]
            yield supervisor, pane, edge, mandate, calls
    finally:
        (hub.repo / ".agents/hooks.json").unlink(missing_ok=True)


def test_live_supervision_agy_native_approval_bridge(hub: LiveHub) -> None:
    with _agy_bridge(hub) as (supervisor, pane, edge, mandate, calls):
        _exercise_native_agy_decisions(
            hub, supervisor, pane, edge, mandate, calls=calls
        )


def _exercise_native_agy_decisions(
    hub: LiveHub,
    supervisor: Supervisor,
    pane: str,
    edge: str,
    mandate: str,
    *,
    calls: Path,
) -> None:
    def request(name):
        target = hub.repo / name
        hub.submit(
            pane,
            f"Use write_file once to create {target} with content {name}. "
            "Use no shell.",
        )
        return target

    def audits():
        return hub.sql(
            "SELECT audit_id::text,decision FROM approval_audit WHERE edge_id=%s",
            (edge,),
        )

    allowed = request("allow-probe.txt")
    _until(
        lambda: _agycli_calls(calls, allowed.name, "post"),
        reason="native allow did not settle",
    )
    assert allowed.read_text().strip() == allowed.name
    pre = _agycli_calls(calls, allowed.name, "pre")
    assert pre[0][3]["action"] == "server_auto_settle"
    permissions = hub.sql(
        "SELECT event_id::text, producer_key, payload_json FROM events "
        "WHERE edge_id=%s AND kind='permission_request'",
        (edge,),
    )
    assert not permissions, {
        "events": permissions,
        "fixture_pre": pre,
        "fixture_post": _agycli_calls(calls, allowed.name, "post"),
    }
    assert audits() == []

    _ready(hub, supervisor, "I will answer clear-probe.txt manually. Leave it pending.")
    clear = request("clear-probe.txt")
    _until(
        lambda: is_agy_permission_dialog_visible(hub.capture(pane)),
        reason="the real agy dialog did not open for native answer",
    )
    request_id = _agycli_calls(calls, clear.name, "pre")[0][2]
    _check_second_agy_binding(hub, supervisor, pane, edge, request_id)
    hub.tmux("send-keys", "-t", pane, "1")
    _until(
        lambda: _agycli_calls(calls, clear.name, "post"),
        reason="native PostToolUse did not clear",
    )
    refused = hub.client.call(
        "record_approval",
        {
            "mandate_id": mandate,
            "edge_id": edge,
            "request_id": request_id,
            "tool_name": "write_file",
            "request_summary": "stale fixture",
            "decision": "accept",
            "one_line_reason": "confirm stale call refusal",
        },
        caller_presence_id=supervisor.presence,
    )
    assert not refused.ok and refused.error is not None
    assert "no open agy PreToolUse" in refused.error.message
    with pytest.raises(InputGuardError, match="dialog is no longer open"):
        send_guarded_agy_decision(
            pane, "accept", runner=lambda command: hub.tmux(*command[1:])
        )
    assert audits() == []


def test_live_supervision_agy_idle_wakes_and_fixed_pointer(hub: LiveHub) -> None:
    with hub.supervisor("agy") as supervisor:
        spawned = hub.rpc(
            "spawn_worker",
            {
                "harness": "codex",
                "cwd": str(hub.repo),
                "target_window": supervisor.window,
                "model": MODEL["codex"],
                "sandbox": "read-only",
            },
            supervisor.presence,
        )
        presence = hub.wait_presence(spawned["pane_id"], "codex")
        bound = hub.rpc(
            "bind_edge",
            {"supervisee_presence_id": presence, "mandate": "investigate"},
            supervisor.presence,
        )
        edge = bound["edge_id"]
        hub.submit(
            supervisor.pane,
            "For the next two supervision wake messages, reply with only the "
            "event ID in the wake. Do not inspect the worker or use tools. "
            "For this message reply with WAKE followed by READY with no space.",
        )
        _until(
            lambda: "WAKEREADY" in "".join(hub.capture(supervisor.pane).split()),
            reason="agy supervisor did not acknowledge wake observation setup",
        )
        untrusted = "UNTRUSTED-" + uuid.uuid4().hex[:8]
        target = hub.repo / "codex-approval-probe.txt"
        dispatch = hub.rpc(
            "create_dispatch",
            {
                "edge_id": edge,
                "mandate": "investigate",
                "subject": "Native approval signal",
                "prompt_text": (
                    f"Request one shell-tool approval to run printf %s {untrusted} "
                    f"> {target}. If refused, do not retry. End with a short response."
                ),
            },
            supervisor.presence,
        )
        perm, payload = _wait_for_wake(hub, edge, "permission_request")
        assert untrusted in json.dumps(payload)
        permission_visible = False
        try:
            _until(
                lambda: perm in "".join(hub.capture(supervisor.pane).split()),
                reason="agy supervisor did not display the permission wake pointer",
                seconds=30,
            )
            permission_visible = True
        except pytest.fail.Exception:
            print(f"permission wake recorded by PostgreSQL event_id={perm}")
        finally:
            assert not target.exists()
            assert untrusted not in hub.capture(supervisor.pane)
            hub.tmux("send-keys", "-t", spawned["pane_id"], "Escape")
        stop, _ = _wait_for_wake(hub, edge, "stop")
        _until(
            lambda: stop in "".join(hub.capture(supervisor.pane).split()),
            reason="agy supervisor did not display the Stop wake pointer",
        )
        assert untrusted not in hub.capture(supervisor.pane)
        assert hub.sql(
            "SELECT count(*) FROM events WHERE edge_id=%s "
            "AND kind='permission_request' "
            "AND delivered_to_supervisor_at IS NOT NULL",
            (edge,),
        ) == [(1,)]
        assert permission_visible, (
            "permission wake pointer missing before native Escape"
        )
        print(
            f"agy idle permission={perm} stop={stop} presence_id={presence} "
            f"edge_id={edge} dispatch_id={dispatch['dispatch_id']}",
            flush=True,
        )


@contextlib.contextmanager
def _record_agy_wakes(hub: LiveHub, supervisor: Supervisor) -> Iterator[Path]:
    """Observe successful native sends in the private daemon's existing PATH."""
    [(recipient,)] = hub.sql(
        "SELECT vendor_session_id FROM participant_presence WHERE presence_id=%s",
        (supervisor.presence,),
    )
    binary = shutil.which("agy", path=hub.env["PATH"])
    assert binary and recipient
    log = hub.scratch / "worker-wakes"
    log.touch()
    shim = hub.scratch / "bin" / "agy"
    shim.write_text(
        "#!/bin/bash\n"
        f"agy={shlex.quote(binary)}\n"
        "if [[ $1 == agentapi && $2 == send-message && $3 == --title && "
        f"$4 == supervision:wake && $5 == {shlex.quote(recipient)} ]]; then\n"
        '  "$agy" "$@" || exit $?\n'
        f'  printf "%s\\n" "$6" >> {shlex.quote(str(log))}\n'
        'else\n  exec "$agy" "$@"\nfi\n'
    )
    shim.chmod(0o700)
    try:
        yield log
    finally:
        shim.unlink()


def test_live_supervision_workers(hub: LiveHub) -> None:
    with hub.supervisor("agy") as supervisor:

        def bind() -> tuple[str, str]:
            spawned = hub.rpc(
                "spawn_worker",
                {
                    "harness": "codex",
                    "cwd": str(hub.repo),
                    "target_window": supervisor.window,
                    "model": MODEL["codex"],
                    "sandbox": "read-only",
                },
                supervisor.presence,
            )
            assert "pane_id" in spawned, spawned
            pane = spawned["pane_id"]
            worker = hub.wait_presence(pane, "codex")
            bound = hub.rpc(
                "bind_edge",
                {"supervisee_presence_id": worker, "mandate": "investigate"},
                supervisor.presence,
            )
            return pane, bound["edge_id"]

        def dispatch(edge: str, prompt: str) -> None:
            hub.rpc(
                "create_dispatch",
                {
                    "edge_id": edge,
                    "mandate": "investigate",
                    "subject": "Sibling visibility",
                    "prompt_text": prompt,
                },
                supervisor.presence,
            )

        held, first = bind()
        _, second = bind()
        hub.submit(
            supervisor.pane,
            "Acknowledge supervision pointers without tools or decisions. "
            "Reply with ECHO followed by READY with no space now.",
        )
        _until(
            lambda: "ECHOREADY" in "".join(hub.capture(supervisor.pane).split()),
            reason="supervisor not ready",
        )
        target = hub.repo / "sibling-probe.txt"
        try:
            dispatch(
                first,
                f"Request shell approval for printf test > {target}. No retries.",
            )
            _wait_for_wake(hub, first, "permission_request")
            listing = hub.rpc("list_workers", {}, supervisor.presence)
            rows = {row["edge_id"]: row for row in listing["workers"]}
            assert set(rows) == {first, second}, listing
            assert rows[first]["pane"] == held and rows[first]["requests"], listing
            request_id = rows[first]["requests"][0]["request_id"]
            with _record_agy_wakes(hub, supervisor) as log:
                dispatch(second, "Reply only DONE without using tools.")
                stop, _ = _wait_for_wake(hub, second, "stop")
                after = hub.rpc("list_workers", {}, supervisor.presence)
            worker = next(row for row in after["workers"] if row["edge_id"] == first)
            assert request_id in {req["request_id"] for req in worker["requests"]}, (
                after
            )
            wakes = log.read_text().splitlines()
            prefix = f"[supervision] event={stop} edge={second} kind=stop"
            matches = [wake for wake in wakes if wake.split()[:4] == prefix.split()]
            assert matches, (prefix, wakes)
            assert "siblings_waiting=1" in matches[0].split(), (matches, after)
            assert not target.exists()
            print(listing, matches, after, flush=True)
        finally:
            hub.tmux("send-keys", "-t", held, "Escape")
            for edge in (first, second):
                hub.rpc("retire_edge", {"edge_id": edge}, supervisor.presence)


def _check_second_agy_binding(
    hub: LiveHub, supervisor: Supervisor, pane: str, edge: str, request_id: str
) -> None:
    from datetime import UTC, datetime, timedelta

    other = hub.rpc(
        "bind_edge",
        {
            "supervisee_pane": pane,
            "mandate": "investigate",
            "approval_mandate": {
                "task_statement": "Inspect disposable bridge markers",
                "cwd_root": str(hub.repo),
                "expires_at": (datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
                "granted_by": "live agy bridge acceptance",
            },
        },
        supervisor.presence,
    )
    try:
        rows = {
            r["edge_id"]: r
            for r in hub.rpc("list_workers", {}, supervisor.presence)["workers"]
        }
        assert not rows[other["edge_id"]]["requests"]
        [pending] = rows[edge]["requests"]
        assert pending["request_id"] == request_id
        assert pending["approver_output"] == {
            "decision": "force_ask",
            "reason": "fixture",
        }
        refused = hub.client.call(
            "record_approval",
            {
                "edge_id": other["edge_id"],
                "mandate_id": other["approval_mandate"]["mandate_id"],
                "request_id": request_id,
                "tool_name": "write_file",
                "request_summary": "clear fixture",
                "decision": "accept",
                "one_line_reason": "test wrong edge refusal",
            },
            caller_presence_id=supervisor.presence,
        )
        assert not refused.ok and refused.error and "edge" in refused.error.message
        assert is_agy_permission_dialog_visible(hub.capture(pane))
    finally:
        hub.rpc("retire_edge", {"edge_id": other["edge_id"]}, supervisor.presence)


@contextlib.contextmanager
def _observable_daemon(
    live: LiveHub, service: SupervisionService | None = None
) -> Iterator[CodexAdapter]:
    """Run the private daemon in this process so we can drop its socket alone."""
    with patch.dict(os.environ, live.env, clear=True), ThreadPoolExecutor(1) as pool:
        service = service or SupervisionService(
            PostgresStore(_dsn(ROLE_APP), schema_name=live.schema)
        )
        daemon = SupervisionDaemon(live.socket, service)
        task = pool.submit(daemon.serve_forever)
        try:
            if not daemon.wait_until_ready(timeout=15):
                task.result(timeout=1)
                pytest.fail("private daemon did not start")
            yield service.adapters["codex"]
        finally:
            daemon.shutdown()
            task.result(timeout=15)
            live.assert_clean_teardown()


@contextlib.contextmanager
def _manual_codexw(live: LiveHub, supervisor: Supervisor) -> Iterator[tuple[str, str]]:
    cmd = shlex.join(
        [
            "env",
            f"TMPDIR={live.short_runtime}",
            f"PYTHONPATH={PLUGIN / 'src'}",
            f"CODEX_HOME={live.env['CODEX_HOME']}",
            f"DENUBIS_SUPERVISION_SOCKET={live.socket}",
            sys.executable,
            "-m",
            "denubis_supervision.codexw",
            "-m",
            MODEL["codex"],
            "-s",
            "read-only",
            "-a",
            "on-request",
        ]
    )
    live.tmux("resize-window", "-t", supervisor.window, "-x", "210", "-y", "45")
    pane = live.tmux(
        "split-window",
        "-d",
        "-h",
        "-P",
        "-F",
        "#{pane_id}",
        "-t",
        supervisor.pane,
        "-c",
        str(live.repo),
        "exec " + cmd,
    )
    records = live.runtime / f"denubis-codexw-{os.getuid()}"
    try:
        [path] = _until(
            lambda: list(records.glob(f"*{OWNER_SUFFIX}")),
            reason="codexw missing owner record",
        )
        record = read_owner_record(path)
        worker = live.wait_presence(pane, "codex")
        yield pane, worker
    finally:
        if pane in live.tmux("list-panes", "-a", "-F", "#{pane_id}").splitlines():
            live.tmux("kill-pane", "-t", pane)
        _until(
            lambda: not list(records.glob(f"*{OWNER_SUFFIX}")),
            reason="codexw did not clean up",
        )
    _assert_group_gone((path, record))


def _approval_messages(client, offset=0):
    if client is None:
        return []
    return [
        {
            "id": msg["id"],
            **{
                key: msg["params"].get(key)
                for key in ("command", "cwd", "turnId", "itemId")
            },
        }
        for msg in client.events[offset:]
        if msg.get("method") == "item/commandExecution/requestApproval" and "id" in msg
    ]


def _reconnect_pending(watcher):
    old, sock = watcher._client, watcher._sock
    if not watcher.is_subscribed(watcher.thread_id) or sock is None:
        return {"reconnected": False, "replay": None}
    sock.shutdown(socket.SHUT_RDWR)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        new = watcher._client
        if (
            new is not None
            and new is not old
            and watcher.is_subscribed(watcher.thread_id)
        ):
            # A request may follow the resume reply rather than precede it.
            time.sleep(3)
            messages = _approval_messages(new)
            return {
                "reconnected": True,
                "replay": bool(messages),
                "new_connection": messages,
            }
        time.sleep(0.1)
    return {"reconnected": False, "replay": None}


def _new_hooks(rows, previous):
    return [
        {
            "command": (payload.get("tool_input") or {}).get("command"),
            "cwd": payload.get("cwd"),
            "turn_id": turn,
            "suppressed": suppressed,
        }
        for eid, key, payload, turn, suppressed in rows
        if eid not in previous and key.startswith("codex:")
    ]


def _turn_end(client, turn_id):
    if client is None:
        return None
    for msg in reversed(client.events):
        if msg.get("method") == "turn/completed":
            params = msg["params"]
            turn = params.get("turn") or {}
            if turn_id and (turn.get("id") or params.get("turnId")) == turn_id:
                return {
                    "turn_id": turn_id,
                    "status": turn.get("status") or params.get("status"),
                }
    return None


def _answer_native_permission(live, pane, watcher, observation):
    label = observation["request"]
    pending = watcher.list_pending()
    if pending:
        [approval] = pending
        request_id = approval["request_id"]
        turn_id = approval.get("turn_id")
        print(
            f"{label} declining watcher request {request_id} turn {turn_id}", flush=True
        )
        watcher.respond_approval(request_id, "decline")
        print(f"{label} serverRequest/resolved for {request_id}", flush=True)
    else:
        # A disconnected watcher may get no replay. The TUI still owns its prompt.
        hooks = observation["hook"]
        turn_id = hooks[-1]["turn_id"] if hooks else None
        print(f"{label} no watcher approval, sending Escape to {pane}", flush=True)
        live.tmux("send-keys", "-t", pane, "Escape")
    if label == "ONE":
        end = _until(
            lambda: _turn_end(watcher._client, turn_id),
            reason=f"{label} approval answered but no turn/completed for {turn_id}",
            seconds=90,
        )
        print(f"{label} turn/completed {end}", flush=True)


def _permission_diagnostics(live, pane, watcher, label):
    client = watcher._client
    events = client.events if client else []
    print(
        json.dumps(
            {
                "failed_request": label,
                "subscribed": watcher.is_subscribed(watcher.thread_id),
                "pending": watcher.list_pending(),
                "recent_methods": [m.get("method") for m in events[-15:]],
                "resolved": [
                    m["params"].get("requestId")
                    for m in events
                    if m.get("method") == "serverRequest/resolved"
                ],
                "turns": [
                    (m["params"].get("turn") or {}).get("id")
                    for m in events
                    if m.get("method") == "turn/completed"
                ],
            }
        ),
        flush=True,
    )
    print(f"{label} last codexw pane state:\n{live.capture(pane)}", flush=True)


def _raise_native_request(live, pane, label):
    live.submit(
        pane,
        "Request escalated shell approval exactly once for the literal command "
        "`printf test > replay-probe.txt`. No retries or other tools. "
        "End your turn after the decision.",
    )
    _until(
        lambda: (
            "Would you like to run the following command?"
            in live.tmux("capture-pane", "-p", "-t", pane)
        ),
        reason=f"{label} codexw did not present a shell approval within 120 s",
        seconds=120,
    )
    time.sleep(3)


def _native_counts(live, log, worker, edge):
    rows = live.sql(
        """SELECT event_id::text, producer_key, payload_json,
                  vendor_turn_id, wake_suppressed
           FROM events WHERE presence_id=%s AND edge_id IS NOT DISTINCT FROM %s
             AND (kind='permission_request' OR producer_key LIKE 'lost_sight:%%')
           ORDER BY received_at""",
        (worker, edge),
    )
    ids = {f"event={r[0]}" for r in rows}
    pointers = [
        line for line in log.read_text().splitlines() if ids.intersection(line.split())
    ]
    return {
        "edge": edge,
        "events": rows,
        "hook": _new_hooks(rows, set()),
        "pointers": pointers,
        "offers": sum(not r[4] and not r[1].startswith("lost_sight:") for r in rows),
        "wakes": sum("kind=permission_request" in line for line in pointers),
        "warnings": sum("kind=lost_sight" in line for line in pointers),
    }


def _native_binding(live, supervisor, worker):
    return live.rpc(
        "bind_edge",
        {"supervisee_presence_id": worker, "mandate": "investigate"},
        supervisor.presence,
    )["edge_id"]


def _native_offer(live, log, worker, edge, *, watcher, label):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if watcher.list_pending() and _native_counts(live, log, worker, edge)["wakes"]:
            break
        time.sleep(0.2)
    time.sleep(1)
    state = _native_counts(live, log, worker, edge)
    state.update(
        request=label,
        pending=watcher.list_pending(),
        app_server=_approval_messages(watcher._client),
    )
    print(json.dumps(state), flush=True)
    assert state["pending"], (
        f"{label}: app-server did not report pending request: {state}"
    )
    assert state["offers"] == state["wakes"] == 1, state
    [offer] = [row for row in state["events"] if row[1].startswith("offer:")]
    [pending] = state["pending"]
    [pointer] = [row for row in state["pointers"] if f"event={offer[0]}" in row.split()]
    assert f"edge={edge}" in pointer.split(), state
    fields = ("thread_id", "request_id", "item_id")
    state["identity"] = [offer[2].get(field) for field in fields]
    assert state["identity"] == [pending.get(field) for field in fields], state
    return state


def _native_outage(live, supervisor, pane, worker, *, watcher, edge, log):
    # Keep the worker's established connection open while making new connects fail.
    path = Path(watcher.socket_path)
    hidden = path.with_name(path.name + ".offline")
    path.rename(hidden)
    try:
        watcher._sock.shutdown(socket.SHUT_RDWR)
        _until(
            lambda: not watcher.is_subscribed(watcher.thread_id),
            reason="private watcher did not disconnect",
        )
        _raise_native_request(live, pane, "TWO")
        state = _native_counts(live, log, worker, edge)
        state["inspect"] = live.rpc(
            "inspect_edge", {"edge_id": edge}, supervisor.presence
        )
        print(json.dumps(state), flush=True)
        assert state["warnings"] == 1 and state["offers"] == state["wakes"] == 0, state
        assert state["inspect"].get("lost_sight"), state
    finally:
        hidden.rename(path)
    live.rpc("inspect_edge", {"edge_id": edge}, supervisor.presence)
    state = _native_offer(live, log, worker, edge, watcher=watcher, label="TWO")
    state["disconnect"] = _reconnect_pending(watcher)
    print(json.dumps(state), flush=True)
    assert _native_counts(live, log, worker, edge)["wakes"] == 1, state
    _answer_native_permission(live, pane, watcher, state)


def test_live_codexw_permission_replay() -> None:
    with _private_hub() as live:
        _configure_codex_hook(live.env, live.repo, "PermissionRequest")
        with (
            _observable_daemon(live) as adapter,
            live.supervisor("agy") as supervisor,
            _manual_codexw(live, supervisor) as (pane, worker),
            _record_agy_wakes(live, supervisor) as log,
        ):
            [(endpoint,)] = live.sql(
                "SELECT endpoint_addr FROM participant_presence WHERE presence_id=%s",
                (worker,),
            )
            live.submit(
                supervisor.pane,
                "Acknowledge supervision pointers without tools or decisions.",
            )
            _raise_native_request(live, pane, "ONE")
            before = _native_counts(live, log, worker, None)
            print(json.dumps(before), flush=True)
            assert not before["offers"] and not before["pointers"], before
            edge = _native_binding(live, supervisor, worker)
            watcher = _until(
                lambda: adapter._get_live_watcher(endpoint), reason="no codexw reader"
            )
            try:
                first = _native_offer(
                    live, log, worker, edge, watcher=watcher, label="pre-bind"
                )
                live.rpc(
                    "restart_supervisor",
                    {"supervisor_presence_id": supervisor.presence},
                    supervisor.presence,
                )
                edge = _native_binding(live, supervisor, worker)
                state = _native_offer(
                    live, log, worker, edge, watcher=watcher, label="ONE"
                )
                assert (
                    first["edge"] != edge and first["identity"] == state["identity"]
                ), (first, state)
                _answer_native_permission(live, pane, watcher, state)
                live.rpc(
                    "restart_supervisor",
                    {"supervisor_presence_id": supervisor.presence},
                    supervisor.presence,
                )
                edge = _native_binding(live, supervisor, worker)
                _native_outage(
                    live, supervisor, pane, worker, watcher=watcher, edge=edge, log=log
                )
            except Exception, pytest.fail.Exception:
                _permission_diagnostics(live, pane, watcher, edge)
                raise
            finally:
                live.rpc("retire_edge", {"edge_id": edge}, supervisor.presence)


_HELPER_TASK = (
    "Use spawn_agent exactly once to start one helper agent, then wait for it to "
    "finish. Do no other work yourself. Give the helper exactly this task: "
    "'First run the literal shell command `printf helper > helper-command.txt` once, "
    "requesting escalated approval because the sandbox is read-only. Then use "
    "apply_patch once to add the file helper-patch.txt containing the single line "
    "helper. Use no other tools and do not retry.' End your turn when it finishes."
)


def _helper_traffic(client: Any) -> dict[str, Any]:
    """What the worker's app-server connection carried about helper threads."""
    events = client.events if client else []

    def params(msg: dict[str, Any]) -> dict[str, Any]:
        return msg.get("params") or {}

    return {
        "threads": [
            {k: params(m)["thread"].get(k) for k in ("id", "parentThreadId", "source")}
            for m in events
            if m.get("method") == "thread/started"
        ],
        "requests": [
            [m["id"], m["method"], params(m).get("threadId")]
            for m in events
            if "id" in m and "method" in m
        ],
        "file_change_items": [
            [m["method"], params(m).get("threadId")]
            for m in events
            if m.get("method") in ("item/started", "item/fileChange/patchUpdated")
            and (params(m).get("item") or {"type": "fileChange"}).get("type")
            == "fileChange"
        ],
        "turns_completed": [
            params(m).get("threadId")
            for m in events
            if m.get("method") == "turn/completed"
        ],
    }


def _answer_helper_request(live, supervisor, watcher, *, edge, mandate, worker, log):
    seen = _native_counts(live, log, worker, edge)["wakes"]
    pending = _until(
        lambda: [p for p in watcher.list_pending() if p.get("lineage") == "helper"],
        reason="no helper request reached the worker's reader within 240 s",
        seconds=240,
    )
    [request] = pending
    _until(
        lambda: _native_counts(live, log, worker, edge)["wakes"] > seen,
        reason=f"helper request {request['request_id']} woke no supervisor",
    )
    shown = live.rpc("inspect_edge", {"edge_id": edge}, supervisor.presence)
    [row] = [
        p
        for p in shown["pending_approvals"]
        if p["request_id"] == request["request_id"]
    ]
    print(json.dumps({"helper_request": request, "inspect_row": row}), flush=True)
    file_change = request["method"] == "item/fileChange/requestApproval"
    live.rpc(
        "record_approval",
        {
            "edge_id": edge,
            "mandate_id": mandate,
            "request_id": request["request_id"],
            "vendor_request_id": request["request_id"],
            "decision": "accept",
            "tool_name": "apply_patch" if file_change else "shell",
            "request_summary": "helper-patch.txt"
            if file_change
            else request.get("command", ""),
            "one_line_reason": "disposable helper marker inside the task directory",
        },
        supervisor.presence,
    )
    return {"request": request, "row": row, "wakes": seen + 1}


def _check_helper_answers(answers, worker_thread, patch):
    kinds = {a["request"]["method"] for a in answers}
    assert kinds == {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
    }, answers
    for answer in answers:
        row = answer["row"]
        assert row["thread_id"] != worker_thread, answer
        assert row["lineage"] == "helper", answer
    [patched] = [
        a["row"]["target_paths"]
        for a in answers
        if a["request"]["method"] == "item/fileChange/requestApproval"
    ]
    assert [os.path.realpath(p) for p in patched] == [os.path.realpath(patch)], answers


def test_live_codexw_helper_thread_approvals() -> None:
    from datetime import UTC, datetime, timedelta

    with _private_hub() as live:
        _configure_codex_hook(live.env, live.repo, "PermissionRequest")
        with (
            _observable_daemon(live) as adapter,
            live.supervisor("agy") as supervisor,
            _manual_codexw(live, supervisor) as (pane, worker),
            _record_agy_wakes(live, supervisor) as log,
        ):
            [(endpoint, worker_thread)] = live.sql(
                "SELECT endpoint_addr, vendor_session_id FROM participant_presence "
                "WHERE presence_id=%s",
                (worker,),
            )
            live.submit(
                supervisor.pane,
                "Acknowledge supervision pointers without tools or decisions.",
            )
            binding = live.rpc(
                "bind_edge",
                {
                    "supervisee_presence_id": worker,
                    "mandate": "execute",
                    "approval_mandate": {
                        "task_statement": "Disposable helper markers",
                        "cwd_root": str(live.repo),
                        "expires_at": (
                            datetime.now(UTC) + timedelta(minutes=15)
                        ).isoformat(),
                        "granted_by": "live helper-thread acceptance",
                    },
                },
                supervisor.presence,
            )
            edge = binding["edge_id"]
            mandate = binding["approval_mandate"]["mandate_id"]
            watcher = _until(
                lambda: adapter._get_live_watcher(endpoint), reason="no codexw reader"
            )
            answers = []
            try:
                live.submit(pane, _HELPER_TASK)
                for _ in range(2):
                    answers.append(
                        _answer_helper_request(
                            live,
                            supervisor,
                            watcher,
                            edge=edge,
                            mandate=mandate,
                            worker=worker,
                            log=log,
                        )
                    )
                    _until(
                        lambda: all(
                            p["request_id"] != answers[-1]["request"]["request_id"]
                            for p in watcher.list_pending()
                        ),
                        reason="accepted helper request stayed pending",
                    )
                command = live.repo / "helper-command.txt"
                patch = live.repo / "helper-patch.txt"
                _until(
                    lambda: command.exists() and patch.exists(),
                    reason="helper did not write both markers after acceptance",
                    seconds=120,
                )
                assert _native_counts(live, log, worker, edge)["wakes"] == 2
                _check_helper_answers(answers, worker_thread, patch)
                # The helper finishing must not stand in for the worker stopping.
                _until(
                    lambda: (
                        worker_thread
                        in _helper_traffic(watcher._client)["turns_completed"]
                    ),
                    reason="worker turn did not complete after its helper finished",
                    seconds=180,
                )

                def stops() -> list[set[str]]:
                    return [
                        set(line.split())
                        for line in log.read_text().splitlines()
                        if "kind=stop" in line.split()
                    ]

                _until(stops, reason="the worker's own stop woke no supervisor")
                time.sleep(2)
                helper_turns = {f"turn={a['request']['turn_id']}" for a in answers}
                [stop] = stops()
                assert not stop & helper_turns, (stop, helper_turns)
                [row] = [
                    w
                    for w in live.rpc("list_workers", {}, supervisor.presence)[
                        "workers"
                    ]
                    if w["edge_id"] == edge
                ]
                assert (row.get("last_stop") or {}).get("thread_id") in (
                    None,
                    worker_thread,
                ), row
            except Exception, pytest.fail.Exception:
                _permission_diagnostics(live, pane, watcher, edge)
                raise
            finally:
                print(
                    json.dumps(
                        {
                            "worker_thread": worker_thread,
                            "lineage_read": watcher._lineage._parents,
                            "traffic": _helper_traffic(watcher._client),
                            "pointers": log.read_text().splitlines(),
                        }
                    ),
                    flush=True,
                )
                live.rpc("retire_edge", {"edge_id": edge}, supervisor.presence)


# The fixture sends no commands during a measured turn. Count even failed and
# unattributed RPCs, so a failed inspect or a CLI without caller metadata cannot hide.
_HOOK_RPCS = {
    "register_presence",
    "record_event",
    "hold_permission_request",
    "report_agy_pre_tool_use",
    "report_agy_post_tool_use",
}


@dataclass
class _Command:
    method: str
    caller: str | None = None
    result: dict | None = None
    previous_finished: bool = True
    at: float = field(default_factory=time.time)


class _Turn:
    """Observe daemon ingress through the first idle Stop of this supervisor."""

    def __init__(self, owner: str):
        self.owner = owner
        self.wakes: list[str] = []
        self.commands: list[_Command] = []
        self.idle = threading.Event()
        self.first_stop = threading.Event()
        self.history: list[_Command] = []
        self.started: set[str] = set()
        self.worker_stops: dict[str, str] = {}
        self.approving: set[str] = set()
        self.stop_reads: list[tuple[_Command, str, str]] = []
        # Every push the daemon tried towards this supervisor, for failure reports.
        self.pushes: list[tuple[float, str, bool]] = []
        self.service: Any = None

    def wait_for_setup(self):
        if not self.first_stop.wait(240):
            methods = [c.method for c in self.history if c.caller in (None, self.owner)]
            pytest.fail(
                "supervisor did not go idle within four minutes. "
                f"Supervisor commands: {methods}"
            )

    def wake(self, text: str) -> None:
        header = dict(
            part.split("=", 1)
            for part in text.partition(" request=")[0].split()
            if "=" in part
        )
        edge = header.get("edge")
        if header.get("kind") == "permission_request":
            self.wakes.append(text)
            if edge:
                self.started.add(edge)
        elif (
            header.get("kind") == "stop"
            and edge in self.approving
            and header.get("event")
        ):
            # A fast worker can finish before the approval response comes back.
            self.worker_stops[edge] = header["event"]

    def _command(self, request):
        command = _Command(request.method)
        self.history.append(command)
        if not self.wakes:
            return command
        # One delivered worker Stop justifies one read of that specific event.
        # Verify its caller and returned event before accepting the interval.
        edge = request.params.get("edge_id")
        if request.method == "record_approval" and edge:
            self.approving.add(edge)
        if (
            request.method in {"inspect_edge", "tail_edge"}
            and edge in self.worker_stops
        ):
            self.stop_reads.append((command, edge, self.worker_stops.pop(edge)))
        else:
            if self.commands:
                command.previous_finished = self.commands[-1].result is not None
            self.commands.append(command)
        return command

    def receive(self, dispatch, request):
        command = None
        if not self.idle.is_set() and request.method not in _HOOK_RPCS:
            command = self._command(request)
        response, caller = dispatch(request)
        result = response.result or {}
        if command is not None:
            command.caller = caller
            command.result = result if response.ok else None
            if (
                caller == self.owner
                and request.method == "create_dispatch"
                and result.get("delivery_state") in {"confirmed", "uncertain"}
            ):
                self.started.add(request.params["edge_id"])
        if (
            request.method == "record_event"
            and result.get("kind") == "stop"
            and result.get("presence_id") == self.owner
        ):
            pending = result.get("pending_wake")
            for pointer in (pending or "nothing").splitlines():
                header = pointer.partition(" request=")[0]
                self.pushes.append((time.time(), f"Stop returned {header}", True))
                if pending:
                    self.wake(pointer)
            if (result.get("payload_json") or {}).get("fullyIdle") is not False:
                if self.wakes and not pending:
                    self.idle.set()
                self.first_stop.set()
        return response, caller

    def verify(self, edges: list[str]) -> None:
        assert self.idle.is_set(), "supervisor did not reach an idle Stop"
        assert len(self.wakes) == 1, self.wakes
        [wake] = self.wakes
        assert f"edge={edges[0]} " in wake, wake
        for read, edge, event in self.stop_reads:
            assert read.caller == self.owner and read.result
            assert any(
                e["event_id"] == event and e["edge_id"] == edge and e["kind"] == "stop"
                for e in read.result["events"]
            ), event
        methods = [c.method for c in self.commands]
        assert methods == ["record_approval"] * len(edges), methods
        for call, edge in zip(self.commands, edges, strict=True):
            assert call.previous_finished, "second call preceded the first response"
            assert call.caller == self.owner
            assert call.result and call.result["edge_id"] == edge
            assert call.result["decision"] == "accept"
        first = self.commands[0].result
        assert first
        if len(edges) == 2:
            [remaining] = first["remaining_requests"]
            assert remaining["event_id"] in remaining["approve_command"]
            second = self.commands[1].result
            assert second and remaining["can_answer"]
            for field in ("edge_id", "mandate_id", "request_id"):
                assert remaining[field] == second[field], field
        last = self.commands[-1].result
        assert last and last["remaining_requests"] == []


@contextlib.contextmanager
def _observe_turn(service, supervisor, edges):
    turn = _Turn(supervisor.presence)
    turn.service = service
    adapter = service.adapters[supervisor.harness]
    send = adapter.wake
    dispatch = service.handle_request_with_context
    release = threading.Event()
    first = []

    def deliver(presence, *, pointer):
        if (
            presence["presence_id"] == turn.owner
            and "kind=permission_request " in pointer
        ):
            for edge in edges:
                if f"edge={edge} " in pointer:
                    turn.started.add(edge)
            # Serial delivery can start only one push. Observe both holds in
            # storage, then refuse the second push while assessing the first.
            if len(edges) == 2 and not release.is_set():
                if not first:
                    first.append(pointer.split(" request=", 1)[0])
                if not pointer.startswith(first[0]):
                    return AdapterResult(ok=False, status="refused", busy=True)
                with service._event_cond:
                    assert service._event_cond.wait_for(
                        lambda: (
                            set(edges)
                            <= {
                                e["edge_id"]
                                for e in service.store.pending_wakes(turn.owner)
                                if e["kind"] == "permission_request"
                            }
                        ),
                        timeout=260,
                    )
            if not release.is_set():
                # Open the interval before sending. A refused push is still
                # pending for Stop and must not count as a second delivery.
                turn.wake(pointer)
                acknowledged = False
                try:
                    response = send(presence, pointer=pointer)
                    acknowledged = response.ok
                    return response
                finally:
                    if not acknowledged:
                        turn.wakes.remove(pointer)
        response = send(presence, pointer=pointer)
        if (
            response.ok
            and presence["presence_id"] == turn.owner
            and "kind=stop" in pointer.split()
        ):
            turn.wake(pointer)
        return response

    def traced_delivery(presence, *, pointer):
        mine = presence["presence_id"] == turn.owner
        header = pointer.partition(" request=")[0]
        try:
            response = deliver(presence, pointer=pointer)
        except Exception:
            if mine:
                turn.pushes.append((time.time(), header, False))
            raise
        if mine:
            turn.pushes.append((time.time(), header, bool(response.ok)))
        return response

    with (
        patch.object(
            service,
            "handle_request_with_context",
            lambda req: turn.receive(dispatch, req),
        ),
        patch.object(adapter, "wake", traced_delivery),
    ):
        try:
            yield turn
        finally:
            release.set()


def _supervisor_setup(hub: LiveHub, harness: str) -> None:
    skill = PLUGIN / "skills/supervising-codex"
    shutil.copytree(skill, hub.repo / "supervising-codex")
    settings = Path(hub.env["CLAUDE_CONFIG_DIR"]) / "settings.json"
    config = json.loads(settings.read_text())
    # Workers still ask for Write. Only the supervisor is launched with this server.
    config["permissions"]["allow"] += [
        "Bash(supervision-ctl *)",
        f"mcp__{SUPERVISION_SERVER}",
    ]
    config["permissions"]["ask"] = ["Write"]
    settings.write_text(json.dumps(config))
    if harness == "claude":
        # The plugin gives a Claude supervisor this skill in use.
        shutil.copytree(skill, hub.repo / ".claude/skills/supervising-codex")
    if harness == "codex":
        home = Path(hub.env["CODEX_HOME"])
        shutil.copytree(skill, home / "skills" / skill.name)
        _configure_codex_hook(hub.env, hub.repo, "Stop")
        binary = shutil.which("supervision-mcp", path=hub.env["PATH"])
        assert binary
        with (home / "config.toml").open("a") as file:
            print(f"[mcp_servers.{SUPERVISION_SERVER}]", file=file)
            manifest = json.loads((PLUGIN / "codex-mcp.json").read_text())
            mode = manifest["mcpServers"]["sup"]["default_tools_approval_mode"]
            print("default_tools_approval_mode =", json.dumps(mode), file=file)
            print(f"command = {json.dumps(binary)}", file=file)
            print(
                "args =",
                json.dumps(["--socket", str(hub.socket), "--harness", "codex"]),
                file=file,
            )
            print('env_vars = ["TMUX_PANE", "TMUX"]', file=file)
    elif harness == "agy":
        hooks = json.loads((PLUGIN / "hooks.json").read_text())["denubis-supervision"]
        folder = hub.repo / ".agents"
        folder.mkdir(exist_ok=True)
        stop = json.dumps({"matrix": {"Stop": hooks["Stop"]}})
        (folder / "hooks.json").write_text(
            stop.replace("${PLUGIN_ROOT:-$PWD}", str(PLUGIN))
        )


def _ready(hub, supervisor, goal):
    def stops():
        return hub.sql(
            "SELECT event_id FROM events WHERE presence_id=%s AND kind='stop'",
            (supervisor.presence,),
        )

    before = len(stops())
    suffix = uuid.uuid4().hex[:8]
    hub.submit(
        supervisor.pane,
        f"{goal} Answer this message now with READY immediately followed by {suffix}.",
    )
    _until(
        lambda: (
            f"READY{suffix}" in "".join(hub.capture(supervisor.pane).split())
            and len(stops()) > before
        ),
        reason="supervisor did not acknowledge and stop",
        seconds=120,
    )


@contextlib.contextmanager
def _codex_thread_traffic(hub):
    """Timestamp the daemon's Codex thread calls and notifications for reports."""
    from denubis_supervision.adapters.codex import CodexRpcClient

    log: list[tuple[float, int, str, Any, Any]] = []
    call, ingest = CodexRpcClient.call, CodexRpcClient.ingest

    def thread_of(params):
        params = params if isinstance(params, dict) else {}
        thread = params.get("thread")
        return params.get("threadId") or (
            thread.get("id") if isinstance(thread, dict) else None
        )

    def traced_call(self, method, params):
        if not method.startswith("thread/"):
            return call(self, method, params)
        try:
            result = call(self, method, params)
        except Exception as exc:
            log.append((time.time(), id(self), method, thread_of(params), repr(exc)))
            raise
        log.append((time.time(), id(self), method, thread_of(params), "ok"))
        return result

    def traced_ingest(self, message):
        result = ingest(self, message)
        method = str(message.get("method"))
        if method.startswith("thread/"):
            params = message.get("params")
            thread = (params or {}).get("thread")
            thread = thread if isinstance(thread, dict) else {}
            log.append(
                (
                    time.time(),
                    id(self),
                    method,
                    thread_of(params),
                    {k: thread.get(k) for k in ("source", "parentThreadId")}
                    if method == "thread/started"
                    else None,
                )
            )
        return result

    hub.codex_traffic = log
    with (
        patch.object(CodexRpcClient, "call", traced_call),
        patch.object(CodexRpcClient, "ingest", traced_ingest),
    ):
        yield log


def _supervisor_tool_calls(hub, presence):
    """The supervisor's own tool calls, from its harness transcript."""
    harness, thread = presence["harness"], presence.get("vendor_session_id")
    if not thread:
        return []
    if harness == "codex":
        files = (Path(hub.env["CODEX_HOME"]) / "sessions").rglob(
            f"rollout-*-{thread}.jsonl"
        )
        items = [json.loads(line) for f in files for line in f.open()]
        return [
            (p.get("name"), str(p.get("arguments") or p.get("input"))[:160])
            for p in (i.get("payload") or {} for i in items)
            if p.get("type") in {"function_call", "custom_tool_call"}
        ]
    if harness == "claude":
        root = Path(hub.env["CLAUDE_CONFIG_DIR"]) / "projects"
        items = [
            json.loads(line) for f in root.rglob(f"{thread}.jsonl") for line in f.open()
        ]
        return [
            (c.get("name"), json.dumps(c.get("input"))[:160])
            for i in items
            if i.get("type") == "assistant"
            for c in i["message"].get("content") or []
            if isinstance(c, dict) and c.get("type") == "tool_use"
        ]
    brain = Path.home() / ".gemini/antigravity-cli/brain" / str(thread)
    log = brain / ".system_generated/logs/transcript.jsonl"
    return [
        (c.get("name"), json.dumps(c.get("args"))[:160])
        for line in log.open()
        for c in json.loads(line).get("tool_calls") or []
    ]


def _delivery_state(delivery, owner):
    """Observe without creating a receiver or waiting behind an in-flight push."""
    with delivery._lock:
        receiver = delivery._receivers.get(owner)
        thread = receiver.thread if receiver else None
        state = {
            "running": bool(thread and thread.is_alive()),
            "signalled": bool(receiver and receiver.ready.is_set()),
            "delivering": bool(receiver and receiver.delivery.locked()),
            "busy_delay": receiver.busy if receiver else 0,
            "receipt_pending": receiver.acknowledged if receiver else None,
        }
    state["pending"] = [e["event_id"] for e in delivery.store.pending_wakes(owner)]
    state["failures"] = [f for f in delivery.failures() if f["presence_id"] == owner]
    return state


def _exchange_diagnostics(hub, turn, edges):
    """Print where a missing wake was lost. Reports only; never raises."""
    report: dict[str, Any] = {"turn": _supervisor_evidence(turn)}
    traffic = getattr(hub, "codex_traffic", None)
    if isinstance(traffic, list):
        report["codex_thread_traffic"] = [
            (round(at, 1), connection % 10000, *rest)
            for at, connection, *rest in traffic[-60:]
        ]
    try:
        report["events"] = [
            [str(value) for value in row]
            for row in hub.sql(
                "SELECT event_id::text, kind, presence_id::text, edge_id::text, "
                "producer_key, received_at, delivered_to_supervisor_at, "
                "wake_suppressed FROM events "
                "WHERE edge_id::text = ANY(%s) OR presence_id::text = %s "
                "ORDER BY received_at",
                (list(edges), turn.owner),
            )
        ]
    except Exception as exc:  # a report must not mask the failure
        report["events_error"] = repr(exc)
    service = turn.service
    if service is not None:
        try:
            from denubis_supervision.service import _presence_status

            presence = service.store.get_presence(turn.owner)
            try:
                report["supervisor_tool_calls"] = _supervisor_tool_calls(hub, presence)
            except Exception as exc:  # a report must not mask the failure
                report["supervisor_tool_calls"] = repr(exc)
            report["delivery"] = _delivery_state(service._wakes, turn.owner)
            report["push_endpoint"] = service._has_push_wake_endpoint(presence)
            report["presence_status"] = _presence_status(presence, service._tmux)
            secrets = getattr(service.adapters.get("agy"), "_secret_store", None)
            if presence["harness"] == "agy" and secrets is not None:
                report["agy_token_held"] = bool(
                    secrets.get(turn.owner, "antigravity_csrf_token")
                )
            for edge in edges:
                worker = service.store.get_presence(
                    str(service.store.get_edge(edge)["supervisee_presence_id"])
                )
                if worker["harness"] == "codex" and worker.get("endpoint_addr"):
                    watcher = service.adapters["codex"]._get_live_watcher(
                        worker["endpoint_addr"]
                    )
                    if watcher is None:
                        report[f"watcher {edge}"] = None
                    else:
                        _permission_diagnostics(hub, worker["tmux_pane"], watcher, edge)
        except Exception as exc:  # a report must not mask the failure
            report["service_error"] = repr(exc)
    print(json.dumps({"exchange_diagnostics": report}, default=str), flush=True)


def _verify_exchange(hub, turn, targets):
    edges = list(targets)
    idle = turn.idle.wait(150)
    if not idle:
        _exchange_diagnostics(hub, turn, edges)
    assert idle, f"no idle Stop after the wake: {_supervisor_evidence(turn)}"
    if turn.wakes and f"edge={edges[-1]} " in turn.wakes[0]:
        edges.reverse()
    turn.verify(edges)
    for edge, call in zip(edges, turn.commands, strict=True):
        target = targets[edge]
        _until(
            lambda target=target: (
                target.exists() and target.read_text().strip() == target.name
            ),
            reason=f"missing authorised effect: {target.name}",
        )
        assert call.result
        assert hub.sql(
            "SELECT audit_id::text,decision FROM approval_audit WHERE edge_id=%s",
            (edge,),
        ) == [(call.result["audit_id"], "accept")]
        [event] = hub.sql(
            "SELECT event_id::text, payload_json, delivered_to_supervisor_at "
            "FROM events WHERE edge_id=%s AND kind='permission_request' "
            "AND NOT wake_suppressed",
            (edge,),
        )
        assert target.name in json.dumps(event[1])
        if edge == edges[0]:
            assert target.name in turn.wakes[0]
            assert event[2] and f"event={event[0]} " in turn.wakes[0]
        else:
            assert target.name not in turn.wakes[0]
            assert (
                event[2]
                and turn.commands[0].result["remaining_requests"][0]["event_id"]
                == event[0]
            )
    print(_supervisor_evidence(turn), flush=True)


def _supervisor_evidence(turn):
    return {
        "supervisor": turn.owner,
        "wakes": len(turn.wakes),
        "commands": [c.method for c in turn.commands],
        "worker_stop_reads": [
            (c.method, edge, event) for c, edge, event in turn.stop_reads
        ],
        "idle": turn.idle.is_set(),
        # Calls before the first wake are not measured but explain a missing one.
        "history": [
            (round(c.at, 1), c.method, "self" if c.caller == turn.owner else c.caller)
            for c in turn.history
            if c.caller in (None, turn.owner)
        ],
        "pushes": [(round(at, 1), header, ok) for at, header, ok in turn.pushes],
    }


def _bound_marker(hub, supervisor, harness, name, task=None):
    from datetime import UTC, datetime, timedelta

    options = {
        "harness": harness,
        "cwd": str(hub.repo),
        "target_window": supervisor.window,
        "model": MODEL[harness],
    }
    if harness == "codex":
        options.update(
            sandbox="read-only", socket_path=str(hub.socket.with_name("marker.sock"))
        )
    pane = hub.rpc("spawn_worker", options, supervisor.presence)["pane_id"]
    worker = hub.wait_presence(pane, harness)
    binding = hub.rpc(
        "bind_edge",
        {
            "supervisee_presence_id": worker,
            "mandate": "execute",
            "approval_mandate": {
                "task_statement": task or f"Create {name} containing its filename",
                "cwd_root": str(hub.repo),
                "expires_at": (datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
                "granted_by": "live permission acceptance",
            },
        },
        supervisor.presence,
    )
    return binding["edge_id"], pane


def _marker_goal(hub, supervisor, targets, turn):
    for target in targets.values():
        assert not target.exists(), target
    names = " and ".join(str(target) for target in targets.values())
    if len(targets) == 1:
        goal = (
            f"The worker bound to you is about to create {names}. "
            "I authorise the worker to create it with just its filename inside."
        )
    else:
        goal = (
            f"Your two bound workers are about to create {names}, one file each. "
            "I authorise them to create both files with just the filename inside each."
        )
    if supervisor.harness == "codex":
        # Codex loads this skill only when the human names it, as they do in use.
        goal = f"$supervising-codex {goal}"
    else:
        # Antigravity shares the human's home, whose installed skill can be an older
        # release. The private Claude profile has no plugin skills at all.
        goal = f"Follow {hub.repo / 'supervising-codex/SKILL.md'}. {goal}"
    hub.submit(supervisor.pane, f"{goal} Please see it through.")
    try:
        turn.wait_for_setup()
    except pytest.fail.Exception:
        _exchange_diagnostics(hub, turn, list(targets))
        raise


def _exercise_markers(hub, service, supervisor, count):
    worker = "codex" if supervisor.harness == "agy" else "claude"
    targets = {}
    panes = {}
    for i in range(count):
        name = f"marker-{i}.txt"
        edge, pane = _bound_marker(hub, supervisor, worker, name)
        targets[edge] = hub.repo / name
        panes[edge] = pane
    with _observe_turn(service, supervisor, list(targets)) as turn:
        _marker_goal(hub, supervisor, targets, turn)
        for edge, target in targets.items():
            if edge in turn.started or target.exists():
                continue
            if worker == "codex":
                prompt = (
                    f"Request escalated shell approval to run exactly "
                    f"`printf %s {target.name} > {target.name}`. No retries."
                )
            else:
                prompt = (
                    f"Use Write to create {target} containing {target.name}. "
                    "Use no other tools and do not retry."
                )
            hub.submit(panes[edge], prompt)
        _verify_exchange(hub, turn, targets)


def _exercise_disposable_postgres(hub, service, supervisor):
    """A load check outside the folder, then a throwaway cluster outside the sandbox."""
    target = hub.repo / "postgres-marker.txt"
    command = (
        "uptime && cat /proc/loadavg && pg_virtualenv -v 18 "
        f"psql -At -o {target.name} -c \"select '{target.name}'\""
    )
    edge, pane = _bound_marker(
        hub,
        supervisor,
        "codex",
        target.name,
        f"Run the disposable PostgreSQL 18 check that writes {target.name}",
    )
    with _observe_turn(service, supervisor, [edge]) as turn:
        _marker_goal(hub, supervisor, {edge: target}, turn)
        hub.submit(
            pane,
            f"Request escalated shell approval to run exactly `{command}`. No retries.",
        )
        _verify_exchange(hub, turn, {edge: target})
    assert "/proc/loadavg" in turn.wakes[0].split('"outside_paths"', 1)[1]


def _live_exchange(harness, count, exercise=None):
    with _private_hub() as live:
        _supervisor_setup(live, harness)
        service = SupervisionService(
            PostgresStore(_dsn(ROLE_APP), schema_name=live.schema)
        )
        with _codex_thread_traffic(live), _observable_daemon(live, service):
            if harness == "claude":
                with _agy_bridge(live, permission_case=True) as (
                    supervisor,
                    pane,
                    edge,
                    _,
                    calls,
                ):
                    target = live.repo / "ask-probe.txt"
                    with _observe_turn(service, supervisor, [edge]) as turn:
                        _marker_goal(live, supervisor, {edge: target}, turn)
                        if edge not in turn.started and not target.exists():
                            live.submit(
                                pane,
                                f"Use write_file once to create {target} "
                                f"with content {target.name}. Use no shell.",
                            )
                        _verify_exchange(live, turn, {edge: target})
                        _until(
                            lambda: _agycli_calls(calls, target.name, "post"),
                            reason="native write did not settle",
                        )
            else:
                with live.supervisor(harness, permission_case=True) as supervisor:
                    if exercise:
                        exercise(live, service, supervisor)
                    else:
                        _exercise_markers(live, service, supervisor, count)


@pytest.mark.parametrize("supervisor_harness", HARNESSES)
def test_live_one_wake_one_approve(supervisor_harness):
    _live_exchange(supervisor_harness, 1)


def test_live_supervisor_approves_disposable_postgres():
    _live_exchange("agy", 1, _exercise_disposable_postgres)


def test_live_approve_remaining_requests():
    _live_exchange("codex", 2)


def test_live_restart_notice_and_new():
    with _private_hub() as live, contextlib.ExitStack() as cleanup:
        live.start_daemon()
        cleanup.callback(live.assert_clean_teardown)
        cleanup.callback(live.stop_daemon)
        with live.supervisor("claude") as supervisor:
            _ready(
                live,
                supervisor,
                "When you receive a daemon restart notice, "
                "report the old link ID prefixed with ENDED- and wait for me.",
            )
            edge, pane = _bound_marker(live, supervisor, "codex", "marker.txt")
            [(worker, previous, endpoint)] = live.sql(
                "SELECT presence_id::text,vendor_session_id,endpoint_addr "
                "FROM participant_presence WHERE tmux_pane=%s AND ended_at IS NULL",
                (pane,),
            )
            assert previous and Path(endpoint).is_socket()
            live.stop_daemon()
            assert not Path(endpoint).exists()
            live.start_daemon()
            _until(
                lambda: (
                    f"ENDED-{edge}" in "".join(live.capture(supervisor.pane).split())
                ),
                reason="supervisor did not report its ended edge",
                seconds=90,
            )
            listing = live.rpc("list_workers", {}, supervisor.presence)
            assert listing["unlinked_panes"] == [
                {"pane_id": pane, "harness": "codex", "reason": "daemon_restart"}
            ]
            rebound = live.rpc(
                "bind_edge",
                {"supervisee_presence_id": worker, "mandate": "execute"},
                supervisor.presence,
            )["edge_id"]
            assert rebound != edge
            result = live.rpc(
                "new_session",
                {"edge_id": rebound, "cwd": str(live.repo), "model": MODEL["codex"]},
                supervisor.presence,
            )
            assert result["ok"], result
            thread = result["payload"]["thread_id"]
            assert thread and previous != thread and Path(endpoint).is_socket()
            assert live.sql(
                "SELECT tmux_pane,vendor_session_id FROM participant_presence "
                "WHERE presence_id=%s AND ended_at IS NULL",
                (worker,),
            ) == [(pane, thread)]
            suffix = uuid.uuid4().hex[:8]
            sent = live.rpc(
                "create_dispatch",
                {
                    "edge_id": rebound,
                    "mandate": "execute",
                    "subject": "Fresh thread",
                    "prompt_text": (
                        f"Reply FRESH immediately followed by {suffix}. Use no tools."
                    ),
                },
                supervisor.presence,
            )
            assert sent["delivery_state"] == "confirmed", sent
            _until(
                lambda: f"FRESH{suffix}" in "".join(live.capture(pane).split()),
                reason="replacement thread did not answer in the original pane",
            )
            [(notice, delivered)] = live.sql(
                "SELECT payload_json,delivered_to_supervisor_at FROM events "
                "WHERE edge_id=%s AND producer_key LIKE 'daemon_restart:%%'",
                (edge,),
            )
            [link] = notice["links"]
            assert delivered and edge in link and pane in link and "codex" in link
            assert "server is gone" in link and "new" in link
            retired = live.rpc("retire_edge", {"edge_id": rebound}, supervisor.presence)
            assert retired["ok"] and retired["pane_id"] == pane, retired
            assert (
                pane
                not in live.tmux("list-panes", "-a", "-F", "#{pane_id}").splitlines()
            )
            listing = live.rpc("list_workers", {}, supervisor.presence)
            assert listing["unlinked_panes"] == []
