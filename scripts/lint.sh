#!/usr/bin/env bash
# Run every lint, format, type and complexity check over the tree and report.
#
# Usage: scripts/lint.sh [--staged] [FILE...]
#
# scripts/lint_report.py runs ruff check, ruff format --check, ty, complexipy
# and vulture over the whole tree, writes each tool's full output to
# lint-report.txt inside the Git directory, and prints one line per tool with
# its finding count and the report path.
#
# Findings in the files being committed are printed and exit 1. The commit hook
# passes --staged, which takes those files from the index; FILE arguments
# (relative to the repository root) name them by hand.
#
# Every other finding is warn-only (Brian, 2026-10-21: "I suspect we'll need to
# be warn only before we have a massive refactor"): it is counted and the
# script exits 0. Set LINT_STRICT=1 to exit non-zero when any tool fails.
#
# Every tool runs through the uv-locked dev group so the versions here can
# never disagree with uv.lock. Nothing here autofixes: `ruff format` only
# checks, so the py314 formatter never rewrites a py311 script by surprise
# (the per-file-target-version table in pyproject.toml is the real guard).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
exec uv run --frozen scripts/lint_report.py "$@"
