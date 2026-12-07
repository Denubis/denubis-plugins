# Todo: Any-to-Any Tmux Supervision Loop

All implementation outcomes (O0, O1a, O1b, O2, O3, O4) and live verification gates on `feat/any-to-any-supervision` (`167b9b3e`) + `permission-queue:feat/supervision-daemon` (`5f4e6b5`):

- [x] **Gate 1 (O2 live — 43-col `gpt-6.2-sol` approval, stop, retire):**
  - [x] Live `spawn` (`-C cwd`, detached `codex app-server`), `bind` (with `approval_mandate`), `send` (`confirmed`), `inspect` (live `item/commandExecution/requestApproval` via persistent `CodexSocketWatcher`), `approve` (`accept` + `audit_id` + `post_approval_message`), `stop` event on `turn/completed`, and `retire` (`GATE1_LIVE_ALL_PASSED_OK`).
- [x] **Gate 2 (O3 live — `agy 1.5.25` hooks & Decision 1 `wait --once` fallback):**
  - [x] Live `SessionStart` & `Stop` hooks registered `agy` presence and recorded `stop` events; `AgyAdapter.approve()` refused cleanly per ADR 0012 (`GATE2_LIVE_AGY_HOOKS_OK`).
  - [x] Empirical finding: `agy 1.5.25` omits `ANTIGRAVITY_LS_ADDRESS` / `ANTIGRAVITY_CSRF_TOKEN` from hooks; implemented Decision 1's documented `wait_event` RPC and `supervision-ctl wait --once --edge-id <id>` fallback (`167b9b3e`).
- [x] **Gate 3 (O4 live — Claude `2.1.332` hooks & messaging socket):**
  - [x] Live `SessionStart` registered `session_id` + `$CLAUDE_CODE_MESSAGING_SOCKET`, `ClaudeAdapter.send()` delivered (`priority: "later"`), `supervision-claude.py` recorded live `stop` event, `ClaudeAdapter.compact()` refused cleanly (`GATE3_LIVE_CLAUDE_ALL_PASSED_OK`).
  - Note: live held `PermissionRequest` (`allow`/`deny`) and `claude_state` retirement on native pane `Yes` are verified in unit/integration tests; live interactive pane-Yes confirmation remains part of Human UAT below.
- [x] **Gate 4a (Fresh independent verifier & host gates on `167b9b3e`):**
  - [x] Fresh `fresh-surface-verifier` (`5d56d95a`): **PASS** (`815 passed, 1 skipped`, `ruff`/`complexipy <= 15`/`ty` green, 14 MCP tools `<= 55` chars, `SKILL.md` 9,392 bytes `< 24,000`, `0` `capture-pane` hits, stdlib-only isolation clean).
  - [x] Host gates: live Postgres 18.7 (`4/4`), `claude plugin validate --strict` (Passed), `agy plugin validate` (0 skill/hook/MCP-name errors), `check_durable_records.py` (exit 0), full repo pre-commit `pytest` (Passed).
- [ ] **Gate 4b (Human UAT sign-off, branch normalisation, & human-authorised merge):**
  - [ ] Brian signs off on final UAT.
  - [ ] Normalise `feat/any-to-any-supervision` (`git reset --soft main && git commit ...`, `BEFORE_TREE == AFTER_TREE`), hand Brian `/denubis-plan-and-execute:merge-to-main feat/any-to-any-supervision`, and flip `permission-queue/pyproject.toml` `[tool.uv.sources]` back to `../brian-ed3d-plugins/plugins/denubis-external-agents` after merge.
