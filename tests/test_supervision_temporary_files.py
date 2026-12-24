"""Temporary files are inside every live grant, whichever harness asks."""

from datetime import UTC, datetime, timedelta

import pytest
from denubis_supervision.adapters.claude import _approval_mandate_error_reason
from denubis_supervision.adapters.codex_approvals import check_affirmable
from denubis_supervision.pending_requests import _mandate_covers_path

NOW = datetime(2026, 12, 17, tzinfo=UTC)
SCRATCH = "/tmp/o1-measure/parity/with-exec.sh"
ELSEWHERE = "/elsewhere/file"


def _grant(**changes):
    return {
        "task_statement": "task",
        "cwd_root": "/workspace/repo",
        "expires_at": NOW + timedelta(hours=1),
        "revoked_at": None,
        "supervisor_harness": "agy",
        "supervisee_harness": "claude",
        **changes,
    }


def _edit(path):
    return {
        "method": "item/fileChange/requestApproval",
        "params": {"itemId": "i", "threadId": "t", "turnId": "u"},
        "changes": [{"path": path, "kind": {"type": "add"}, "diff": "+x"}],
    }


def test_claude_and_agy_grants_cover_temporary_files():
    assert (
        _approval_mandate_error_reason(_grant(), target_path=SCRATCH, now=NOW) is None
    )
    assert _mandate_covers_path(_grant(), SCRATCH, NOW)


def test_codex_edit_to_a_temporary_file_can_be_accepted():
    request = _edit(SCRATCH)
    assert (
        check_affirmable(request, "/workspace/repo", changes=request["changes"]) is None
    )


def test_a_mixed_codex_edit_is_still_refused():
    changes = _edit(SCRATCH)["changes"] + _edit(ELSEWHERE)["changes"]
    assert check_affirmable(_edit(SCRATCH), "/workspace/repo", changes=changes)


@pytest.mark.parametrize(
    ("grant", "path"),
    [
        (_grant(), ELSEWHERE),
        (_grant(), "/tmp-other/file"),
        (_grant(expires_at=NOW - timedelta(hours=1)), SCRATCH),
        (_grant(revoked_at=NOW), SCRATCH),
    ],
)
def test_other_limits_stand(grant, path):
    assert _approval_mandate_error_reason(grant, target_path=path, now=NOW)
    assert not _mandate_covers_path(grant, path, NOW)


def test_a_link_out_of_the_temporary_directory_is_judged_by_its_target(tmp_path):
    link = tmp_path / "link"
    link.symlink_to("/elsewhere", target_is_directory=True)
    assert not _mandate_covers_path(_grant(), str(link / "file"), NOW)
