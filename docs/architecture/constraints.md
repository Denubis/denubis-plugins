# Quality Constraints

Repository-wide and cross-plugin limits on `brian-ed3d-plugins`, and how each is verified.
[`AGENTS.md`](../../AGENTS.md) owns the contributor rules; where a rule lives there, the
row here names it and gives only its verification. A plugin's internal invariants live in
that plugin's docstrings, tests, and `README.md`.

## Repository integrity

| Constraint | Requirement | Verification |
|---|---|---|
| Version sync | `AGENTS.md`, "Version sync". | `tests/test_marketplace_sync.py`, `tests/test_codex_marketplace.py`, and `tests/test_antigravity_plugins.py` check the manifests and catalogues. The `CHANGELOG.md` entry is checked in release review. |
| Per-plugin scope | `AGENTS.md`, "Single-concern plugins". The mixed bundles are `denubis-plan-and-execute` and `denubis-external-agents`. | Directory and manifest review per release. |
| Plugin and skill manifest shape | Plugin descriptions, skill descriptions, frontmatter YAML, and references between skill files follow the repository's shape rules. Every link in a plugin's Markdown works from an installed copy. | `tests/test_skill_descriptions.py`, `tests/test_skill_frontmatter_yaml.py`, `tests/test_skill_reference_integrity.py`, `tests/test_packaged_links.py`, `tests/test_antigravity_plugins.py`, and `claude plugin validate . --strict`. |
| Commands in skills | No program sets a variable for the plugin's folder in the shell that a model uses. Claude Code replaces `${CLAUDE_PLUGIN_ROOT}` by the folder in a skill, a slash command or an agent as it loads the text, but not in a skill's references, and Codex replaces it nowhere. So a skill writes `<skill-dir>` for its own folder and says once what that stands for; its references point there. Only a slash command or an agent may write the variable. | `tests/test_skill_command_blocks.py` checks that every plugin file which a skill, a reference, a command or an agent names in this way exists, that no loaded text explains the variable, which the model would read as one computer's folder, and that no Bash block needs a variable that nobody sets. |
| Durable-record citations | A durable record cites nothing that a fresh checkout lacks because it sits in a worktree, an exchange directory, or an ignored path (ADR 0042, ADR 0043). | `plugins/denubis-git-commit/scripts/check_durable_records.py`, run by the commit skill, blocks these. It reports an absent path without blocking. Tests: `tests/test_commit_durable_records.py`. |
| Links in the documentation | Every relative link and heading anchor in `docs/` and in the Markdown files at the repository root leads somewhere. | `tests/test_skill_reference_integrity.py`. |

## Python runtime

| Constraint | Requirement | Verification |
|---|---|---|
| Python floor | `AGENTS.md`, "Runtime and tooling". A PEP 723 `requires-python` declaration must match the syntax its script uses. | `pyproject.toml` `requires-python` and `[tool.ruff]` `target-version`. |
| Older-floor scripts and the formatter | `ruff format` runs at the 3.14 target and silently rewrites `except (A, B):` into the parenthesis-free form, which is a `SyntaxError` below 3.14. A script declaring an older floor, and any module it imports, is listed in `[tool.ruff.per-file-target-version]` or catches one exception per clause. | That table in `pyproject.toml` lists the affected files. |
| Hook launcher contract | A Python hook under `plugins/*/hooks/*.py` declares a PEP 723 block with `requires-python = ">=3.14"`, its dependencies, and `[tool.ty.environment] python-version = "3.14"`. It launches through `uv run --project "${CLAUDE_PLUGIN_ROOT}"` (`"${PLUGIN_ROOT}"` in Codex) with `--script --python '>=3.14' --no-project`, so uv supplies the interpreter on Linux and macOS and the hook may import plugin packages. A preflight reports a missing `uv`, and Claude's launcher reports a hook that uv could not start. A `hooks/pretooluse-bash.sh` holds the same `uv run` line, with `$PLUGIN_ROOT` taken from its own path, and no report of its own: the dispatcher that starts it [reports a hook that fails](../../plugins/denubis-hook-pretooluse-dispatcher/README.md#when-a-hook-fails). tmux starts `branch-strip.sh` of `denubis-hook-branch-bg`, which holds the same line and shows a missing `uv` in the strip. There is no fallback to a bare `python3` (ADR 0038, ADR 0046). | `tests/test_hook_uv_script_contract.py`, `tests/test_hook_launcher_cwd_independence.py`, `tests/test_hook_launcher_failure_report.py`, `tests/test_branch_strip.py`, and `tests/test_dispatcher.bats`. |
| Codex tool servers | Codex starts a plugin's MCP server without `PLUGIN_ROOT`, in the session's folder and with a short list of variables (observed on 0.179.0). So its entry sets `"cwd": "."`, uses no variable, and names in `env_vars` whatever else the server needs. It starts through `uv tool run --from .`, because `uv run` writes a `uv.lock` into the plugin, and Codex then withdraws its approval of the plugin's hooks. | `tests/test_codex_marketplace.py`; the test that starts the servers needs `DENUBIS_LIVE_TESTS=1`. |

## Hook boundaries

| Constraint | Requirement | Verification |
|---|---|---|
| Instruction delivery | No plugin in `.claude-plugin/marketplace.json` registers a `UserPromptSubmit` settings hook. No mod delivers text through `prompt.compose`, `prompt.submit`, or `session.append` unless `PERMITTED_MOD_DELIVERIES` lists it with the human ruling that allows it (ADR 0051). The Codex-only `denubis-hook-carry-on` is outside this check and registers `UserPromptSubmit`. | `tests/test_instruction_delivery.py`. |
| Fork isolation | The guard denies a `gh` command that names a repository other than the allowed one, and does nothing with neither `ALLOWED_GH_REPO` nor an `origin`. Its [README](../../plugins/denubis-hook-gh-fork-guard/README.md) lists where it looks and what it does not read. | `plugins/denubis-hook-gh-fork-guard/hooks/gh-fork-guard.py` and `tests/test_gh_fork_guard.py`. No test covers the case with no allowed repository. |
| Concrete code-write violations | JavaScript injection in E2E, Playwright, or integration tests and `metadata.create_all()` outside Alembic version files are denied before a `Write`, `Edit`, or `apply_patch` call. Code written by a shell command is not inspected. Word patterns that depend on context are not treated as violations. | `plugins/denubis-hook-code-quality-guard/hooks/code-quality-guard.py` and `tests/test_code_quality_guard.py`. |

## Workspace and process

| Constraint | Requirement | Verification |
|---|---|---|
| Workspace test collection | One root `pytest` run collects every configured testpath, across the root project and all workspace members. No plugin `tests/` directory directly holds an `__init__.py`, which would make pytest need extra `sys.path` setup. | The `pytest` hook in `.pre-commit-config.yaml`, and `testpaths` in `pyproject.toml`. |
| Lint, type, and complexity gate | Findings in the files being committed block the commit; findings elsewhere warn unless `LINT_STRICT=1`. PEP 723 scripts and workspace members carry the root lint standards (ADR 0032). | `scripts/lint.sh` and the `lint-report` hook in `.pre-commit-config.yaml`. |
| Checks for other languages | Each plugin's TypeScript tests, `shellcheck` on every tracked shell script, and every bats suite pass. No bats assertion is one that can never fail (`shellcheck` codes SC2314 and SC2315). A missing tool is a failure. A bats suite names each script it covers, or the script's folder, by repository path, because the commit hook finds a changed script's suites by those names. | The `lint-other` hook in `.pre-commit-config.yaml` runs the checks that the staged TypeScript, shell, and bats files need. `scripts/lint.sh --other`, run by hand, covers the whole tree. `tests/test_lint_report.py` fails for a suite that names nothing. |
| Workflow evidence | Design precedes implementation planning. Features and fixes start from a failing test, and failing tests are never deleted to pass. Completion rests on acceptance-criterion coverage, tests, operational checks, and irreducible human UAT; model review produces leads, and the proposer never verifies its own work (ADR [2026-11-08-bbs-proposer-never-verifies](decisions/2026-11-08-bbs-proposer-never-verifies.md)). | The `denubis-plan-and-execute` skills carry these as procedure, which is not mechanical enforcement. Evidence comes from the repository, tests, tools, or the human at each boundary, and from `tests/skill-evals/plan-and-execute/`. |

## Crash-recovery liveness contract

Two plugins share this contract. The wrapper and hook in `denubis-plan-and-execute` write
a marker, `<wrapper-pid>.live`, in `~/.claude/run/` (override: `CRASH_RECOVERY_RUN_DIR`).
`denubis-crash-recovery` reads it. The reader's own rules are in its docstrings and in
[its database page](../../plugins/denubis-crash-recovery/docs/database.md).

The two plugins can drift apart. After changing the marker on either side, run
`tests/test_claude_wrapper_liveness.bats`: its “seam” tests pass a marker the wrapper wrote
through a real scan. The commit hook runs it when the wrapper or the suite changes, not when the
Python reader does.

| Constraint | Requirement | Verification |
|---|---|---|
| Writer-side liveness lifecycle | At startup `claude-wrapper.sh` writes the marker atomically (temporary file, then `mv`). The keys are `cwd`, `started`, and `boot_id`, plus `session_id` and `start_time` when known; command-line arguments are never recorded. The wrapper removes the marker when `claude` exits 0 or 130, before the transcript-archive prompt, and keeps it as crash evidence on any other exit. It inspects the exit status rather than using `trap EXIT`, so a killed `claude` leaves the marker. The wrapper does not check the filesystem type; the reader refuses network and FUSE filesystems, and accepts overlayfs and any type it cannot detect. | `tests/test_claude_wrapper_liveness.bats` for the writer; `plugins/denubis-crash-recovery/scripts/crash_recovery/tests/test_liveness.py` in the crash-recovery package for the reader. |
| Live-transcript marker maintenance | The marker's `session_id=` line names the live transcript, not the one at launch. The `SessionStart` hook `update-live-marker.py` rewrites only that line, never blocks session start, and never touches a marker the wrapper did not create (ADR [0003](decisions/0003-marker-tracks-live-transcript-via-sessionstart-hook.md)). | `tests/test_update_live_marker.bats`, and the `CR_LIVE_FILE` test in `tests/test_claude_wrapper_liveness.bats`. No unit test proves the whole path from `/clear` through a crash to triage; `docs/implementation-plans/2026-06-12-crash-detection/uat-requirements.md` holds that human check. |
| Wrapper exit-code capture + transcript-archive gate | The wrapper captures the `claude` exit status with `\|\| EXIT_CODE=$?` and a default of 0, because `set -euo pipefail` would otherwise abort before the marker cleanup. The transcript-archive prompt runs only after exit 0 (ADR [0001](decisions/0001-wrapper-exit-code-capture-under-set-e.md)). A failed archive prints a warning and does not change the exit code. | The AC5.5, M1, and archive tests in `tests/test_claude_wrapper_liveness.bats`. |
| Bats env-var contract | Tests that run `claude-wrapper.sh` set `CLAUDE_REAL_BINARY` to replace the Claude binary. `REAL_CLAUDE` is a variable inside the wrapper, not a setting (ADR [0002](decisions/0002-bats-tests-use-claude-real-binary-env-var.md)). | Every test in `tests/test_claude_wrapper_liveness.bats`. |
| Session-type re-sampling | `crash_recovery.jsonl._REAL_TYPES` lists the top-level JSONL `type` values that count as session content, and it goes stale as Claude Code adds types. At each Claude Code minor-version bump, re-sample real main-session JSONLs; if a new content type appears, update `_REAL_TYPES` and add a regression fixture. | No test can detect this: the trigger is an outside release. A missed type shows up as sessions whose tail the classifier does not recognise. |
