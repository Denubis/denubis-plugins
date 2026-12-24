"""Review failure paths and the lifetime of their files."""

import threading

import pytest
from denubis_supervision.protocol import ProtocolError
from denubis_supervision.review_pass import BoundReviewer
from denubis_supervision.review_staging import ReviewPassError
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.tmux import TmuxError
from supervision_fake_tmux import FakeTmux


@pytest.fixture
def reviewer(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    panes = FakeTmux(123, {"%1": ("@1", 201), "%2": ("@1", 202)})
    output = tmp_path / "denubis-review-output-test"
    output.mkdir()

    class Missing(BoundReviewer):
        def wait(self, tmux, *, timeout=1):
            raise ReviewPassError("no return")

    service = SupervisionService(
        InMemoryStore(),
        tmux=panes,
        adapters={"claude": object(), "agy": object()},
        review_staging_root=tmp_path,
        bound_reviewer_spawner=lambda *a, **kw: Missing("%2", output),
    )
    caller = service.register_presence(
        harness="agy",
        project_realpath=str(source),
        tmux_server_pid=123,
        tmux_window="@1",
        tmux_pane="%1",
        pid=201,
    )
    return service, caller["presence_id"], panes


@pytest.mark.parametrize(
    ("target", "prompt", "registered", "message"),
    [
        ("agy", "check", True, "same-harness"),
        ("claude", " ", True, "non-empty"),
        ("claude", " ", False, "non-empty"),
    ],
)
def test_review_refusal(reviewer, target, prompt, registered, message):
    service, caller, _ = reviewer
    with pytest.raises(ProtocolError, match=message):
        service.review_runs.review_pass(
            {"target_harness": target, "prompt": prompt, "supervisor_harness": "agy"},
            caller_presence_id=caller if registered else None,
        )


@pytest.mark.parametrize("missing", [True, False])
def test_review_rechecks_pane(reviewer, missing, monkeypatch):
    service, caller, panes = reviewer
    query = panes.query_pane

    def changed(pane):
        if missing:
            raise TmuxError("lost pane")
        return query("%2")

    row = service.store.get_presence(caller)
    monkeypatch.setattr(service.callers, "caller_presence", lambda _: row)
    monkeypatch.setattr(panes, "query_pane", changed)
    with pytest.raises(
        ProtocolError, match="unavailable" if missing else "identity changed"
    ):
        service.review_runs.review_pass(
            {"target_harness": "claude", "prompt": "check"}, caller_presence_id=caller
        )


def test_bound_dispatch_failure(reviewer, tmp_path, monkeypatch):
    service, caller, panes = reviewer
    external = tmp_path / "external"
    external.write_text("check")

    def fail(*args, **kwargs):
        assert "Staged external files" in kwargs["prompt_text"]
        raise RuntimeError("dispatch failed")

    monkeypatch.setattr(service.dispatches, "create_dispatch", fail)
    with pytest.raises(RuntimeError, match="dispatch failed"):
        service.review_runs.review_pass(
            {
                "target_harness": "claude",
                "prompt": "check",
                "paths": [str(external)],
                "include_confirmed": True,
            },
            caller_presence_id=caller,
        )
    assert panes.pane_exited("%2")
    assert not list(tmp_path.glob("denubis-review-*"))
    assert not service.store.list_active_edges()
    assert [r["presence_id"] for r in service.store.list_active_presences()] == [caller]


@pytest.mark.parametrize("closed", ["before", "during", "never"])
def test_review_that_cannot_start_leaves_folders_only_for_an_open_pane(
    reviewer, closed, tmp_path, monkeypatch
):
    service, caller, panes = reviewer

    def kill(pane):
        if closed == "during":
            del panes.panes[pane]
        raise TmuxError(f"can't kill pane: {pane}")

    def fail(*args, **kwargs):
        raise RuntimeError("dispatch failed")

    if closed == "before":
        del panes.panes["%2"]
    monkeypatch.setattr(panes, "kill_pane", kill)
    monkeypatch.setattr(service.dispatches, "create_dispatch", fail)
    with pytest.raises(TmuxError if closed == "before" else RuntimeError):
        service.review_runs.review_pass(
            {"target_harness": "claude", "prompt": "check"}, caller_presence_id=caller
        )
    folders = list(tmp_path.glob("denubis-review-*"))
    assert len(folders) == (2 if closed == "never" else 0)


@pytest.mark.parametrize(
    ("registered", "closes_itself"), [(True, False), (True, True), (False, False)]
)
def test_review_failure_record(
    reviewer, registered, closes_itself, tmp_path, monkeypatch
):
    service, caller, panes = reviewer
    threads = []
    start = threading.Thread.start

    def track(thread):
        threads.append(thread)
        start(thread)

    def fail(*args, **kwargs):
        raise OSError("review unavailable")

    monkeypatch.setattr(threading.Thread, "start", track)
    monkeypatch.setattr("denubis_supervision.review_runs.execute_review_process", fail)

    def failed_kill(pane):
        if closes_itself:
            del panes.panes[pane]
        raise TmuxError("busy")

    monkeypatch.setattr(panes, "kill_pane", failed_kill)
    initial = service.review_runs.review_pass(
        {
            "target_harness": "claude",
            "prompt": "check",
            "supervisor_harness": "agy",
            "cwd": str(tmp_path / "source"),
        },
        caller_presence_id=caller if registered else None,
    )
    threads[0].join(5)
    assert not threads[0].is_alive()
    result = service.get_review_result(pass_id=initial["pass_id"])
    assert result["status"] == "failed"
    if registered:
        assert result["failure"] == "missing_return"
        errors = None if closes_itself else ["busy"]
        assert result.get("cleanup_errors") == errors
        output = tmp_path / "denubis-review-output-test"
        assert output.exists() is not closes_itself
    else:
        assert result["review_output"] == {"error": "review unavailable"}
        assert "failure" not in result
    with pytest.raises(ProtocolError, match="not found"):
        service.get_review_result(pass_id="other")


@pytest.mark.parametrize("busy", [True, False])
def test_unstarted_owned_reviewer(reviewer, tmp_path, monkeypatch, busy):
    service, _, _ = reviewer
    output = tmp_path / "denubis-review-output-test"
    staging = tmp_path / "staging"
    staging.mkdir()
    stopped = []

    def stop(owner, directory):
        stopped.append((owner, directory))
        if busy:
            raise OSError("busy")

    monkeypatch.setattr("denubis_supervision.review_runs.stop_bound_reviewer", stop)
    service.review_runs._cleanup_unstarted_review(
        BoundReviewer("%2", output, owner_record=output / "owner"), staging
    )
    assert stopped == [(service.process_owner, output)]
    assert output.exists() == busy
    assert staging.exists() == busy
