"""Regression tests for Steps 2.5, 2.6, and 2.7."""

from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from denubis_supervision.adapters.base import AdapterResult
from denubis_supervision.adapters.codex_approvals import (
    check_affirmable,
    command_outside_paths,
)
from denubis_supervision.adapters.codex_connection import (
    _MAX_FRAME,
    _MAX_MESSAGE,
    CodexRpcWire,
)
from denubis_supervision.protocol import ErrorCode, ProtocolError, Request
from denubis_supervision.review_gate import compute_artifact_manifest_sha256
from denubis_supervision.review_pass import (
    BoundReviewer,
    verify_quote_provenance,
)
from denubis_supervision.review_staging import stage_review_tree_with_map
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.tmux import PaneMembership, TmuxController, TmuxError
from supervision_fake_codex import codex_reviewer_adapter
from supervision_fake_tmux import FakeTmux

REPO_ROOT = Path(__file__).resolve().parents[1]
CODEX_HOOK = (
    REPO_ROOT / "plugins" / "denubis-external-agents" / "hooks" / "supervision-codex.py"
)


def test_codex_64mib_frame_cap_and_target_path_scope() -> None:
    assert _MAX_FRAME == 64 * 1024 * 1024
    assert _MAX_MESSAGE == 64 * 1024 * 1024

    # Verify >1.5 MiB frame decodes cleanly through CodexRpcWire
    left, right = socket.socketpair()
    try:
        wire = CodexRpcWire(left, deadline=time.monotonic() + 5.0)
        payload = json.dumps({"big": "x" * (1600 * 1024)}).encode("utf-8")
        header = bytes([0x81, 127]) + struct.pack(">Q", len(payload))

        def _send() -> None:
            right.sendall(header + payload)

        sender = threading.Thread(target=_send, daemon=True)
        sender.start()
        msg = wire.recv_json()
        sender.join(timeout=2.0)
        assert len(msg["big"]) == 1600 * 1024
    finally:
        left.close()
        right.close()

    repo = Path("/workspace/repo")
    bad_cmd_req = {
        "method": "item/commandExecution/requestApproval",
        "params": {
            "kind": "command",
            "command": "cp local.txt /etc/hosts",
            "cwd": str(repo),
            "availableDecisions": ["accept", "decline"],
        },
    }
    assert check_affirmable(bad_cmd_req, str(repo)) is None
    assert "/etc/hosts" in (command_outside_paths(bad_cmd_req, str(repo)) or "")

    traversal_req = {
        "method": "item/commandExecution/requestApproval",
        "params": {
            "kind": "command",
            "command": "cat ../secret.txt",
            "cwd": str(repo),
            "availableDecisions": ["accept", "decline"],
        },
    }
    assert check_affirmable(traversal_req, str(repo)) is None
    traversal = command_outside_paths(traversal_req, str(repo)) or ""
    assert "../secret.txt (/workspace/secret.txt)" in traversal

    ok_req = {
        "method": "item/commandExecution/requestApproval",
        "params": {
            "kind": "command",
            "command": "pytest tests/test_unit.py",
            "cwd": str(repo),
            "availableDecisions": ["accept", "decline"],
        },
    }
    assert check_affirmable(ok_req, str(repo)) is None
    assert command_outside_paths(ok_req, str(repo)) is None


def test_codex_native_file_change_approval_checks_exact_context(tmp_path: Path) -> None:
    from denubis_supervision.adapters.codex_paths import file_change_events

    root = tmp_path / "repo"
    root.mkdir()
    params = {"threadId": "thread", "turnId": "turn", "itemId": "patch"}
    request = {
        "id": 0,
        "method": "item/fileChange/requestApproval",
        "params": {
            **params,
            "reason": "Apply patch",
            "grantRoot": None,
            "startedAtMs": 1,
        },
    }
    inside = {"path": str(root / "file.txt"), "kind": {"type": "add"}, "diff": "+one"}
    outside = {
        "path": "/elsewhere/other.txt",
        "kind": {"type": "add"},
        "diff": "+two",
    }

    def patch_update(ids, changes):
        return {
            "method": "item/fileChange/patchUpdated",
            "params": {**ids, "changes": changes},
        }

    assert check_affirmable(request, str(root)) is not None
    other_turn = patch_update({**params, "turnId": "other"}, [outside])
    context = file_change_events([patch_update(params, [inside]), other_turn], params)
    assert check_affirmable(request, str(root), changes=context) is None
    context = file_change_events([patch_update(params, [inside, outside])], params)
    assert "outside" in (check_affirmable(request, str(root), changes=context) or "")
    assert "outside" in (check_affirmable(request, "/repo", changes=context) or "")
    direct = {**request, "params": {**params, "path": inside["path"]}}
    assert check_affirmable(direct, str(root)) is None
    incomplete = {**direct, "params": {"threadId": "thread", "path": inside["path"]}}
    assert check_affirmable(incomplete, str(root)) is not None
    rooted = {**direct, "params": {**direct["params"], "grantRoot": str(root)}}
    assert "broader permission" in (check_affirmable(rooted, str(root)) or "")
    move = {**inside, "kind": {"type": "update", "move_path": outside["path"]}}
    assert "outside" in (check_affirmable(request, str(root), changes=[move]) or "")


def test_new_session_persists_thread_id_and_retire_surfaces_cleanup_errors() -> None:
    store = InMemoryStore()

    class _Adapter:
        harness = "codex"

        def new(self, _presence: dict[str, Any], **_kw: Any) -> AdapterResult:
            return AdapterResult(
                ok=True, status="ok", payload={"thread_id": "thr-fresh-999"}
            )

        def retire(
            self, _presence: dict[str, Any], *, kill_pane: bool = True
        ) -> AdapterResult:
            _ = kill_pane
            return AdapterResult(
                ok=False,
                status="partial_cleanup",
                message="kill_pane failed",
                payload={"cleanup_errors": ["kill_pane %2 failed: gone"]},
            )

    svc = SupervisionService(
        store,
        tmux=FakeTmux(100, {"%1": ("@1", 200), "%2": ("@1", 201)}),
        adapters={"codex": _Adapter()},
    )
    sup = svc.register_presence(
        harness="agy",
        project_realpath="/repo",
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%1",
        pid=200,
    )
    wrk = svc.register_presence(
        harness="codex",
        project_realpath="/repo",
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%2",
        pid=201,
        endpoint_kind="codex_rpc",
        vendor_session_id="thr-old-1",
    )
    inst = svc.start_supervisor_instance(sup["presence_id"], granted_by="brian")
    edge = svc.bind_edge(inst["instance_id"], wrk["presence_id"], mandate="execute")

    res = svc.handle_request(
        Request(
            method="new_session",
            params={"edge_id": edge["edge_id"], "cwd": "/repo"},
        )
    )
    assert res.ok is True
    updated_wrk = store.get_presence(wrk["presence_id"])
    assert updated_wrk is not None
    assert updated_wrk["vendor_session_id"] == "thr-fresh-999"

    retired = svc.retire_edge(edge["edge_id"])
    assert retired["retired"] is True
    assert retired["ok"] is False
    assert retired["cleanup_errors"] == ["kill_pane %2 failed: gone"]


def test_review_pass_git_staging_external_include_and_strict_line_provenance(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("line_one = 1\nline_two = 2\n", encoding="utf-8")
    outside = tmp_path / "external_notes.md"
    outside.write_text("# Notes\nCRITICAL_EXTERNAL_FACT\n", encoding="utf-8")

    # External path refused without include_confirmed=True
    with pytest.raises(ValueError, match="escapes source_root"):
        stage_review_tree_with_map(
            repo,
            include=(str(outside),),
            include_confirmed=False,
            staging_parent=tmp_path,
        )

    # Confirmed external path staged under _external/ inside self-contained git repo
    staged, locator_map = stage_review_tree_with_map(
        repo,
        include=(str(outside),),
        include_confirmed=True,
        staging_parent=tmp_path,
    )
    try:
        assert (staged / ".git").is_dir()
        assert len(locator_map) == 1
        staged_ext_rel = next(iter(locator_map))
        assert staged_ext_rel.startswith("_external/")
        assert locator_map[staged_ext_rel] == str(outside.resolve())

        # Exact path + exact line passes and maps back to canonical source_path
        ok_prov = verify_quote_provenance(
            [
                {"path": "app.py", "line": 2, "quote": "line_two = 2"},
                {
                    "path": staged_ext_rel,
                    "line": 2,
                    "quote": "CRITICAL_EXTERNAL_FACT",
                },
            ],
            staged,
            locator_map=locator_map,
        )
        assert ok_prov.ok is True
        assert ok_prov.status == "verified"
        ext_match = next(q for q in ok_prov.verified if q.path == staged_ext_rel)
        assert ext_match.source_path == str(outside.resolve())

        # Wrong line number for a real quote is rejected!
        wrong_line = verify_quote_provenance(
            [{"path": "app.py", "line": 1, "quote": "line_two = 2"}],
            staged,
            locator_map=locator_map,
        )
        assert wrong_line.ok is False
        assert wrong_line.status == "unverified"

        # Explicit empty findings returns status == "no_findings"
        empty_prov = verify_quote_provenance([], staged)
        assert empty_prov.ok is True
        assert empty_prov.status == "no_findings"
    finally:
        import shutil

        shutil.rmtree(staged, ignore_errors=True)


def test_async_review_pass_durable_post_teardown_read_and_review_worker_scope(
    tmp_path: Path, monkeypatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.py").write_text("VALUE = 42\n", encoding="utf-8")

    def fake_exec(_tmux: TmuxController, *, timeout: float) -> dict[str, Any]:
        assert timeout == 1800.0
        time.sleep(0.05)
        return {
            "summary": "Verified VALUE",
            "findings": [{"path": "lib.py", "line": 1, "quote": "VALUE = 42"}],
            "returncode": 0,
        }

    monkeypatch.setattr(
        TmuxController,
        "query_pane",
        lambda _self, pane: PaneMembership(100, "$0", "@1", pane, 199 + int(pane[1:])),
    )
    monkeypatch.setattr(TmuxController, "kill_pane", lambda _self, _pane: None)
    output = tmp_path / "denubis-review-output-test"

    class Reviewer(BoundReviewer):
        def release(self) -> None:
            pass

        def wait(self, tmux: TmuxController, *, timeout: float = 1800.0):
            return fake_exec(tmux, timeout=timeout)

    store = InMemoryStore()

    svc = SupervisionService(
        store,
        tmux=FakeTmux(
            100,
            {
                "%1": ("@1", 200),
                "%2": ("@1", 201),
                "%3": ("@1", 202),
                "%4": ("@1", 203),
            },
        ),
        adapters={"codex": codex_reviewer_adapter()},
        bound_reviewer_spawner=lambda *args, **kwargs: Reviewer("%2", output),
    )
    sup = svc.register_presence(
        harness="agy",
        project_realpath=str(repo),
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%1",
        pid=200,
    )
    started = svc.handle_request(
        Request(
            method="review_pass",
            params={
                "target_harness": "codex",
                "prompt": "Check lib.py",
                "cwd": str(repo),
            },
            caller_presence_id=sup["presence_id"],
        )
    )
    assert started.ok is True and started.result is not None
    assert started.result["status"] == "running"
    dispatch_id = started.result["dispatch_id"]
    edge_id = started.result["edge_id"]

    # Poll durable review_result until background worker finishes and tears down /tmp
    deadline = time.monotonic() + 3.0
    final_res: dict[str, Any] = {}
    while time.monotonic() < deadline:
        final_res = svc.get_review_result(dispatch_id=dispatch_id)
        if final_res["status"] != "running":
            break
        time.sleep(0.03)
    assert final_res["status"] == "completed"
    assert final_res["ok"] is True
    assert final_res["provenance"]["status"] == "verified"
    assert not Path(final_res["staging_dir"]).exists()

    # inspect_edge works even after teardown using edge_id
    inspected = svc.handle_request(
        Request(method="inspect_edge", params={"edge_id": edge_id})
    )
    assert inspected.ok is True and inspected.result is not None
    assert inspected.result["review_result"]["dispatch_id"] == dispatch_id

    # Review-mandate worker cannot call record_return for an unrelated dispatch
    wrk1 = svc.register_presence(
        harness="codex",
        project_realpath=str(repo),
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%4",
        pid=203,
    )
    wrk2 = svc.register_presence(
        harness="claude",
        project_realpath=str(repo),
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%3",
        pid=202,
    )
    inst = svc.start_supervisor_instance(sup["presence_id"], granted_by="brian")
    edge_exec = svc.bind_edge(
        inst["instance_id"], wrk2["presence_id"], mandate="execute"
    )
    edge_rev = svc.bind_edge(inst["instance_id"], wrk1["presence_id"], mandate="review")
    _ = edge_rev
    other_disp = svc.create_dispatch(
        edge_exec["edge_id"],
        mandate="execute",
        subject="other",
        prompt_text="other",
    )
    denied = svc.handle_request(
        Request(
            method="record_return",
            params={
                "dispatch_id": other_disp["dispatch_id"],
                "summary": "hijack",
                "artifact_manifest_sha256": "abc",
            },
            caller_presence_id=wrk1["presence_id"],
        )
    )
    assert denied.ok is False and denied.error is not None
    assert denied.error.code == ErrorCode.MANDATE_VIOLATION.value


def test_ac13_disk_manifest_lineage_halt_open_questions_and_ac11_reconcile(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    target_file = repo / "deliverable.py"
    target_file.write_text("x = 1\n", encoding="utf-8")

    store = InMemoryStore()
    svc = SupervisionService(
        store, tmux=FakeTmux(100, {"%1": ("@1", 200), "%2": ("@1", 201)})
    )
    sup_a = svc.register_presence(
        harness="agy",
        project_realpath=str(repo),
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%1",
        pid=200,
        vendor_session_id="sup-a-v1",
    )
    wrk_a = svc.register_presence(
        harness="codex",
        project_realpath=str(repo),
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%2",
        pid=201,
        vendor_session_id="wrk-a-1",
    )
    inst_a = svc.start_supervisor_instance(sup_a["presence_id"], granted_by="brian")
    edge_a = svc.bind_edge(
        inst_a["instance_id"], wrk_a["presence_id"], mandate="execute"
    )

    # 1. On-disk manifest check catches mutation after Stop!
    disp1 = svc.create_dispatch(
        edge_a["edge_id"], mandate="execute", subject="s1", prompt_text="p1"
    )
    sha1 = compute_artifact_manifest_sha256(["deliverable.py"], repo)
    assert sha1 is not None
    ret1 = svc.record_return(
        disp1["dispatch_id"],
        summary="v1",
        artifact_manifest_sha256=sha1,
        artifact_refs=["deliverable.py"],
    )
    target_file.write_text("x = 999  # mutated after Stop\n", encoding="utf-8")
    with pytest.raises(ProtocolError) as exc_mut:
        svc.review_return(
            ret1["return_id"],
            artifact_manifest_sha256=sha1,
            disposition="accepted",
        )
    assert exc_mut.value.code is ErrorCode.REFUSED

    # Restore file, test vague filler refused without advancing count, then 3 rejections
    target_file.write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(ProtocolError) as exc_vague:
        svc.review_return(
            ret1["return_id"],
            artifact_manifest_sha256=sha1,
            disposition="changes_requested",
            demonstrated_gap="bad",
        )
    assert exc_vague.value.code is ErrorCode.MANDATE_VIOLATION

    r1 = svc.review_return(
        ret1["return_id"],
        artifact_manifest_sha256=sha1,
        disposition="changes_requested",
        demonstrated_gap="deliverable.py line 1 violates requirement AC-01",
    )
    assert r1["review_disposition"] == "changes_requested"

    disp2 = svc.create_dispatch(
        edge_a["edge_id"],
        mandate="execute",
        subject="s2",
        prompt_text="p2",
        predecessor_dispatch_id=disp1["dispatch_id"],
    )
    ret2 = svc.record_return(
        disp2["dispatch_id"], summary="v2", artifact_manifest_sha256="sha-v2"
    )
    r2 = svc.review_return(
        ret2["return_id"],
        artifact_manifest_sha256="sha-v2",
        disposition="changes_requested",
        demonstrated_gap="deliverable.py still fails pytest check",
    )
    assert r2["review_disposition"] == "changes_requested"

    disp3 = svc.create_dispatch(
        edge_a["edge_id"],
        mandate="execute",
        subject="s3",
        prompt_text="p3",
        predecessor_dispatch_id=disp2["dispatch_id"],
    )
    ret3 = svc.record_return(
        disp3["dispatch_id"], summary="v3", artifact_manifest_sha256="sha-v3"
    )
    r3 = svc.review_return(
        ret3["return_id"],
        artifact_manifest_sha256="sha-v3",
        disposition="changes_requested",
        demonstrated_gap="third mismatch on deliverable.py check",
    )
    assert r3["review_disposition"] == "halted"
    assert r3["escalated"] is True
    assert "AC-13 review cap halted" in r3["escalation_notice"]
    oq_file = repo / ".notes" / "project_open-questions.md"
    assert oq_file.is_file()
    assert "AC-13 Supervision Review Cap Halted" in oq_file.read_text(encoding="utf-8")


def test_ac11_replacement_session_start_and_pane_reconcile(tmp_path: Path) -> None:
    store = InMemoryStore()
    svc = SupervisionService(
        store,
        tmux=FakeTmux(
            100,
            {
                "%1": ("@1", 200),
                "%2": ("@1", 201),
                "%11": ("@2", 300),
                "%12": ("@2", 301),
            },
        ),
        agy_parent_of=lambda _conversation: "",
    )
    sup_a = svc.register_presence(
        harness="agy",
        project_realpath=str(tmp_path),
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%1",
        pid=200,
        vendor_session_id="sup-a-v1",
    )
    wrk_a = svc.register_presence(
        harness="codex",
        project_realpath=str(tmp_path),
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%2",
        pid=201,
        vendor_session_id="wrk-a-1",
    )
    inst_a = svc.start_supervisor_instance(sup_a["presence_id"], granted_by="brian")
    edge_a = svc.bind_edge(
        inst_a["instance_id"], wrk_a["presence_id"], mandate="execute"
    )
    sup_b = svc.register_presence(
        harness="claude",
        project_realpath=str(tmp_path),
        tmux_server_pid=100,
        tmux_window="@2",
        tmux_pane="%11",
        pid=300,
        vendor_session_id="sup-b-v1",
    )
    wrk_b = svc.register_presence(
        harness="codex",
        project_realpath=str(tmp_path),
        tmux_server_pid=100,
        tmux_window="@2",
        tmux_pane="%12",
        pid=301,
        vendor_session_id="wrk-b-1",
    )
    inst_b = svc.start_supervisor_instance(sup_b["presence_id"], granted_by="brian")
    edge_b = svc.bind_edge(
        inst_b["instance_id"], wrk_b["presence_id"], mandate="execute"
    )

    svc.register_presence(
        harness="agy",
        project_realpath=str(tmp_path),
        tmux_server_pid=100,
        tmux_window="@1",
        tmux_pane="%1",
        pid=250,
        vendor_session_id="sup-a-v2",
    )
    edge_a_after = store.get_edge(edge_a["edge_id"])
    edge_b_after = store.get_edge(edge_b["edge_id"])
    assert edge_a_after is not None and edge_a_after["retired_at"] is not None
    assert edge_b_after is not None and edge_b_after["retired_at"] is None

    def fake_tmux(cmd: tuple[str, ...]) -> str:
        pane = cmd[cmd.index("-t") + 1]
        if pane == "%12":
            raise TmuxError("can't find pane: %12")
        return "100\t$1\t@2\t%11\t300\n"

    rec = svc.reconcile_live_panes(tmux=TmuxController(runner=fake_tmux))
    assert rec["retired_edges"] == [edge_b["edge_id"]]
    edge_b_gone = store.get_edge(edge_b["edge_id"])
    assert edge_b_gone is not None and edge_b_gone["retire_reason"] == "pane_gone"


def test_codex_hook_session_start_registers_presence_fail_open(tmp_path: Path) -> None:
    # Verify SessionStart with CODEX_THREAD_ID succeeds cleanly when daemon is down
    proc = subprocess.run(
        [sys.executable, str(CODEX_HOOK)],
        input=json.dumps({"hook_event_name": "SessionStart", "cwd": str(tmp_path)}),
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "DENUBIS_SUPERVISION_SOCKET": str(tmp_path / "missing.sock"),
            "CODEX_THREAD_ID": "thr-standalone-1",
            "TMUX_PANE": "%77",
        },
        check=False,
    )
    assert proc.returncode == 0
    assert proc.stdout == ""


def test_codex_bash_lc_outside_path_named_and_non_uuid_audit_normalized(
    tmp_path: Path,
) -> None:
    """Name a wrapped command's outside path to the supervisor; normalise audit IDs."""
    import uuid

    from denubis_supervision.adapters.codex_approvals import check_affirmable
    from denubis_supervision.approvals import normalize_audit_request_ids

    outside_req = {
        "method": "item/commandExecution/requestApproval",
        "params": {
            "cwd": str(tmp_path),
            "availableDecisions": ["accept", "decline"],
            "command": '/usr/bin/bash -lc "touch /elsewhere/outside-escape.txt"',
        },
    }
    assert check_affirmable(outside_req, str(tmp_path)) is None
    named = command_outside_paths(outside_req, str(tmp_path)) or ""
    assert "/elsewhere/outside-escape.txt" in named

    quoted_request = {
        "method": "item/commandExecution/requestApproval",
        "params": {
            "cwd": str(tmp_path),
            "availableDecisions": ["accept", "decline"],
            "command": "printf '%s' 'left;right'",
        },
    }
    assert check_affirmable(quoted_request, str(tmp_path)) is None

    inside_file = tmp_path / "ok.txt"
    inside_req = {
        "method": "item/commandExecution/requestApproval",
        "params": {
            "cwd": str(tmp_path),
            "availableDecisions": ["accept", "decline"],
            "command": (
                f"/usr/bin/bash -lc \"python3 -c \\\"open('{inside_file}','w')"
                ".write('ok')\\\"\""
            ),
        },
    }
    assert check_affirmable(inside_req, str(tmp_path)) is None

    req_uuid, vendor_id = normalize_audit_request_ids("edge-123", "0", None)
    assert str(uuid.UUID(req_uuid)) == req_uuid
    assert vendor_id == "0"


def test_hold_permission_request_over_unix_socket_and_claude_pending_approvals(
    tmp_path: Path,
) -> None:
    """hold_permission_request preserves vendor_session_id over Unix socket RPC."""
    import threading
    from datetime import UTC, datetime, timedelta

    from denubis_supervision.adapters.claude import (
        ClaudeAdapter,
        HeldPermissionCoordinator,
    )
    from denubis_supervision.client import SupervisionClient
    from denubis_supervision.daemon import SupervisionDaemon

    coord = HeldPermissionCoordinator()
    svc = SupervisionService(
        InMemoryStore(),
        tmux=FakeTmux(100, {"%1": ("@1", 200), "%2": ("@1", 201)}),
        adapters={"claude": ClaudeAdapter(permission_coordinator=coord)},
        permission_coordinator=coord,
    )
    sock_path = tmp_path / "hub.sock"
    daemon = SupervisionDaemon(sock_path, svc, permission_coordinator=coord)
    srv_thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    srv_thread.start()
    assert daemon.wait_until_ready(timeout=3.0)
    try:
        sup = svc.register_presence(
            harness="agy",
            project_realpath=str(tmp_path),
            tmux_server_pid=100,
            tmux_window="@1",
            tmux_pane="%1",
            pid=200,
        )
        wrk = svc.register_presence(
            harness="claude",
            project_realpath=str(tmp_path),
            tmux_server_pid=100,
            tmux_window="@1",
            tmux_pane="%2",
            pid=201,
            endpoint_kind="claude_inbox",
            endpoint_addr="/tmp/fake-claude.sock",
            vendor_session_id="claude-unix-1",
        )
        inst = svc.start_supervisor_instance(sup["presence_id"], granted_by="brian")
        edge = svc.bind_edge(inst["instance_id"], wrk["presence_id"], mandate="execute")
        mandate = svc.grant_approval_mandate(
            edge["edge_id"],
            task_statement="test",
            cwd_root=str(tmp_path),
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
            granted_by="brian",
        )

        client = SupervisionClient(sock_path)
        hold_out: dict[str, Any] = {}

        def _hold() -> None:
            res = client.call(
                "hold_permission_request",
                {
                    "producer_key": "unix-hold-1",
                    "vendor_session_id": "claude-unix-1",
                    "tmux_pane": "%2",
                    "tool_name": "Write",
                    "tool_input": {"file_path": "/elsewhere/outside-nope.txt"},
                    "hold_timeout": 5.0,
                },
                io_timeout=6.0,
            )
            hold_out["res"] = res

        t = threading.Thread(target=_hold, daemon=True)
        t.start()
        pending: list[dict[str, Any]] = []
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            insp = client.call("inspect_edge", {"edge_id": edge["edge_id"]})
            if insp.ok and insp.result and insp.result.get("pending_approvals"):
                pending = insp.result["pending_approvals"]
                break
            time.sleep(0.05)
        assert len(pending) == 1
        req_id = pending[0]["request_id"]
        [row] = svc.list_workers(sup["presence_id"])["workers"]
        assert row["requests"][0]["summary"] == {
            "tool_name": "Write",
            "tool_args": {"file_path": "/elsewhere/outside-nope.txt"},
            "target_path": "/elsewhere/outside-nope.txt",
        }
        # Accept outside cwd_root refused; decline succeeds!
        bad = client.call(
            "record_approval",
            {
                "mandate_id": mandate["mandate_id"],
                "edge_id": edge["edge_id"],
                "request_id": req_id,
                "tool_name": "Write",
                "request_summary": "outside",
                "decision": "accept",
                "one_line_reason": "should refuse",
            },
            caller_presence_id=sup["presence_id"],
        )
        assert not bad.ok
        good = client.call(
            "record_approval",
            {
                "mandate_id": mandate["mandate_id"],
                "edge_id": edge["edge_id"],
                "request_id": req_id,
                "tool_name": "Write",
                "request_summary": "outside",
                "decision": "decline",
                "one_line_reason": "out of scope",
            },
            caller_presence_id=sup["presence_id"],
        )
        assert good.ok
        t.join(timeout=3.0)
        assert hold_out["res"].ok and hold_out["res"].result["decision"] == "deny"
    finally:
        daemon.shutdown()
        srv_thread.join(timeout=3.0)
