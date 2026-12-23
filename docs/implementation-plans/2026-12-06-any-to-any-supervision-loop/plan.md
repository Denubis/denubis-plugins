# Implementation Plan: Any-to-Any Tmux Supervision Loop

- **Accepted design:** `docs/design-plans/2026-12-04-any-to-any-supervision-loop.md` (`Status: Current design`, accepted `2026-12-06`)
- **Working root (public plugin repo):** `/home/brian/people/Brian/brian-ed3d-plugins`
- **Sibling private daemon repo (ADR 0040):** `/home/brian/people/Brian/permission-queue`
- **Intended integration branches:** `main` in `brian-ed3d-plugins` (task branch `feat/any-to-any-supervision`, created in a task worktree via `using-git-worktrees` before implementation begins) and `main` in `permission-queue` (task branch `feat/supervision-daemon`).
- **Open prerequisite blocker:** Phase 0 scratch-pane authorisation from Brian (for temporary `codex 0.172.0`, `agy 1.5.24`, and `claude 2.1.332` probe panes). Same-family approval mandates remain disallowed per ADR 0011 property 7 / ADR 0037.

## Current Repository Evidence

- `pyproject.toml`: uv workspace with Python `>=3.14`; `uv run pytest`, `scripts/lint.sh`, `claude plugin validate . --strict`, `agy plugin validate plugins/denubis-external-agents`, and `uv run --script plugins/denubis-git-commit/scripts/check_durable_records.py` are the project verification gates.
- `plugins/denubis-external-agents/`: currently ships `hooks/hooks.json` + `hooks/supervisee-offers.py`, `scripts/codex_supervisor.py`, and `skills/supervising-codex/SKILL.md` (60,728 bytes — truncated at 24,000 bytes by `agy`).
- `tests/test_hook_uv_script_contract.py`, `tests/test_hook_launcher_cwd_independence.py`, `tests/test_hook_launcher_failure_report.py`, `tests/test_codex_marketplace.py`, `tests/test_antigravity_plugins.py`: enforce dual-provider `claude-hooks.json` / `codex-hooks.json` split, exact ADR 0046 `--project`-anchored launcher templates, and stdlib-only offline hooks.
- `/home/brian/people/Brian/permission-queue/`: holds `src/permission_queue/{queue.py,claude_state.py,tmux_source.py,codex_pane_state.py}` and currently path-loads `codex_supervisor.py` pending `denubis-supervision` (ADR 0040).
- Installed CLIs verified `2026-12-04`: `codex-cli 0.172.0` (`app-server` JSON schema verified), `agy 1.5.24` (same-LS `agentapi send-message` idle wake verified; multi-LS separation and headless empty-`cwd` verified), `claude 2.1.332`.

## Acceptance Criteria Ownership

Every design criterion (`AC-01`–`AC-13`) has one primary evidence owner:

| Criterion | Primary Owner | Verification Type |
|---|---|---|
| `AC-01` (Package, stdlib base, `permission-queue` import; MCP launcher) | Outcome 1 (package, stdlib base, `permission-queue`), Outcome 3 (MCP launcher) | Automated + operational import/build check |
| `AC-02` (`agent_record` DDL, composite FKs, single-action audit, `UNIQUE(producer_key)`) | Outcome 1 | Automated Postgres schema/migration tests (on the test run's own temporary PostgreSQL server) |
| `AC-03` (Dual-provider & `agy` stdlib hooks, `<500 ms` fail-open, valid JSON stdout) | Outcomes 2, 3, 4 (per harness) | `test_hook_uv_script_contract.py` + `test_codex_marketplace.py` + extended `agy` hook test |
| `AC-04` (Zero `capture-pane` scraping + 43-column phone-width invariance) | Outcome 2 (Codex), Outcome 3 (`agy`) | Static check + 43-column live smoke |
| `AC-05` (Codex `0.172.0` adapter fidelity + approval-in-the-loop) | Outcome 2 (de-risked in Outcome 0) | Fake-server tests + live `0.172.0` smoke |
| `AC-06` (`agy 1.5.24` multi-LS adapter, MCP; `agy ↔ Claude` & `<24 KB` `SKILL.md`) | Outcome 3 (`agy` adapter, MCP, `agy ↔ Codex`), Outcome 4 (`agy ↔ Claude`, `<24 KB` `SKILL.md` zero-truncation gate) | Unit tests + `agy plugin validate` + live `1.5.24` smoke |
| `AC-07` (Claude `2.1.332` adapter, held `PermissionRequest`, `claude_state` retirement) | Outcome 4 (de-risked in Outcome 0) | Unit tests + live `2.1.332` smoke |
| `AC-08` (Two-stop `execute`, plan gate, ephemeral read-only `review-pass`) | Outcome 2 (core/Codex), Outcome 4 (full 3-harness `review-pass`) | Behavioural tests + live `review-pass` smoke |
| `AC-09` (`PermissionRequest` routing, outside-checkout scope check, `agy` visibility gate) | Outcome 2 (Codex), Outcome 4 (Claude), Outcome 0 (`agy` probe) | Behavioural tests + live outside-checkout probe |
| `AC-10` (Fixed-pointer wake sanitisation — zero worker prose in wakes; superseded for permission requests by ADR 2026-12-17-bbs-one-approve-per-permission-request) | Outcome 1 (service) + Outcome 2 (live) | Automated injection-resistance tests |
| `AC-11` (Independent supervisor restart isolation, daemon restart ending every link with one notice per affected surviving supervisor and same-pane recovery, no `uncertain` replay, bypass-flag refusal) | Outcome 1 | Automated service & spawn-guard tests |
| `AC-12` (November evidence preservation, retirement, ADR repointing, `rg` + durable-record checks) | Outcome 4 | `rg` zero-hits check + `check_durable_records.py` |
| `AC-13` (Epicycle `demonstrated_gap` requirement + `review_round` cap escalation) | Outcome 2 | Automated `supervision_review` tests |

---

## Execution (Multi-Agent `sol` Fan-Out Layout)

Designed so the coordinating session (`agy` / human) can drive parallel `sol` (latest `-sol` at `xhigh`, ADR 0027) panes in isolated git worktrees created from the task branch via `using-git-worktrees`, with a fresh independent checker (never the implementer, ADR `2026-11-08-bbs-proposer-never-verifies`) verifying every piece before joining.

| Work | Implementer & Worktree | Starts After | Checker (Fresh, Non-Author) |
|---|---|---|---|
| **O0 — Phase 0 live probes + Codex approval-in-the-loop smoke** | Coordinator (`agy`, host tmux; no repo code edits, probe log in scratch) | Brian's scratch-pane authorisation | Coordinator records raw JSON/frame evidence |
| **O1a — `denubis-supervision` stdlib core, schema DDL, service, daemon, CLI** | `sol` (`xhigh`); worktree `sup-o1-core` (via `using-git-worktrees`) on `feat/sup-o1-core` from task branch | O0 (probe contracts frozen) | Fresh `code-reviewer` / `dba-reviewer` (schema) |
| **O1b — `permission-queue` daemon wrapper & classifier import cutover** | `sol` (`xhigh`); `/home/brian/people/Brian/permission-queue` branch `feat/supervision-daemon` | O1a joined to task branch | Fresh `code-reviewer` |
| **O2 — Codex `0.172.0` adapter, `codex-hooks.json`, mandate/epicycle review gate** | `sol` (`xhigh`); worktree `sup-o2-codex` (via `using-git-worktrees`) on `feat/sup-o2-codex` from task branch | O1a joined | Fresh `code-reviewer` + live `0.172.0` smoke |
| **O3 — `agy 1.5.24` multi-LS adapter, plugin-root `hooks.json`, cross-harness Stdio MCP** | `sol` (`xhigh`); worktree `sup-o3-agy` (via `using-git-worktrees`) on `feat/sup-o3-agy` from task branch | O1a joined (runs **in parallel** with O2 — zero shared files!) | Fresh `code-reviewer` + `agy plugin validate` |
| **O4 — Claude `2.1.332` adapter, `claude-hooks.json`, `review-pass`, `<24 KB` skill, retirement** | `sol` (`xhigh`); worktree `sup-o4-claude` (via `using-git-worktrees`) on `feat/sup-o4-claude` from task branch | O2 + O3 joined | Fresh `code-reviewer` + `test-analyst` + 3×3 smoke |

- **Shared files & single owner (Coordinator owns at join time):** `pyproject.toml`, `uv.lock`, `.claude-plugin/marketplace.json`, `.agents/plugins/marketplace.json`, `CHANGELOG.md`, `plugins/denubis-external-agents/{.claude-plugin/plugin.json,.codex-plugin/plugin.json,plugin.json}`, `docs/architecture/decisions/README.md`. Parallel branches O2 and O3 touch strictly disjoint files (`adapters/codex.py` + `hooks/codex-hooks.json` + `hooks/supervision-codex.py` vs `adapters/agy.py` + `hooks.json` + `scripts/agy_hook.py` + `mcp_server.py` + `mcp_config.json`).
- **Join order & combined checks:** `O1a` -> `O1b` -> (`O2`, `O3` in either order, re-running `uv run pytest` + `scripts/lint.sh` after each join) -> `O4` (re-running full `uv run pytest`, `scripts/lint.sh`, `claude plugin validate . --strict`, `agy plugin validate plugins/denubis-external-agents`, `check_durable_records.py`, and `rg` retirement check).
- **Test runs:** Implementers run only narrow unit/contract tests for their owned modules; the coordinator runs the full `uv run pytest` suite once per join on the combined task branch. Postgres schema tests run against a temporary PostgreSQL server, one for each test run (never one for each test).
- **Cleanup (all created worktrees and branches):** Temporary agent worktrees/branches in `brian-ed3d-plugins` (`sup-o1-core` / `feat/sup-o1-core`, `sup-o2-codex` / `feat/sup-o2-codex`, `sup-o3-agy` / `feat/sup-o3-agy`, `sup-o4-claude` / `feat/sup-o4-claude`) are each removed via `git worktree remove` + `git branch -d` after their join and combined checks pass, verified via `git worktree list` and `git branch --list`. The `brian-ed3d-plugins` task worktree/branch (`feat/any-to-any-supervision`) and the sibling `permission-queue` branch (`feat/supervision-daemon`) both remain intact until Brian authorises their final merges into `main` (via `/denubis-plan-and-execute:merge-to-main` in `brian-ed3d-plugins` and an explicit human-authorised merge/cleanup in `permission-queue`).
- **Git lifecycle:** Plan approval authorises private checkpoints, joins, squashes on the task branch, and removal of temporary agent worktrees. Final merge to `main`, push, publication, `approver` script re-pinning, and Codex `/hooks` trust remain strictly human-authorised.

---

## Outcome 0: Phase 0 Live Vendor Probes & Codex Approval-in-the-Loop Smoke

**Goal:** Establish live `2026-12-06` empirical proof for every unverified harness contract — including a working Codex (`sol`) approval-in-the-loop smoke test — before writing adapter code.
**Depends on:** Brian's authorisation to open temporary scratch panes in tmux.
**Owns:** De-risks `AC-05`, `AC-06`, `AC-07`, `AC-09` (`agy` prompt visibility).

### Files and consumers
- Read-only reference: existing experiment script in the stale `supervision-infrastructure` worktree (`codex_rpc.py`, `04-live-results.md`), `permission-queue/src/permission_queue/{queue.py,claude_state.py}`.
- Output: probe results recorded in `docs/implementation-plans/2026-12-06-any-to-any-supervision-loop/worklog.md` (and scrubbed November `0.163.0` summary prepared for `AC-12`).
- First real consumer: Outcomes 2, 3, and 4 adapter implementations.

### Work
1. **Probe 0.1 — Codex `0.172.0` + Approval-in-the-Loop Smoke:** Launch a private `codex app-server --listen unix://<tmp.sock>` with `-s workspace-write -a on-request` and a scratch `sol` pane (`codex --remote unix://<tmp.sock> -C /tmp/<scratch>`). Verify: (a) empty-thread first `turn/start` without `thread/resume`, (b) a harmless command targeting a path outside `/tmp/<scratch>` triggers an `on-request` approval with an exact request ID, (c) supervisor inspects exact command and sends single-action `accept` (confirming one execution marker, stale retry refused, and first post-approval AI reply captured), (d) separate `decline` and `turn/interrupt` probes, (e) `turn/steer`, `thread/compact/start`, `new` (TUI respawn + loaded-list diff), and whether `turn/start` or `thread/inject_items` wakes an idle Codex supervisor.
2. **Probe 0.2 — `agy 1.5.24` Cross-LS Idle Wake & Prompt Visibility:** Launch one scratch `agy` pane in `/tmp/<scratch>`, capture its `(conversationId, ANTIGRAVITY_LS_ADDRESS, ANTIGRAVITY_CSRF_TOKEN)` via `SessionStart` env, let it go idle with a half-typed draft in its composer, and invoke `agy agentapi send-message` from outside with the target pane's LS env. Verify: (a) idle pane wakes without disturbing the draft, (b) `Esc` interrupts an active turn, (c) `Stop` hook no-op JSON (`{"decision": "stop"}` vs `{}`) and `continuationActive` loop guard, (d) `agy conversations compact <id> --yes` TUI behaviour, and (e) whether an open native `agy` permission prompt can be observed externally before Brian answers it (ADR 0012 visibility gate).
3. **Probe 0.3 — Claude `2.1.332` Socket & Held `PermissionRequest`:** Launch one scratch `claude` pane in `/tmp/<scratch>`. Verify: (a) `$CLAUDE_CODE_MESSAGING_SOCKET` default priority (mid-turn `steer`) and `priority: "later"` (idle wake + `plan`-mode 5-minute check), (b) held `PermissionRequest` central `allow`/`deny` + immediate `claude_state.py` (`state != "blocked"`) retirement on native `Yes` while a second request remains answerable, and (c) `Esc` interrupt.
4. Tear down all three scratch panes, temp sockets, and temp dirs; record observed results and any contract adjustments in `worklog.md`.

### Verification
- Run: Live probe commands against scratch panes in `/tmp/<scratch>`.
- Positive signal: Every probe produces recorded JSON/frame/log evidence and all scratch panes/dirs are cleaned up.
- Failure signal: Any unverified assumption fails live (e.g., `agy` prompt invisible externally, or `0.172.0` changed a method); record the exact delta and adjust the affected Outcome before coding.

### Finished-work implication
None: operational probe evidence settles Phase 0.

---

## Outcome 1: Shared `denubis-supervision` Bedrock & `permission-queue` Daemon Integration

**Goal:** Installable Python `>=3.14` `denubis-supervision` uv workspace member (stdlib-only base + `[daemon]` extra for `psycopg`), verified `agent_record` Postgres schema/migrations, domain service, reusable daemon runner, and `permission-queue` cutover removing its `codex_supervisor.py` path-loader.
**Depends on:** Outcome 0.
**Owns:** `AC-01`, `AC-02`, `AC-10` (service sanitisation), `AC-11`.

### Files and consumers
- Create (in `brian-ed3d-plugins`):
  - `plugins/denubis-external-agents/pyproject.toml` (uv workspace member; stdlib-only base; `[project.optional-dependencies] daemon = ["psycopg[binary]>=3.2"]`; console entries `supervision-ctl` and `supervision-daemon`; `supervision-mcp` entry added in Outcome 3 when `mcp_server.py` is created).
  - `plugins/denubis-external-agents/src/denubis_supervision/{__init__.py,protocol.py,client.py,schema.py,service.py,daemon.py,tmux.py,cli.py,legacy_classifier.py}` and `adapters/base.py`.
  - `tests/test_supervision_{protocol,schema,service,daemon,tmux}.py`.
- Modify (in `brian-ed3d-plugins`, coordinator join): `pyproject.toml` (add workspace member).
- Modify (in `permission-queue`, Outcome 1b): `pyproject.toml` (depend on `denubis-supervision[daemon]`), `src/permission_queue/codex_pane_state.py` (import ADR 0040 item 4 symbols from `denubis_supervision.legacy_classifier`), and add opt-in `supervision-daemon` deployment wrapper + systemd user unit template (never auto-enabled on boot).
- First real consumer: `permission-queue` viewer + daemon wrapper, and `supervision-ctl` CLI against live local `supervision-daemon`.

### Work
1. Write failing behavioural tests for: protocol versioning, `agent_record` DDL invariants (self-binding, cross-window/cross-tmux-server binding, same-family `approval_mandate`, missing `task_statement`, standing-grant decision refusal, `UNIQUE(producer_key)`), independent supervisor restart vs daemon restart (`AC-11`, every link expires on daemon restart, each affected surviving supervisor receives one notice by push or at Stop and can rebind from the same pane with fresh authority), non-replay of `uncertain` dispatches, bypass-flag refusal across all 3 harnesses (`AC-11`), fixed-pointer wake sanitisation (`AC-10`), and stdlib-only import without `psycopg`/`permission-queue` (`AC-01`).
2. Implement `denubis_supervision` modules and `agent_record` migrations (declarative composite FKs + `CHECK`s; owner/app/reader roles per ADR 0026; `returns.artifact_manifest_sha256`; nullable `vendor_request_id` / `vendor_turn_id`; in-memory-only secret store in `daemon.py`).
3. Cut over `permission-queue` to import `denubis_supervision.legacy_classifier` and wrap `denubis_supervision.daemon` with Brian's Postgres credentials and `$XDG_RUNTIME_DIR/denubis-supervision/hub.sock` (`0600`).

### Verification
- Run: `uv run pytest tests/test_supervision_*.py` (with `DENUBIS_LIVE_TESTS=1`, on the test run's own temporary PostgreSQL server), `uv run --no-project --with ./plugins/denubis-external-agents --python '>=3.14' python -c "import denubis_supervision.client, denubis_supervision.cli"` (without `psycopg`), and `uv run --frozen pytest -q` in `/home/brian/people/Brian/permission-queue`.
- Positive signal: All DDL negative-constraint tests fail on bad inserts; client imports cleanly with `psycopg` absent; `permission-queue` passes with `codex_supervisor.py` path-loader deleted.
- Failure signal: Any DDL invariant enforced only in Python, any import of `psycopg` in base modules, or any remaining path-load of `codex_supervisor.py`.

### Finished-work implication
None: automated and operational checks settle Outcome 1.

---

## Outcome 2: Codex `0.172.0` Adapter, Hooks, & Mandate/Epicycle Review Gate

**Goal:** End-to-end non-scraping Codex supervision over `codex app-server` JSON-RPC with dual-provider `codex-hooks.json`, single-action approval-in-the-loop, mandate-aware two-stop continuation, and epicycle-resistant `supervision_review`.
**Depends on:** Outcome 1a joined.
**Owns:** `AC-03` (Codex), `AC-04` (Codex), `AC-05`, `AC-08` (core/Codex), `AC-09` (Codex), `AC-10` (live), `AC-13`.

### Files and consumers
- Create/Modify:
  - `plugins/denubis-external-agents/src/denubis_supervision/adapters/codex.py` (`codex app-server` JSON-RPC client, ADR 0010 `model_catalog_json` stripping, ADR 0027/0006 model/effort resolution, `item/tool/requestUserInput` escalation, zero `capture-pane`).
  - `plugins/denubis-external-agents/hooks/codex-hooks.json` + `plugins/denubis-external-agents/hooks/supervision-codex.py` (stdlib-only PEP 723, ADR 0046 `--project` launcher, `<500 ms` fail-open).
  - `tests/test_supervision_codex_adapter.py`, `tests/test_supervision_review_gate.py`.
- First real consumer: CLI (`uv run --project "$plugin_root" supervision-ctl ...`) supervising a live `codex 0.172.0` `sol` pane.

### Work
1. Write failing fake-server & behavioural tests for: empty-thread no-resume, busy `send` refusal, `steer`/`interrupt`/`compact`/`new` (fresh cwd/model/effort per ADR `2026-11-07`), single-action `approve` (refusing `acceptForSession`, expired/missing mandate, stale request ID), `supervision_review` rejecting empty `demonstrated_gap` and escalating on `review_round > 2` (`AC-13`), two-stop `execute` progression + digest mismatch refusal + `plan`-boundary halt (`AC-08`), and `<500 ms` fail-open when daemon is stopped (`AC-03`).
2. Implement `adapters/codex.py` and `hooks/supervision-codex.py` + `hooks/codex-hooks.json`.
3. Run live smoke test against a `codex 0.172.0` `sol` pane at 43-column width (`AC-04`), including an outside-checkout `PermissionRequest` (`AC-09`) and fixed-pointer wake with prompt-injection payload (`AC-10`).

### Verification
- Run: `uv run pytest tests/test_supervision_codex_adapter.py tests/test_supervision_review_gate.py tests/test_hook_uv_script_contract.py` + static `rg "capture-pane" plugins/denubis-external-agents/src/` (must return 0 hits).
- Positive signal: All fake-server, hook-contract, and 43-column live smoke checks pass with zero `capture-pane` calls.
- Failure signal: Any `capture-pane` call, any `acceptForSession` path, any hook failure when daemon is down, or `test_hook_uv_script_contract.py` red.

### Finished-work implication
Deferred to complete-surface UAT after Outcome 4.

---

## Outcome 3: Antigravity (`agy 1.5.24`) Multi-LS Adapter, Hooks, & Cross-Harness Stdio MCP Server

**Goal:** First-class `agy` peer support (multi-LS daemon routing via `agentapi`, workspace-bound tmux `spawn`/`new`, plugin-root `hooks.json` with valid JSON stdout) and a stdlib-only Stdio MCP server registered for `agy`, Claude, and Codex so supervisors and sandboxed workers reach the hub cleanly.
**Depends on:** Outcome 1a joined (runs **in parallel** with Outcome 2; live `agy ↔ Codex` smoke runs after O2 joins).
**Owns:** `AC-01` (MCP launcher), `AC-03` (`agy`), `AC-04` (`agy`), `AC-06` (`agy` adapter, MCP, `agy ↔ Codex`).

### Files and consumers
- Create/Modify:
  - `plugins/denubis-external-agents/src/denubis_supervision/adapters/agy.py` (workspace-bound tmux `spawn`/`new` scrubbing `ANTIGRAVITY_*` env vars, multi-LS `agentapi send-message` wake/steer, `Esc` interrupt, `approve` refused per ADR 0012).
  - `plugins/denubis-external-agents/src/denubis_supervision/mcp_server.py` (stdlib-only Stdio JSON-RPC MCP server with role-scoped permissions: `mandate = review` workers restricted to `supervision_return` only).
  - `plugins/denubis-external-agents/hooks.json` + `plugins/denubis-external-agents/scripts/agy_hook.py` (stdlib-only PEP 723; outputs `{}` / no-op JSON on fail-open).
  - `plugins/denubis-external-agents/mcp_config.json` (`/bin/sh -c 'exec uv run --project "$PLUGIN_ROOT" --python ">=3.14" supervision-mcp'`), `.mcp.json` (Claude), `plugins/denubis-external-agents/pyproject.toml` (add `supervision-mcp` console entry at coordinator join), and `.codex-plugin/plugin.json` `mcpServers` (coordinator join).
  - `tests/test_supervision_agy_adapter.py`, `tests/test_supervision_mcp.py`, and extend `tests/test_antigravity_plugins.py` to validate plugin-root `hooks.json` + `mcp_config.json`.
- First real consumer: Live `agy 1.5.24` supervisor driving a `codex 0.172.0` `sol` worker via MCP with zero bash-sandbox prompts.

### Work
1. Write failing unit/contract tests for: `agy` env scrubbing on `spawn`/`new`, in-RAM-only `ANTIGRAVITY_CSRF_TOKEN` (verified absent from Postgres and logs), `agy` `approve` refusal (`unsupported_capability`), `agy_hook.py` valid JSON stdout when daemon is down (`AC-03`), MCP role-scoping (refusing `supervision_send`/`supervision_spawn` from `mandate = review` callers), and `agy` plugin-root `hooks.json` / `mcp_config.json` schema validation.
2. Implement `adapters/agy.py`, `mcp_server.py`, `hooks.json`, `scripts/agy_hook.py`, `mcp_config.json`, and `.mcp.json`.
3. After O2 joins, run live `agy ↔ Codex` bidirectional smoke at 43-column width (`AC-04`, `AC-06`).

### Verification
- Run: `uv run pytest tests/test_supervision_agy_adapter.py tests/test_supervision_mcp.py tests/test_antigravity_plugins.py` and `agy plugin validate plugins/denubis-external-agents`.
- Positive signal: Zero bash-sandbox prompts from `agy` MCP calls; `agy plugin validate` passes with zero errors; cross-LS idle wake confirmed live.
- Failure signal: `CSRF` token written to disk/DB/logs, empty stdout from `agy_hook.py`, or `mcp_config.json` `ENOENT` in installed plugin cache.

### Finished-work implication
Deferred to complete-surface UAT after Outcome 4.

---

## Outcome 4: Claude Code `2.1.332` Adapter, Ephemeral `review-pass`, `<24 KB` Skill, & Retirement

**Goal:** Complete 3×3 any-to-any supervision (`Claude ↔ Codex ↔ agy`), one-call read-only cross-model `review-pass` with disclosure staging & quote-provenance gate, unified `<24 KB` supervision skill, preservation of November experiment evidence, and clean retirement of superseded October artefacts and stale worktree.
**Depends on:** Outcomes 2 and 3 joined.
**Owns:** `AC-03` (Claude), `AC-06` (`agy ↔ Claude`, `<24 KB` `SKILL.md` zero-truncation gate), `AC-07`, `AC-08` (full `review-pass`), `AC-09` (Claude), `AC-12`.

### Files and consumers
- Create/Modify:
  - `plugins/denubis-external-agents/src/denubis_supervision/adapters/claude.py` (`$CLAUDE_CODE_MESSAGING_SOCKET` with unique `dispatch_id`, `--disallowed-tools AskUserQuestion`, `Esc` interrupt, `claude_state` `state != "blocked"` retirement, `context = unknown`, external `compact` refused in favour of handover prompt).
  - `plugins/denubis-external-agents/src/denubis_supervision/review_pass.py` (gitignore-filtered `/tmp` staging + `--include-confirmed` gate, mechanical read-only per harness including disabling `Bash` on Claude, MCP role restriction, `grep -nF` quote-provenance gate, auto-teardown).
  - `plugins/denubis-external-agents/hooks/claude-hooks.json` + `plugins/denubis-external-agents/hooks/supervision-claude.py` (ADR 0046 failure-report wrapper, explicit `PermissionRequest` hold timeout, `SessionStart`/`Stop`/`PostToolUse`/`PostToolUseFailure`, `compact-nag` ~80 s handover suppression; split out of `hooks/hooks.json` and disposition `hooks/supervisee-offers.py`).
  - `plugins/denubis-external-agents/skills/supervising-codex/SKILL.md` (refactored `<24,000` bytes with sibling reference docs so `agy plugin validate` emits zero truncation warnings), plus wiring `plugins/denubis-external-agents/skills/codex-peer-review/SKILL.md` and `plugins/denubis-academic/skills/paper-review/SKILL.md` as `review-pass` consumers.
  - `docs/architecture/decisions/2026-12-06-bbs-any-to-any-supervision-core.md` (superseding ADR repointing ADRs `0011, 0028, 0035, 0036, 0037, 0039, 0040, 0041, 2026-11-08` and recording scrubbed November `0.163.0` experiment summary), `docs/architecture/plugins/denubis-external-agents/0-context.md` (living architecture update).
  - Delete (after preserving scrubbed November summary): `docs/design-plans/2026-10-09-cross-provider-messaging/`, `docs/design-plans/2026-10-24-supervision-infrastructure.md`, `docs/design-plans/2026-10-24-claude-supervision-spec.md`, `docs/implementation-plans/2026-10-24-supervision-infrastructure/`, and remove stale `supervision-infrastructure` git worktree.
  - `tests/test_supervision_claude_adapter.py`, `tests/test_supervision_review_pass.py`.
- First real consumer: Full 3×3 live smoke (`Claude ↔ Codex ↔ agy`) + `supervision_review_pass` cross-model review.

### Work
1. Write failing tests for: Claude adapter (`--disallowed-tools AskUserQuestion`, stdin `session_id`, unique `dispatch_id`, `claude_state` `state != "blocked"` retirement leaving a second request answerable, `compact-nag` handover suppression, direct `compact` refusal), `review-pass` (gitignore staging, `--include-confirmed` refusal, Claude `Bash` disabled, MCP `supervision_send` refused for reviewers, `grep -nF` quote-provenance rejection of fabricated quote, auto-teardown).
2. Implement `adapters/claude.py`, `review_pass.py`, `hooks/claude-hooks.json`, `hooks/supervision-claude.py` (removing bare `hooks/hooks.json`), and `<24 KB` `SKILL.md`.
3. Preserve scrubbed November `0.163.0` experiment summary, write superseding ADR repointing the 9 ADRs, update living architecture, and remove the superseded October artefacts and stale `supervision-infrastructure` worktree.
4. Run full repository gates (`uv run pytest`, `scripts/lint.sh`, `claude plugin validate . --strict`, `agy plugin validate plugins/denubis-external-agents`, `check_durable_records.py` on owned files, and `rg` confirming zero links to retired paths).

### Verification
- Run: `uv run pytest`, `scripts/lint.sh`, `claude plugin validate . --strict`, `agy plugin validate plugins/denubis-external-agents`, `uv run --script plugins/denubis-git-commit/scripts/check_durable_records.py docs/design-plans/2026-12-04-any-to-any-supervision-loop.md docs/architecture/decisions/2026-12-06-bbs-any-to-any-supervision-core.md`, and `rg "2026-10-09-cross-provider-messaging|2026-10-24-supervision-infrastructure|2026-10-24-claude-supervision-spec|\.worktrees" docs/`.
- Positive signal: All test suites and plugin validators pass with zero `SKILL.md` truncation warnings and zero `rg` hits on retired paths.
- Failure signal: Any `rg` hit on retired paths, `test_codex_marketplace.py` failing on `hooks/hooks.json`, or `review-pass` allowing a reviewer to mutate files or drive another pane.

---

## Complete-Surface Human UAT (After Outcome 4 & All Automated Checks Pass)

1. **Real-task `agy` → `sol` supervision loop (smug stop + plan boundary + approval):** Start a real bounded task in a `sol` pane supervised by `agy`. Confirm `agy` advances `sol` past an early `Stop` under `execute`, halts and reports to you at a `plan` gate without coding, and surfaces an out-of-scope permission request cleanly. *Falsifier:* You have to manually type "carry on", copy-paste between panes, or catch an unflagged out-of-scope install yourself.
2. **One-shot cross-model `review-pass`:** Trigger `supervision_review_pass` from an idle-waiting supervisor to a different harness/model on a real plan or diff. Confirm the idle supervisor wakes automatically, inspects the return via MCP, and acts on demonstrated flaws while dropping speculative nitpicks. *Falsifier:* You have to relay the reviewer's output manually or the reviewer spins in nitpick epicycles.
3. **Mobile (`mosh`) ergonomics:** Attach from your phone at ~43 columns while a supervised pair runs and check that status, wakes, and `permission-queue` stay calm and legible. *Falsifier:* Narrow width breaks status/sends or floods the screen with repeated reminder spam.
