#!/usr/bin/env bash
# Antigravity CLI (agy) wrapper — launches interactive/print sessions from the
# Git repository root of the current working directory so agy maps the session
# to the repo's project rather than a subdirectory.
#
# Source of truth: managed in denubis-plan-and-execute plugin.
#
# Behavior:
#   - Resolves the real agy binary via AGY_REAL_BINARY (default: ~/.local/bin/agy).
#   - For session invocations inside a Git working tree, switches to
#     `git rev-parse --show-toplevel` before exec'ing agy.
#   - Preserves relative path arguments for path-taking flags (--add-dir,
#     --log-file, and file-backed --settings / --json-schema) by resolving them
#     against the caller's original PWD before changing directory.
#   - Skips directory switching for non-session subcommands (help, plugin, mcp,
#     conversations, models, changelog, update, install, agent/agents,
#     remote-control, mic-serve, acp) and when AGY_NO_GIT_ROOT is non-empty.
#
# Usage:
#   Fish: alias agyw '~/.gemini/bin/agy-wrapper'

set -euo pipefail

# Find real agy binary — standard install location, overridable via env
REAL_AGY="${AGY_REAL_BINARY:-$HOME/.local/bin/agy}"

if [[ ! -x "$REAL_AGY" ]]; then
    echo "error: agy binary not found at $REAL_AGY" >&2
    echo "Set AGY_REAL_BINARY to the correct path." >&2
    exit 1
fi

# Skip git-root switching if explicitly disabled
if [[ -n "${AGY_NO_GIT_ROOT:-}" ]]; then
    exec "$REAL_AGY" "$@"
fi

# Skip git-root switching for help flags or management subcommands
if [[ $# -gt 0 ]]; then
    case "$1" in
        -h|--help|help|acp|agent|agents|changelog|conversations|install|mcp|mic-serve|models|plugin|plugins|remote-control|update)
            exec "$REAL_AGY" "$@"
            ;;
    esac
fi

ORIG_PWD="$PWD"
GIT_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || true)"

# Not inside a Git working tree, or already at the Git root
if [[ -z "$GIT_ROOT" || ! -d "$GIT_ROOT" || "$GIT_ROOT" == "$ORIG_PWD" ]]; then
    exec "$REAL_AGY" "$@"
fi

# Resolve a relative path against ORIG_PWD (preserving absolute and ~ paths).
resolve_path() {
    local val="$1"
    if [[ -z "$val" || "$val" == /* || "$val" == '~' || "$val" == \~/* ]]; then
        printf '%s' "$val"
        return 0
    fi
    if command -v realpath >/dev/null 2>&1; then
        realpath -m -- "$ORIG_PWD/$val"
    else
        printf '%s/%s' "$ORIG_PWD" "$val"
    fi
}

# For flags that accept either inline JSON or a file path (--settings,
# --json-schema), only resolve when the relative path actually exists in
# ORIG_PWD.
resolve_existing_file_or_keep() {
    local val="$1"
    if [[ -z "$val" || "$val" == /* || "$val" == '~' || "$val" == \~/* ]]; then
        printf '%s' "$val"
        return 0
    fi
    if [[ -e "$ORIG_PWD/$val" ]]; then
        resolve_path "$val"
    else
        printf '%s' "$val"
    fi
}

ARGS=()
expect_kind=""

for arg in "$@"; do
    if [[ -n "$expect_kind" ]]; then
        case "$expect_kind" in
            path)
                ARGS+=("$(resolve_path "$arg")")
                ;;
            file_or_inline)
                ARGS+=("$(resolve_existing_file_or_keep "$arg")")
                ;;
        esac
        expect_kind=""
        continue
    fi

    case "$arg" in
        --add-dir|--log-file)
            ARGS+=("$arg")
            expect_kind="path"
            ;;
        --add-dir=*)
            ARGS+=("--add-dir=$(resolve_path "${arg#--add-dir=}")")
            ;;
        --log-file=*)
            ARGS+=("--log-file=$(resolve_path "${arg#--log-file=}")")
            ;;
        --settings|--json-schema)
            ARGS+=("$arg")
            expect_kind="file_or_inline"
            ;;
        --settings=*)
            ARGS+=("--settings=$(resolve_existing_file_or_keep "${arg#--settings=}")")
            ;;
        --json-schema=*)
            ARGS+=("--json-schema=$(resolve_existing_file_or_keep "${arg#--json-schema=}")")
            ;;
        *)
            ARGS+=("$arg")
            ;;
    esac
done

cd "$GIT_ROOT"
exec "$REAL_AGY" "${ARGS[@]}"
