"""A path in a Codex command's text is named to the supervisor and refuses nothing.

Ruling: docs/architecture/decisions/
2026-12-17-bbs-supervisors-judge-commands-that-mention-outside-paths.md
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from denubis_supervision.adapters.base import is_within_cwd_root
from denubis_supervision.adapters.codex_approvals import check_affirmable
from denubis_supervision.inspection import format_inspection
from denubis_supervision.service import _request_answer
from denubis_supervision.wake import (
    MAX_STOP_BLOCK_BYTES,
    format_wake_pointer,
    permission_details,
)
from test_supervision_codex_adapter import fake_server
from test_supervision_store_contract import (
    _eventually,
    edge,
    offer_case,
    service,
    store,
)

__all__ = ["edge", "fake_server", "offer_case", "service", "store"]

FOLDER = "/workspace/repo"
COMMAND = "item/commandExecution/requestApproval"
# The command a Codex worker sent on 2026-12-17, exactly as its app-server
# offered it. The daemon refused it because it reads /proc/loadavg.
OBSERVED = (
    "/usr/bin/bash -lc \"uptime && awk '{exit \"'!($1 < 12)}'\"' /proc/loadavg && "
    "pg_virtualenv -v 18 -o max_connections=1000 -o "
    'unix_socket_directories=\\""\'$PWD/.notes" node --test '
    "--test-name-pattern='\"'exports only each|removes stale|shows saga Supernatural' "
    'web/tests/record_export.test.ts"'
)


def _grant(case: Any) -> str:
    return case.svc.grant_approval_mandate(
        case.edge["edge_id"],
        task_statement="Run the record export tests",
        cwd_root=FOLDER,
        expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        granted_by="human",
    )["mandate_id"]


def _wake_for(case: Any, command: str) -> tuple[str, dict[str, Any]]:
    _grant(case)
    case.msg["params"].update(
        command=command, cwd=FOLDER, availableDecisions=["accept", "decline"]
    )
    case.receive()
    _eventually(lambda: case.sent)
    [wake] = case.sent
    return wake, json.loads(wake.split(" request=", 1)[1])


def test_the_observed_command_is_approved_through_the_service(offer_case):
    wake, request = _wake_for(offer_case, OBSERVED)
    assert request["can_answer"] is True, request
    assert request["worker"]["command"] == OBSERVED
    result = offer_case.svc.record_approval_decision(
        request["mandate_id"],
        offer_case.edge["edge_id"],
        event_id=wake.split("event=", 1)[1].split()[0],
        decision="accept",
        one_line_reason="reads the load average before the test run",
    )
    assert result["decision"] == "accept"
    assert offer_case.fake_server.client_responses == [
        {"id": 0, "result": {"decision": "accept"}}
    ]


def test_the_wake_inspect_and_workers_name_the_outside_path(offer_case):
    _, request = _wake_for(offer_case, OBSERVED)
    warning = request["outside_paths"]
    assert "/proc/loadavg" in warning
    assert ".notes" not in warning and "record_export" not in warning
    assert "approve_command" in request
    edge_id = offer_case.edge["edge_id"]
    shown = offer_case.rpc("inspect_edge", edge_id=edge_id, readable=True)
    [pending] = shown["pending_approvals"]
    assert pending["outside_paths"] == warning
    assert f"Outside paths: {warning}" in format_inspection(shown)
    [row] = offer_case.rpc("list_workers")["workers"]
    [listed] = row["requests"]
    assert listed["can_answer"] is True
    assert listed["outside_paths"] == warning


def test_a_command_inside_the_folder_has_no_outside_paths(offer_case):
    _, request = _wake_for(offer_case, "cat web/tests/record_export.test.ts")
    assert request["can_answer"] is True
    assert "outside_paths" not in request


def _grant_row(**changes: Any) -> dict[str, Any]:
    return {
        "mandate_id": "grant",
        "revoked_at": None,
        "expires_at": datetime.now(UTC) + timedelta(hours=1),
        "task_statement": "Run the record export tests",
        "cwd_root": FOLDER,
        "supervisor_harness": "claude",
        "supervisee_harness": "codex",
        **changes,
    }


def _command(command: str, **params: Any) -> dict[str, Any]:
    return {
        "method": COMMAND,
        "params": {
            "command": command,
            "cwd": FOLDER,
            "availableDecisions": ["accept", "decline"],
            **params,
        },
    }


@pytest.mark.parametrize(
    ("command", "named"),
    [
        ("cp local.txt /etc/hosts", ["/etc/hosts"]),
        ("cat ../secret.txt", ["../secret.txt (/workspace/secret.txt)"]),
        (
            '/usr/bin/bash -lc "touch /elsewhere/outside-escape.txt"',
            ["/elsewhere/outside-escape.txt"],
        ),
    ],
)
def test_outside_paths_are_named_not_refused(command, named):
    request = _command(command)
    assert check_affirmable(request, FOLDER) is None
    answer = _request_answer(request, [_grant_row()], "codex")
    assert answer["can_answer"] is True
    for path in named:
        assert path in answer["outside_paths"]


@pytest.mark.parametrize("command", ["cat 'unclosed", "cat ~no-such-user-here/file"])
def test_unreadable_paths_are_said_and_not_refused(command):
    request = _command(command)
    assert check_affirmable(request, FOLDER) is None
    answer = _request_answer(request, [_grant_row()], "codex")
    assert answer["can_answer"] is True
    assert "could not be read" in answer["outside_paths"]


def test_temporary_paths_are_not_named():
    answer = _request_answer(_command("cp /tmp/a /var/tmp/b"), [_grant_row()], "codex")
    assert answer["can_answer"] is True and "outside_paths" not in answer


def test_var_tmp_is_temporary():
    assert is_within_cwd_root("/var/tmp/pg-socket/.s.PGSQL.5432", "/repo")
    assert not is_within_cwd_root("/var/tmp-other/file", "/repo")
    assert not is_within_cwd_root("/var/other/file", "/repo")


def test_the_wake_keeps_its_size_limit_with_many_outside_paths():
    paths = " ".join(f"/elsewhere/{index:05d}/{'x' * 40}" for index in range(2000))
    request = _command(f"cat {paths}")
    details = permission_details(
        request, _request_answer(request, [_grant_row()], "codex")
    )
    assert len(details["outside_paths"]) > MAX_STOP_BLOCK_BYTES
    wake = format_wake_pointer(
        event_id="event", edge_id="edge", kind="permission_request", request=details
    )
    assert len(json.dumps({"decision": "block", "reason": wake})) <= (
        MAX_STOP_BLOCK_BYTES
    )
    body = json.loads(wake.split(" request=", 1)[1])
    assert body["action"] == "inspect" and body["cut_characters"] > 0
    assert body["outside_paths"].startswith("Outside the folder")


@pytest.mark.parametrize(
    ("grants", "reason"),
    [
        ([_grant_row(expires_at=datetime.now(UTC) - timedelta(hours=1))], "expired"),
        ([_grant_row(revoked_at=datetime.now(UTC))], "revoked"),
        ([], "no mandate"),
        ([_grant_row(supervisor_harness="codex")], "same-family"),
    ],
)
def test_grant_refusals_stand_for_the_observed_command(grants, reason):
    answer = _request_answer(_command(OBSERVED), grants, "codex")
    assert answer["can_answer"] is False and reason in answer["reason"], answer
    assert "outside_paths" not in answer


@pytest.mark.parametrize(
    ("params", "reason", "refusal"),
    [
        ({"cwd": None}, "missing cwd", "missing cwd"),
        ({"cwd": "/elsewhere"}, "outside rails", "is outside mandate cwd_root"),
        ({"networkApprovalContext": {}}, "network", "network"),
        ({"additionalPermissions": {}}, "broader permission", "broader permission"),
        ({"grantRoot": FOLDER}, "broader permission", "broader permission"),
    ],
)
def test_request_refusals_stand_for_the_observed_command(params, reason, refusal):
    pending = _command(OBSERVED, **params)
    assert refusal in (check_affirmable(pending, FOLDER) or "")
    answer = _request_answer(pending, [_grant_row()], "codex")
    assert answer["can_answer"] is False and reason in answer["reason"], answer
    assert "outside_paths" not in answer


def test_a_file_change_outside_the_folder_is_still_refused():
    change = {"path": "/elsewhere/file", "kind": {"type": "add"}, "diff": "+x"}
    request = {
        "method": "item/fileChange/requestApproval",
        "params": {"threadId": "t", "turnId": "u", "itemId": "i", "cwd": FOLDER},
        "changes": [change],
    }
    assert "outside" in (check_affirmable(request, FOLDER, changes=[change]) or "")
    answer = _request_answer(request, [_grant_row()], "codex")
    assert answer == {"can_answer": False, "reason": "outside rails"}


@pytest.mark.parametrize(
    ("pending", "reason"),
    [
        (
            {"method": "item/tool/requestUserInput", "params": {"questions": []}},
            "A human must answer",
        ),
        ({**_command(OBSERVED), "escalate_to_human": True}, "pass to human"),
    ],
)
def test_questions_and_unverified_helpers_still_go_to_the_human(pending, reason):
    answer = _request_answer(pending, [_grant_row()], "codex")
    assert answer["can_answer"] is False and reason in answer["reason"]
