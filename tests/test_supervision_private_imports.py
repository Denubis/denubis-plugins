"""Count private accesses by expression so relocating lines preserves the baseline."""

import ast
from collections import Counter
from pathlib import Path

import denubis_supervision

PACKAGE = Path(denubis_supervision.__file__).parent
ALLOWED = {
    "adapters/agy.py": {
        "from denubis_supervision.adapters.claude import _validate_approval_mandate": 1
    },
    "adapters/codex.py": {
        "from denubis_supervision.tmux import _default_runner": 1,
        "self._tmux._run": 1,
        "watcher._ended": 1,
        "watcher._pending": 1,
        "watcher._reconnecting": 2,
        "watcher._state_lock": 6,
        "watcher._stop": 3,
        "watcher._unseen": 2,
    },
    "daemon.py": {
        "self.service._notify_change": 1,
        "self.service._on_adapter_event": 1,
        "self.service._wakes": 1,
        "self.service._wire_adapter_callbacks": 1,
    },
    "delivery.py": {
        "self.service._event_wake": 1,
        "self.service._has_push_wake_endpoint": 1,
        "self.service._live_presence": 1,
        "self.service._offer_state": 2,
        "self.service._request_waiting": 1,
        "self.service._wake_relevant": 1,
    },
    "store_postgres.py": {"schema._validate_identifier": 1},
    "service.py": {
        "from denubis_supervision.adapters.claude import "
        "_approval_mandate_error_reason": 1,
        "from denubis_supervision.adapters.codex import _FILE_CHANGE_METHOD": 1,
        "from denubis_supervision.adapters.codex import _check_affirmable": 1,
        "from denubis_supervision.adapters.codex import _parse_vendor_request_id": 1,
        "from denubis_supervision.review_pass import _default_execute_review": 1,
        "from denubis_supervision.review_pass import _evaluate_review_output": 1,
        "getattr(adapter, '_secret_store', None)": 1,
    },
}


def private(name: object) -> bool:
    return isinstance(name, str) and name.startswith("_") and not name.endswith("__")


def private_accesses(tree: ast.Module):
    for node in ast.walk(tree):
        match node:
            case ast.ImportFrom(module=module, level=level, names=names):
                source = "." * level + (module or "")
                for alias in names:
                    if private(alias.name):
                        yield f"from {source} import {alias.name}"
            case ast.Attribute(value=ast.Name(id="self" | "cls")):
                continue
            case ast.Attribute(attr=name) if private(name):
                yield ast.unparse(node)
            case ast.Call(
                func=ast.Name(id="getattr" | "setattr" | "hasattr"),
                args=[_, ast.Constant(value=name), *_],
            ) if private(name):
                yield ast.unparse(node)


def test_private_accesses():
    actual = {}
    for path in PACKAGE.rglob("*.py"):
        counts = Counter(private_accesses(ast.parse(path.read_text())))
        if counts:
            actual[path.relative_to(PACKAGE).as_posix()] = counts
    assert actual == ALLOWED
