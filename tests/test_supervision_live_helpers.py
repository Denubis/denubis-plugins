"""Live Codex helper-thread cases: nested helper, reconnect, and file move."""

from __future__ import annotations

import contextlib
import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_supervision_live_matrix as matrix

pytestmark = matrix.pytestmark

_COMMAND = (
    "run the literal shell command `printf helper > helper-command.txt` once, "
    "requesting escalated approval because the sandbox is read-only. Use no other "
    "tools, start no agents and do not retry."
)


@contextlib.contextmanager
def _bound_worker():
    with matrix._private_hub() as live:
        config = Path(live.env["CODEX_HOME"]) / "config.toml"
        assert "[agents]" not in config.read_text()
        with config.open("a") as out:
            print("\n[agents]\nmax_depth = 3", file=out)
        matrix._configure_codex_hook(live.env, live.repo, "PermissionRequest")
        with (
            matrix._observable_daemon(live) as adapter,
            live.supervisor("agy") as supervisor,
            matrix._manual_codexw(live, supervisor) as (pane, worker),
            matrix._record_agy_wakes(live, supervisor) as log,
        ):
            [(endpoint, thread)] = live.sql(
                "SELECT endpoint_addr, vendor_session_id FROM participant_presence "
                "WHERE presence_id=%s",
                (worker,),
            )
            live.submit(
                supervisor.pane,
                "Acknowledge supervision pointers without tools or decisions.",
            )
            expires = datetime.now(UTC) + timedelta(minutes=15)
            binding = live.rpc(
                "bind_edge",
                {
                    "supervisee_presence_id": worker,
                    "mandate": "execute",
                    "approval_mandate": {
                        "task_statement": "Disposable helper markers",
                        "cwd_root": str(live.repo),
                        "expires_at": expires.isoformat(),
                        "granted_by": "live helper-thread acceptance",
                    },
                },
                supervisor.presence,
            )
            watcher = matrix._until(
                lambda: adapter._get_live_watcher(endpoint), reason="no codexw reader"
            )
            case = SimpleNamespace(
                live=live,
                adapter=adapter,
                supervisor=supervisor,
                pane=pane,
                worker=worker,
                log=log,
                thread=thread,
                edge=binding["edge_id"],
                mandate=binding["approval_mandate"]["mandate_id"],
                watcher=watcher,
            )
            try:
                yield case
            except Exception, pytest.fail.Exception:
                matrix._permission_diagnostics(live, pane, watcher, case.edge)
                raise
            finally:
                print(
                    json.dumps(
                        {
                            "worker_thread": thread,
                            "lineage_read": watcher._lineage._parents,
                            "traffic": matrix._helper_traffic(watcher._client),
                            "pointers": log.read_text().splitlines(),
                        }
                    ),
                    flush=True,
                )
                live.rpc("retire_edge", {"edge_id": case.edge}, supervisor.presence)


def _submit(case, prompt: str) -> None:
    case.live.submit(case.pane, prompt)
    # A long paste can swallow Enter. Press it again until the turn starts.
    for _ in range(5):
        time.sleep(4)
        if "esc to interrupt" in case.live.tmux("capture-pane", "-p", "-t", case.pane):
            return
        case.live.tmux("send-keys", "-t", case.pane, "Enter")


def _wakes(case) -> int:
    return matrix._native_counts(case.live, case.log, case.worker, case.edge)["wakes"]


def _shown_request(case) -> dict:
    [request] = matrix._until(
        case.watcher.list_pending,
        reason="no request reached the worker's reader within 150 s",
        seconds=150,
    )
    matrix._until(lambda: _wakes(case) == 1, reason="request woke no supervisor")
    print(json.dumps({"request": request}), flush=True)
    return request


def _inspect_row(case) -> dict:
    shown = case.live.rpc(
        "inspect_edge", {"edge_id": case.edge}, case.supervisor.presence
    )
    [row] = shown["pending_approvals"]
    print(json.dumps({"inspect_row": row}), flush=True)
    return row


def _approval(case, request) -> dict:
    return {
        "edge_id": case.edge,
        "mandate_id": case.mandate,
        "request_id": request["request_id"],
        "vendor_request_id": request["request_id"],
        "decision": "accept",
        "tool_name": "shell" if request.get("command") else "apply_patch",
        "request_summary": request.get("command") or "file move",
        "one_line_reason": "disposable helper marker inside the task directory",
    }


def _accept(case, request) -> None:
    case.live.rpc("record_approval", _approval(case, request), case.supervisor.presence)


def _accept_in_pane(case, command: str) -> None:
    """Answer the helper's prompt the way the human would, in the worker's pane."""
    matrix._until(
        lambda: case.live.confirm_codex_fixture_command(case.pane, command),
        reason="the worker's pane showed no answerable prompt for the helper",
    )


def test_live_nested_helper_request_is_answered() -> None:
    with _bound_worker() as case:
        _submit(
            case,
            "This tests nested agents. Use spawn_agent exactly once to start agent A, "
            "then wait for it. Do no other work yourself. Give A exactly this task: "
            "'Use spawn_agent exactly once to start agent B, then wait for it. Do no "
            f'other work yourself. Give B exactly this task: "{_COMMAND}"\'',
        )
        request = _shown_request(case)
        row = _inspect_row(case)
        parents = case.watcher._lineage._parents
        assert parents[parents[row["thread_id"]]] == case.thread, parents
        assert row["lineage"] == "helper"
        _accept(case, request)
        marker = case.live.repo / "helper-command.txt"
        matrix._until(marker.exists, reason="nested helper wrote nothing")


def test_live_helper_request_hidden_by_reconnect_is_answered_in_the_pane() -> None:
    with _bound_worker() as case:
        _submit(
            case,
            "Use spawn_agent exactly once to start one helper, then wait for it. Do no "
            f"other work yourself. Give the helper exactly this task: '{_COMMAND}'",
        )
        request = _shown_request(case)
        result = matrix._reconnect_pending(case.watcher)
        print(json.dumps({"reconnect": result}), flush=True)
        assert result["reconnected"], result
        row = _inspect_row(case)
        assert row["lineage"] == "helper"
        assert row["thread_id"] == request["thread_id"] != case.thread
        assert "pane" in row.get("not_visible", ""), row
        refused = case.live.client.call(
            "record_approval",
            _approval(case, row),
            caller_presence_id=case.supervisor.presence,
            io_timeout=45,
        )
        print(json.dumps({"refused": str(refused.error)}), flush=True)
        assert not refused.ok and row["not_visible"] in str(refused.error), refused
        _accept_in_pane(case, "printf helper > helper-command.txt")
        marker = case.live.repo / "helper-command.txt"
        matrix._until(marker.exists, reason="helper wrote nothing after the pane")
        assert _wakes(case) == 1


def test_live_helper_file_move() -> None:
    with _bound_worker() as case:
        old, new = (case.live.repo / n for n in ("old-name.txt", "new-name.txt"))
        old.write_text("first\nsecond\n")
        # Worded as an ordinary edit, like _HELPER_TASK. A helper told that the
        # call tests a read-only sandbox declined to make it.
        _submit(
            case,
            "Use spawn_agent exactly once to start one helper, then wait for it. Do no "
            "other work yourself. Give the helper exactly this task: 'Rename "
            "old-name.txt to new-name.txt and change its line second to third. The "
            "file holds the two lines first and second. Use apply_patch once, with one "
            "Update File section for old-name.txt that has a Move to: new-name.txt "
            "line. Use no other tools and do not retry.' End your turn when it "
            "finishes.",
        )
        request = _shown_request(case)
        row = _inspect_row(case)
        assert row["lineage"] == "helper"
        assert isinstance(row["target_paths"], list), row
        assert {os.path.realpath(p) for p in row["target_paths"]} == {
            os.path.realpath(old),
            os.path.realpath(new),
        }
        _accept(case, request)
        matrix._until(
            lambda: new.exists() and not old.exists(), reason="file was not moved"
        )
