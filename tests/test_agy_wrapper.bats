#!/usr/bin/env bats

WRAPPER="$BATS_TEST_DIRNAME/../plugins/denubis-plan-and-execute/scripts/agy-wrapper.sh"

setup() {
  export TEST_TMP="$(mktemp -d)"
  # Stub agy binary: records PWD and argv, exits with FAKE_AGY_EXIT_CODE.
  cat > "$TEST_TMP/fake-agy.sh" <<'EOF'
#!/usr/bin/env bash
printf 'PWD=%s\n' "$PWD"
i=0
for arg in "$@"; do
    printf 'ARG[%d]=%s\n' "$i" "$arg"
    i=$((i + 1))
done
exit "${FAKE_AGY_EXIT_CODE:-0}"
EOF
  chmod +x "$TEST_TMP/fake-agy.sh"
  export AGY_REAL_BINARY="$TEST_TMP/fake-agy.sh"

  # Create a git repository with a nested subdirectory
  export REPO_DIR="$TEST_TMP/repo"
  mkdir -p "$REPO_DIR/sub/deep"
  git -C "$REPO_DIR" init -q
  git -C "$REPO_DIR" config user.email "test@example.com"
  git -C "$REPO_DIR" config user.name "Test"
  touch "$REPO_DIR/README.md"
  git -C "$REPO_DIR" add README.md
  git -C "$REPO_DIR" commit -q -m "init"

  # Create a non-git directory
  export NONGIT_DIR="$TEST_TMP/nongit"
  mkdir -p "$NONGIT_DIR"
}

teardown() {
  rm -rf "$TEST_TMP"
}

@test "switches to git root when launched from a nested subdirectory" {
  cd "$REPO_DIR/sub/deep"
  run "$WRAPPER" --mode auto
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = "PWD=$REPO_DIR" ]
  [ "${lines[1]}" = "ARG[0]=--mode" ]
  [ "${lines[2]}" = "ARG[1]=auto" ]
}

@test "stays at git root when already at repo root" {
  cd "$REPO_DIR"
  run "$WRAPPER" -p "hello"
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = "PWD=$REPO_DIR" ]
  [ "${lines[1]}" = "ARG[0]=-p" ]
  [ "${lines[2]}" = "ARG[1]=hello" ]
}

@test "stays in PWD when outside a git repository" {
  cd "$NONGIT_DIR"
  run "$WRAPPER" --continue
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = "PWD=$NONGIT_DIR" ]
  [ "${lines[1]}" = "ARG[0]=--continue" ]
}

@test "switches to worktree root when launched from a git worktree subdirectory" {
  wt_dir="$TEST_TMP/worktree"
  git -C "$REPO_DIR" worktree add -q -b wt-branch "$wt_dir"
  mkdir -p "$wt_dir/nested/dir"

  cd "$wt_dir/nested/dir"
  run "$WRAPPER"
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = "PWD=$wt_dir" ]
}

@test "resolves relative --add-dir and --log-file against original PWD" {
  cd "$REPO_DIR/sub/deep"
  run "$WRAPPER" --add-dir . --add-dir=../sibling --log-file ./run.log --log-file=/tmp/abs.log
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = "PWD=$REPO_DIR" ]
  [ "${lines[1]}" = "ARG[0]=--add-dir" ]
  [ "${lines[2]}" = "ARG[1]=$REPO_DIR/sub/deep" ]
  [ "${lines[3]}" = "ARG[2]=--add-dir=$REPO_DIR/sub/sibling" ]
  [ "${lines[4]}" = "ARG[3]=--log-file" ]
  [ "${lines[5]}" = "ARG[4]=$REPO_DIR/sub/deep/run.log" ]
  [ "${lines[6]}" = "ARG[5]=--log-file=/tmp/abs.log" ]
}

@test "resolves file-backed --settings and --json-schema while keeping inline JSON" {
  echo '{}' > "$REPO_DIR/sub/deep/local-settings.json"
  echo '{}' > "$REPO_DIR/sub/deep/schema.json"

  cd "$REPO_DIR/sub/deep"
  run "$WRAPPER" \
    --settings ./local-settings.json \
    --json-schema=schema.json \
    --settings '{"agentMode":"auto"}'
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = "PWD=$REPO_DIR" ]
  [ "${lines[1]}" = "ARG[0]=--settings" ]
  [ "${lines[2]}" = "ARG[1]=$REPO_DIR/sub/deep/local-settings.json" ]
  [ "${lines[3]}" = "ARG[2]=--json-schema=$REPO_DIR/sub/deep/schema.json" ]
  [ "${lines[4]}" = "ARG[3]=--settings" ]
  [ "${lines[5]}" = 'ARG[4]={"agentMode":"auto"}' ]
}

@test "does not switch directory for management subcommands or --help" {
  cd "$REPO_DIR/sub/deep"
  run "$WRAPPER" plugin validate ./my-plugin
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = "PWD=$REPO_DIR/sub/deep" ]
  [ "${lines[1]}" = "ARG[0]=plugin" ]
  [ "${lines[2]}" = "ARG[1]=validate" ]
  [ "${lines[3]}" = "ARG[2]=./my-plugin" ]

  run "$WRAPPER" --help
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = "PWD=$REPO_DIR/sub/deep" ]
  [ "${lines[1]}" = "ARG[0]=--help" ]
}

@test "respects AGY_NO_GIT_ROOT=1 opt-out" {
  cd "$REPO_DIR/sub/deep"
  AGY_NO_GIT_ROOT=1 run "$WRAPPER" --continue
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = "PWD=$REPO_DIR/sub/deep" ]
}

@test "exits non-zero with helpful error when AGY_REAL_BINARY is missing" {
  AGY_REAL_BINARY="$TEST_TMP/does-not-exist" run "$WRAPPER"
  [ "$status" -eq 1 ]
  [[ "$output" == *"agy binary not found"* ]]
  [[ "$output" == *"AGY_REAL_BINARY"* ]]
}

@test "propagates non-zero exit code from agy" {
  cd "$REPO_DIR/sub/deep"
  FAKE_AGY_EXIT_CODE=42 run "$WRAPPER"
  [ "$status" -eq 42 ]
}
