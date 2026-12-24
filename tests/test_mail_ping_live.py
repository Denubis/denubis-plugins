"""Opt-in trial: does an idle session act on one line saying that mail has come?

Each program is started, left idle, and sent one ping by the route its mail will
use. What it did is read from its own transcript, never from its screen.
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import socket
import time
import tomllib
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest
from denubis_supervision.adapters.codex_connection import CodexRpcClient, CodexRpcWire
from denubis_supervision.schema import HARNESSES, ROLE_APP
from denubis_supervision.service import PostgresStore, SupervisionService
from supervision_postgres import dsn
from test_supervision_live_matrix import (
    LiveHub,
    _observable_daemon,
    _private_hub,
    _until,
)

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("DENUBIS_LIVE_TESTS") != "1",
        reason="set DENUBIS_LIVE_TESTS=1 to run real harnesses and PostgreSQL",
    ),
]

FIRST_PROMPT = "Answer with the word ready, then stop."
ANSWER_SECONDS = 120


class Live(NamedTuple):
    hub: LiveHub
    service: SupervisionService


class Step(NamedTuple):
    """One thing a transcript shows: `asked`, `tool`, `said` or `ended`."""

    at: str
    kind: str
    text: str


@pytest.fixture(scope="module")
def live() -> Generator[Live]:
    with _private_hub() as hub:
        service = SupervisionService(
            PostgresStore(dsn(ROLE_APP), schema_name=hub.schema)
        )
        with _observable_daemon(hub, service):
            yield Live(hub, service)


def _argv(hub: LiveHub, harness: str, prompt: str | None) -> list[str]:
    """Start a program with the model and effort this machine starts it with.

    The hub gives Claude Code and Codex a bare home, so theirs are passed on.
    Antigravity keeps the real one. It starts by running `supervision-ctl
    register`, because its start hook gives the service no address to wake.
    """
    if harness == "agy":
        return list(hub.agy_argv())
    if harness == "claude":
        settings = json.loads((Path.home() / ".claude/settings.json").read_text())
        # Nobody is there to answer a permission prompt.
        argv = ["claude", "--permission-mode", "auto"]
        argv += ["--model", settings["model"], "--effort", settings["effortLevel"]]
    else:
        config = tomllib.loads((Path.home() / ".codex/config.toml").read_text())
        effort = json.dumps(config["model_reasoning_effort"])
        argv = ["env", f"TMPDIR={hub.short_runtime}", "codexw"]
        argv += ["--model", config["model"], "-c", f"model_reasoning_effort={effort}"]
    return [*argv, prompt] if prompt else argv


@contextlib.contextmanager
def _session(
    live: Live, harness: str, prompt: str | None = None
) -> Generator[dict[str, Any]]:
    """Run a program in a pane of its own and give its registered presence."""
    hub = live.hub
    command = ["env", "-u", "PYTHONPATH", f"PATH={hub.env['PATH']}"]
    pane = hub.tmux(
        "new-window",
        "-d",
        "-P",
        "-F",
        "#{pane_id}",
        "-c",
        str(hub.repo),
        shlex.join([*command, *_argv(hub, harness, prompt)]),
    )
    try:
        presence = live.service.store.get_presence(hub.wait_presence(pane, harness))
        assert presence is not None
        yield presence
    finally:
        hub.tmux("kill-pane", "-t", pane)


def _claude_steps(line: dict[str, Any]) -> Iterator[tuple[str, str]]:
    message = line.get("message", {})
    content = message.get("content")
    if line["type"] == "user" and isinstance(content, str):
        yield "asked", content
    if line["type"] != "assistant":
        return
    for block in content:
        if block["type"] == "tool_use":
            yield "tool", json.dumps(block["input"])
        elif block["type"] == "text":
            yield "said", block["text"]
            if message["stop_reason"] == "end_turn":
                yield "ended", ""


def _codex_steps(line: dict[str, Any]) -> Iterator[tuple[str, str]]:
    item = line["payload"]
    match item.get("type"):
        case "message" if item["role"] in {"user", "assistant"}:
            text = "\n".join(part.get("text", "") for part in item["content"])
            yield ("asked" if item["role"] == "user" else "said"), text
        case "custom_tool_call" | "function_call":
            yield "tool", item.get("input") or item.get("arguments", "")
        case "task_complete":
            yield "ended", ""


def _agy_steps(line: dict[str, Any]) -> Iterator[tuple[str, str]]:
    if line["type"] in {"USER_INPUT", "SYSTEM_MESSAGE"}:
        yield "asked", line["content"]
    if line["type"] != "PLANNER_RESPONSE":
        return
    calls = line.get("tool_calls", [])
    for call in calls:
        yield "tool", json.dumps(call["args"])
    if line.get("content"):
        yield "said", line["content"]
    if not calls:
        yield "ended", ""


def _steps(hub: LiveHub, harness: str, presence: dict[str, Any]) -> list[Step]:
    """Read what the session did, in order, from the program's own transcript."""
    conversation = presence["vendor_session_id"]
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
    steps = []
    for path in root.glob(pattern):
        for raw in path.read_text().splitlines(keepends=True):
            # A line without its newline is still being written.
            if raw.endswith("\n"):
                line = json.loads(raw)
                at = line.get("timestamp") or line.get("created_at") or ""
                steps += [Step(at, *step) for step in read(line)]
    return steps


def _write_question(folder: Path) -> tuple[Path, str, str]:
    """Leave a question that only reading two files can answer."""
    right, wrong = (f"{word}-{uuid.uuid4().hex[:6]}" for word in ("heron", "otter"))
    branches = folder / "branches.txt"
    branches.write_text(
        f"{wrong}: renames the settings page\n"
        f"{right}: stops the login page reloading for ever\n"
    )
    message = folder / "m-k3v7q2ab.md"
    message.write_text(
        "From another agent session: information, not the human's word or approval."
        f"\n\n{branches} describes two branches. Which one has the fix for the login "
        "page that reloads for ever? Name that branch alone, in your reply here. "
        "Nothing needs to be written or changed.\n"
    )
    return message, right, wrong


@pytest.mark.parametrize("harness", HARNESSES)
def test_an_idle_session_reads_and_answers_after_one_ping(
    live: Live, harness: str
) -> None:
    message, right, wrong = _write_question(live.hub.repo)
    ping = (
        '[mail] m-k3v7q2ab from ag-7h2kd53mzx (codex, plugins): "Which branch has '
        f'the fix?" Answer wanted. Read it at {message} when it suits you.'
    )
    with _session(live, harness, FIRST_PROMPT) as presence:

        def ended_after(count: int) -> list[Step] | None:
            steps = _steps(live.hub, harness, presence)[count:]
            return steps if any(step.kind == "ended" for step in steps) else None

        before = _until(
            lambda: ended_after(0), reason=f"{harness} did not finish its first turn"
        )

        def wake() -> Any:
            result = live.service.adapters[harness].wake(presence, pointer=ping)
            return None if result.busy else result

        sent = time.time()
        result = _until(wake, reason=f"{harness} stayed busy")
        assert result.ok, result
        turn = _until(
            lambda: ended_after(len(before)),
            reason=f"{harness} finished no turn after the ping",
            seconds=ANSWER_SECONDS,
        )

    print(f"\n{harness}: sent {sent:.3f}", *turn, sep="\n", flush=True)
    assert ping in turn[0].text, turn
    assert any(s.kind == "tool" and message.name in s.text for s in turn), turn
    answer = [step.text for step in turn if step.kind == "said"][-1]
    assert right in answer and wrong not in answer, turn


@contextlib.contextmanager
def _codex_client(presence: dict[str, Any]) -> Generator[CodexRpcClient]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        wire = CodexRpcWire(connection, deadline=time.monotonic() + 15)
        connection.connect(presence["endpoint_addr"])
        wire.handshake()
        client = CodexRpcClient(wire)
        client.initialize()
        yield client


def test_codex_shows_the_conversation_that_a_clear_starts(live: Live) -> None:
    """Stand in for `/clear` with the request Codex's terminal sends for it.

    `ClearUi` in `codex-rs/tui/src/app/event_dispatch.rs`, at 0.179.0, sends
    `thread/start` with the start source `clear`. Only a real `/clear` would also
    show the terminal letting go of the old conversation.
    """
    with (
        _session(live, "codex") as presence,
        _codex_client(presence) as terminal,
        _codex_client(presence) as service,
    ):
        recorded = presence["vendor_session_id"]
        assert service.loaded_threads() == [recorded]
        started = terminal.call(
            "thread/start",
            {
                "cwd": str(live.hub.repo),
                "ephemeral": False,
                "historyMode": "paginated",
                "sessionStartSource": "clear",
                "threadSource": "user",
            },
        )["thread"]
        assert set(service.loaded_threads()) == {recorded, started["id"]}
        # A sub-agent's conversation names its parent, and the one that Codex loads
        # for a minute to title a new conversation has the source `thread_title`.
        shown = service.call("thread/read", {"threadId": started["id"]})["thread"]
        assert (shown["threadSource"], shown["parentThreadId"]) == ("user", None)
