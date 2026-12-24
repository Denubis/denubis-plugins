"""Exercise the installed hook commands with a private supervision socket."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from denubis_supervision.protocol import Response, decode_request, encode_message

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/denubis-external-agents"
INTAKE = "scripts/agy_approver_intake.py"
AGY = "scripts/agy_hook.py"
ANSWER = b'{"decision": "deny", "reason": "keep this"}\n'
LONE_SURROGATE = "\ud83d"
HOOKS = {
    "hooks/supervision-claude.py": b"",
    "hooks/supervision-codex.py": b"",
    AGY: b'{"decision": "stop"}\n',
    INTAKE: ANSWER,
}


def run_hook(
    script: Path, path: Path, *, status: int = 0, text: str = "text"
) -> subprocess.CompletedProcess[bytes]:
    cmd = ["uv", "run"]
    if script.name != Path(INTAKE).name:
        cmd.extend(["--project", str(script.parents[1])])
    cmd.extend(["--script", "--python", ">=3.14", "--no-project", str(script)])
    payload: dict[str, object] = {
        "hook_event_name": "Stop",
        "session_id": "session",
        "last_assistant_message": text,
    }
    if script.name == Path(AGY).name:
        cmd.extend(["--event", "Stop"])
        payload = {
            "hookEventName": "Stop",
            "conversationId": "session",
            "continuationActive": False,
            "terminationReason": text,
        }
    elif script.name == Path(INTAKE).name:
        payload = {
            "conversationId": "session",
            "toolCall": {"id": "call", "name": "write_file", "args": {"text": text}},
        }
        approver = path.with_suffix(".py")
        approver.write_text(
            "import sys\n"
            f"assert sys.stdin.buffer.read() == {json.dumps(payload).encode()!r}\n"
            f"sys.stdout.buffer.write({ANSWER!r})\n"
            "sys.stderr.write('diagnostic')\n"
            f"sys.exit({status})\n"
        )
        cmd.extend(
            [
                "--event",
                "PreToolUse",
                "--approver-python",
                sys.executable,
                "--approver-script",
                str(approver),
            ]
        )
    env = dict(
        os.environ,
        DENUBIS_SUPERVISION_SOCKET=str(path),
        PYTHONPATH="",
        PYTHONNOUSERSITE="1",
    )
    return subprocess.run(
        cmd,
        input=json.dumps(payload).encode(),
        capture_output=True,
        env=env,
        timeout=10,
        check=False,
    )


def serve_once(
    script: Path,
    path: Path,
    reply: bytes | None,
    *,
    wake: str | None = None,
    text: str = "text",
) -> subprocess.CompletedProcess[bytes]:
    with (
        socket.socket(socket.AF_UNIX) as server,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        server.bind(str(path))
        server.listen()
        server.settimeout(5)
        process = pool.submit(run_hook, script, path, text=text)
        conn, _ = server.accept()
        with conn:
            conn.settimeout(5)
            with conn.makefile("rb") as stream:
                request = decode_request(stream.read())
            if script == PLUGIN / INTAKE:
                assert request.method == "report_agy_pre_tool_use"
                assert request.params["effective_decision"] == "deny"
            else:
                assert request.method == "record_event"
                assert request.params["kind"] == "stop"
            assert json.dumps(text) in json.dumps(request.params)
            if wake is not None:
                response = Response.success(request.request_id, {"pending_wake": wake})
                line = encode_message(response).encode()
                middle = len(line) // 2
                conn.sendall(line[:middle])
                time.sleep(0.05)
                try:
                    conn.sendall(line[middle:])
                except BrokenPipeError:
                    # A hook that stopped reading early must fail on its missing output.
                    return process.result()
            elif reply is not None:
                conn.sendall(reply)
                conn.shutdown(socket.SHUT_WR)
            return process.result()


@pytest.mark.parametrize("hook", HOOKS)
@pytest.mark.parametrize(
    "failure",
    ["absent", "silent", "malformed", "invalid-utf8", "truncated", "too-deep"],
)
def test_hook_fails_open(tmp_path: Path, hook: str, failure: str) -> None:
    path = tmp_path / "hub"
    script = PLUGIN / hook
    if failure == "absent":
        result = run_hook(script, path)
    else:
        replies = {
            "silent": None,
            "malformed": b"oops\n",
            "invalid-utf8": b"\xff\n",
            "truncated": b'{"version":1,"ok":true,"result":',
            "too-deep": b"[" * 500_000 + b"\n",
        }
        result = serve_once(script, path, replies[failure])
    assert result.returncode == 0, result.stderr
    assert result.stdout == HOOKS[hook]
    if hook == INTAKE:
        assert result.stderr == b"diagnostic"


@pytest.mark.parametrize("hook", HOOKS)
def test_hook_reports_a_lone_surrogate(tmp_path: Path, hook: str) -> None:
    result = serve_once(PLUGIN / hook, tmp_path / "hub", None, text=LONE_SURROGATE)
    assert (result.returncode, result.stdout) == (0, HOOKS[hook]), result.stderr


def intake_with_client(tmp_path: Path, source: str | None) -> Path:
    """Copy the wrapper beside a stand-in client module, or beside none."""
    script = tmp_path / INTAKE
    script.parent.mkdir()
    shutil.copyfile(PLUGIN / INTAKE, script)
    if source is not None:
        package = tmp_path / "src/denubis_supervision"
        package.mkdir(parents=True)
        (package / "client.py").write_text(source)
    return script


@pytest.mark.parametrize(
    "client",
    [
        None,
        "raise RuntimeError('broken package')\n",
        "def call_fail_open(*_, **__):\n    raise RuntimeError('broken call')\n",
    ],
    ids=["absent", "broken-package", "broken-call"],
)
def test_intake_keeps_approver_result_when_the_report_fails(
    tmp_path: Path, client: str | None
) -> None:
    script = intake_with_client(tmp_path, client)
    result = run_hook(script, tmp_path / "hub", status=7)
    assert (result.returncode, result.stdout, result.stderr) == (
        7,
        ANSWER,
        b"diagnostic",
    )


def test_intake_answers_before_it_reports(tmp_path: Path) -> None:
    script = intake_with_client(
        tmp_path, "import os\n\ndef call_fail_open(*_, **__):\n    os._exit(9)\n"
    )
    result = run_hook(script, tmp_path / "hub")
    assert (result.returncode, result.stdout, result.stderr) == (
        9,
        ANSWER,
        b"diagnostic",
    )


def test_intake_finds_the_approver_in_the_home_folder(tmp_path: Path) -> None:
    approver = tmp_path / ".claude/hooks/approver"
    (approver / ".venv/bin").mkdir(parents=True)
    (approver / ".venv/bin/python3").symlink_to(sys.executable)
    (approver / "agy_approver.py").write_text(
        f"import sys\nsys.stdout.buffer.write({ANSWER!r})\n"
    )
    result = subprocess.run(
        [sys.executable, str(PLUGIN / INTAKE)],
        input=b"",
        capture_output=True,
        env={"HOME": str(tmp_path)},
        timeout=10,
        check=False,
    )
    assert (result.returncode, result.stdout) == (0, ANSWER), result.stderr


@pytest.mark.parametrize(
    "hook", ["hooks/supervision-claude.py", "hooks/supervision-codex.py"]
)
def test_stop_prints_wake_split_across_reads(tmp_path: Path, hook: str) -> None:
    result = serve_once(PLUGIN / hook, tmp_path / "hub", None, wake="Check worker")
    assert result.returncode == 0, result.stderr
    assert result.stdout == b'{"decision": "block", "reason": "Check worker"}\n'


@pytest.mark.parametrize("hook", [hook for hook in HOOKS if hook != INTAKE])
def test_stop_prints_wake_with_a_lone_surrogate(tmp_path: Path, hook: str) -> None:
    result = serve_once(PLUGIN / hook, tmp_path / "hub", None, wake=LONE_SURROGATE)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["reason"] == LONE_SURROGATE


@pytest.mark.parametrize("hook", HOOKS)
def test_hook_leaves_review_and_service_unloaded(
    tmp_path: Path, hook: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONPROFILEIMPORTTIME", "1")
    result = run_hook(PLUGIN / hook, tmp_path / "hub")
    assert result.returncode == 0, result.stderr
    assert b"denubis_supervision.requests" in result.stderr
    assert b"denubis_supervision.review_pass" not in result.stderr
    assert b"denubis_supervision.service" not in result.stderr
