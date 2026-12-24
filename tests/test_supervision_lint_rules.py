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
    "CodexLaunch.spawn",
    "CodexApprovals.approve",
    "CodexSocketWatcher._send_watched_approval",
    "CodexApprovals._validate_pending_approval",
    "CodexApprovals._send_approval_and_capture",
    "call_fail_open",
    "ProcessOwner.start",
    "execute_review_process",
    "spawn_bound_reviewer",
    "run_review_pass",
    "SupervisionStore.update_presence",
    "SupervisionStore.list_events_for_presence",
    "InMemoryStore.update_presence",
    "InMemoryStore.list_events_for_presence",
    "PostgresStore.update_presence",
    "PostgresStore.list_events_for_presence",
    "SupervisionService.__init__",
    "Sessions.register_presence",
    "Binding._grant",
    "Approvals.record_approval_decision",
    "Dispatches.create_dispatch",
    "Dispatches.record_return",
    "Dispatches.review_return",
    "Events.record_event",
    "Events.record_resolved_event",
    "PermissionHolds.hold_permission_request",
    "AgyDialogs.report_agy_pre_tool_use",
    "TmuxController.split_window",
    "format_wake_pointer",
}

# PLR2004 retained in legacy_classifier.py.
CLASSIFIER_NUMBERS = {("_command_line", "2"), ("_process_group", "2")}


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
    assert arguments == Counter(KEYWORD_INTERFACES)
    assert numbers == Counter(CLASSIFIER_NUMBERS)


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
