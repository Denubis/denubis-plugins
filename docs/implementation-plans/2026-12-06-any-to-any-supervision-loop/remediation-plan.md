# Remediation & Live Verification Plan: Any-to-Any Tmux Supervision Loop

- **Branch / Worktree:** `feat/any-to-any-supervision` in `/home/brian/people/Brian/brian-ed3d-plugins/.worktrees/any-to-any-supervision` (sibling `permission-queue:feat/supervision-daemon`)
- **Trigger:** UAT review identified three unresolved gaps:
  1. `agy` keeps re-prompting for permission on `denubis-external-agents_sup` MCP tools even after Brian grants `"for this session"` approval.
  2. Only 4 narrow live probes were run; the full 3×3 supervisor × supervisee matrix and several per-harness live capabilities (`AgyAdapter.send()`, `wait --once` live wake, Claude live held `PermissionRequest` + native pane-`Yes` retirement, Codex `decline`/`steer`/`interrupt`/`compact`/`new`) have not been verified live.
  3. The `815`-test pytest suite is mocked/in-process (except 1 live Postgres schema test), while the live probes lived only as ephemeral scratch scripts.

---

## Phase 1 — Diagnose & Fix `agy` MCP `"for this session"` Approval Failure

**Goal:** Identify the exact cause of repeated MCP permission prompts in `agy` after `"for this session"` is selected, fix our side (or document exact reproduction + working allow-list/hook fix if it is an `agy` binary issue), and verify live that a second call does not re-prompt.

**Steps:**
1. **Investigate root cause (no guessing):**
   - Check whether any active `PreToolUse` hook (e.g. `~/.gemini/config/hooks.json` / `agy_approver.py`) intercepts `call_mcp_tool` and returns `ask` (which overrides session-level `allow` under `Deny > Ask > Allow`).
   - Check `supervision-mcp` process lifecycle and stderr logs to rule out process restarts/disconnects between calls.
   - Check how `agy 1.5.25` matches `"for this session"` approvals on `call_mcp_tool` (server name, tool name, arguments, and MCP tool `annotations` such as `readOnlyHint`).
2. **Implement fix:**
   - Add accurate MCP tool `annotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) to all 14 tools in `plugins/denubis-external-agents/src/denubis_supervision/mcp_server.py` (with unit tests).
   - Apply the root-cause fix (in `mcp_server.py`, `mcp_config.json`, or documented `agy` permission/hook config depending on step 1's finding).
3. **Live verification:**
   - In a live `agy` session, grant `"for this session"` on a `denubis-external-agents_sup` tool and invoke it again; confirm the second call executes with **zero** permission prompt.

---

## Phase 2 — Live Verification of Remaining Per-Harness Capabilities

Run real tmux panes in `/tmp` (against a live `supervision-daemon` backed by **real Postgres 18.7**, never `InMemoryStore`) to close every capability currently only covered by mocks:

1. **Codex `0.172.0` (`gpt-6.2-sol`):**
   - Live `decline` on a real `item/commandExecution/requestApproval`.
   - Live stale-retry refusal after an approval is already settled.
   - Live `steer` mid-turn, `interrupt` mid-turn, `compact`, and `new` (fresh session in same pane).
2. **Antigravity `agy 1.5.25`:**
   - Live `AgyAdapter.spawn()` and `AgyAdapter.send()` (delivering a real turn to a live `agy` worker pane).
   - Live `AgyAdapter.interrupt()` (`Esc` on an active turn).
   - Live `supervision-ctl wait --once --edge-id <id>` running as a background task in a real `agy` supervisor, waking automatically when a worker emits `permission_request` and `stop` (zero polling).
3. **Claude Code `2.1.332`:**
   - Live `ClaudeAdapter.spawn()` (`--disallowed-tools AskUserQuestion`), mid-turn `steer`, and `interrupt` (`Esc`).
   - Live held `PermissionRequest` (`allow` and `deny`) on an outside-checkout command via `HeldPermissionCoordinator` + `supervision_approve`.
   - Live native pane-`Yes` retirement: trigger a real `PermissionRequest`, answer `Yes` in the pane, confirm `claude_state` retires the held request immediately and a subsequent request remains answerable.

Any defect exposed live is fixed in code with a unit regression test and re-run live until green.

---

## Phase 3 — Live 3×3 Supervisor × Supervisee Matrix (Real Postgres 18.7)

Exercise all **9** live pairings on real tmux panes against a live `supervision-daemon` + Postgres 18.7, recording real `edge_id`, `dispatch_id`, `event_id`, and `audit_id` rows from Postgres and confirming clean pane teardown:

| Supervisor \ Supervisee | **Codex (`0.172.0`)** | **Claude (`2.1.332`)** | **`agy` (`1.5.25`)** |
|---|---|---|---|
| **`agy`** | MCP `spawn`→`bind`→`send`→`inspect`→`approve`→`wait --once`→`retire` | MCP `spawn`/`bind`→`send`→held `PermissionRequest` `approve`→`stop`→`retire` | MCP `bind`→`send`→`stop`→`approve` refused (same-family & ADR 0012) |
| **Claude** | MCP/CLI `bind`→`send`→`inspect`→`approve`→`stop`→`retire` | Same-family `bind`→`send`→`stop`→`approval_mandate` refused (ADR 0011) | `bind`→`send`→`stop`→`approve` refused |
| **Codex** | Same-family `bind`→`send`→`stop`→`approval_mandate` refused (ADR 0011) | MCP/CLI `bind`→`send`→held `PermissionRequest` `approve`→`stop` | `bind`→`send`→`stop`→`approve` refused |

Also verify live `supervision_review_pass` from each supervisor harness (`agy`, `claude`, `codex`) confirming same-harness refusal and cross-model quote-provenance enforcement.

---

## Phase 4 — Version-Controlled Opt-In Live Test Suite

- Keep default `uv run pytest` fast, offline, and deterministic (mocked/in-process unit tests + live Postgres schema test).
- Move the live harness & 3×3 matrix checks out of ephemeral scratch scripts into an opt-in pytest module (`tests/test_supervision_live_matrix.py`, gated by `DENUBIS_LIVE_TESTS=1` / `-m live`) so live tests are repeatable and clearly separated from mocked unit tests.
- Always report mocked unit test counts and live test counts **separately**.

---

## Phase 5 — Fresh Independent Verification & Human UAT

1. Run a fresh independent verifier on the final commit (mocked unit suite, live Postgres schema test, `ruff`/`complexipy <= 15`/`ty`, `claude plugin validate --strict`, `agy plugin validate`, `check_durable_records.py`) alongside the recorded Phase 1–3 live matrix results.
2. Present Brian with the 3 real-task UAT scenarios from `plan.md` (including confirming MCP `"for this session"` works cleanly in his `agy` session).
3. Only after Brian's UAT sign-off: normalise `feat/any-to-any-supervision` (`BEFORE_TREE == AFTER_TREE`) and hand over `/denubis-plan-and-execute:merge-to-main feat/any-to-any-supervision`.
