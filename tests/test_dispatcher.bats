#!/usr/bin/env bats
# Tests for the PreToolUse:Bash dispatcher.
# Uses environment variable overrides to isolate from real hooks.

REPO_ROOT="$(cd "$(dirname "$BATS_TEST_FILENAME")/.." && pwd)"
# The dispatcher is a pure-stdlib Python script; invoke via `uv run python`
# (the same entrypoint hooks.json uses). uv is silent on stderr in a synced
# project, so the `[ -z "$output" ]` assertions stay valid.
DISPATCHER="$REPO_ROOT/plugins/denubis-hook-pretooluse-dispatcher/hooks/pretooluse-bash-dispatcher.py"

setup() {
    export TEST_DIR="$(mktemp -d)"
    export DISPATCHER_DROP_DIR="$TEST_DIR/drop"
    export DISPATCHER_MARKETPLACE_DIR="$TEST_DIR/marketplaces"
    export DISPATCHER_SETTINGS_FILE="$TEST_DIR/settings.json"
    export DISPATCHER_CACHE_FILE="$TEST_DIR/cache"

    mkdir -p "$DISPATCHER_DROP_DIR"
    mkdir -p "$DISPATCHER_MARKETPLACE_DIR"

    # Default settings — no enabled plugins
    echo '{"enabledPlugins":{}}' > "$DISPATCHER_SETTINGS_FILE"
}

teardown() {
    rm -rf "$TEST_DIR"
}

SAMPLE_INPUT='{"tool_name":"Bash","tool_input":{"command":"git status"}}'

# ── Helper: create a plugin convention file ──

create_plugin_hook() {
    local marketplace="$1" plugin="$2" priority="$3" script_body="$4"
    local dir="$DISPATCHER_MARKETPLACE_DIR/$marketplace/plugins/$plugin/hooks"
    mkdir -p "$dir"
    cat > "$dir/pretooluse-bash.sh" <<HOOK
#!/usr/bin/env bash
# dispatcher-priority: $priority
$script_body
HOOK
    chmod +x "$dir/pretooluse-bash.sh"
}

enable_plugin() {
    local plugin="$1" marketplace="$2"
    local key="${plugin}@${marketplace}"
    local tmp
    tmp=$(jq --arg k "$key" '.enabledPlugins[$k] = true' "$DISPATCHER_SETTINGS_FILE")
    echo "$tmp" > "$DISPATCHER_SETTINGS_FILE"
}

# ═══════════════════════════════════════════════════════════════════════
# Drop directory tests (backwards compatibility)
# ═══════════════════════════════════════════════════════════════════════

@test "empty state exits silently" {
    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    [ -z "$output" ]
}

@test "drop dir: hook that exits 0 with no output passes through" {
    cat > "$DISPATCHER_DROP_DIR/10-noop" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
exit 0
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/10-noop"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    [ -z "$output" ]
}

@test "drop dir: deny hook returns deny immediately" {
    cat > "$DISPATCHER_DROP_DIR/10-deny" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"permissionDecision":"deny"},"systemMessage":"blocked by test"}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/10-deny"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    result=$(echo "$output" | jq -r '.hookSpecificOutput.permissionDecision')
    [ "$result" = "deny" ]
    reason=$(echo "$output" | jq -r '.hookSpecificOutput.permissionDecisionReason')
    [ "$reason" = "blocked by test" ]
}

@test "drop dir: reasonless deny gains a model-facing fallback" {
    cat > "$DISPATCHER_DROP_DIR/10-deny" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"permissionDecision":"deny"}}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/10-deny"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    reason=$(echo "$output" | jq -r '.hookSpecificOutput.permissionDecisionReason')
    [ -n "$reason" ]
    [ "$reason" != "null" ]
}

@test "drop dir: legacy nested system message becomes the model-facing reason" {
    cat > "$DISPATCHER_DROP_DIR/10-deny" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"permissionDecision":"deny","systemMessage":"legacy reason"}}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/10-deny"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    reason=$(echo "$output" | jq -r '.hookSpecificOutput.permissionDecisionReason')
    [ "$reason" = "legacy reason" ]
    transcript=$(echo "$output" | jq -r '.systemMessage')
    [ "$transcript" = "legacy reason" ]
}

@test "drop dir: allow hook with updatedInput passes through" {
    cat > "$DISPATCHER_DROP_DIR/50-rewrite" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow","permissionDecisionReason":"test rewrite","updatedInput":{"command":"rtk git status"}}}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/50-rewrite"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    decision=$(echo "$output" | jq -r '.hookSpecificOutput.permissionDecision')
    [ "$decision" = "allow" ]
    cmd=$(echo "$output" | jq -r '.hookSpecificOutput.updatedInput.command')
    [ "$cmd" = "rtk git status" ]
}

@test "drop dir: deny stops processing before allow" {
    cat > "$DISPATCHER_DROP_DIR/10-deny" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"permissionDecision":"deny"},"systemMessage":"denied"}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/10-deny"

    cat > "$DISPATCHER_DROP_DIR/50-allow" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"permissionDecision":"allow","updatedInput":{"command":"rtk git status"}}}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/50-allow"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    decision=$(echo "$output" | jq -r '.hookSpecificOutput.permissionDecision')
    [ "$decision" = "deny" ]
}

@test "drop dir: advisory context and updatedInput merge" {
    cat > "$DISPATCHER_DROP_DIR/10-advisory" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"additionalContext":"fork policy reminder"}}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/10-advisory"

    cat > "$DISPATCHER_DROP_DIR/50-rewrite" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"permissionDecision":"allow","updatedInput":{"command":"rtk git status"}}}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/50-rewrite"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    context=$(echo "$output" | jq -r '.hookSpecificOutput.additionalContext')
    [[ "$context" == *"fork policy"* ]]
    cmd=$(echo "$output" | jq -r '.hookSpecificOutput.updatedInput.command')
    [ "$cmd" = "rtk git status" ]
}

@test "drop dir: non-executable files are skipped" {
    echo "This is not a hook script." > "$DISPATCHER_DROP_DIR/README"
    # Deliberately NOT chmod +x

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    [ -z "$output" ]
}

@test "drop dir: invalid JSON output is skipped" {
    cat > "$DISPATCHER_DROP_DIR/10-bad" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo "not json"
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/10-bad"

    cat > "$DISPATCHER_DROP_DIR/50-good" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"additionalContext":"from good hook"}}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/50-good"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    context=$(echo "$output" | jq -r '.hookSpecificOutput.additionalContext')
    [[ "$context" == *"from good hook"* ]]
}

# ═══════════════════════════════════════════════════════════════════════
# Plugin auto-discovery tests
# ═══════════════════════════════════════════════════════════════════════

@test "plugin: disabled plugin convention file is not discovered" {
    create_plugin_hook "test-mp" "test-plugin" 10 \
        'cat > /dev/null; echo "{\"hookSpecificOutput\":{\"additionalContext\":\"should not appear\"}}"'
    # Plugin NOT enabled in settings

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    [ -z "$output" ]
}

@test "drop dir: non-object JSON output is skipped" {
    cat > "$DISPATCHER_DROP_DIR/10-bad" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '[]'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/10-bad"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    [ -z "$output" ]
}

@test "plugin: enabled plugin convention file is discovered and run" {
    create_plugin_hook "test-mp" "test-plugin" 10 \
        'cat > /dev/null; echo "{\"hookSpecificOutput\":{\"additionalContext\":\"from plugin\"}}"'
    enable_plugin "test-plugin" "test-mp"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    context=$(echo "$output" | jq -r '.hookSpecificOutput.additionalContext')
    [[ "$context" == *"from plugin"* ]]
}

@test "plugin: priority ordering — low-priority plugin runs before high-priority drop dir" {
    # Plugin at priority 10 (deny)
    create_plugin_hook "test-mp" "guard" 10 \
        'cat > /dev/null; echo "{\"hookSpecificOutput\":{\"permissionDecision\":\"deny\"},\"systemMessage\":\"blocked by plugin\"}"'
    enable_plugin "guard" "test-mp"

    # Drop dir at priority 50 (allow + rewrite)
    cat > "$DISPATCHER_DROP_DIR/50-rewrite" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"permissionDecision":"allow","updatedInput":{"command":"rtk git status"}}}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/50-rewrite"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    # Deny from plugin at priority 10 should win
    decision=$(echo "$output" | jq -r '.hookSpecificOutput.permissionDecision')
    [ "$decision" = "deny" ]
}

@test "plugin: mixed sources merge — plugin advisory + drop dir rewrite" {
    # Plugin at priority 10 (advisory)
    create_plugin_hook "test-mp" "advisor" 10 \
        'cat > /dev/null; echo "{\"hookSpecificOutput\":{\"additionalContext\":\"plugin advisory\"}}"'
    enable_plugin "advisor" "test-mp"

    # Drop dir at priority 50 (rewrite)
    cat > "$DISPATCHER_DROP_DIR/50-rewrite" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"permissionDecision":"allow","updatedInput":{"command":"rtk git status"}}}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/50-rewrite"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    context=$(echo "$output" | jq -r '.hookSpecificOutput.additionalContext')
    [[ "$context" == *"plugin advisory"* ]]
    cmd=$(echo "$output" | jq -r '.hookSpecificOutput.updatedInput.command')
    [ "$cmd" = "rtk git status" ]
}

@test "plugin: convention file without priority comment defaults to 50" {
    # Create a convention file with no priority comment
    local dir="$DISPATCHER_MARKETPLACE_DIR/test-mp/plugins/no-priority/hooks"
    mkdir -p "$dir"
    cat > "$dir/pretooluse-bash.sh" <<'HOOK'
#!/usr/bin/env bash
# No dispatcher-priority comment here
cat > /dev/null
echo '{"hookSpecificOutput":{"additionalContext":"default priority hook"}}'
HOOK
    chmod +x "$dir/pretooluse-bash.sh"
    enable_plugin "no-priority" "test-mp"

    # Drop dir at priority 10 (runs first)
    cat > "$DISPATCHER_DROP_DIR/10-first" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"additionalContext":"first hook"}}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/10-first"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    # Both should appear in context (concatenated)
    context=$(echo "$output" | jq -r '.hookSpecificOutput.additionalContext')
    [[ "$context" == *"first hook"* ]]
    [[ "$context" == *"default priority"* ]]
}

# ═══════════════════════════════════════════════════════════════════════
# Hooks that fail
# ═══════════════════════════════════════════════════════════════════════

REPAIR="run /denubis-00-getting-started:setup to check and repair plugin environments"

@test "failure: plugin hook that ends with status 1 and no output is reported" {
    create_plugin_hook "test-mp" "guard" 10 'cat > /dev/null; exit 1'
    enable_plugin "guard" "test-mp"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    message=$(echo "$output" | jq -r '.systemMessage')
    [ "$message" = "guard: pretooluse-bash.sh failed (exit 1) and did not check this command; $REPAIR" ]
    # Claude Code rejects an answer that holds an empty hookSpecificOutput.
    [ "$(echo "$output" | jq -c keys)" = '["systemMessage"]' ]
}

@test "failure: plugin hook that cannot be started is reported" {
    create_plugin_hook "test-mp" "guard" 10 ''
    enable_plugin "guard" "test-mp"
    echo '#!/nonexistent/interpreter' > "$DISPATCHER_MARKETPLACE_DIR/test-mp/plugins/guard/hooks/pretooluse-bash.sh"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    message=$(echo "$output" | jq -r '.systemMessage')
    [ "$message" = "guard: pretooluse-bash.sh failed (No such file or directory) and did not check this command; $REPAIR" ]
}

@test "failure: drop dir hook is reported by its file name, and later hooks still run" {
    printf '#!/usr/bin/env bash\necho "not json"\nexit 3\n' > "$DISPATCHER_DROP_DIR/10-broken"
    printf '#!/usr/bin/env bash\necho %s\n' \
        "'{\"hookSpecificOutput\":{\"additionalContext\":\"from good hook\"}}'" \
        > "$DISPATCHER_DROP_DIR/50-good"
    chmod +x "$DISPATCHER_DROP_DIR/10-broken" "$DISPATCHER_DROP_DIR/50-good"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    message=$(echo "$output" | jq -r '.systemMessage')
    [ "$message" = "$DISPATCHER_DROP_DIR/10-broken failed (exit 3) and did not check this command" ]
    context=$(echo "$output" | jq -r '.hookSpecificOutput.additionalContext')
    [ "$context" = "from good hook" ]
}

@test "failure: a hook's answer counts whatever its status" {
    create_plugin_hook "test-mp" "guard" 10 \
        'echo "{\"hookSpecificOutput\":{\"additionalContext\":\"answered\"}}"; exit 1'
    enable_plugin "guard" "test-mp"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    context=$(echo "$output" | jq -r '.hookSpecificOutput.additionalContext')
    [ "$context" = "answered" ]
    message=$(echo "$output" | jq -r '.systemMessage')
    [ "$message" = "null" ]
}

# ═══════════════════════════════════════════════════════════════════════
# Caching tests
# ═══════════════════════════════════════════════════════════════════════

@test "cache: second invocation uses cache" {
    create_plugin_hook "test-mp" "cached" 10 \
        'cat > /dev/null; echo "{\"hookSpecificOutput\":{\"additionalContext\":\"cached result\"}}"'
    enable_plugin "cached" "test-mp"

    # First run — builds cache
    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    [ -f "$DISPATCHER_CACHE_FILE" ]

    # Verify cache has a HASH line
    head -1 "$DISPATCHER_CACHE_FILE" | grep -q "^HASH:"

    # Second run — should use cache (same result)
    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    context=$(echo "$output" | jq -r '.hookSpecificOutput.additionalContext')
    [[ "$context" == *"cached result"* ]]
}

@test "cache: invalidated when settings change" {
    create_plugin_hook "test-mp" "cached" 10 \
        'cat > /dev/null; echo "{\"hookSpecificOutput\":{\"additionalContext\":\"should appear\"}}"'

    # First run — plugin not enabled, cache built with no hooks
    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    [ -z "$output" ]

    local old_hash
    old_hash=$(head -1 "$DISPATCHER_CACHE_FILE")

    # Enable the plugin (changes settings.json mtime)
    sleep 1  # Ensure mtime differs
    enable_plugin "cached" "test-mp"

    # Second run — cache should be invalidated, plugin discovered
    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    context=$(echo "$output" | jq -r '.hookSpecificOutput.additionalContext')
    [[ "$context" == *"should appear"* ]]
}

@test "cache: invalidated when a drop dir hook gains or loses its executable bit" {
    printf '#!/usr/bin/env bash\necho %s\n' \
        "'{\"hookSpecificOutput\":{\"additionalContext\":\"from hook\"}}'" \
        > "$DISPATCHER_DROP_DIR/50-hook"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ -z "$output" ]

    chmod +x "$DISPATCHER_DROP_DIR/50-hook"
    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [[ "$output" == *"from hook"* ]]

    chmod -x "$DISPATCHER_DROP_DIR/50-hook"
    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ -z "$output" ]
}

# ═══════════════════════════════════════════════════════════════════════
# Diagnostics tests
# ═══════════════════════════════════════════════════════════════════════

@test "--list shows discovered hooks" {
    create_plugin_hook "test-mp" "guard" 10 'exit 0'
    enable_plugin "guard" "test-mp"

    cat > "$DISPATCHER_DROP_DIR/50-rewrite" <<'HOOK'
#!/usr/bin/env bash
exit 0
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/50-rewrite"

    run uv run python "$DISPATCHER" --list
    [ "$status" -eq 0 ]
    [[ "$output" == *"plugin:guard@test-mp"* ]]
    [[ "$output" == *"drop:50-rewrite"* ]]
    [[ "$output" == *"Marketplace:"* ]]
}

@test "--list shows empty state" {
    run uv run python "$DISPATCHER" --list
    [ "$status" -eq 0 ]
    [[ "$output" == *"(none)"* ]]
}

@test "drop dir: context-only hook output still carries hookEventName" {
    cat > "$DISPATCHER_DROP_DIR/30-context" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"additionalContext":"advisory only"}}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/30-context"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    event=$(echo "$output" | jq -r '.hookSpecificOutput.hookEventName')
    [ "$event" = "PreToolUse" ]
    ctx=$(echo "$output" | jq -r '.hookSpecificOutput.additionalContext')
    [ "$ctx" = "advisory only" ]
}

@test "drop dir: deny passthrough carries hookEventName" {
    cat > "$DISPATCHER_DROP_DIR/10-deny" <<'HOOK'
#!/usr/bin/env bash
cat > /dev/null
echo '{"hookSpecificOutput":{"permissionDecision":"deny"},"systemMessage":"blocked by test"}'
HOOK
    chmod +x "$DISPATCHER_DROP_DIR/10-deny"

    run uv run python "$DISPATCHER" <<< "$SAMPLE_INPUT"
    [ "$status" -eq 0 ]
    event=$(echo "$output" | jq -r '.hookSpecificOutput.hookEventName')
    [ "$event" = "PreToolUse" ]
}
