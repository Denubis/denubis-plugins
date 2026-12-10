# Remediation & Live Verification Plan (v4 — Post 3-Platform Probes & Dual Cross-Checks)

- **Amended design:** [2026-12-04-any-to-any-supervision-loop.md](../../design-plans/2026-12-04-any-to-any-supervision-loop.md) (revised `2026-12-09`)
- **Branch / Worktree:** `feat/any-to-any-supervision` (`167b9b3e`, isolated feature worktree) + sibling `permission-queue:feat/supervision-daemon` (`5f4e6b5`)
- **Cross-checks & live probes folded in:**
  - [2026-12-07-sol-critical-peer-review.md](./2026-12-07-sol-critical-peer-review.md) (`codex` / `gpt-6.2-sol`, `xhigh`)
  - [2026-12-08-claude-design-crosscheck.md](./2026-12-08-claude-design-crosscheck.md) (`claude-fable-5-2`)
  - [2026-12-08-codex-design-crosscheck.md](./2026-12-08-codex-design-crosscheck.md) (`codex` / `gpt-6.2-sol`, `xhigh`)
  - Live probes in [worklog.md](./worklog.md): `agy 1.5.25` (`U1`, `U2`, `U3a/b/c`, `U4`, `U4b`), `codex 0.172.0` (`X1`, `X1b`), `claude 2.1.332` (`C1a/b/c`, `C2`).
- **Human rulings (`72fff05e` lines `921`, `1008`, `1024`, `1041`, `1043`, `1047`, `1054`, `1060`, `1062`, `1106`):**
  1. Ship `codexw` wrapper (matching `claudew`/`agyw`) so hand-launched Codex supervisors attach to a daemon-known `app-server` (publishing `(endpoint, thread_id, pane_id)` and owning cleanup) and receive automatic idle wakes.
  2. AC-13 escalation after 3 consecutive valid mismatch rejections (one per reviewed revision in a lineage) writes an open-question ticket to the project open-questions file resolved via `git --git-common-dir` (ADR 0005, moving to an ADR once settled) **and** prints/notifies in the supervisor pane.
  3. Support individually `--include-confirmed` external paths outside `source_root` in `review-pass` now (verified against staged bytes first, then persisting canonical source paths + staged-to-source map in the durable return before `/tmp` teardown).
  4. Use side-by-side (`-h`) tmux splits in `tmux.py` and keep pane cleanup strict (testing both 43-col measured worker pane width and 43-col phone window width separately).
  5. **One existing `approver` line + thin ADR 0012:50 intake wrapper + server-only `agy` `input_guard` (`L1106`):** Wrap `~/.gemini/config/hooks.json` `agy_approver.py` with a thin pass-through intake wrapper (leaving `agy_approver.py` untouched, forwarding exact stdout to `agy`, never pre-emptively denying out-of-scope calls, and reporting `(conversation_id, tool_call_id, effective_decision, rewritten_args)` to the daemon; missing/ambiguous decisions never confer auto-allow). Residual ~50 ms pre-send race on `agy` `input_guard` accepted by Brian (`L1106`), mitigated by re-checking the open dialog immediately before `send-keys` and confirming settlement via `PostToolUse` before writing `approval_audit`. Wire `permission-queue/board.py` handoff for escalated `agy` occurrences and amend ADR 0012 alongside ADR 0040 and `2026-12-06-bbs-any-to-any-supervision-core.md`.

---

## Step 1 — Design Amendment & Dual Cross-Check (COMPLETED `2026-12-09`)

All empirical unknowns across `agy 1.5.25`, `codex 0.172.0`, and `claude 2.1.332` are live-probed with positive controls, both independent cross-checks are provenance-verified, and all findings + human rulings are folded into [2026-12-04-any-to-any-supervision-loop.md](../../design-plans/2026-12-04-any-to-any-supervision-loop.md).

---

## Step 2 — Code Repairs & Regression Tests (7 Bounded Work Packages)

Every package adds behavioural + real-Postgres regression tests before moving on. **Do not remove `mcp_config.json` from the `agy` plugin until Step 2.3's live CLI cutover is verified against the running daemon.**

### 2.1 PostgreSQL 18.7 Presence Lookup, Local DB Provisioning, & Fail-Closed Daemon
- Fix `PostgresStore.find_active_presence()` (`service.py:586–603`) to cast **both** untyped null checks as `::text` (`(%s::text IS NOT NULL AND vendor_session_id = %s) OR (%s::text IS NOT NULL AND tmux_pane = %s)` — `tmux_pane` is `TEXT`, never `bigint`).
- Test vendor-only, pane-only, and combined lookups via the real RPC against a migrated throwaway schema using the ADR 0026 **app role** (after owner-role migration).
- Provision and migrate local `agent_record` database (with owner/app/reader roles per ADR 0026).
- Make both the packaged `supervision-daemon` (unless explicit `--in-memory` test flag is passed) and `permission-queue-supervision-daemon` **fail closed** if PostgreSQL is unreachable — never silently fall back to `InMemoryStore`.

### 2.2 Single-Owner Multi-Client `/tmp` Unix Socket & Shared Resolver
- Add one shared `default_socket_path()` resolver (`/tmp/denubis-supervision-<uid>/hub.sock`, overrideable via `DENUBIS_SUPERVISION_SOCKET`) used identically by `client.py`, `daemon.py`, all hooks, `permission-queue/src/permission_queue/supervision_daemon.py`, and `permission-queue/systemd/denubis-supervision.service`.
- In `daemon.py`: `lstat`-verify socket parent directory ownership (`uid`) and mode (`0700`, non-symlink), acquire an exclusive `flock` lockfile **before** calling `start_daemon_epoch()` or touching the socket pathname, reclaim only a verified stale socket, and on shutdown remove only the listener owned by the exiting daemon.
- Test: two concurrent clients, refused second daemon without mutating `daemon_epoch` or unlinking the live socket, and clean recovery after abrupt exit.

### 2.3 Full `supervision-ctl` CLI Parity, `agy` Auto-Registration Upsert, `agy` `PreToolUse`/`PostToolUse`, `codexw`, & `-h` Tmux Layout
- **CLI parity (`cli.py`):** Add all missing verbs (`register`, `spawn`, `new`, `steer`, `interrupt`, `approve`, `compact`, `review-result`), caller auto-discovery (`ANTIGRAVITY_CONVERSATION_ID`, `CODEX_THREAD_ID`, `TMUX_PANE`), and `--approval-mandate` arguments on `bind`.
- **Upsert presence & daemon CSRF capture (`service.py`, `daemon.py`):** Upsert by `(tmux_server_pid, tmux_pane, vendor_session_id)` onto the existing live presence (never minting duplicate rows on every call); capture `ANTIGRAVITY_CSRF_TOKEN` in daemon middleware across **all** RPCs (never storing it in Postgres or logs) and store `ANTIGRAVITY_PROJECT_ID` alongside `ANTIGRAVITY_LS_ADDRESS`.
- **Option A `agy` worker bootstrap (`adapters/agy.py`):** Launch via `tmux split-window -h -c <cwd>` (git workspace) with `agy --add-dir <cwd> --prompt-interactive "<one-line uv run --project <plugin> --no-sync --offline supervision-ctl register>"`, scrubbing inherited `ANTIGRAVITY_*` env vars, and gate `bind`/`send` on endpoint+token readiness.
- **`agy` `PreToolUse` + `PostToolUse` hooks & server-only `input_guard` bridge (`hooks.json`, `scripts/agy_hook.py`, `adapters/agy.py`, `permission-queue`):** Instant no-op `{}` for unbound sessions; for actively bound `agy` supervisees, `PreToolUse` sends exact structured `(tool_id, tool_name, tool_args)` to `supervision-daemon` before any native popup, and `PostToolUse` clears `tool_id`. While `tool_id` is open, `supervision-daemon` (never an AI) confirms `agy`'s native dialog (`1. Yes` / `2. No`) is open: (1) if existing `agy_approver.py` already returned `allow` for that call, the server presses single-action `1` directly via atomic 6-field `input_guard` (`permission-queue/tmux_source.py`, zero AI turns); (2) if `agy_approver.py` returned `ask` and the call is inside an active cross-family mandate (`cwd_root`, `expires_at`), the daemon wakes the driving AI supervisor once → supervisor calls `inspect` + `approve` in one turn → server executes single-action `1` or `Escape`/`2` via `input_guard` and writes `approval_audit`; (3) if outside `cwd_root`, expired, no mandate, or wider implications, it escalates straight to Brian on `permission-queue` (answered via `input_guard`). Refuse `input_guard` if `tool_id` cleared, dialog closed, process changed, or `synchronize-panes` is on.
- **`tmux.py` layout:** Switch `split_window` to side-by-side (`-h`) by default.
- **`codexw` wrapper:** Add `codexw` console entry / wrapper launching hand-opened Codex sessions attached to a daemon-known private `0700` `app-server` socket and registering their presence + endpoint so idle Codex supervisors wake automatically.
- **Exact `agy` launcher in `SKILL.md` (`<24,000` bytes):** Document `uv run --project /home/brian/.gemini/config/plugins/denubis-external-agents --no-sync --offline supervision-ctl <verb>`, verify live across 5 verbs and 2 turns under real `agy_approver.py`, and **only then** remove `mcp_config.json` from `plugins/denubis-external-agents/` and update `tests/test_antigravity_plugins.py`.

### 2.4 Unified Wake Push & Claude Held `PermissionRequest` Lifecycle
- **Unified exclusive-claim wake delivery (`service.py`):** Implement one per-event delivery state machine shared by push (`_push_wake_for_event`) and `Stop` pull (`record_event`), with idle/readiness check, atomic claim (`delivered_to_supervisor_at` set only on acknowledged delivery so push + Stop pull can never double-deliver), and an observable failure record when a recipient is stale/unreachable. Surface `"wake_delivery": "manual_wait_required"` on `send` if a supervisor has no push-wake endpoint.
- **Claude held `PermissionRequest` (`hooks/supervision-claude.py`, `service.py`, `adapters/claude.py`, `permission-queue`):** Wire `PermissionRequest` to a holding daemon RPC (`hold_permission_request`) backed by `HeldPermissionCoordinator` so `approve` settles live Claude prompts (`allow`/`deny`). Wire `PostToolUse`, `PostToolUseFailure`, and `claude_state` (`state != "blocked"`) to immediately retire the held request on native pane `Yes` **and** native `No`/Escape, leaving a second identical request answerable.

### 2.5 Codex `64 MiB` Frame Cap, `new` Rebinding, Scope & Audit Hygiene, & Durable `retire` Ownership
- Raise `CodexRpcWire._MAX_FRAME` and `_MAX_MESSAGE` from `1 MiB`/`4 MiB` to `64 MiB` (`adapters/codex.py:424,443`).
- On `new`, persist the newly loaded `thread_id` (`vendor_session_id`) on the bound presence and move `CodexSocketWatcher` to the new thread.
- Tighten Codex `approve` scope check (`adapters/codex.py:609`) to inspect command target paths (not only `params.get("cwd")`) against `cwd_root`, escalating when outside or undetermined.
- Require a **provider-confirmed** decision before writing any `accept`/`decline` row to `approval_audit` (refusing missing-endpoint or unsupported `agy` `allow` with zero false audit rows).
- Persist daemon-spawned Codex `app-server` PID/socket ownership so `retire` cleans up panes/processes/sockets across daemon restarts and reports partial cleanup errors truthfully instead of swallowing exceptions.
- Handle slow new-worktree Codex boot cleanly in `spawn` (extended readiness wait + explicit `"booting"` status rather than immediate `thread_id: null`).

### 2.6 Async Bound `review-pass`, Strict Line-Number Quote Provenance, External `--include-confirmed`, & Post-Retirement Read
- Persist a durable review-pass result record keyed by `dispatch_id` containing structured `findings` (`path`, `line`, `quote`), provenance status, and raw summary **before** tearing down the edge/pane/`/tmp` staging.
- Make `review-pass` initialise the `/tmp` staged copy as a self-contained git workspace (`git init -q`) so `agy` reviewers stay confined wholly inside `/tmp`, return `{pass_id, edge_id, dispatch_id}` promptly (with staging/boot bounded cleanly and independent of model inference), and add structured `findings` (`path`, `line`, `quote`) to CLI and MCP `return` schemas across all 3 harnesses with one idempotent per-`dispatch_id` terminal transition (explicit non-`ok` states for missing return, refusal, crash, or restart).
- For `agy` reviewers: spawn side-by-side (`-h`) with `--add-dir <staging> --settings '{"permissions":{"deny":["write_file(*)","edit_file(*)"]}}' --prompt-interactive` plus a mechanical shell-write boundary allowing only `register`/`return` (negatively tested for both file and shell writes), exclude bootstrap `Stop` until the review dispatch is confirmed, and enforce role-scoped hub permissions bound to that exact `dispatch_id` (refusing unresolved control callers and unrelated dispatches).
- Fix `verify_quote_provenance` (`review_pass.py:238–321`) to check **exact claimed `path` + exact claimed `line` + verbatim `quote`** against staged bytes first, then persist canonical source paths + staged-to-source map inside the durable return before `/tmp` teardown, with three explicit outcomes: `verified`, `no_findings` (explicit empty `findings: []`), and `unverified` (never `ok` on `provenance=None`).
- Support individually `--include-confirmed` external paths outside `source_root` (staged under `/tmp/<staging>/_external/` with an explicit locator map back to the original paths).
- Allow read-only `inspect` / `review-result` on retired edges keyed by `dispatch_id` or `edge_id` so woken supervisors always retrieve verified results after teardown.

### 2.7 Review Gate (`AC-13`), Restart Isolation (`AC-11`), ADR Amendments (`AC-12`), & Gated Live Schema Tests
- Verify `artifact_manifest_sha256` against current on-disk files on `supervision-ctl review` (refusing release if files changed since `Stop`).
- Require resolvable mismatch evidence for `changes_requested` (refusing invented non-empty text or irrelevant citations without advancing count), count one accepted rejection per reviewed revision in a lineage, and on the 3rd valid rejection durably set `halted`, resolve the project open-questions file via `git --git-common-dir` (ADR 0005), append one actionable open-question ticket, and emit a supervisor pane escalation notice.
- Tie supervisor instance authority and expiry to actual lifecycle (`ADR 0039`): carry real human command ref in `granted_by`, retire previous supervisor instance on replacement `SessionStart` **and** detect supervisor/worker pane closure to retire owned edges/resources cleanly while preserving other supervisors' panes (`AC-11`).
- Reconcile single worker presence on `spawn` + `SessionStart` for all three harnesses (Claude, Codex, `agy`) and add `CODEX_THREAD_ID` + standalone Codex presence registration.
- Propose ADR amendments updating `2026-12-06-bbs-any-to-any-supervision-core.md`, ADR `0012` (server-side `agy` `input_guard` bridge), and ADR `0040` (`AC-12`) for Brian's approval.
- Explicitly gate live PostgreSQL tests in `tests/test_supervision_schema.py` behind `DENUBIS_LIVE_TESTS=1` so default `uv run pytest` is 100% host-independent.

---

## Step 3 — Live Per-Harness Proofs (Real Tmux Panes + Real PostgreSQL 18.7)

Run against a restarted `permission-queue-supervision-daemon` on real PostgreSQL 18.7 (failing setup if `InMemoryStore` is active; proving rows in `agent_record` via SQL under the app/reader role):
1. **Codex `0.172.0` (`gpt-6.2-sol`, 43-col + `codexw`):** `spawn`, `bind`, `send`, live `approve` (`accept`, `decline`, stale-retry refusal, in-root `cwd` targeting outside path refused), `steer`, `interrupt`, `compact`, `new` + follow-up `send`/`Stop` on new thread, `tail` on a >1 MiB turn, `codexw` automatic idle wake, and `retire` verifying pane/process/socket gone.
2. **Claude `2.1.332`:** `spawn` (`--disallowed-tools AskUserQuestion`), `bind`, `send`, `steer`, `interrupt`, live held `PermissionRequest` (`allow`, `deny`, outside-checkout refusal), live native pane `Yes` **and** `No`/Escape retirement followed by a second identical answerable request, and automatic idle wake of a Claude supervisor.
3. **`agy 1.5.25` (43-col):** Zero-prompt sandboxed `uv run --project <installed-plugin> --no-sync --offline supervision-ctl` across 5 verbs and 2 turns; automatic single-turn idle wake of an `agy` supervisor on **both** a live Codex `permission_request` (*before* human answers) and a live `stop` (plus fixed-pointer prompt-injection check `AC-10`); Option A `→ agy` worker dispatch + `steer` + `interrupt`; server-side `agy` approval bridge at **43 columns** (`PreToolUse` + server dialog confirm + atomic 6-field `input_guard` single-action `1`/`Escape` — testing both existing-`approver`-`allow` zero-AI-turn settlement AND `ask` single-wake-turn supervisor `inspect`+`approve`, plus `input_guard` refusal when dialog closes / native answer already cleared `tool_id`, and zero false audit rows); daemon-down `<500 ms` fail-open on all 3 harnesses (`AC-03`).
4. **Live `AC-08` / `AC-11` / `AC-13` sequences:** post-return file edit refused on digest mismatch; 3 rejections triggering durable `halted` + open-questions ticket + supervisor pane notice; two real supervisors on one daemon proving restart of supervisor A expires only A (`edge_expired`) while B keeps running, then daemon restart expires both while preserving history.

---

## Step 4 — Live 3×3 Matrix, Cross-Harness Async `review-pass`, & Opt-In Live Pytest Suite

1. Run all **9** live `{agy, claude, codexw} × {codex, claude, agy}` pairings via each supervisor's real entry point against real PostgreSQL 18.7, recording real Postgres row IDs and clean pane teardown.
2. Run live asynchronous bound cross-model `review-pass` with **each harness acting as both launcher and reviewer** (`agy ↔ codex`, `agy ↔ claude`, `claude ↔ codex`, including `agy` as read-only reviewer, a >3m `xhigh` run, an `--include-confirmed` external file outside `source_root`, post-teardown result retrieval, same-harness refusal, and `grep -nF` rejection of both fabricated quotes and wrong line numbers).
3. Save the live suite as `tests/test_supervision_live_matrix.py` (gated by `DENUBIS_LIVE_TESTS=1` / `-m live`) and report mocked, live-executed, skipped, and failed counts separately.

---

## Step 5 — Fresh Independent Verification & Updated Human UAT

1. Fresh independent verifier pass across: mocked unit suite (`uv run pytest`), gated live Postgres & live 3×3 matrix results, static checks (`ruff`, `complexipy <= 15`, `ty`, `0` `capture-pane` in Codex/Claude adapters and AI-accessible tools), `claude plugin validate --strict`, `agy plugin validate`, `check_durable_records.py`, and two-repo deployment check (verifying `permission-queue` against a retained dependency reference before removing the feature worktree).
2. **Executable Human UAT (superseding stale `plan.md` MCP/XDG instructions):**
   - **UAT 1 (`agy` → `sol` real task over `/tmp` Unix socket):** From a fresh `agy 1.5.25` pane using `supervision-ctl` (zero MCP popups, zero remembering), drive a real bounded task in a `sol` pane: verify automatic idle wake on a real `permission_request` and `Stop`, smug-stop progression under `execute`, clean halt at `plan` boundary, and clean `retire`.
   - **UAT 2 (Async cross-model `review-pass` with external `--include-confirmed`):** Launch an async cross-model review (`gpt-6.2-sol` at `xhigh` or `claude`), let the supervisor go idle, verify it wakes automatically after completion (even past 3 minutes) and reads verified findings after pane teardown.
   - **UAT 3 (`mosh` / 43-column ergonomics & `codexw`):** Check 43-column legibility, side-by-side `-h` spawns, and clean pane teardown with zero approval-prompt spam.
3. Only after Brian's UAT sign-off: normalise `feat/any-to-any-supervision` (`BEFORE_TREE == AFTER_TREE`) and hand over `/denubis-plan-and-execute:merge-to-main feat/any-to-any-supervision`.
