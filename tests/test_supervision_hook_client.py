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
HOOKS = {
    "hooks/supervision-claude.py": b"",
    "hooks/supervision-codex.py": b"",
    AGY: b'{"decision": "stop"}\n',
    INTAKE: ANSWER,
}


def run_hook(
    script: Path, path: Path, *, status: int = 0
) -> subprocess.CompletedProcess[bytes]:
    cmd = ["uv", "run"]
    if script.name != Path(INTAKE).name:
        cmd.extend(["--project", str(script.parents[1])])
    cmd.extend(["--script", "--python", ">=3.14", "--no-project", str(script)])
    payload: dict[str, object] = {"hook_event_name": "Stop", "session_id": "session"}
    if script.name == Path(AGY).name:
        cmd.extend(["--event", "Stop"])
        payload = {
            "hookEventName": "Stop",
            "conversationId": "session",
            "continuationActive": False,
        }
    elif script.name == Path(INTAKE).name:
        payload = {
            "conversationId": "session",
            "toolCall": {"id": "call", "name": "write_file", "args": {}},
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
    script: Path, path: Path, reply: bytes | None, *, split_wake: bool = False
) -> subprocess.CompletedProcess[bytes]:
    with (
        socket.socket(socket.AF_UNIX) as server,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        server.bind(str(path))
        server.listen()
        server.settimeout(5)
        process = pool.submit(run_hook, script, path)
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
            if split_wake:
                response = Response.success(
                    request.request_id, {"pending_wake": "Check worker"}
                )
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
    "failure", ["absent", "silent", "malformed", "invalid-utf8", "truncated"]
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
        }
        result = serve_once(script, path, replies[failure])
    assert result.returncode == 0, result.stderr
    assert result.stdout == HOOKS[hook]
    if hook == INTAKE:
        assert result.stderr == b"diagnostic"


@pytest.mark.parametrize("broken", [False, True])
def test_intake_without_package_keeps_approver_result(
    tmp_path: Path, broken: bool
) -> None:
    script = tmp_path / INTAKE
    script.parent.mkdir()
    shutil.copyfile(PLUGIN / INTAKE, script)
    if broken:
        package = tmp_path / "src/denubis_supervision"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("raise RuntimeError('broken package')\n")
        (package / "client.py").touch()
    result = run_hook(script, tmp_path / "hub", status=7)
    assert (result.returncode, result.stdout, result.stderr) == (
        7,
        ANSWER,
        b"diagnostic",
    )


@pytest.mark.parametrize(
    "hook", ["hooks/supervision-claude.py", "hooks/supervision-codex.py"]
)
def test_stop_prints_wake_split_across_reads(tmp_path: Path, hook: str) -> None:
    result = serve_once(PLUGIN / hook, tmp_path / "hub", None, split_wake=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == b'{"decision": "block", "reason": "Check worker"}\n'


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
