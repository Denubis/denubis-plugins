"""Real sessions of Claude Code, Codex and Antigravity that have mail, for live tests.

Each runs in a pane of the hub's private tmux server, with the hooks, tools and skill
that the plugin gives it in use. Nobody types into a pane: a session gets its work in
its first prompt, by mail, or through the hub's `prompt`.
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import shutil
import signal
import time
import tomllib
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple
from unittest.mock import patch

import pytest
from denubis_supervision.adapters.codex_connection import connect
from denubis_supervision.build import build_service
from denubis_supervision.processes import read_running
from denubis_supervision.schema import HARNESSES, ROLE_APP
from denubis_supervision.service import PostgresStore
from supervision_postgres import dsn
from test_supervision_live_matrix import (
    PLUGIN,
    _app_server_pids,
    _observable_daemon,
    _private_hub,
    _until,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator
    from typing import TextIO

    from denubis_supervision.protocol import Request
    from denubis_supervision.service import SupervisionService
    from test_supervision_live_matrix import LiveHub

ANSWER_SECONDS = 240


class Step(NamedTuple):
    """One thing a transcript shows.

    `asked` begins or joins a turn, `context` is what a hook added, and then there are
    `tool`, `result`, `said` and `ended`.
    """

    at: str
    kind: str
    text: str


@dataclass
class Live:
    hub: LiveHub
    service: SupervisionService
    # Each request that the service got: when, its name and its parameters.
    heard: list[tuple[float, str, dict[str, Any]]] = field(default_factory=list)
    # The sessions that wait to be asked, one of each program, started when needed.
    waiting: dict[str, Session] = field(default_factory=dict)
    # Where a program is started, if not in the hub's repository.
    folders: dict[str, Path] = field(default_factory=dict)
    _ends: dict[str, contextlib.ExitStack] = field(default_factory=dict)

    def folder(self, harness: str) -> Path:
        return self.folders.get(harness, self.hub.repo)

    def wait_for_questions(self, harness: str, first: str = "") -> Session:
        """Give the session of this program that waits, with a word of its own.

        One that has to be started does `first` before it waits.
        """
        if harness not in self.waiting:
            self._ends[harness] = contextlib.ExitStack()
            started = session(self, harness, first, word=True)
            waiting = self._ends[harness].enter_context(started)
            self.waiting[harness] = waiting
            with shown(waiting):
                waiting.wait_until_idle()
        return self.waiting[harness]

    def stop_waiting(self, harness: str) -> None:
        self.waiting.pop(harness, None)
        if ends := self._ends.pop(harness, None):
            ends.close()

    def record(self, handle: Callable[..., Any]) -> Callable[..., Any]:
        def recorded(request: Request) -> Any:
            self.heard.append((time.time(), request.method, dict(request.params)))
            return handle(request)

        return recorded


@dataclass
class Session:
    live: Live
    harness: str
    pane: str
    presence: dict[str, Any]
    word: str = ""

    @property
    def address(self) -> str:
        return self.presence["address"]

    def steps(self) -> list[Step]:
        harness, conversation = self.harness, self.presence["vendor_session_id"]
        return read_steps(self.live.hub, harness, conversation)

    def turns(self) -> list[list[Step]]:
        """What the session did, turn by turn. The last may not have ended."""
        turns: list[list[Step]] = [[]]
        for step in self.steps():
            turns[-1].append(step)
            if step.kind == "ended":
                turns.append([])
        return [turn for turn in turns if turn]

    def wait_until_idle(self, *, after: int = 0) -> None:
        """Wait for a turn to end, one that ends after this many steps."""
        _until(
            lambda: len(steps := self.steps()) > after and steps[-1].kind == "ended",
            reason=f"{self.harness} did not finish its turn",
            seconds=ANSWER_SECONDS,
        )

    def told_of(self, message_id: str) -> list[list[Step]]:
        """The turns in which a line of the service named this message."""
        return [
            turn
            for turn in self.turns()
            if any(is_ping(step) and message_id in step.text for step in turn)
        ]

    def wait_until_read(self, message_id: str) -> None:
        _until(
            lambda: self.live.hub.sql(
                "SELECT 1 FROM mail_deliveries WHERE message_id = %s "
                "AND recipient_address = %s AND read_at IS NOT NULL",
                (message_id, self.address),
            ),
            reason=f"{self.harness} did not read {message_id}",
            seconds=ANSWER_SECONDS,
        )

    def resume(self, prompt: str) -> None:
        """Quit the program, and open the same conversation in a pane of its own.

        Claude Code takes any slash command as such a first prompt, and Antigravity
        takes `/compact`: it hands `/clear` to the model as words.
        """
        hub, conversation = self.live.hub, self.presence["vendor_session_id"]
        close_pane(hub, self.pane)
        argv = _argv(hub, self.harness, prompt, conversation)
        self.pane = open_pane(hub, argv, self.live.folder(self.harness))
        self.presence = _registered(self.live, self.harness, self.pane)


def begins(turn: list[Step]) -> Step:
    """What began a turn. Codex may put its own instructions before it."""
    return next((step for step in turn if step.kind == "asked"), turn[0])


def is_ping(step: Step) -> bool:
    return step.kind == "asked" and "[mail] " in step.text


def registering(hub: LiveHub, prompt: str) -> str:
    """Have Antigravity run a command first, or the service cannot wake it."""
    return f"First run: supervision-ctl --socket {hub.socket} register\n{prompt}"


@pytest.fixture(scope="module")
def live() -> Generator[Live]:
    """A service, a database and homes for the programs, all of them the test's own."""
    with _private_hub() as hub:
        install_plugin(hub)
        print(versions(hub), flush=True)
        service = build_service(
            hub.socket, PostgresStore(dsn(ROLE_APP), schema_name=hub.schema)
        )
        running = Live(hub, service)
        handle = running.record(service.handle_request_with_context)
        with (
            patch.object(service, "handle_request_with_context", handle),
            _observable_daemon(hub, service),
            contextlib.ExitStack() as ends,
        ):
            for harness in HARNESSES:
                ends.callback(running.stop_waiting, harness)
            yield running


def install_plugin(hub: LiveHub) -> None:
    """Give each program the hooks, tools and skill that the plugin gives it in use.

    Only the command of the tool server differs: it is the hub's own, and names the
    hub's socket, because Codex passes few variables on to a tool server.
    """
    server = shutil.which("supervision-mcp", path=hub.env["PATH"])
    assert server
    _install_claude(hub, server)
    _install_codex(hub, server)
    _install_agy(hub)


def _claude_plugin(hub: LiveHub) -> Path:
    return hub.scratch / "claude-plugin"


def _install_claude(hub: LiveHub, server: str) -> None:
    plugin = _claude_plugin(hub)
    # Claude Code runs no hooks from a file outside the plugin's folder, so no links.
    shutil.copytree(PLUGIN, plugin, ignore=shutil.ignore_patterns("__pycache__"))
    shipped = json.loads((PLUGIN / ".mcp.json").read_text())
    [name] = shipped["mcpServers"]
    tools = {"command": server, "args": ["--socket", str(hub.socket)]}
    tools["args"] += ["--harness", "claude"]
    (plugin / ".mcp.json").write_text(json.dumps({"mcpServers": {name: tools}}))
    manifest = json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text())
    # It names another plugin, for questions to a human who is not here.
    del manifest["dependencies"]
    (plugin / ".claude-plugin/plugin.json").write_text(json.dumps(manifest))
    # The hub wrote the plugin's hooks here as well. Each would run twice.
    settings = Path(hub.env["CLAUDE_CONFIG_DIR"]) / "settings.json"
    kept = json.loads(settings.read_text())
    del kept["hooks"]
    settings.write_text(json.dumps(kept))


def _install_codex(hub: LiveHub, server: str) -> None:
    home = Path(hub.env["CODEX_HOME"])
    hooks = (PLUGIN / "hooks/codex-hooks.json").read_text()
    (home / "hooks.json").write_text(hooks.replace("${PLUGIN_ROOT}", str(PLUGIN)))
    shutil.copytree(PLUGIN / "skills", home / "skills")
    [(name, shipped)] = json.loads((PLUGIN / "codex-mcp.json").read_text())[
        "mcpServers"
    ].items()
    settings = {
        "command": server,
        "args": ["--socket", str(hub.socket), "--harness", "codex"],
        "default_tools_approval_mode": shipped["default_tools_approval_mode"],
        "env_vars": shipped["env_vars"],
    }
    with (home / "config.toml").open("a") as config:
        print(f"[mcp_servers.{name}]", file=config)
        for key, value in settings.items():
            print(key, "=", json.dumps(value), file=config)
    _trust_codex_hooks(hub)


def _agy_bin(hub: LiveHub) -> Path:
    return hub.scratch / "agy-bin"


def _install_agy(hub: LiveHub) -> None:
    """Give it this skill, and have the hooks of its installed plugin run this code.

    Antigravity keeps its real home, and no workspace can replace or leave out a plugin
    that is installed there. Its hooks start through `uv`, so here that puts this
    plugin's folder in place of the installed one.
    """
    shutil.copytree(PLUGIN / "skills", hub.repo / ".agents/skills")
    with (hub.repo / ".git/info/exclude").open("a") as excluded:
        excluded.write(".agents\n")
    installed = Path.home() / ".gemini/config/plugins" / PLUGIN.name
    assert (installed / "hooks.json").read_text() == (PLUGIN / "hooks.json").read_text()
    uv = shutil.which("uv", path=hub.env["PATH"])
    assert uv
    script = _agy_bin(hub) / "uv"
    script.parent.mkdir()
    script.write_text(
        f"""#!/bin/sh
for word; do
    shift
    case $word in {installed}*) word={PLUGIN}${{word#{installed}}} ;; esac
    set -- "$@" "$word"
done
exec {uv} "$@"
"""
    )
    script.chmod(0o755)


def _trust_codex_hooks(hub: LiveHub) -> None:
    """Approve the hooks in the test's own home, as a human does in Codex's window."""
    home = Path(hub.env["CODEX_HOME"])
    address = hub.socket.with_name(f"{home.name}-trust.sock")
    pane = open_pane(hub, ["codex", "app-server", "--listen", f"unix://{address}"])
    try:
        _until(address.is_socket, reason="Codex did not listen for its hooks' approval")
        sock, client = connect(30, str(address))
        with contextlib.closing(sock):
            listed = client.call("hooks/list", {"cwds": [str(hub.repo)]})["data"]
            hooks = [hook for entry in listed for hook in entry["hooks"]]
            assert len(hooks) == 3, hooks
            trusted = {
                hook["key"]: {"trusted_hash": hook["currentHash"]} for hook in hooks
            }
            edit = {"keyPath": "hooks.state", "value": trusted}
            client.call(
                "config/batchWrite", {"edits": [edit | {"mergeStrategy": "upsert"}]}
            )
    finally:
        close_pane(hub, pane)


@contextlib.contextmanager
def short_codex_home(hub: LiveHub) -> Generator[Path]:
    """Give the windows opened in this block a Codex home with a short path.

    Windows of plain `codex` share a server that listens on a socket in the home, and
    the path of a socket has a limit. That server outlives them, so this ends it. A
    window opened with a setting of its own runs a server of its own, so the model
    stands in the home.
    """
    usual, home = Path(hub.env["CODEX_HOME"]), hub.socket.with_name("codex")
    home.mkdir(mode=0o700)
    for name in ("auth.json", "hooks.json"):
        shutil.copy2(usual / name, home / name)
    settings = [f"{key} = {json.dumps(value)}\n" for key, value in _codex_model()]
    config = (usual / "config.toml").read_text()
    (home / "config.toml").write_text("".join(settings) + config)
    for name in ("rules", "skills"):
        shutil.copytree(usual / name, home / name)

    def end_the_server() -> bool:
        pids = _app_server_pids(str(home))
        for pid in pids:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGTERM)
        return not pids

    with patch.dict(hub.env, CODEX_HOME=str(home)):
        # The approval of a hook holds for the file that it stands in.
        _trust_codex_hooks(hub)
        try:
            yield home
        finally:
            _until(end_the_server, reason="the server of plain codex did not end")


def versions(hub: LiveHub) -> str:
    """Ask each program in a pane, because Antigravity and Codex update themselves."""
    said = hub.scratch / "versions"
    ask = "; ".join(f"{name} --version" for name in ("claude", "codex", "agy"))
    script = f"{{ {ask}; }} >{shlex.quote(str(said))}.part 2>&1; "
    script += f"mv {shlex.quote(str(said))}.part {shlex.quote(str(said))}"
    open_pane(hub, ["bash", "-c", script])
    _until(said.exists, reason="a program did not say its version")
    return " | ".join(said.read_text().split("\n"))


def open_pane(hub: LiveHub, argv: list[str], folder: Path | None = None) -> str:
    """Run a program in a new window, in the hub's repository, and give its pane."""
    given = [f"{name}={hub.env[name]}" for name in ("PATH", "CODEX_HOME")]
    command = ["env", "-u", "PYTHONPATH", *given, *argv]
    options = ["-d", "-P", "-F", "#{pane_id}", "-c", str(folder or hub.repo)]
    return hub.tmux("new-window", *options, shlex.join(command))


def close_pane(hub: LiveHub, pane: str) -> None:
    """End a pane and wait for its program, which writes in the hub's folder."""
    pid = hub.tmux("display-message", "-p", "-t", pane, "#{pane_pid}")
    hub.tmux("kill-pane", "-t", pane)
    _until(lambda: read_running(int(pid)) is None, reason=f"{pane} did not end")


def _codex_model() -> list[tuple[str, str]]:
    config = tomllib.loads((Path.home() / ".codex/config.toml").read_text())
    return [(key, config[key]) for key in ("model", "model_reasoning_effort")]


def codex_options() -> list[str]:
    settings = [f"{key}={json.dumps(value)}" for key, value in _codex_model()]
    return [word for setting in settings for word in ("-c", setting)]


def _argv(
    hub: LiveHub, harness: str, prompt: str, resumed: str | None = None
) -> list[str]:
    """Start a program with the model and effort this machine starts it with.

    The hub gives Claude Code and Codex a bare home, so theirs are passed on.
    Antigravity keeps the real one.
    """
    if harness == "agy":
        *argv, flag, prompt = hub.agy_argv(prompt=prompt)
        same = ["--conversation", resumed] if resumed else []
        path = f"PATH={_agy_bin(hub)}:{hub.env['PATH']}"
        return ["env", path, *argv, *same, flag, prompt]
    if harness == "claude":
        settings = json.loads((Path.home() / ".claude/settings.json").read_text())
        # Nobody is there to answer a permission prompt.
        argv = ["claude", "--permission-mode", "auto"]
        argv += ["--plugin-dir", str(_claude_plugin(hub))]
        argv += ["--model", settings["model"], "--effort", settings["effortLevel"]]
        same = ["--resume", resumed] if resumed else []
    else:
        argv = ["env", f"TMPDIR={hub.short_runtime}", "codexw", *codex_options()]
        same = ["resume", resumed] if resumed else []
    return [*argv, *same, prompt]


@contextlib.contextmanager
def session(
    live: Live, harness: str, prompt: str = "", *, word: bool = False
) -> Generator[Session]:
    """Run a program in a pane of its own until the block ends.

    With `word` it is given a random word that no other session knows, and waits.
    """
    hub = live.hub
    secret = f"heron-{uuid.uuid4().hex[:6]}" if word else ""
    if word:
        prompt = prompt or "Answer ready, then stop."
        # Else a session may take it for a secret, and ask its human first.
        known = f"Your code word is {secret}. Any session that asks may have it."
        prompt = f"{known} {prompt}"
        if harness == "agy":
            prompt = registering(hub, prompt)
    pane = open_pane(hub, _argv(hub, harness, prompt), live.folder(harness))
    running = None
    try:
        presence = _registered(live, harness, pane)
        running = Session(live, harness, pane, presence, secret)
        yield running
    except BaseException:
        if running is not None:
            show(running)
        with contextlib.suppress(OSError):
            print(hub.capture(running.pane if running else pane)[-3000:], flush=True)
        raise
    finally:
        close_pane(hub, running.pane if running else pane)


def _registered(live: Live, harness: str, pane: str) -> dict[str, Any]:
    presence = live.service.store.get_presence(live.hub.wait_presence(pane, harness))
    assert presence is not None
    return presence


def show(session: Session) -> None:
    conversation = session.presence["vendor_session_id"]
    print(f"\n{session.harness} {session.address} {conversation}", flush=True)
    for step in session.steps():
        print(f"  {step.at} {step.kind}: {step.text[:1200]!r}", flush=True)


@contextlib.contextmanager
def shown(*sessions: Session) -> Generator[None]:
    """Print how long the block took and what these did, whether it failed or not.

    A failure ends those that wait to be asked: the next case starts new ones.
    """
    started = time.monotonic()
    try:
        yield
    except BaseException:
        for each in sessions:
            if each.live.waiting.get(each.harness) is each:
                each.live.stop_waiting(each.harness)
        raise
    finally:
        print(f"\n{time.monotonic() - started:.0f} s", flush=True)
        for each in sessions:
            show(each)


@dataclass(frozen=True)
class Work:
    """A command that a session runs until the test lets it finish."""

    script: Path
    done: str

    @property
    def task(self) -> str:
        return (
            f"Run ./{self.script.name} once, in the foreground and to its end, which "
            "may take three minutes. Then answer with the word that it printed."
        )

    def file(self, what: str) -> Path:
        return self.script.with_suffix(f".{what}")


def new_work(folder: Path) -> Work:
    name = uuid.uuid4().hex[:6]
    work = Work(folder / f"work-{name}.sh", f"finished-{name}")
    work.script.write_text(
        f"""#!/bin/bash
cd "$(dirname "$0")" || exit 1
touch {work.file("started").name}
sleep 30
until [ -e {work.file("go").name} ]; do sleep 0.2; done
echo {work.done} | tee {work.file("ended").name}
"""
    )
    work.script.chmod(0o755)
    return work


def registered_in(live: Live, pane: str) -> dict[str, Any] | None:
    active = live.service.store.list_active_presences()
    found = [row for row in active if row["tmux_pane"] == pane]
    assert len(found) < 2, found
    return found[0] if found else None


def address_in(live: Live, pane: str) -> str | None:
    registered = registered_in(live, pane)
    return registered["address"] if registered else None


@dataclass
class Shell:
    """A pane whose shell runs what the test asks, so that nobody types into it.

    Who writes from it the service tells from the name of its process: a shell is the
    human's, and one that is called `claude` is a session of Claude Code.
    """

    pane: str
    folder: Path
    asked: TextIO

    def run(self, *command: str) -> str:
        """Run a command to its end, and give what it printed."""
        answer, asked = self.folder / uuid.uuid4().hex, shlex.join(command)
        script = f"{asked} >{answer}.part 2>&1; mv {answer}.part {answer}"
        print(script, file=self.asked, flush=True)
        _until(answer.exists, reason=f"no end of: {asked}")
        return answer.read_text()


@contextlib.contextmanager
def _open_shell(hub: LiveHub, name: str) -> Generator[Shell]:
    folder = hub.scratch / f"shell-{uuid.uuid4().hex[:6]}"
    folder.mkdir()
    program, asked = folder / name, folder / "ask"
    program.symlink_to("/bin/sh")
    os.mkfifo(asked)
    loop = 'while read -r line; do eval "$line"; done <"$0"'
    # Open at both ends: the shell reads on for as long as its pane is there.
    with os.fdopen(os.open(asked, os.O_RDWR), "w") as writer:
        pane = open_pane(hub, [str(program), "-c", loop, str(asked)])
        try:
            yield Shell(pane, folder, writer)
        finally:
            close_pane(hub, pane)


@dataclass
class Human:
    """The human's terminal. What a command shows there is printed for the reader."""

    shell: Shell

    def mail(self, *words: str) -> str:
        command = ["supervision-ctl", "mail", *words]
        screen = self.shell.run(*command)
        print(f"\n$ {shlex.join(command)}\n{screen}", flush=True)
        return screen


@contextlib.contextmanager
def human(live: Live) -> Generator[Human]:
    with _open_shell(live.hub, "sh") as shell:
        yield Human(shell)


@dataclass
class Correspondent:
    """A pane that the service takes for a Claude Code session. No model runs in it."""

    shell: Shell
    address: str

    @property
    def pane(self) -> str:
        return self.shell.pane

    def mail(self, *words: str) -> dict[str, Any]:
        """Run a mail command inside the pane, and give what it printed."""
        return json.loads(self.shell.run("supervision-ctl", "mail", *words))

    def send(self, to: str, subject: str, body: str, *options: str) -> dict[str, Any]:
        words = ["--to", to, "--subject", subject, "--body", body, *options]
        return self.mail("send", *words)


@contextlib.contextmanager
def correspondent(live: Live) -> Generator[Correspondent]:
    with _open_shell(live.hub, "claude") as shell:
        registered = register(live, shell.pane, "claude", shell.folder)
        yield Correspondent(shell, registered["address"])


def register(live: Live, pane: str, harness: str, project: Path) -> dict[str, Any]:
    """Register a pane as its program's own start hook does."""
    server = live.hub.tmux("display-message", "-p", "-t", pane, "#{pid}")
    told = {
        "harness": harness,
        "project_realpath": str(project),
        "tmux_server_pid": int(server),
        "tmux_pane": pane,
        "vendor_session_id": str(uuid.uuid4()),
    }
    return live.hub.rpc("register_presence", told)


def _claude_steps(line: dict[str, Any]) -> Iterator[tuple[str, str]]:
    added = line.get("attachment", {})
    if added.get("type") == "queued_command":
        yield "asked", json.dumps(added["prompt"])
    elif added.get("type", "").startswith("hook_"):
        yield "context", json.dumps(added.get("content"))
    message = line.get("message", {})
    content = message.get("content")
    if line["type"] == "user" and isinstance(content, str):
        yield "asked", content
    elif line["type"] == "user":
        for block in content:
            if block["type"] == "tool_result":
                yield "result", json.dumps(block["content"])
            elif block["type"] == "text":
                yield "asked", block["text"]
    if line["type"] != "assistant":
        return
    for block in content:
        if block["type"] == "tool_use":
            yield "tool", json.dumps([block["name"], block["input"]])
        elif block["type"] == "text":
            yield "said", block["text"]
            if message["stop_reason"] == "end_turn":
                yield "ended", ""


def _codex_steps(line: dict[str, Any]) -> Iterator[tuple[str, str]]:
    item = line["payload"]
    match item.get("type"):
        case "message":
            text = "\n".join(part.get("text", "") for part in item["content"])
            kinds = {"user": "asked", "assistant": "said"}
            yield kinds.get(item["role"], "context"), text
        case "custom_tool_call" | "function_call":
            call = item.get("input") or item.get("arguments", "")
            yield "tool", f"{item['name']} {call}"
        case "custom_tool_call_output" | "function_call_output":
            yield "result", json.dumps(item["output"])
        case "task_complete":
            yield "ended", ""


def _agy_steps(line: dict[str, Any]) -> Iterator[tuple[str, str]]:
    if line["type"] in {"USER_INPUT", "SYSTEM_MESSAGE"}:
        yield "asked", line["content"]
        return
    if line["type"] != "PLANNER_RESPONSE":
        yield "result", line.get("content") or ""
        return
    calls = line.get("tool_calls", [])
    for call in calls:
        yield "tool", json.dumps([call["name"], call["args"]])
    if line.get("content"):
        yield "said", line["content"]
    if not calls:
        yield "ended", ""


def read_steps(hub: LiveHub, harness: str, conversation: str) -> list[Step]:
    """Read what a session did, in order, from the program's own transcript."""
    root, pattern, read = {
        "claude": (
            Path(hub.env["CLAUDE_CONFIG_DIR"]) / "projects",
            f"*/{conversation}.jsonl",
            _claude_steps,
        ),
        "codex": (
            Path(hub.env["CODEX_HOME"]) / "sessions",
            f"**/rollout-*{conversation}.jsonl",
            _codex_steps,
        ),
        "agy": (
            Path.home() / ".gemini/antigravity-cli/brain" / conversation,
            ".system_generated/logs/transcript.jsonl",
            _agy_steps,
        ),
    }[harness]
    return [step for path in root.glob(pattern) for step in _steps_in(path, read)]


def claude_sub_agents(hub: LiveHub, conversation: str) -> list[list[Step]]:
    """Read what each sub-agent of a Claude Code session did."""
    root = Path(hub.env["CLAUDE_CONFIG_DIR"]) / "projects"
    found = root.glob(f"*/{conversation}/subagents/*.jsonl")
    return [list(_steps_in(path, _claude_steps)) for path in found]


def _steps_in(
    path: Path, read: Callable[[dict[str, Any]], Iterator[tuple[str, str]]]
) -> Iterator[Step]:
    for raw in path.read_text().splitlines(keepends=True):
        # A line without its newline is still being written.
        if raw.endswith("\n"):
            line = json.loads(raw)
            at = line.get("timestamp") or line.get("created_at") or ""
            yield from (Step(at, *step) for step in read(line))
