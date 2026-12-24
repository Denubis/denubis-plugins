"""Enforce the two extra supervision rules independently of repository-wide ignores."""

import ast
import json
import subprocess
from collections import Counter
from pathlib import Path

import denubis_supervision

PACKAGE = Path(denubis_supervision.__file__).parent

# PLR0913 retained for keyword callers in tests and permission-queue.
KEYWORD_INTERFACES = {
    "AgyApprovalCoordinator.open_call",
    "_build_agy_launch_argv",
    "AgyAdapter.__init__",
    "AgyAdapter.spawn",
    "AgyAdapter.approve",
    "HeldPermissionCoordinator.register_pending",
    "HeldPermissionCoordinator.resolve",
    "ClaudeAdapter.spawn",
    "ClaudeAdapter.approve",
    "CodexSocketWatcher.__init__",
    "CodexAdapter.__init__",
    "CodexAdapter.spawn",
    "CodexAdapter.approve",
    "call_fail_open",
    "ProcessOwner.start",
    "_default_execute_review",
    "spawn_bound_reviewer",
    "run_review_pass",
    "SupervisionStore.update_presence",
    "SupervisionStore.list_events_for_presence",
    "InMemoryStore.update_presence",
    "InMemoryStore.list_events_for_presence",
    "PostgresStore.update_presence",
    "PostgresStore.list_events_for_presence",
    "SupervisionService.__init__",
    "SupervisionService.register_presence",
    "SupervisionService._grant",
    "SupervisionService.record_approval_decision",
    "SupervisionService.create_dispatch",
    "SupervisionService.record_return",
    "SupervisionService.review_return",
    "SupervisionService.record_event",
    "SupervisionService._record_resolved_event",
    "SupervisionService.hold_permission_request",
    "SupervisionService.report_agy_pre_tool_use",
    "SupervisionService._run_async_review_worker",
    "TmuxController.split_window",
    "format_wake_pointer",
}

TO_GROUP = {
    "AgyAdapter._validate_open_call",
    "_pending_entry",
    "CodexSocketWatcher.respond_approval",
    "CodexSocketWatcher._send_watched_approval",
    "CodexAdapter._build_codex_argv",
    "CodexAdapter._dispatch_turn_start",
    "CodexAdapter._validate_pending_approval",
    "CodexAdapter._approve_via_watcher",
    "CodexAdapter._execute_approval",
    "CodexAdapter._approve_on_new_connection",
    "CodexAdapter._send_approval_and_capture",
    "_poll_and_register_thread",
    "_launch_in_pane",
    "build_default_adapters",
    "append_ac13_open_question",
    "_parse_grep_match",
    "_build_review_exec_argv",
    "_execute_owned_review",
    "_teardown_review_pass",
    "SupervisionService._register_observed_presence",
    "SupervisionService._execute_live_approval",
    "SupervisionService._register_spawned_worker",
    "SupervisionService._attach_spawn_presence",
    "SupervisionService._start_bound_review",
    "SupervisionService._start_async_review_pass",
    "TmuxController.respawn_pane",
}

# PLR2004 retained in legacy_classifier.py.
CLASSIFIER_NUMBERS = {("_command_line", "2"), ("_process_group", "2")}

TO_NAME = {
    ("capture_pane_guard_snapshot", "6"),
    ("CodexRpcWire.handshake", "16384"),
    ("CodexRpcWire._validate_upgrade", "2"),
    ("CodexRpcWire.send_frame", "126"),
    ("CodexRpcWire.send_frame", "65536"),
    ("CodexRpcWire._read_payload", "126"),
    ("CodexRpcWire._read_payload", "127"),
    ("CodexRpcWire.recv_json", "9"),
    ("CodexRpcWire.recv_json", "10"),
    ("CodexRpcWire.recv_json", "8"),
    ("_collect_tokens_from_subcommand", "3"),
    ("_extract_command_path_tokens", "3"),
    ("_context_percent_left", "12000"),
    ("CodexAdapter.human_answer_approval", "4"),
    ("CodexAdapter.quota", "100"),
    ("_ensure_private_parent_dir", "0o700"),
    ("WakeDelivery._deliver", "3"),
    ("is_concrete_demonstrated_gap", "2"),
    ("_parse_grep_match", "2"),
    ("BoundReviewer._read_result", "126"),
    ("registration_target", "3"),
}


def function_at(tree: ast.Module, row: int) -> str:
    return ".".join(
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.lineno <= row <= (node.end_lineno or node.lineno)
    )


def test_extra_lint_rules():
    result = subprocess.run(
        [
            "ruff",
            "check",
            "--isolated",
            "--select",
            "PLR0913,PLR2004",
            "--output-format",
            "json",
            str(PACKAGE),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode in (0, 1), result.stderr
    trees = {}
    arguments = Counter()
    numbers = Counter()
    for finding in json.loads(result.stdout):
        path = Path(finding["filename"])
        if path not in trees:
            trees[path] = ast.parse(path.read_text())
        function = function_at(trees[path], finding["location"]["row"])
        if finding["code"] == "PLR0913":
            arguments[function] += 1
        else:
            assert finding["code"] == "PLR2004"
            literal = finding["message"].split("`")[1]
            numbers[function, literal] += 1
    assert arguments == Counter(KEYWORD_INTERFACES | TO_GROUP)
    assert numbers == Counter(CLASSIFIER_NUMBERS | TO_NAME)


def _producer_target(target):
    match target:
        case ast.Name(id="producer_key") | ast.Attribute(attr="producer_key"):
            return True
        case ast.Subscript(slice=ast.Constant(value="producer_key")):
            return True
    return False


def _producer_values(tree):
    for node in ast.walk(tree):
        match node:
            case ast.keyword(arg="producer_key", value=value):
                yield value
            case ast.Dict(keys=keys, values=values):
                for key, value in zip(keys, values, strict=True):
                    if isinstance(key, ast.Constant) and key.value == "producer_key":
                        yield value
            case ast.Assign(targets=targets, value=value) if any(
                map(_producer_target, targets)
            ):
                yield value
            case ast.AnnAssign() | ast.NamedExpr() | ast.AugAssign():
                if _producer_target(node.target) and node.value is not None:
                    yield node.value


def _builds_key(value):
    match value:
        case ast.Constant(value=str()) | ast.JoinedStr() | ast.BinOp(op=ast.Add()):
            return True
        case ast.Lambda(body=body):
            return _builds_key(body)
        case ast.Call(keywords=keywords):
            return any(
                _builds_key(arg.value)
                for arg in keywords
                if arg.arg in {"default", "default_factory"}
            )
    return False


def test_producer_keys_are_built_in_event_keys():
    violations = [
        f"{path.relative_to(PACKAGE)}:{value.lineno}: {ast.unparse(value)}"
        for path in PACKAGE.rglob("*.py")
        if path != PACKAGE / "event_keys.py"
        for value in _producer_values(ast.parse(path.read_text()))
        if _builds_key(value)
    ]
    assert not violations, violations
