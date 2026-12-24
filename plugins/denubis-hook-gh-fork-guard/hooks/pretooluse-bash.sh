#!/usr/bin/env bash
# dispatcher-priority: 10
# PreToolUse:Bash hook for gh-fork-guard: blocks gh commands that name another repository.
set -euo pipefail
PLUGIN_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec uv run --project "$PLUGIN_ROOT" --script --python '>=3.14' --no-project "$PLUGIN_ROOT/hooks/gh-fork-guard.py"
