#!/usr/bin/env bats
# Hermetic tests for the isolated native Codex Ponytail launcher.
# Bats runs each @test in a subshell, which ShellCheck does not model when
# tracking exported test-fixture variables.
# shellcheck disable=SC2030,SC2031

REPO_ROOT="$(cd "$(dirname "$BATS_TEST_FILENAME")/.." && pwd)"
SCRIPT="$REPO_ROOT/plugins/denubis-external-agents/scripts/codex-ponytail"
PROFILE_EDITOR="$REPO_ROOT/plugins/denubis-external-agents/scripts/update_codex_profile.py"
COMPLETION="$REPO_ROOT/plugins/denubis-external-agents/completions/codex-ponytail.fish"
COMPLETION_INSTALLER="$REPO_ROOT/plugins/denubis-external-agents/scripts/install-ponytail-fish-completions"
FAKE_CODEX_FIXTURE="$REPO_ROOT/tests/fixtures/fake_codex"
FAKE_VOLTA="$REPO_ROOT/tests/fixtures/fake_volta"
# Read under the real HOME, before setup() replaces it. Each tool otherwise looks
# beneath the disposable HOME for what it installed beneath the real one.
CONFIGURED_UV_CACHE_DIR="$(uv cache dir)"
CONFIGURED_UV_PYTHON_DIR="$(uv python dir)"
CONFIGURED_VOLTA_HOME="${VOLTA_HOME:-$HOME/.volta}"
CONFIGURED_NODE="$(command -v node)"

# A version manager's `node` can be a shim that finds itself on PATH and starts
# itself without end. Every `node` in this suite passes through this one, which
# refuses to be started from inside itself, so no such chain gets past one link.
# It alone uses the host's VOLTA_HOME, which means nothing to a host without Volta.
make_guarded_node() {
    local directory="$1"
    mkdir -p "$directory"
    cat > "$directory/node" <<'GUARD'
#!/usr/bin/env bash
if [[ -n "${SUITE_NODE_RUNNING:-}" ]]; then
    printf 'node started itself: %s\n' "$SUITE_NODE_TARGET" >&2
    exit 70
fi
export SUITE_NODE_RUNNING=1 VOLTA_HOME="$SUITE_NODE_VOLTA_HOME"
exec "$SUITE_NODE_TARGET" "$@"
GUARD
    chmod +x "$directory/node"
    export SUITE_NODE_TARGET="$CONFIGURED_NODE"
    export SUITE_NODE_VOLTA_HOME="$CONFIGURED_VOLTA_HOME"
    export PATH="$directory:$PATH"
}

make_repo() {
    local repo="$1"
    git init -q -b main "$repo"
    git -C "$repo" config user.email t@e.st
    git -C "$repo" config user.name test
    printf '.worktrees/\n' > "$repo/.gitignore"
    printf 'hello\n' > "$repo/file.txt"
    git -C "$repo" add -A
    git -C "$repo" commit -qm init
}

setup() {
    TEST_DIR="$(mktemp -d)"
    export TEST_DIR
    export HOME="$TEST_DIR/user-home"
    export TMPDIR="$TEST_DIR/tmp"
    mkdir -p "$TMPDIR"
    unset VOLTA_HOME
    make_guarded_node "$TEST_DIR/guarded-bin"
    export CODEX_PONYTAIL_TESTING=1
    export CODEX_PONYTAIL_HOME="$TEST_DIR/ponytail-home"
    FAKE_CODEX="$TEST_DIR/fake-codex"
    cp "$FAKE_CODEX_FIXTURE" "$FAKE_CODEX"
    chmod +x "$FAKE_CODEX"
    export FAKE_CODEX
    export CODEX_PONYTAIL_BINARY="$FAKE_CODEX"
    FAKE_PONYTAIL="$TEST_DIR/upstream-ponytail"
    git init -q -b main "$FAKE_PONYTAIL"
    git -C "$FAKE_PONYTAIL" config user.email t@e.st
    git -C "$FAKE_PONYTAIL" config user.name test
    mkdir -p "$FAKE_PONYTAIL/.claude-plugin" "$FAKE_PONYTAIL/skills/ponytail"
    printf '{"name":"ponytail","version":"4.9.0"}\n' \
        > "$FAKE_PONYTAIL/.claude-plugin/plugin.json"
    printf 'stub\n' > "$FAKE_PONYTAIL/skills/ponytail/SKILL.md"
    git -C "$FAKE_PONYTAIL" add -A
    git -C "$FAKE_PONYTAIL" commit -qm initial
    export CODEX_PONYTAIL_URL="$FAKE_PONYTAIL"
    CODEX_PONYTAIL_SHA="$(git -C "$FAKE_PONYTAIL" rev-parse HEAD)"
    export CODEX_PONYTAIL_SHA
    export FAKE_CODEX_CALLS="$TEST_DIR/codex-calls"
    export FAKE_CODEX_SESSION_ARGS="$TEST_DIR/session-args"
    export FAKE_CODEX_SESSION_HOME="$TEST_DIR/session-home"
    export FAKE_CODEX_SESSION_XDG="$TEST_DIR/session-xdg"
    export FAKE_CODEX_SESSION_OPENAI_KEY="$TEST_DIR/session-openai-key"
    export FAKE_CODEX_SESSION_CODEX_KEY="$TEST_DIR/session-codex-key"
    export GIT_CONFIG_GLOBAL=/dev/null
    export GIT_CONFIG_SYSTEM=/dev/null

    # The profile editor is a PEP 723 script, so retain uv's configured cache
    # rather than inventing a package cache beneath each disposable HOME. Tests
    # for uv's no-override behaviour explicitly unset this value.
    export UV_CACHE_DIR="$CONFIGURED_UV_CACHE_DIR"
    export UV_PYTHON_INSTALL_DIR="$CONFIGURED_UV_PYTHON_DIR"
    unset PIP_CACHE_DIR HF_HOME TORCH_HOME CARGO_HOME \
        XDG_CACHE_HOME NPM_CONFIG_CACHE npm_config_cache

    mkdir -p "$HOME/.agents/skills"
    WORK="$TEST_DIR/work"
    export WORK
    make_repo "$WORK"
    cd "$WORK" || return
}

teardown() {
    cd / || true
    rm -rf "$TEST_DIR"
}

@test "--help identifies the isolated native launcher" {
    run bash "$SCRIPT" --help

    [ "$status" -eq 0 ]
    [[ "$output" == *"codex-ponytail <name> [<codex-args>...]"* ]]
    [[ "$output" == *"CODEX_HOME"* ]]
    [[ "$output" == *"One-time setup"* ]]
}

@test "Fish completes every local branch, including the caller checkout" {
    mkdir -p "$TEST_DIR/bin" "$WORK/.worktrees/ordinary"
    ln -s "$SCRIPT" "$TEST_DIR/bin/codex-ponytail"
    git -C "$WORK" branch parked
    git -C "$WORK" worktree add -q -b research/topic "$WORK/.worktrees/feature"

    run env PATH="$TEST_DIR/bin:$PATH" fish --no-config -c \
        "source '$COMPLETION'; complete -C 'codex-ponytail --dry-run '"

    [ "$status" -eq 0 ]
    [ "$output" = $'main\tLocal branch\nparked\tLocal branch\nresearch/topic\tLocal branch' ]
}

@test "Fish completion installer writes relocatable regular files" {
    local config_home="$TEST_DIR/config"
    mkdir -p "$config_home/fish/completions"
    ln -s "$COMPLETION" \
        "$config_home/fish/completions/codex-ponytail.fish"
    ln -s "$REPO_ROOT/plugins/denubis-external-agents/completions/claude-ponytail.fish" \
        "$config_home/fish/completions/claude-ponytail.fish"

    run env XDG_CONFIG_HOME="$config_home" "$COMPLETION_INSTALLER"

    [ "$status" -eq 0 ]
    [ -f "$config_home/fish/completions/codex-ponytail.fish" ]
    [ ! -L "$config_home/fish/completions/codex-ponytail.fish" ]
    [ -f "$config_home/fish/completions/claude-ponytail.fish" ]
    [ ! -L "$config_home/fish/completions/claude-ponytail.fish" ]
    cmp "$COMPLETION" \
        "$config_home/fish/completions/codex-ponytail.fish"
    cmp "$REPO_ROOT/plugins/denubis-external-agents/completions/claude-ponytail.fish" \
        "$config_home/fish/completions/claude-ponytail.fish"
}

@test "packaged launcher resolves its self-contained profile editor" {
    local packaged_scripts="$TEST_DIR/packaged-plugin/scripts"
    mkdir -p "$packaged_scripts"
    cp "$SCRIPT" "$packaged_scripts/codex-ponytail"
    cp "$PROFILE_EDITOR" "$packaged_scripts/update_codex_profile.py"
    chmod +x "$packaged_scripts/codex-ponytail" \
        "$packaged_scripts/update_codex_profile.py"

    run bash "$packaged_scripts/codex-ponytail" feature

    [ "$status" -eq 0 ]
    [ -f "$CODEX_PONYTAIL_HOME/ponytail.config.toml" ]
    [ -f "$FAKE_CODEX_SESSION_ARGS" ]
}

# `node` and `codex` as Volta provides them, in a Volta home outside HOME, with
# records as Volta 2.0.2 writes them.
make_volta_shims() {
    local volta_home="$1" image="$1/tools/image" tool
    mkdir -p "$volta_home/bin" "$volta_home/tools/user/bins" \
        "$image/node/26.13.1/bin" "$image/packages/@openai/codex/bin"
    ln -s "$TEST_DIR/guarded-bin/node" "$image/node/26.13.1/bin/node"
    ln -s "$FAKE_CODEX" "$image/packages/@openai/codex/bin/codex"
    for tool in volta volta-shim; do
        cp "$FAKE_VOLTA" "$volta_home/bin/$tool"
        chmod +x "$volta_home/bin/$tool"
    done
    for tool in node codex; do
        ln -s "$volta_home/bin/volta-shim" "$volta_home/bin/$tool"
    done
    printf '%s\n' '{' '  "node": {' '    "runtime": "26.13.1",' '    "npm": "12.2.3"' '  },' \
        '  "pnpm": null,' '  "yarn": null' '}' > "$volta_home/tools/user/platform.json"
    printf '%s\n' '{' '  "name": "codex",' '  "package": "@openai/codex",' \
        '  "platform": {' '    "node": "26.13.1"' '  }' '}' \
        > "$volta_home/tools/user/bins/codex.json"
    export FAKE_VOLTA_RESTARTS="$TEST_DIR/volta-restarts"
    export PATH="$volta_home/bin:$PATH"
    unset CODEX_PONYTAIL_BINARY
}

assert_launched_without_restart() {
    [ ! -e "$FAKE_VOLTA_RESTARTS" ]
    [ "$status" -eq 0 ]
    [ -f "$FAKE_CODEX_SESSION_ARGS" ]
}

assert_shim_refused() {
    [ ! -e "$FAKE_VOLTA_RESTARTS" ]
    [ "$status" -ne 0 ]
    [[ "$output" == *"no Volta home can run $1"* ]]
    [ ! -e "$CODEX_PONYTAIL_HOME" ]
    [ ! -e "$WORK/.worktrees/feature" ]
}

@test "Volta shims from outside HOME run their tools instead of restarting themselves" {
    make_volta_shims "$TEST_DIR/volta"

    run bash "$SCRIPT" feature

    assert_launched_without_restart
}

@test "a VOLTA_HOME that does not own the shims is replaced by the one that does" {
    make_volta_shims "$TEST_DIR/volta"
    export VOLTA_HOME="$TEST_DIR/another-volta"

    run bash "$SCRIPT" feature

    assert_launched_without_restart
}

@test "a project's Volta pin serves a home that has no default Node" {
    make_volta_shims "$TEST_DIR/other-volta"
    make_volta_shims "$TEST_DIR/volta"
    rm "$TEST_DIR/volta/tools/user/platform.json"
    printf '{"name": "work", "volta": {"node": "26.13.1"}}\n' > "$WORK/package.json"

    run bash "$SCRIPT" feature

    assert_launched_without_restart
}

@test "a Volta home without Node is refused when PATH leads only to another shim" {
    make_volta_shims "$TEST_DIR/other-volta"
    make_volta_shims "$TEST_DIR/volta"
    printf '%s\n' '{' '  "node": null,' '  "pnpm": null,' '  "yarn": null' '}' \
        > "$TEST_DIR/volta/tools/user/platform.json"

    run bash "$SCRIPT" feature

    assert_shim_refused "$TEST_DIR/volta/bin/node"
}

@test "a Volta home without Codex is refused when PATH leads only to another shim" {
    make_volta_shims "$TEST_DIR/other-volta"
    make_volta_shims "$TEST_DIR/volta"
    rm "$TEST_DIR/volta/tools/user/bins/codex.json"

    run bash "$SCRIPT" feature

    assert_shim_refused "$TEST_DIR/volta/bin/codex"
}

@test "a shim linked from an ordinary folder does not turn it into a Volta home" {
    make_volta_shims "$TEST_DIR/volta"
    mkdir -p "$TEST_DIR/local/bin"
    ln -s "$TEST_DIR/volta/bin/node" "$TEST_DIR/volta/bin/codex" "$TEST_DIR/local/bin"
    export PATH="$TEST_DIR/local/bin:$PATH"

    run bash "$SCRIPT" feature

    assert_launched_without_restart
    [ ! -e "$TEST_DIR/local/tools" ]
}

@test "the printed invocation names the Volta home that owns the codex shim" {
    make_volta_shims "$TEST_DIR/volta"

    run bash "$SCRIPT" --dry-run feature

    [ "$status" -eq 0 ]
    [[ "$output" == *"VOLTA_HOME='$TEST_DIR/volta' '$TEST_DIR/volta/bin/codex'"* ]]
}

@test "the printed invocation omits an inherited VOLTA_HOME when no tool is a shim" {
    export VOLTA_HOME="$TEST_DIR/inherited-volta"

    run bash "$SCRIPT" --dry-run feature

    [ "$status" -eq 0 ]
    [[ "$output" == *"--profile ponytail"* ]]
    [[ "$output" != *"VOLTA_HOME"* ]]
}

@test "literal branch validation rejects revision syntax and HEAD" {
    run bash "$SCRIPT" '@{-1}'
    [ "$status" -ne 0 ]
    [[ "$output" == *"invalid worktree name"* ]]
    [ ! -e "$CODEX_PONYTAIL_HOME" ]

    run bash "$SCRIPT" HEAD
    [ "$status" -ne 0 ]
    [[ "$output" == *"invalid worktree name"* ]]
    [ ! -e "$CODEX_PONYTAIL_HOME" ]
}

@test "an unqualified branch suffix refuses with the unique full-name suggestion" {
    git -C "$WORK" branch hotfix/deploy-local-vitest

    run bash "$SCRIPT" deploy-local-vitest

    [ "$status" -ne 0 ]
    [[ "$output" == *"did you mean 'hotfix/deploy-local-vitest'"* ]]
    [ ! -e "$CODEX_PONYTAIL_HOME" ]
    [ ! -e "$WORK/.worktrees/deploy-local-vitest" ]
}

@test "production mode ignores test-only source and home overrides" {
    unset CODEX_PONYTAIL_TESTING

    run bash "$SCRIPT" --dry-run feature

    [ "$status" -eq 0 ]
    [[ "$output" == *"$HOME/.codex-ponytail"* ]]
    [[ "$output" == *"DietrichGebert/ponytail"* ]]
    [[ "$output" == *"0a4dd63ad4541f4f655c4108a295916f3c1d8fda"* ]]
    [[ "$output" != *"$CODEX_PONYTAIL_HOME"* ]]
    [[ "$output" != *"$CODEX_PONYTAIL_URL"* ]]
    [[ "$output" != *"$CODEX_PONYTAIL_SHA"* ]]
}

@test "unsafe worktree preflight happens before isolated-home mutation" {
    rm "$WORK/.gitignore"
    git -C "$WORK" add -A
    git -C "$WORK" commit -qm drop-ignore

    run bash "$SCRIPT" feature

    [ "$status" -ne 0 ]
    [[ "$output" == *"not gitignored"* ]]
    [ ! -e "$CODEX_PONYTAIL_HOME" ]
    [ ! -e "$WORK/.worktrees/feature" ]
}

@test "a branch checked out in another unmanaged worktree is rejected before home mutation" {
    git -C "$WORK" worktree add -q -b elsewhere "$TEST_DIR/elsewhere"
    run bash "$SCRIPT" elsewhere

    [ "$status" -ne 0 ]
    [[ "$output" == *"already checked out"* ]]
    [ ! -e "$CODEX_PONYTAIL_HOME" ]
}

@test "requesting the caller branch launches the caller checkout" {
    run bash "$SCRIPT" main

    [ "$status" -eq 0 ]
    mapfile -d '' args < "$FAKE_CODEX_SESSION_ARGS"
    [ "${args[0]}" = "-C" ]
    [ "${args[1]}" = "$WORK" ]
    [ ! -e "$WORK/.worktrees/main" ]
}

# A main checkout can be bare while all work happens in linked worktrees.
# check-ignore cannot run in the bare root at all, so asking it there conflates
# "cannot answer" with "not ignored" and rejects a repository that qualifies.
make_bare_main() {
    git -C "$WORK" worktree add -q "$TEST_DIR/linked" -b linked
    git -C "$WORK" config core.bare true
    cd "$TEST_DIR/linked" || return 1
}

@test "a bare main checkout resolves the gitignore guard from a linked worktree" {
    make_bare_main

    run bash "$SCRIPT" --dry-run feature

    [ "$status" -eq 0 ]
    [[ "$output" == *"$WORK/.worktrees/feature"* ]]
}

@test "a bare main checkout still rejects a repository that does not ignore worktrees" {
    rm "$WORK/.gitignore"
    git -C "$WORK" add -A
    git -C "$WORK" commit -qm drop-ignore
    make_bare_main

    run bash "$SCRIPT" --dry-run feature

    [ "$status" -ne 0 ]
    [[ "$output" == *"not gitignored"* ]]
}

@test "a bare main checkout falls back to a linked worktree when the caller is in neither" {
    make_bare_main
    cd "$WORK" || return

    run bash "$SCRIPT" --dry-run feature

    [ "$status" -eq 0 ]
    [[ "$output" == *"$WORK/.worktrees/feature"* ]]
}

@test "symlinked isolated home is rejected without following it" {
    local redirected="$TEST_DIR/redirected"
    mkdir "$redirected"
    ln -s "$redirected" "$CODEX_PONYTAIL_HOME"

    run bash "$SCRIPT" feature

    [ "$status" -ne 0 ]
    [[ "$output" == *"must not be a symlink"* ]]
    [ ! -e "$redirected/config.toml" ]
    [ ! -e "$WORK/.worktrees/feature" ]
}

@test "symlinked base config cannot redirect plugin state" {
    local normal_config="$HOME/.codex/config.toml"
    mkdir -p "$CODEX_PONYTAIL_HOME" "$(dirname "$normal_config")"
    printf 'cli_auth_credentials_store = "file"\n' > "$normal_config"
    ln -s "$normal_config" "$CODEX_PONYTAIL_HOME/config.toml"

    run bash "$SCRIPT" feature

    [ "$status" -ne 0 ]
    [[ "$output" == *"base Codex config must not be a symlink"* ]]
    [ "$(cat "$normal_config")" = 'cli_auth_credentials_store = "file"' ]
    [ ! -e "$WORK/.worktrees/feature" ]
}

@test "symlink at requested worktree path is not treated as registered" {
    git -C "$WORK" worktree add -q -b feature "$TEST_DIR/actual-worktree"
    mkdir -p "$WORK/.worktrees"
    ln -s "$TEST_DIR/actual-worktree" "$WORK/.worktrees/feature"

    run bash "$SCRIPT" feature

    [ "$status" -ne 0 ]
    [[ "$output" == *"not a registered git worktree"* ]]
    [ ! -e "$CODEX_PONYTAIL_HOME" ]
}

@test "symlinked managed profile cannot redirect writes" {
    local redirected="$TEST_DIR/redirected-profile"
    mkdir -p "$CODEX_PONYTAIL_HOME" "$redirected"
    ln -s "$redirected" "$CODEX_PONYTAIL_HOME/ponytail.config.toml"

    run bash "$SCRIPT" feature

    [ "$status" -ne 0 ]
    [[ "$output" == *"managed profile must not be a symlink"* ]]
    [ -z "$(find "$redirected" -mindepth 1 -maxdepth 1 -print -quit)" ]
    [ ! -e "$WORK/.worktrees/feature" ]
}

@test "symlinked lock cannot redirect or truncate writes" {
    local redirected="$HOME/.codex/lock-target"
    mkdir -p "$CODEX_PONYTAIL_HOME" "$(dirname "$redirected")"
    printf 'preserve lock target\n' > "$redirected"
    ln -s "$redirected" "$CODEX_PONYTAIL_HOME/.codex-ponytail.lock"

    run bash "$SCRIPT" feature

    [ "$status" -ne 0 ]
    [[ "$output" == *"lock must not be a symlink"* ]]
    [ "$(cat "$redirected")" = "preserve lock target" ]
    [ ! -e "$WORK/.worktrees/feature" ]
}

@test "fresh invocation bootstraps pinned native Ponytail before the worktree" {
    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    [ -d "$WORK/.worktrees/feature" ]
    [ -f "$CODEX_PONYTAIL_HOME/config.toml" ]
    [ -f "$CODEX_PONYTAIL_HOME/ponytail.config.toml" ]
    [ -f "$CODEX_PONYTAIL_HOME/fake-codex-state/plugins/ponytail@ponytail-pinned" ]
    [ "$(stat -c %a "$CODEX_PONYTAIL_HOME")" = "700" ]
    [ "$(stat -c %a "$CODEX_PONYTAIL_HOME/xdg-config")" = "700" ]
    [ "$(stat -c %a "$CODEX_PONYTAIL_HOME/.codex-ponytail.lock")" = "600" ]
    grep -F -- "$(printf '%q ' plugin marketplace add "$CODEX_PONYTAIL_HOME/marketplace" --json)" \
        "$FAKE_CODEX_CALLS"
    grep -F -- "plugin add ponytail@ponytail-pinned --json" \
        "$FAKE_CODEX_CALLS"
    [ "$(git -C "$CODEX_PONYTAIL_HOME/marketplace/plugin" rev-parse HEAD)" \
        = "$CODEX_PONYTAIL_SHA" ]
    diff -qr "$CODEX_PONYTAIL_HOME/marketplace/plugin" \
        "$CODEX_PONYTAIL_HOME/plugins/cache/ponytail-pinned/ponytail/4.9.0"
    [ -f "$FAKE_CODEX_SESSION_ARGS" ]
}

@test "invalid hand-written profile is rejected without overwriting state" {
    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]
    printf '\n[hooks.state.test]\ntrusted = true\n' >> "$CODEX_PONYTAIL_HOME/config.toml"
    printf 'session\n' > "$CODEX_PONYTAIL_HOME/session-sentinel"
    printf 'stale profile\n' > "$CODEX_PONYTAIL_HOME/ponytail.config.toml"
    rm -f "$FAKE_CODEX_SESSION_ARGS"

    run bash "$SCRIPT" feature

    [ "$status" -ne 0 ]
    [[ "$output" == *"could not update Codex profile"* ]]
    grep -F -- "[plugins.\"ponytail@ponytail-pinned\"]" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- "[hooks.state.test]" "$CODEX_PONYTAIL_HOME/config.toml"
    [ "$(cat "$CODEX_PONYTAIL_HOME/session-sentinel")" = "session" ]
    [ "$(cat "$CODEX_PONYTAIL_HOME/ponytail.config.toml")" = "stale profile" ]
    [ ! -e "$FAKE_CODEX_SESSION_ARGS" ]
}

@test "rerun refreshes managed skills while preserving Codex-owned profile tables" {
    local profile="$CODEX_PONYTAIL_HOME/ponytail.config.toml"
    local hook_table='[hooks.state."ponytail@ponytail-pinned:hooks/claude-codex-hooks.json:session_start:0:0"]'
    local project_table='[projects."/tmp/reviewed-project"]'
    local obsolete_skill="$HOME/.agents/skills/obsolete/SKILL.md"
    mkdir -p "$(dirname "$obsolete_skill")"
    printf 'obsolete\n' > "$obsolete_skill"

    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]
    grep -F -- "$obsolete_skill" "$profile"

    mv "$HOME/.agents/skills/obsolete" "$TEST_DIR/obsolete-skill"
    mkdir -p "$HOME/.agents/skills/current"
    printf 'current\n' > "$HOME/.agents/skills/current/SKILL.md"
    local managed_profile
    managed_profile=$(<"$profile")
    printf '%s\n' \
        'hand_written = "preserve me" # user comment' \
        'literal = """' \
        '[[skills.config]]' \
        'this is string data, not a table' \
        '"""' \
        '' \
        "$managed_profile" \
        '' \
        "$project_table" \
        'trust_level = "trusted"' \
        '' \
        '[hooks.state]' \
        '' \
        "$hook_table" \
        'trusted_hash = "sha256:test-hook-trust"' \
        > "$profile"

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- 'hand_written = "preserve me" # user comment' "$profile"
    grep -F -- 'this is string data, not a table' "$profile"
    grep -F -- "$HOME/.agents/skills/current/SKILL.md" "$profile"
    run grep -F -- "$obsolete_skill" "$profile"
    [ "$status" -eq 1 ]
    [ "$(grep -cF -- '[[skills.config]]' "$profile")" -eq 2 ]
    awk -v table="$project_table" '
        $0 == table { inside = 1; tables++; next }
        /^[[:space:]]*\[/ { inside = 0 }
        inside && $0 == "trust_level = \"trusted\"" { values++ }
        END { exit !(tables == 1 && values == 1) }
    ' "$profile"
    awk -v table="$hook_table" '
        $0 == table { inside = 1; tables++; next }
        /^[[:space:]]*\[/ { inside = 0 }
        inside && $0 == "trusted_hash = \"sha256:test-hook-trust\"" { values++ }
        END { exit !(tables == 1 && values == 1) }
    ' "$profile"
}

# A supervising process reads Codex's status out of the terminal title, so an
# isolated home that configures no title produces a pane nothing can drive.
@test "a fresh isolated home configures a terminal title carrying status" {
    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- "[tui]" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- "terminal_title" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- '"status"' "$CODEX_PONYTAIL_HOME/config.toml"
    # A supervisor reads the remaining-context percentage off the status line to
    # honour its dispatch floor, so a title alone leaves it unable to check.
    grep -F -- "status_line" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- '"context-remaining"' "$CODEX_PONYTAIL_HOME/config.toml"
}

@test "an isolated home predating the title setting gains it on the next run" {
    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]
    printf '%s\n' \
        '# Initialized by codex-ponytail; Codex owns subsequent plugin and hook state.' \
        'cli_auth_credentials_store = "file"' \
        > "$CODEX_PONYTAIL_HOME/config.toml"

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- "terminal_title" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- 'cli_auth_credentials_store = "file"' "$CODEX_PONYTAIL_HOME/config.toml"
}

@test "an existing tui section is left alone rather than duplicated" {
    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]
    printf '%s\n' \
        'cli_auth_credentials_store = "file"' \
        '[tui]' \
        'terminal_title = ["status", "chosen-by-hand"]' \
        > "$CODEX_PONYTAIL_HOME/config.toml"

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- "chosen-by-hand" "$CODEX_PONYTAIL_HOME/config.toml"
    [ "$(grep -c -F -- "[tui]" "$CODEX_PONYTAIL_HOME/config.toml")" -eq 1 ]
}

# Codex's built-in sandbox default is network_access = false for workspace-write,
# which blocks the isolated home from reaching a package index (e.g. `uv sync`)
# even though the operator's normal Codex home grants it.
@test "a fresh isolated home configures workspace-write network access" {
    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- "[sandbox_workspace_write]" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- "network_access = true" "$CODEX_PONYTAIL_HOME/config.toml"
}

@test "an isolated home predating the network access setting gains it on the next run" {
    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]
    printf '%s\n' \
        '# Initialized by codex-ponytail; Codex owns subsequent plugin and hook state.' \
        'cli_auth_credentials_store = "file"' \
        '' \
        '[tui]' \
        'terminal_title = ["status"]' \
        > "$CODEX_PONYTAIL_HOME/config.toml"

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- "[sandbox_workspace_write]" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- "network_access = true" "$CODEX_PONYTAIL_HOME/config.toml"
}

@test "an existing sandbox_workspace_write section is left alone rather than duplicated" {
    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]
    printf '%s\n' \
        'cli_auth_credentials_store = "file"' \
        '[sandbox_workspace_write]' \
        'network_access = false' \
        'writable_roots = ["chosen-by-hand"]' \
        > "$CODEX_PONYTAIL_HOME/config.toml"

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- "chosen-by-hand" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- "network_access = false" "$CODEX_PONYTAIL_HOME/config.toml"
    [ "$(grep -c -F -- "[sandbox_workspace_write]" "$CODEX_PONYTAIL_HOME/config.toml")" -eq 1 ]
}

# The status line is where context-remaining lives, and the context floor reads
# it. A [tui] section this script wrote before the status line was part of the
# block therefore leaves the floor unable to see the meter, which is a refusal to
# dispatch rather than a cosmetic gap.
@test "a codex-ponytail tui section missing the status line gains it" {
    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]
    printf '%s\n' \
        'cli_auth_credentials_store = "file"' \
        '' \
        '# Added by codex-ponytail so a supervisor can read Codex status.' \
        '[tui]' \
        'terminal_title = ["status"]' \
        > "$CODEX_PONYTAIL_HOME/config.toml"

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- "status_line" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- "context-remaining" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- 'terminal_title = ["status"]' "$CODEX_PONYTAIL_HOME/config.toml"
    [ "$(grep -c -F -- "[tui]" "$CODEX_PONYTAIL_HOME/config.toml")" -eq 1 ]
}

# A section this script wrote itself is not the operator's choice, so leaving it
# alone strands every home initialized before the cache grant existed: the grant
# lands in the script and can never reach the config. The marker comment the
# script already writes is what tells its own output apart from a hand-written
# section, which the test above still leaves untouched.
@test "a codex-ponytail sandbox section predating the cache grant gains writable roots" {
    local uv_cache="$TEST_DIR/uv cache" npm_cache="$TEST_DIR/npm cache"
    export UV_CACHE_DIR="$uv_cache"
    export npm_config_cache="$npm_cache"
    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]
    printf '%s\n' \
        '# Initialized by codex-ponytail; Codex owns subsequent plugin and hook state.' \
        'cli_auth_credentials_store = "file"' \
        '' \
        '# Added by codex-ponytail so the isolated sandbox can reach a package index.' \
        '[sandbox_workspace_write]' \
        'network_access = true' \
        > "$CODEX_PONYTAIL_HOME/config.toml"

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- "writable_roots" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- "$uv_cache" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- "$npm_cache" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- "network_access = true" "$CODEX_PONYTAIL_HOME/config.toml"
    [ "$(grep -c -F -- "[sandbox_workspace_write]" "$CODEX_PONYTAIL_HOME/config.toml")" -eq 1 ]
}

@test "printed invocation restricts the sandbox to workspace-write with on-request approval" {
    run bash "$SCRIPT" --dry-run feature

    [ "$status" -eq 0 ]
    [[ "$output" == *"-s workspace-write"* ]]
    [[ "$output" == *"-a on-request"* ]]
}

# uv and npm caches are required grants, not existence-gated candidates: the
# operator wants them present unconditionally, so a directory that has never
# been created yet (a brand-new machine, before either tool has run) is
# granted the same as one that already exists.
@test "uv and npm caches are granted at their override paths even before the directory exists" {
    local uv_cache="$TEST_DIR/uv cache" npm_cache="$TEST_DIR/npm cache"
    export UV_CACHE_DIR="$uv_cache"
    export npm_config_cache="$npm_cache"
    [ ! -e "$uv_cache" ]
    [ ! -e "$npm_cache" ]

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- "writable_roots" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- "$uv_cache" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- "$npm_cache" "$CODEX_PONYTAIL_HOME/config.toml"
}

# With no override set, each tool's own documented default is resolved and
# granted just the same — proving the fallback computation runs, not just
# override-variable passthrough. Neither default directory is pre-created
# here, for the same unconditional-grant reason as above.
@test "uv and npm caches are granted at their documented defaults with no override set" {
    unset UV_CACHE_DIR
    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- "$HOME/.cache/uv" "$CODEX_PONYTAIL_HOME/config.toml"
    grep -F -- "$HOME/.npm" "$CODEX_PONYTAIL_HOME/config.toml"
}

# pip, Hugging Face, torch, cargo, and a bare XDG_CACHE_HOME grant were all
# candidates at one point; none of them ships because no concrete need for
# this launcher's actual workloads was found. Setting their env vars (even to
# directories that exist) must not smuggle them into writable_roots.
@test "sandbox writable roots are limited to uv and npm, not every cache-shaped env var" {
    local pip_cache="$TEST_DIR/pip" hf_cache="$TEST_DIR/hf" torch_cache="$TEST_DIR/torch"
    local cargo_home="$TEST_DIR/cargo" xdg_cache="$TEST_DIR/xdg"
    mkdir -p "$pip_cache" "$hf_cache" "$torch_cache" "$cargo_home" "$xdg_cache"
    export PIP_CACHE_DIR="$pip_cache" HF_HOME="$hf_cache" TORCH_HOME="$torch_cache"
    export CARGO_HOME="$cargo_home" XDG_CACHE_HOME="$xdg_cache"
    unset UV_CACHE_DIR

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    run grep -F -- "$pip_cache" "$CODEX_PONYTAIL_HOME/config.toml"
    [ "$status" -eq 1 ]
    run grep -F -- "$hf_cache" "$CODEX_PONYTAIL_HOME/config.toml"
    [ "$status" -eq 1 ]
    run grep -F -- "$torch_cache" "$CODEX_PONYTAIL_HOME/config.toml"
    [ "$status" -eq 1 ]
    run grep -F -- "$cargo_home" "$CODEX_PONYTAIL_HOME/config.toml"
    [ "$status" -eq 1 ]
    # $xdg_cache is checked as an exact array entry, not a substring: with
    # UV_CACHE_DIR unset, uv's own default legitimately resolves to
    # "$xdg_cache/uv", which correctly does contain $xdg_cache as a prefix.
    run grep -F -- "\"$xdg_cache\"," "$CODEX_PONYTAIL_HOME/config.toml"
    [ "$status" -eq 1 ]
}

@test "the printed invocation no longer carries a cache directory flag" {
    export UV_CACHE_DIR="$TEST_DIR/uv-cache"
    mkdir -p "$UV_CACHE_DIR"

    run bash "$SCRIPT" --dry-run feature

    [ "$status" -eq 0 ]
    [[ "$output" != *"--add-dir"* ]]
}

@test "profile disables real and symlinked global skills by SKILL.md path" {
    mkdir -p "$HOME/.agents/skills/real"
    printf '%s\n' '---' 'name: real' 'description: test' '---' \
        > "$HOME/.agents/skills/real/SKILL.md"
    mkdir -p "$TEST_DIR/symlink-target"
    printf '%s\n' '---' 'name: linked' 'description: test' '---' \
        > "$TEST_DIR/symlink-target/SKILL.md"
    ln -s "$TEST_DIR/symlink-target" "$HOME/.agents/skills/linked"

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- "path = \"$HOME/.agents/skills/real/SKILL.md\"" \
        "$CODEX_PONYTAIL_HOME/ponytail.config.toml"
    grep -F -- "path = \"$HOME/.agents/skills/linked/SKILL.md\"" \
        "$CODEX_PONYTAIL_HOME/ponytail.config.toml"
    [ "$(grep -cF 'enabled = false' "$CODEX_PONYTAIL_HOME/ponytail.config.toml")" -eq 2 ]
}

@test "new global skill is denied on the following invocation" {
    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]
    run grep -F -- "/later/SKILL.md" "$CODEX_PONYTAIL_HOME/ponytail.config.toml"
    [ "$status" -eq 1 ]
    mkdir -p "$HOME/.agents/skills/later"
    printf '%s\n' '---' 'name: later' 'description: test' '---' \
        > "$HOME/.agents/skills/later/SKILL.md"

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    grep -F -- "path = \"$HOME/.agents/skills/later/SKILL.md\"" \
        "$CODEX_PONYTAIL_HOME/ponytail.config.toml"
}

@test "bootstrap failure creates no worktree and does not launch Codex" {
    export FAKE_CODEX_FAIL_PLUGIN=1

    run bash "$SCRIPT" feature

    # fake_codex exits 43 when told to refuse `plugin add`.
    [ "$status" -eq 43 ]
    [ ! -e "$WORK/.worktrees/feature" ]
    [ ! -e "$FAKE_CODEX_SESSION_ARGS" ]
}

@test "a changed audited sha refreshes the pinned plugin automatically" {
    run bash "$SCRIPT" one
    [ "$status" -eq 0 ]
    printf 'updated\n' > "$FAKE_PONYTAIL/updated.txt"
    git -C "$FAKE_PONYTAIL" add updated.txt
    git -C "$FAKE_PONYTAIL" commit -qm updated
    CODEX_PONYTAIL_SHA="$(git -C "$FAKE_PONYTAIL" rev-parse HEAD)"
    export CODEX_PONYTAIL_SHA

    run bash "$SCRIPT" two

    [ "$status" -eq 0 ]
    [ "$(git -C "$CODEX_PONYTAIL_HOME/marketplace/plugin" rev-parse HEAD)" \
        = "$CODEX_PONYTAIL_SHA" ]
    [ "$(cat "$CODEX_PONYTAIL_HOME/plugins/cache/ponytail-pinned/ponytail/4.9.0/updated.txt")" \
        = updated ]
}

@test "a failed pin refresh leaves the previous checkout and installed plugin intact" {
    run bash "$SCRIPT" one
    [ "$status" -eq 0 ]
    local old_sha
    old_sha="$(git -C "$CODEX_PONYTAIL_HOME/marketplace/plugin" rev-parse HEAD)"

    export CODEX_PONYTAIL_SHA="0000000000000000000000000000000000000000"
    export CODEX_PONYTAIL_URL="$TEST_DIR/definitely-not-a-repo"
    run bash "$SCRIPT" two

    [ "$status" -ne 0 ]
    [[ "$output" == *"could not fetch Ponytail"* ]]
    [ "$(git -C "$CODEX_PONYTAIL_HOME/marketplace/plugin" rev-parse HEAD)" = "$old_sha" ]
    [ "$(cat "$CODEX_PONYTAIL_HOME/plugins/cache/ponytail-pinned/ponytail/4.9.0/skills/ponytail/SKILL.md")" \
        = stub ]
    [ ! -e "$WORK/.worktrees/two" ]
}

@test "a modified audited checkout is replaced before Codex loads it" {
    run bash "$SCRIPT" one
    [ "$status" -eq 0 ]
    printf 'tampered\n' > "$CODEX_PONYTAIL_HOME/marketplace/plugin/skills/ponytail/SKILL.md"

    run bash "$SCRIPT" two

    [ "$status" -eq 0 ]
    [ "$(cat "$CODEX_PONYTAIL_HOME/marketplace/plugin/skills/ponytail/SKILL.md")" = stub ]
    [ -z "$(git -C "$CODEX_PONYTAIL_HOME/marketplace/plugin" status --porcelain --untracked-files=all)" ]
}

@test "a symlinked managed marketplace cannot redirect writes" {
    local redirected="$TEST_DIR/redirected-marketplace"
    mkdir -p "$CODEX_PONYTAIL_HOME" "$redirected"
    ln -s "$redirected" "$CODEX_PONYTAIL_HOME/marketplace"

    run bash "$SCRIPT" feature

    [ "$status" -ne 0 ]
    [[ "$output" == *"managed marketplace path must not be a symlink"* ]]
    [ -z "$(find "$redirected" -mindepth 1 -print -quit)" ]
    [ ! -e "$WORK/.worktrees/feature" ]
}

seed_legacy_ponytail() {
    local state="$CODEX_PONYTAIL_HOME/fake-codex-state"
    mkdir -p "$state/marketplaces" "$state/plugins" "$CODEX_PONYTAIL_HOME/legacy"
    printf '%s\n%s\n' 'DietrichGebert/ponytail' 'old-revision' \
        > "$state/marketplaces/ponytail"
    printf '%s\n%s\n%s\n' '4.8.4' "$CODEX_PONYTAIL_HOME/legacy" \
        'https://github.com/DietrichGebert/ponytail.git' \
        > "$state/plugins/ponytail@ponytail"
}

@test "legacy Ponytail is retired only after the pinned local plugin installs" {
    seed_legacy_ponytail
    printf '%s\n' \
        'cli_auth_credentials_store = "file"' \
        '[hooks.state.test]' \
        'trusted = true' > "$CODEX_PONYTAIL_HOME/config.toml"
    printf 'session\n' > "$CODEX_PONYTAIL_HOME/session-sentinel"

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    [ -f "$CODEX_PONYTAIL_HOME/fake-codex-state/plugins/ponytail@ponytail-pinned" ]
    [ ! -e "$CODEX_PONYTAIL_HOME/fake-codex-state/plugins/ponytail@ponytail" ]
    [ ! -e "$CODEX_PONYTAIL_HOME/fake-codex-state/marketplaces/ponytail" ]
    local add_line remove_line
    add_line=$(grep -n -F 'plugin add ponytail@ponytail-pinned --json' "$FAKE_CODEX_CALLS" | cut -d: -f1)
    remove_line=$(grep -n -F 'plugin remove ponytail@ponytail --json' "$FAKE_CODEX_CALLS" | cut -d: -f1)
    [ "$add_line" -lt "$remove_line" ]
    grep -F -- '[hooks.state.test]' "$CODEX_PONYTAIL_HOME/config.toml"
    [ "$(cat "$CODEX_PONYTAIL_HOME/session-sentinel")" = session ]
}

@test "failed pinned installation leaves the legacy plugin and marketplace intact" {
    seed_legacy_ponytail
    export FAKE_CODEX_FAIL_PLUGIN=1

    run bash "$SCRIPT" feature

    # fake_codex exits 43 when told to refuse `plugin add`.
    [ "$status" -eq 43 ]
    [ -f "$CODEX_PONYTAIL_HOME/fake-codex-state/plugins/ponytail@ponytail" ]
    [ -f "$CODEX_PONYTAIL_HOME/fake-codex-state/marketplaces/ponytail" ]
    [ ! -e "$WORK/.worktrees/feature" ]
}

@test "installed plugin content must match the audited checkout exactly" {
    export FAKE_CODEX_CORRUPT_INSTALL=1

    run bash "$SCRIPT" feature

    [ "$status" -ne 0 ]
    [[ "$output" == *"installed Ponytail does not match"* ]]
    [ ! -e "$WORK/.worktrees/feature" ]
}

@test "dry run creates neither isolated state nor worktree" {
    run bash "$SCRIPT" --dry-run feature

    [ "$status" -eq 0 ]
    [ ! -e "$CODEX_PONYTAIL_HOME" ]
    [ ! -e "$WORK/.worktrees/feature" ]
    [[ "$output" == *"dry run"* ]]
    [[ "$output" == *"CODEX_HOME"* ]]
}

@test "direct Codex launch isolates config and handles an apostrophe path" {
    local apostrophe_work="$TEST_DIR/work's path"
    make_repo "$apostrophe_work"
    cd "$apostrophe_work"
    export OPENAI_API_KEY="normal-openai-key"
    export CODEX_API_KEY="normal-codex-key"

    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]
    [ "$(cat "$FAKE_CODEX_SESSION_HOME")" = "$CODEX_PONYTAIL_HOME" ]
    [ "$(cat "$FAKE_CODEX_SESSION_XDG")" = "$CODEX_PONYTAIL_HOME/xdg-config" ]
    [ "$(cat "$FAKE_CODEX_SESSION_OPENAI_KEY")" = "unset" ]
    [ "$(cat "$FAKE_CODEX_SESSION_CODEX_KEY")" = "unset" ]
    grep -F -- "--profile ponytail -C" "$FAKE_CODEX_CALLS"
    mapfile -d '' args < "$FAKE_CODEX_SESSION_ARGS"
    [ "${args[0]}" = "-C" ]
    [ "${args[1]}" = "$apostrophe_work/.worktrees/feature" ]
}

@test "launches Codex and passes every argument after the worktree unchanged" {
    git -C "$WORK" worktree add -q -b feature "$WORK/.worktrees/feature"
    export OPENAI_API_KEY="normal-openai-key"
    export CODEX_API_KEY="normal-codex-key"

    run bash "$SCRIPT" feature resume --last

    [ "$status" -eq 0 ]
    mapfile -d '' args < "$FAKE_CODEX_SESSION_ARGS"
    [ "${args[0]}" = "-C" ]
    [ "${args[1]}" = "$WORK/.worktrees/feature" ]
    [ "${args[2]}" = "-s" ]
    [ "${args[3]}" = "workspace-write" ]
    [ "${args[4]}" = "-a" ]
    [ "${args[5]}" = "on-request" ]
    [ "${args[6]}" = "resume" ]
    [ "${args[7]}" = "--last" ]
    [ "$(cat "$FAKE_CODEX_SESSION_OPENAI_KEY")" = "unset" ]
    [ "$(cat "$FAKE_CODEX_SESSION_CODEX_KEY")" = "unset" ]
}

@test "a new worktree branches from the caller worktree HEAD" {
    git -C "$WORK" worktree add -q -b caller "$WORK/.worktrees/caller"
    printf 'caller commit\n' > "$WORK/.worktrees/caller/caller.txt"
    git -C "$WORK/.worktrees/caller" add caller.txt
    git -C "$WORK/.worktrees/caller" commit -qm caller
    local caller_head main_head
    caller_head="$(git -C "$WORK/.worktrees/caller" rev-parse HEAD)"
    main_head="$(git -C "$WORK" rev-parse HEAD)"
    [ "$caller_head" != "$main_head" ]
    cd "$WORK/.worktrees/caller"

    run bash "$SCRIPT" child

    [ "$status" -eq 0 ]
    [ "$(git -C "$WORK/.worktrees/child" rev-parse HEAD)" = "$caller_head" ]
}

@test "direct Codex launch handles a newline worktree path" {
    local newline_work="$TEST_DIR/"$'work\nnewline'
    make_repo "$newline_work"
    cd "$newline_work"

    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]
    mapfile -d '' args < "$FAKE_CODEX_SESSION_ARGS"
    [ "${args[0]}" = "-C" ]
    [ "${args[1]}" = "$newline_work/.worktrees/feature" ]
}

@test "registered worktree is reused but an ordinary directory is rejected" {
    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]

    run bash "$SCRIPT" feature
    [ "$status" -eq 0 ]
    [[ "$output" == *"reusing existing worktree"* ]]

    mkdir -p "$WORK/.worktrees/ordinary"
    run bash "$SCRIPT" ordinary
    [ "$status" -ne 0 ]
    [[ "$output" == *"not a registered git worktree"* ]]
}

@test "a registered branch reuses its differently named worktree path" {
    git -C "$WORK" worktree add -q -b research/topic \
        "$WORK/.worktrees/research-topic"

    run bash "$SCRIPT" research/topic

    [ "$status" -eq 0 ]
    [[ "$output" == *"reusing existing worktree $WORK/.worktrees/research-topic"* ]]
}

@test "normal Codex, global skills, and Claude state remain untouched" {
    mkdir -p "$HOME/.codex" "$HOME/.claude" "$HOME/.cache/claude-ponytail"
    printf 'normal codex\n' > "$HOME/.codex/sentinel"
    printf 'global skills\n' > "$HOME/.agents/skills/sentinel"
    printf 'claude\n' > "$HOME/.claude/sentinel"
    printf 'claude ponytail\n' > "$HOME/.cache/claude-ponytail/sentinel"

    run bash "$SCRIPT" feature

    [ "$status" -eq 0 ]
    [ "$(cat "$HOME/.codex/sentinel")" = "normal codex" ]
    [ "$(cat "$HOME/.agents/skills/sentinel")" = "global skills" ]
    [ "$(cat "$HOME/.claude/sentinel")" = "claude" ]
    [ "$(cat "$HOME/.cache/claude-ponytail/sentinel")" = "claude ponytail" ]
    # Besides listing and launching, it asks Codex for these two changes only.
    # The expected text is quoted as fake_codex logs it.
    run grep -vE '^(plugin (marketplace )?list|--profile) ' "$FAKE_CODEX_CALLS"
    [ "${#lines[@]}" -eq 2 ]
    [ "${lines[0]}" = "$(printf '%q ' plugin marketplace add "$CODEX_PONYTAIL_HOME/marketplace" --json)" ]
    [ "${lines[1]}" = "$(printf '%q ' plugin add ponytail@ponytail-pinned --json)" ]
}
