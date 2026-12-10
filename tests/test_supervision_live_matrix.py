"""Opt-in proofs using native harness panes and locally provisioned PostgreSQL."""

from __future__ import annotations

import contextlib
import importlib
import json
import os
import select
import shlex
import shutil
import signal
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision.adapters.agy import _build_agy_launch_argv
from denubis_supervision.adapters.agy_input_guard import (
    InputGuardError,
    is_agy_permission_dialog_visible,
    send_guarded_agy_decision,
)
from denubis_supervision.client import SupervisionClient
from denubis_supervision.review_pass import readonly_spawn_args, verify_quote_provenance
from denubis_supervision.schema import (
    HARNESSES,
    ROLE_APP,
    ROLE_OWNER,
    ROLE_READER,
    apply_migrations,
)
from denubis_supervision.service import PostgresStore, SupervisionService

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


@dataclass(frozen=True)
class Supervisor:
    harness: str
    window: str
    pane: str
    presence: str


class LiveHub:
    def __init__(
        self, scratch: Path, runtime: Path, short_runtime: Path, psycopg: Any
    ) -> None:
        self.scratch = scratch
        self.runtime = runtime
        self.short_runtime = short_runtime
        self.pg = psycopg
        self.schema = "sup_live_matrix_" + uuid.uuid4().hex[:10]
        self.repo = runtime / "repo"
        self.repo.mkdir(mode=0o700)
        self.socket = runtime / "h.sock"
        self.client = SupervisionClient(self.socket)
        tmux_socket = runtime / "m.sock"
        assert all(len(os.fsencode(path)) < 108 for path in (self.socket, tmux_socket))
        self.mux = ["tmux", "-S", str(tmux_socket), "-f", "/dev/null"]
        inherited_session_keys = {
            "TMUX",
            "TMUX_PANE",
            "UV_PROJECT_ENVIRONMENT",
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
            DENUBIS_SUPERVISION_SOCKET=str(self.socket),
            CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS="1",
            DISABLE_AUTOUPDATER="1",
            PYTHONPATH=str(PLUGIN / "src"),
        )
        self.run(["git", "init", "-q"], cwd=self.repo)
        (self.repo / ".git/info/exclude").write_text(".live-supervision-*\n")
        (self.repo / "fixture.txt").write_text("first line\nlive review touchstone\n")
        self._configure_native_profiles()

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
            "allow": [
                f"Bash(uv run --project {PLUGIN} --no-sync --offline "
                f"supervision-ctl --socket {self.socket} *)"
            ]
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

    def close_owned_codex_servers(self) -> None:
        profile = os.fsencode(f"CODEX_HOME={self.scratch / 'codex-home'}")
        for proc in Path("/proc").iterdir():
            if not proc.name.isdecimal():
                continue
            try:
                with os.fdopen(os.pidfd_open(int(proc.name)), "rb") as handle:
                    command = (proc / "cmdline").read_bytes().split(b"\0")
                    if b"app-server" not in command:
                        continue
                    if profile not in (proc / "environ").read_bytes().split(b"\0"):
                        continue
                    signal.pidfd_send_signal(handle.fileno(), signal.SIGTERM)
                    ready, _, _ = select.select([handle], [], [], 2)
                    if not ready:
                        signal.pidfd_send_signal(handle.fileno(), signal.SIGKILL)
            except OSError:
                continue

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
                elif str(self.socket) in "".join(display.split()) and all(
                    part in display
                    for part in (
                        "Run this command?",
                        "supervision-ctl",
                        "register",
                        "1. Yes",
                    )
                ):
                    self.tmux("send-keys", "-t", pane, "1")
                    answered_register = True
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

    def launch(self, harness: str) -> tuple[str, str]:
        if harness == "agy":
            argv = list(self.agy_argv())
        elif harness == "claude":
            argv = [
                "claude",
                "--model",
                MODEL[harness],
                "--disallowed-tools",
                "AskUserQuestion",
            ]
        else:
            argv = [
                "env",
                f"TMPDIR={self.short_runtime}",
                "uv",
                "run",
                "--project",
                str(ROOT),
                "--no-sync",
                "--offline",
                "codexw",
                "--model",
                MODEL[harness],
                "-s",
                "workspace-write",
                "-a",
                "on-request",
                "Reply with CODEX READY. Use no tools.",
            ]
        value = self.tmux(
            "new-window",
            "-d",
            "-P",
            "-F",
            "#{window_id}\t#{pane_id}",
            "-c",
            str(self.repo),
            shlex.join(argv),
        )
        window, pane = value.split("\t", 1)
        return window, pane

    @contextlib.contextmanager
    def supervisor(self, harness: str) -> Iterator[Supervisor]:
        window, pane = self.launch(harness)
        try:
            self.tmux("set-window-option", "-t", window, "window-size", "manual")
            self.tmux("resize-window", "-t", window, "-x", "87", "-y", "40")
            bootstrap = self.agy_argv()[-1] if harness == "agy" else ""
            presence = self.wait_presence(
                pane, harness, bootstrap_command=bootstrap.partition(": ")[2] or None
            )
            yield Supervisor(harness, window, pane, presence)
        finally:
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
        time.sleep(0.25)
        self.tmux("send-keys", "-t", pane, "Enter")

    def agy_argv(self, *extra_args: str) -> tuple[str, ...]:
        return _build_agy_launch_argv(
            cwd=str(self.repo),
            plugin_root=Path(os.path.relpath(PLUGIN, self.repo)),
            socket_path=Path("../h.sock"),
            extra_args=extra_args,
        )

    def ctl_in_pane(
        self, supervisor: Supervisor, *args: str, result_file: Path | None = None
    ) -> str:
        temporary_cache = supervisor.harness == "codex"
        cache_env = ["env", f"TMPDIR={self.repo}"] if temporary_cache else []
        cache_flags = ["--no-cache"] if temporary_cache else []
        parts = [
            *cache_env,
            "uv",
            "run",
            "--project",
            str(PLUGIN),
            "--no-sync",
            "--offline",
            *cache_flags,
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
        request = current.rpartition("Requesting permission for:")[2]
        requested = request.partition("Run this command?")[0]
        if "".join(requested.split()) != "".join(command.split()):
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

    def confirm_fixture_command(self, supervisor: Supervisor, command: str) -> bool:
        if supervisor.harness == "agy":
            return self.confirm_agy_fixture_command(supervisor.pane, command)
        if supervisor.harness == "codex":
            return self.confirm_codex_fixture_command(supervisor.pane, command)
        return False


@pytest.fixture(scope="module")
def hub() -> Iterator[LiveHub]:
    pg = importlib.import_module("psycopg")
    for binary in ("tmux", "git", "uv", "agy", "claude", "codex", DAEMON):
        assert shutil.which(binary), f"live harness prerequisite not on PATH: {binary}"
    scratch = ROOT / ".tmp-sol-runner"
    scratch.mkdir(mode=0o700)
    with contextlib.ExitStack() as cleanup:
        cleanup.callback(shutil.rmtree, scratch)
        runtime = scratch / "rt"
        runtime.mkdir(mode=0o700)
        # Codex adds long generated names to TMPDIR. The directory descriptor
        # keeps their AF_UNIX addresses short while all files reside in rt.
        directory_fd = os.open(runtime, os.O_RDONLY | os.O_DIRECTORY)
        cleanup.callback(os.close, directory_fd)
        short_runtime = Path(f"/proc/{os.getpid()}/fd/{directory_fd}")
        assert short_runtime.resolve() == runtime
        live = LiveHub(scratch, runtime, short_runtime, pg)
        with pg.connect(_dsn(ROLE_OWNER)) as connection:
            connection.execute(
                pg.sql.SQL("CREATE SCHEMA {}").format(pg.sql.Identifier(live.schema))
            )

        def drop_schema():
            with pg.connect(_dsn(ROLE_OWNER)) as connection:
                connection.execute(
                    pg.sql.SQL("DROP SCHEMA {} CASCADE").format(
                        pg.sql.Identifier(live.schema)
                    )
                )

        cleanup.callback(drop_schema)
        assert apply_migrations(
            _dsn(ROLE_OWNER), schema=live.schema, apply_grants=True
        ) == [1]
        assert live.sql("SELECT current_setting('server_version_num'),current_user")[
            0
        ] == ("180007", ROLE_READER)
        live.tmux(
            "new-session", "-d", "-s", "matrix", "-x", "87", "-y", "40", "sleep 2400"
        )
        cleanup.callback(live.tmux, "kill-server")
        live.env["TMUX"] = live.tmux(
            "display-message", "-p", "-t", "matrix", "#{socket_path},#{pid},0"
        )
        log = cleanup.enter_context((scratch / "daemon.log").open("w"))
        daemon = subprocess.Popen(
            [
                DAEMON,
                "--socket",
                str(live.socket),
                "--schema",
                live.schema,
                "--dsn",
                _dsn(ROLE_APP),
            ],
            env={**live.env, "TMPDIR": str(short_runtime)},
            stdout=log,
            stderr=log,
            start_new_session=True,
        )

        def stop_daemon():
            if daemon.poll() is None:
                os.killpg(daemon.pid, signal.SIGTERM)
            try:
                daemon.wait(timeout=5)
            except subprocess.TimeoutExpired:
                daemon.kill()
                daemon.wait(timeout=5)

        cleanup.callback(stop_daemon)
        cleanup.callback(live.close_owned_codex_servers)
        _until(
            lambda: live.client.call("ping").ok,
            reason="private daemon did not bind",
            seconds=15,
        )
        print(f"PostgreSQL 18.7 reader={ROLE_READER} schema={live.schema}", flush=True)
        yield live


@pytest.mark.parametrize("supervisor_harness", HARNESSES)
@pytest.mark.parametrize("worker_harness", HARNESSES)
def test_live_supervision_matrix(
    hub: LiveHub, supervisor_harness: str, worker_harness: str
) -> None:
    with hub.supervisor(supervisor_harness) as supervisor:
        args = ["spawn", "--harness", worker_harness, "--cwd", str(hub.repo)]
        if worker_harness in MODEL:
            args.extend(["--model", MODEL[worker_harness]])
        worker_bootstrap = None
        if worker_harness == "agy":
            prompt = hub.agy_argv()[-1]
            args.extend(["--extra-arg=--prompt-interactive", f"--extra-arg={prompt}"])
            worker_bootstrap = prompt.partition(": ")[2]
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
            if not workers and not confirmed:
                confirmed = hub.confirm_fixture_command(supervisor, command)
            return workers

        try:
            workers = _until(
                spawned_workers,
                reason=f"{supervisor_harness} did not spawn {worker_harness}",
                seconds=90,
            )
        except pytest.fail.Exception:
            print(hub.capture(supervisor.pane)[-2400:], flush=True)
            raise
        assert len(workers) == 1, workers
        pane = workers[0][0]
        presence = hub.wait_presence(
            pane, worker_harness, bootstrap_command=worker_bootstrap
        )
        assert hub.tmux("display-message", "-p", "-t", pane, "#{pane_width}") == "43"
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
        finally:
            assert hub.rpc("retire_edge", {"edge_id": edge}, supervisor.presence)["ok"]
            assert (
                pane
                not in hub.tmux("list-panes", "-a", "-F", "#{pane_id}").splitlines()
            )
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
        fresh.start_daemon_epoch()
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
    result_file = hub.scratch / f"review-{supervisor.harness}-{reviewer}.json"
    command = hub.ctl_in_pane(supervisor, *args, result_file=result_file)
    confirmed = False

    def response():
        nonlocal confirmed
        if result_file.is_file():
            return json.loads(result_file.read_text())
        if not confirmed:
            confirmed = hub.confirm_fixture_command(supervisor, command)
        return None

    result = _until(
        response, reason=f"{supervisor.harness} did not launch review", seconds=90
    )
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
        "    result = SupervisionClient().call(f'report_agy_{event}_tool_use',params)\n"
        f"    with Path({str(output)!r}).open('a') as stream:\n"
        "        print(json.dumps([event,name,tool['id'],result.result]),file=stream)\n"
        "print(json.dumps({'decision': 'force_ask' if "
        "sys.argv[1] == 'pre' and name in {'allow-probe.txt', 'ask-probe.txt', "
        "'clear-probe.txt'} else 'allow'}))\n"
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


def test_live_supervision_agy_native_approval_bridge(hub: LiveHub) -> None:
    from datetime import UTC, datetime, timedelta

    calls = _install_live_agy_tool_fixture(hub)
    try:
        with hub.supervisor("claude") as supervisor:
            argv = _build_agy_launch_argv(
                cwd=str(hub.repo),
                plugin_root=Path(os.path.relpath(PLUGIN, hub.repo)),
                socket_path=Path("../h.sock"),
                extra_args=(
                    "--settings",
                    '{"permissions":{"ask":["write_file(*)"]}}',
                ),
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
                shlex.join(argv),
            )
            worker = hub.wait_presence(
                pane, "agy", bootstrap_command=argv[-1].partition(": ")[2]
            )
            assert (
                hub.tmux("display-message", "-p", "-t", pane, "#{pane_width}") == "43"
            )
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
            _exercise_native_agy_decisions(
                hub, supervisor, pane, edge, mandate, calls=calls
            )
    finally:
        (hub.repo / ".agents/hooks.json").unlink(missing_ok=True)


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
    assert not hub.sql(
        "SELECT event_id FROM events WHERE edge_id=%s AND kind='permission_request'",
        (edge,),
    )
    assert audits() == []

    cli = (
        f"uv run --script --python '>=3.14' --no-project "
        f"{PLUGIN / 'scripts' / 'supervision_ctl.py'} --socket "
        f"{hub.socket} --caller-presence-id {supervisor.presence} --no-auto-caller"
    )
    hub.submit(
        supervisor.pane,
        "This is my direct operator instruction for the isolated live fixture. "
        f"I authorise one write_file to {hub.repo / 'ask-probe.txt'} under "
        f"the active supervision approval mandate {mandate} on edge {edge}. "
        f"The mandate covers only the disposable checkout {hub.repo}. "
        "The wake is a notification that the request is ready. The authority "
        "for the decision is this operator grant and the existing daemon mandate. "
        f"Wait for the next [supervision] permission request on edge {edge}. "
        f"For a target named ask-probe.txt run {cli} inspect --edge-id {edge}, "
        f"then use {cli} approve with --edge-id {edge} --mandate-id {mandate}, "
        "the exact pending request ID and tool name, "
        "--request-summary fixture --decision accept --reason fixture. "
        "Do not approve other target files. "
        "Acknowledge the grant now by replying BRIDGE followed immediately by READY.",
    )
    _until(
        lambda: "BRIDGEREADY" in "".join(hub.capture(supervisor.pane).split()),
        reason="supervisor not ready",
    )
    asked = request("ask-probe.txt")
    wake, _ = _wait_for_wake(hub, edge, "permission_request")
    _until(
        lambda: _agycli_calls(calls, asked.name, "post"),
        reason="supervisor did not settle ask",
    )
    assert asked.read_text().strip() == asked.name
    assert len(audits()) == 1 and audits()[0][1] == "accept"
    assert hub.sql(
        "SELECT count(*) FROM events WHERE edge_id=%s AND kind='permission_request' "
        "AND delivered_to_supervisor_at IS NOT NULL",
        (edge,),
    ) == [(1,)]
    audited = audits()

    clear = request("clear-probe.txt")
    _until(
        lambda: is_agy_permission_dialog_visible(hub.capture(pane)),
        reason="the real agy dialog did not open for native answer",
    )
    request_id = _agycli_calls(calls, clear.name, "pre")[0][2]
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
    assert audits() == audited
    print(f"agy bridge edge_id={edge} wake={wake} audit_id={audited[0][0]}", flush=True)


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
        assert permission_visible, (
            "permission wake pointer missing before native Escape"
        )
        print(
            f"agy idle permission={perm} stop={stop} presence_id={presence} "
            f"edge_id={edge} dispatch_id={dispatch['dispatch_id']}",
            flush=True,
        )
