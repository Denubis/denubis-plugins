# Worklog: Any-to-Any Tmux Supervision Loop

## 2026-12-06 — Design accepted & implementation plan created

- **Design promoted to `Current design`:** `docs/design-plans/2026-12-04-any-to-any-supervision-loop.md` (accepted by Brian, `cc454af0-b088-4122-9481-3118d89c0cb9` `transcript.jsonl:346`).
- **Pre-plan evidence already verified live (`2026-12-04`):**
  - `codex-cli 0.172.0`: `codex app-server generate-json-schema` confirmed all RPC methods and notifications (plus `item/tool/requestUserInput`).
  - `agy 1.5.24`: `agy agentapi get-conversation-metadata` and same-LS `agy agentapi send-message` (both mid-turn and idle wake) succeeded; multi-LS isolation across separate `agy` tmux panes observed live (`14:Ag:carbon-review` could not ping `cc454af0-...` via its own LS); headless `agentapi new-conversation` and `CreateConversation` (`default-cli-project`) observed producing empty `cwd` denied by `agy_approver.py`.
  - `claude 2.1.332`: `permission-queue/docs/RESULTS.md` (`2026-10-14`, `2.1.299`) verified central `allow`/`deny` via held `PermissionRequest` hook; `claude_state.py:181-209` verified exposing `status == "waiting"` + `waitingFor == "permission prompt"` (`state == "blocked"`).
- **Reviews folded prior to acceptance:** Hydrogen Codex-frustration audit (`1577edb4`), Hydrogen 5-era planning transcript audit (`52029926`), independent Design Verification Reviewer (`9bc5ee25`), Carbon critical peer review (saved in the gitignored Carbon review report), and Astra critical review (`docs/audits/2026-12-06-any-to-any-supervision-loop-review.md`).
- **Implementation plan verified:** Independent `Implementation Plan Reviewer` (`e4aaec83`) verified `plan.md`, `todo.md`, and `worklog.md`; all 3 Blocking, 1 Important, and 3 Minor findings addressed and `check_durable_records.py` confirmed zero blocking findings.

## 2026-12-06 — Outcome 0: Phase 0 live vendor probes

- **Tmux isolation:** Moved coordinator window (`@212`, `Ag:brian-ed3d-plugins`) into dedicated tmux session `supervision-loop`. All scratch windows (`p0-codex`, `p0-agy`, `p0-claude`) and `/tmp/phase0-*` dirs created and torn down cleanly.
- **Probe 0.1 — Codex `0.172.0` (`gpt-6.2-sol`) — PASS:**
  - Private `codex app-server --listen unix://<sock>` **requires socket parent directory mode `0700`** (rejects wider permissions with `socket parent must be owned by the user or root and prevent other users from replacing socket entries`).
  - Handshake requires `initialize` with `{"capabilities": {"experimentalApi": True}}` followed by `{"method": "initialized"}` notification.
  - Empty-thread first `turn/start` succeeded without `thread/resume` (settled via `thread/read` `status.type == "idle"`; `turn/completed` event was not emitted before `thread/resume`). Subsequent `thread/resume` subscribed the connection to notifications and server requests.
  - Approval-in-the-loop (`item/commandExecution/requestApproval`, outside workspace & outside `/tmp` at `~/.cache/phase0-codex-accept-marker.txt`): exact command inspected, single-action `accept` resolved `request_id: 0`, wrote exactly 1 marker line, stale retry ignored, post-approval AI replies captured (`POST_APPROVAL_OK`).
  - Separate `decline` (`request_id: 1`, 0 marker lines), `turn/steer` (`true`), `turn/interrupt` (`turn_status: "interrupted"`), `thread/compact/start` (`contextCompaction` item + `turn/completed`; `thread/compacted` still not emitted on `0.172.0`), `new` via TUI respawn + `thread/loaded/list` diff (1 new thread ID), and idle wake via `turn/start` (`thread/inject_items` also exists) all verified live.
  - Latest `-sol` model observed via `model/list`: `gpt-6.2-sol`.
- **Probe 0.2 — `agy 1.5.25` — PARTIAL (contract deltas recorded; live cross-LS wake deferred to O3 smoke):**
  - Verified `agy` CLI flags: `-c` is `--continue` (NOT workspace dir — workspace binding is via tmux's `-c <cwd>`). `--settings` rejects `"hooks"`.
  - Verified `agy` `hooks.json` schema (`hooks.md`): top-level keys are named hooks (e.g. `{"denubis-supervision": {"SessionStart": [...], "Stop": [...]}}`) in plugin-root `hooks.json` or `.agents/hooks.json`.
  - Scratch `agy` pane hit `You are currently not signed in` on re-run after moving to `.agents/hooks.json`; ADR 0012 (`agy` `approve` refused as `unsupported_capability`) stands; cross-LS idle wake, `Stop` `continuationActive`, and `Esc` interrupt will be verified in O3 live smoke.
- **Probe 0.3 — Claude Code `2.1.332` — PASS (core socket & hooks):**
  - `SessionStart` fired with `session_id` on stdin and `$CLAUDE_CODE_MESSAGING_SOCKET` in env (`socket_exists: true`).
  - `$CLAUDE_CODE_MESSAGING_SOCKET` with `priority: "later"` woke idle Claude `2.1.332` and `Stop` fired with `last_assistant_message: "CLAUDE_IDLE_WAKE_OK"`.
  - `/tmp` writes were auto-allowed by `~/.claude/hooks/approver/` (no `PermissionRequest` fired); held `PermissionRequest` + `claude_state` retirement will be live-smoked in O4 with an outside-`/tmp` command.

## 2026-12-06 — Outcome 1a: `denubis-supervision` core joined into `feat/any-to-any-supervision`

- **Implemented in `.worktrees/sup-o1-core` (`feat/sup-o1-core`)**:
  - `plugins/denubis-external-agents/pyproject.toml` (`denubis-supervision`, Python `>=3.14`, stdlib-only base, `[daemon]` extra for `psycopg[binary]>=3.2`, console scripts `supervision-ctl`, `supervision-daemon`) and registered in root `pyproject.toml` workspace + `uv.lock`.
  - `plugins/denubis-external-agents/src/denubis_supervision/{__init__,protocol,client,schema,service,daemon,tmux,cli,legacy_classifier}.py` and `adapters/{__init__,base}.py`.
  - `tests/test_supervision_{protocol,schema,service,daemon,tmux}.py`.
- **Independent review (`code-reviewer` `4f4b3a1f` + `dba-reviewer` `5c881f50`)**: caught 7 concrete defects (raw `psycopg` `UUID`/`datetime` normalization, daemon startup epoch increment & edge expiry, `mandate="review"` `record_return` allowlist, tightened `agent_record_app` table/column grants & `apply_migrations` grant re-application, `InMemoryStore` RLock + `ON CONFLICT` event atomicity + single-txn `restart_supervisor` + `UPDATE ... RETURNING *` + `UNIQUE (dispatch_id, review_round)`, `approval_audit` composite FK, 5 secondary indexes, and expanded live Postgres tests). All 7 fixed and re-verified before join.
- **Verification**:
  - `uv run pytest tests/test_supervision_*.py -q`: `34 passed, 1 skipped` (offline without `psycopg`).
  - `uv run --no-project --with ./plugins/denubis-external-agents --python '>=3.14' python -c "import denubis_supervision.client, denubis_supervision.cli"`: `STDLIB_INSTALL_OK`.
  - Pre-commit full `pytest` across all configured testpaths, `claude plugin validate --strict`, `gitleaks`, `ruff`, `complexipy <= 15`, `ty`: all passed.
  - Joined `feat/sup-o1-core` into `feat/any-to-any-supervision`.

## 2026-12-06 — Outcome 1b (`permission-queue`) & Outcomes 2 + 3 joined

- **Live Postgres 18.7 verification (O1a):** `uv run --with 'psycopg[binary]>=3.2' pytest tests/test_supervision_schema.py -v` passed `4/4` against local Postgres 18.7 (throwaway schema DDL negative-insert checks + full `PostgresStore` round-trip). Cleaned up `.worktrees/sup-o1-core` and deleted `feat/sup-o1-core`.
- **Outcome 1b (`/home/brian/people/Brian/permission-queue`, branch `feat/supervision-daemon`, commit `5f4e6b5`):**
  - Added `denubis-supervision[daemon]` dependency, replaced `codex_supervisor.py` `importlib` path-loader in `src/permission_queue/codex_pane_state.py` with direct `denubis_supervision.legacy_classifier` import (ADR 0040), added opt-in `src/permission_queue/supervision_daemon.py` + `systemd/denubis-supervision.service` (never auto-enabled on boot), and tests (`258 passed`, `ruff` + pre-commit green).
- **Outcome 2 (`.worktrees/sup-o2-codex` -> joined into `feat/any-to-any-supervision`):**
  - Implemented `adapters/codex.py`, `hooks/codex-hooks.json`, `hooks/supervision-codex.py`, `tests/test_supervision_codex_adapter.py`, `tests/test_supervision_review_gate.py`.
  - Independent `code-reviewer` (`a5b4c109`) caught 5 real defects (hook `presence_id` correlation, `send()` `uncertain` vs `refused` classification, post-approval wait loop, fail-closed missing `cwd` on `approve`, and `quota()`/`context()` implementation); all 5 fixed and verified (`94 passed`, `ruff`/`complexipy <= 15`/`ty` green, 0 `capture-pane` hits).
- **Outcome 3 (`.worktrees/sup-o3-agy` -> joined into `feat/any-to-any-supervision`):**
  - Implemented `adapters/agy.py`, `mcp_server.py`, `hooks.json`, `scripts/agy_hook.py`, `mcp_config.json` (server key shortened to `"sup"` after `agy plugin validate` caught 64-char tool-name prefix limit), `.mcp.json`, `tests/test_supervision_agy_adapter.py`, `tests/test_supervision_mcp.py`, and extended `tests/test_antigravity_plugins.py`.
  - Independent `code-reviewer` (`42623bfc`) caught 7 defects (MCP RPC method wiring, `supervision_review_pass` schema, `agy_hook.py` UUIDv7 `producer_key` & unset `presence_id` handling, `$PLUGIN_ROOT` anchoring, unconditional `ANTIGRAVITY_*` env scrubbing); all fixed and wired cleanly in `service.py` + `tmux.py` + `plugins/denubis-external-agents/pyproject.toml` (`supervision-mcp` entry).
  - Combined checks on `feat/any-to-any-supervision`: `144 passed, 1 skipped`, `ruff` 0 errors, `complexipy <= 15` across all modules, `agy plugin validate` passed (remaining warnings are O4's `SKILL.md` >24 KB and bare `hooks/hooks.json`).

## 2026-12-06 — Outcome 4 joined & complete-surface verification passed

- **Outcome 4 (`.worktrees/sup-o4-claude` -> joined into `feat/any-to-any-supervision`, commit `2003310d`):**
  - Implemented `adapters/claude.py`, `review_pass.py`, `hooks/claude-hooks.json`, `hooks/supervision-claude.py`, `<24 KB` `skills/supervising-codex/SKILL.md` (`8,482` bytes, down from `60,936`), `codex-peer-review` & `paper-review` transport wiring, superseding ADR `docs/architecture/decisions/2026-12-06-bbs-any-to-any-supervision-core.md` (with scrubbed November `0.163.0` summary and raw-source resolvers), `0-context.md` update, and deletion of bare `hooks/hooks.json` + superseded October docs.
  - Independent `code-reviewer` (`151b64d7`) and `test-analyst` (`86f55a99`) caught 6 defects (`SessionStart` `register_presence`, `task_statement` & `steer` `dispatch_id`, recursive `.gitignore` & `root`-confined `grep -nF`, `cli.py` `review-pass` + `service.py` live `pending_wake` pull / `plan`-edge guard / `PostgresStore` presence lookup, Codex `mcpServers`, and ADR raw-source resolvers); all 6 fixed before join.
  - Removed `.worktrees/sup-o4-claude` (`git branch -d feat/sup-o4-claude`) and removed the stale `.worktrees/supervision-infrastructure` worktree (AC-12).
- **Complete-surface fresh verification (`be81a3f2` -> fixes committed `e2da1deb` -> re-verified by fresh runtime verifier `5cc6f81e`):**
  - Fixed 3 wiring defects caught by first fresh verifier (`be81a3f2`): stripped MCP caller-metadata keys before `_dispatch_rpc(**p)`, wired default live adapters (`CodexAdapter`, `AgyAdapter`, `ClaudeAdapter`, `HeldPermissionCoordinator`, `run_review_pass`) into `SupervisionDaemon`/`SupervisionService`, and enforced pending-return re-dispatch refusal in `create_dispatch`.
  - Fresh command-capable verifier (`5cc6f81e`) confirmed **PASS** on all gates:
    - `uv run --frozen --offline pytest tests/test_supervision_*.py tests/test_hook_uv_script_contract.py tests/test_hook_launcher_cwd_independence.py tests/test_hook_launcher_failure_report.py tests/test_codex_marketplace.py tests/test_antigravity_plugins.py -q`: **`357 passed, 1 skipped`**.
    - Live Postgres 18.7 `uv run --with 'psycopg[binary]>=3.2' pytest tests/test_supervision_schema.py -v`: **`4 passed in 0.34s`**.
    - `STDLIB_ALL_OK` across all 7 base modules without `psycopg` or `permission-queue`.
    - `claude plugin validate . --strict`: **PASSED**.
    - `agy plugin validate plugins/denubis-external-agents`: **PASSED** (0 `SKILL.md` truncation warnings, 0 MCP tool-name-length warnings).
    - `check_durable_records.py` on `2026-12-06-bbs-any-to-any-supervision-core.md`: **exit 0**.
    - `supervision-ctl --help` (9 subcommands) & `supervision-ctl status` against missing socket (`service_unavailable` typed JSON, exit 1): **PASSED**.
    - `supervision-mcp` `initialize` + `tools/list`: returned all **13** `supervision_*` tools cleanly.
    - `ruff check`, `ruff format --check`, `complexipy <= 15`, `ty check`: **ALL PASSED**.
    - `rg "capture-pane" plugins/denubis-external-agents/src/`: **0 hits**; `rg` retired October paths in `docs/`: **0 hits**; `SKILL.md`: **8,482 bytes**.
  - Two minor non-blocking doc notes from verifier `5cc6f81e` (deferred so `e2da1deb` stays byte-identical to verified state): `cli.py` uses `--path` where `SKILL.md:100` / `0-context.md:46` write `--include`, and `0-context.md:47` omits `hooks.json` / `scripts/agy_hook.py` from the provider-hooks row.
- **State:** Isolated task branches (`feat/any-to-any-supervision` in `.worktrees/any-to-any-supervision`, `feat/supervision-daemon` in `/home/brian/people/Brian/permission-queue`) remain unmerged pending Human UAT.

## 2026-12-07 — Human UAT #2 failure recorded (returning to implementation)

- **Observed failure (Brian live UAT #2 on `global-instructions-redesign`):**
  1. `supervision_review_pass` returned in ~2s with `{"ok": true, "review_output": {}, "edge_id": null, "supervisor_harness": "unknown"}` on both Astra (`codex`, `gpt-6.2-astra`) and Fable (`claude`, `claude-fable-5-2`), immediately tearing down the pane and staging dir without executing the prompt or collecting output. Root cause: `service._handle_review_pass` called `run_review_pass()` without passing `prompt` or an `execute_review` runner, and `run_review_pass()` defaulted `output = {}` and `ok = True` when `execute_review is None`.
  2. `supervisor_harness` reported `"unknown"` because `agy` plugin `hooks.json` used `$PLUGIN_ROOT` (unset by `agy` on hook invocations, which run with `PWD = plugin_root`) so `SessionStart` did not register presence, and `mcp_server.py` did not infer caller harness from env.
  3. `supervision_review_pass` MCP schema omitted `effort` (preventing ADR 0006 `effort="medium"` for Astra/Fable).
- **Action:** Fixing all 3 bugs in `.worktrees/any-to-any-supervision`, re-running tests + fresh verifier, and re-installing into `agy` before re-presenting UAT #2.

## 2026-12-07 — Human UAT #1 finding recorded (returning to implementation)

- **Observed on live `agy` → `sol` supervision test (`remed-6a-casting-dialog`):**
  - **Worked:** `supervision_status` connected via `sup` MCP (`{"daemon_epoch": 1}`), and `supervision_spawn` spawned `gpt-6.2-sol` (`effort: "xhigh"`) cleanly in tmux pane `%667` with private socket `/tmp/denubis-codex-sockets/codex-....sock`.
  - **Blocked at `supervision_bind`:**
    1. `supervision_status` returned only `{"daemon_epoch": 1}` — missing `presences`, `supervisor_instances`, and `active_edges` (contradicting `SKILL.md:54`).
    2. `supervision_spawn` did not register the spawned worker's `supervisee_presence_id` or return `instance_id` / `supervisee_presence_id`.
    3. `supervision_bind` required raw UUIDs (`instance_id`, `supervisee_presence_id`) with no discovery tool and no `supervisee_pane` convenience resolution.
    4. `create_dispatch` (`supervision_send`) needs to invoke `adapter.send(...)` and settle `delivery_state` when a live adapter + `endpoint_addr` is present.
- **Action:** Fixing all 4 UAT #1 items immediately after `14dfa888` completes UAT #2 fixes, then re-verifying with a fresh verifier.

## 2026-12-07 — Post-UAT #1/#2 fixes verified (`92870c9b`)

- **Committed `92870c9b` on `feat/any-to-any-supervision`:**
  - `review_pass.py`: real non-interactive read-only subprocess execution (`codex exec -s read-only`, `claude -p --disallowed-tools ...`, `agy -p --mode plan`) with `effort`, `model`, `prompt`, `ANTIGRAVITY_*` scrubbing, and fail-closed `_evaluate_review_output` (`ok=False` on empty output or non-zero exit).
  - `service.py`: rich `status` (`daemon_epoch`, `presences`, `supervisor_instances`, `active_edges`); `spawn_worker` auto-registering worker + supervisor and returning `supervisee_presence_id` + `instance_id`; `bind_edge` accepting `supervisee_pane` and optional `instance_id`; `create_dispatch` invoking `adapter.send(...)` and settling `delivery_state` + `vendor_turn_id`; `_handle_review_pass` forwarding `prompt` and refusing `"unknown"` `supervisor_harness`.
  - `mcp_server.py` & `cli.py`: exposed `effort` on `supervision_review_pass` / `review-pass`, `supervisee_pane` on `supervision_bind`, `--include` alias on `review-pass --path`, and env-inferred `supervisor_harness` / `caller_harness`.
  - `hooks.json`: `ROOT="${PLUGIN_ROOT:-$PWD}"` fallback (0 `hooks.json` warnings in `agy plugin validate`).
  - `0-context.md`: added `hooks.json` and `scripts/agy_hook.py` to provider hooks row.
- **Fresh independent verifier (`d6992b1f`) PASS on `92870c9b`:** `199 passed, 1 skipped`, live Postgres 18.7 `4/4 passed`, `agy plugin validate` passed (0 `hooks.json` / `SKILL.md` / MCP tool-name warnings), runtime CLI/MCP/service/review-pass probes passed, `ruff`/`format`/`complexipy <= 15`/`ty` green, 0 `capture-pane` hits, clean working tree. Ready for Human UAT retry.

## 2026-12-07 — Live `supervision_review_pass` verified end-to-end on both Codex and Claude (`1fa97563`)

- **Fixed three additional real UAT #2 blockers exposed on resumed `agy` + live execution:**
  1. `mcp_server.py` / `mcp_config.json` / `.mcp.json` / `codex-mcp.json`: added `--harness {agy,claude,codex}` flag in each provider's MCP config + `initialize` `clientInfo.name` fallback + optional `supervisor_harness` on `supervision_review_pass` schema, so resumed `agy` sessions without `SessionStart` or `ANTIGRAVITY_*` env vars deterministically resolve `supervisor_harness = "agy"` (`86295b38`).
  2. `review_pass.py`: added `--skip-git-repo-check` to `codex exec` (since staged `/tmp/denubis-review-*` trees intentionally omit `.git`).
  3. `client.py` / `mcp_server.py`: raised `io_timeout` to `600 s` for `review_pass` (and `30 s` for `spawn_worker`/`new_session`/`create_dispatch`) instead of the `5 s` default (`1fa97563`).
- **Live end-to-end smoke verified (`1fa97563`)** via real `supervision-mcp --harness agy` → `SupervisionDaemon` → `supervision_review_pass` (zero `SessionStart`, zero `ANTIGRAVITY_*` env):
  - `LIVE_CODEX` (`gpt-6.2-sol`, `sandbox: read-only`, `effort: low`): `ok: true`, `supervisor_harness: "agy"`, `text: "LIVE_CODEX_OK"`.
  - `LIVE_CLAUDE` (`claude -p`, read-only disallowed tools, `effort: low`): `ok: true`, `supervisor_harness: "agy"`, `text: "LIVE_CLAUDE_OK"`.
- **Automated checks:** `200 passed, 1 skipped`, `ruff`, `complexipy <= 15`, `ty`, and `agy plugin validate` all green.

## 2026-12-07 — Live UAT #1 `spawn` → `bind` → `send` verified end-to-end on `gpt-6.2-sol` (`e201bf90`)

- **Fixed UAT #1 `supervision_send` refusal (`e201bf90`):**
  - `adapters/codex.py`: `CodexAdapter.spawn()` now launches a detached `codex app-server --listen unix://<sock>` (in `0700` dir) before opening the Codex TUI pane and polls `loaded_threads()` to capture initial `thread_id`; `CodexAdapter.send()` also auto-discovers the single loaded thread if `vendor_session_id` is absent.
  - `service.py`: `_register_spawned_worker` populates `vendor_session_id` and `capabilities`; `_deliver_dispatch_if_capable` returns `delivery_error`/`delivery_error_code` on refusal and backfills `vendor_session_id` on confirmed delivery.
- **Live end-to-end verification (`e201bf90`)** in a scratch `supervision-loop` tmux window against real `gpt-6.2-sol`:
  - `supervision_spawn` → created live socket `/tmp/denubis-codex-sockets/codex-01a24df6-...sock`, spawned `%680`, captured `thread_id`, returned `supervisee_presence_id` + `instance_id`.
  - `supervision_bind` (`supervisee_pane="%680"`, `mandate="plan"`) → `edge_id: 01a24df6-4b4b-7006-8b5e-37fbe2e5fe24`.
  - `supervision_send` → **`delivery_state: "confirmed"`**, `vendor_turn_id: "01a24df6-4b79-7d32-a9f4-1c07c1915ec4"` (`LIVE_UAT1_SPAWN_BIND_SEND_PASSED_OK`).
- **Automated gates:** `204 passed, 1 skipped`, live Postgres 18.7 `4/4 passed`, `ruff`/`format`/`complexipy <= 15`/`ty` all green.

## 2026-12-07 — Live Codex approval inspection & execution wired (`1e1b82ac`)

- **Committed `1e1b82ac` on `feat/any-to-any-supervision`:**
  - `adapters/codex.py`: added `CodexAdapter.pending_approvals(presence)` querying live `serverRequest` approvals from `codex app-server`, and updated `check_presence` to auto-resolve `thread_id`.
  - `service.py`: `inspect_edge` now returns live `pending_approvals` and `live_status`; `record_approval_decision` (`supervision_approve`) invokes live `adapter.approve(...)` and captures `post_approval_message` (failing closed before audit write if refused); `bind_edge` accepts optional `approval_mandate` (`task_statement`, `cwd_root`, `expires_at`).
  - `mcp_server.py`: exposed optional `approval_mandate` on `supervision_bind` and raised `io_timeout` to `30 s` for `inspect_edge` and `record_approval`.
- **Verification:** `208 passed, 1 skipped`, live Postgres 18.7 `4/4 passed`, `ruff`/`format`/`complexipy <= 15`/`ty` all green.

## 2026-12-07 — Human UAT accepted & `feat/any-to-any-supervision` normalised (`a8d1de2c`)

- **Human UAT accepted:** Brian confirmed UAT passed (`"ok, looks good. merge it /denubis-plan-and-execute:merge-to-main -- tested"`).
- **Normalised task branch (`feat/any-to-any-supervision` in `.worktrees/any-to-any-supervision`):**
  - Squashed provisional/fix series (`0c0222ca`..`1e1b82ac`) into one coherent commit: `a8d1de2c` (`feat(external-agents): add any-to-any tmux supervision loop (denubis-supervision, adapters, MCP, review-pass, AC-12 retirement)`).
  - **Exact accepted tree verified:** `BEFORE_TREE = AFTER_TREE = 594d1d1eb2ba60420675d1d06b3e349220881078` (`EXACT_TREE_MATCH_OK`).
  - **Post-normalisation test rerun:** `uv run --frozen --offline pytest tests/test_supervision_*.py tests/test_hook_uv_script_contract.py tests/test_codex_marketplace.py tests/test_antigravity_plugins.py -q` → **`208 passed, 1 skipped in 6.68s`**, clean `git status -s`.
- **Merge blocker noted:** `main` currently has uncommitted edits from Brian's concurrent `denubis-hook-quiet-agents` session (including `docs/architecture/decisions/README.md`, which overlaps `feat/any-to-any-supervision`). Left `main` untouched to avoid clobbering that session's work; ready for `/denubis-plan-and-execute:merge-to-main` once `main` is clean.

## 2026-12-07 — Live UAT #1 approval & wake failure recorded (returning to implementation)

- **Observed live on `remed-6a` (`edge_id: 01a24e83-...`, pane `%684`):**
  - `sol` stopped on a real `npm run e2e` approval prompt.
  - `supervision_inspect` showed `live_status: {"active_flags": ["waitingOnApproval"], "thread_status": "active"}`, but `pending_approvals: []` and `events: []`, and no wake ping arrived in `agy`.
  - Root cause: `CodexAdapter` opened short-lived per-RPC WebSockets (`connect -> call -> close`) rather than maintaining a persistent subscribed watcher connection per spawned `codex app-server` socket, so `item/*/requestApproval` and `turn/completed` were never captured in real time, and no `supervision_retire` verb existed to clean up old spawned panes/servers.
- **Action:** Implementing persistent `CodexSocketWatcher`, real-time `permission_request`/`stop` event recording + idle supervisor wake push, and `supervision_retire` in `.worktrees/any-to-any-supervision`, then verifying live against a real `gpt-6.2-sol` approval prompt.

## 2026-12-07 — Gate 1 LIVE PASS (43-col `gpt-6.2-sol`, `fba68266`)

- **Fixed & committed:**
  - `3199b94c`: persistent `CodexSocketWatcher`, real-time `permission_request`/`stop` event recording + fixed-pointer wake push, and `supervision_retire` (`211 passed, 1 skipped`, `ruff`/`complexipy <= 15`/`ty` green).
  - `fba68266`: pass `-C cwd` to `codex` TUI and `cwd=cwd` to private `codex app-server` on `spawn`/`new` (caught live by Gate 1's `cwd_root` safety check).
- **Live proof (`gate1_live_codex.py` on `fba68266`, 43-col pane `%692`, real `gpt-6.2-sol`):**
  1. `SPAWN OK`: `%692`, `thread_id: 01a24ea9-6f66-7652-8c89-b12bf26d2a2f`.
  2. `BIND OK`: `edge_id: 01a24ea9-70b5-7080-9fa0-4501a494ce90`, `mandate_id: 01a24ea9-70b5-7080-9fa0-4502d3131a9d`.
  3. `SEND OK`: `vendor_turn_id: 01a24ea9-7164-7242-9741-7161861946a7`.
  4. `INSPECT LIVE APPROVAL OK`: caught real `item/commandExecution/requestApproval` (`request_id: 0`, exact `command`, `cwd`, `reason`) and recorded `events: ['permission_request']`.
  5. `APPROVE OK`: single-action `accept` wrote marker once, recorded `audit_id: 01a24ea9-8dff-70df-ac72-61968982140b`, captured `post_approval_message`.
  6. `STOP EVENT OK`: recorded `stop` event (`01a24ea9-8e9f-70be-ac0a-af7923b53ca5`) on `turn/completed`.
  7. `RETIRE OK`: closed pane `%692`, stopped watcher, terminated `codex app-server` (`GATE1_LIVE_ALL_PASSED_OK`).

## 2026-12-07 — Gate 2 (`agy 1.5.25`) & Gate 3 (`claude 2.1.332`) LIVE results

- **Root cause of pre-tool hook denial on `gate1_live_codex.py` identified:** `agy_approver.py` denied `marker.unlink()` on a computed `Path.home() / ".cache"` path outside `/tmp`. Keeping scratch test scripts strictly under `/tmp` runs cleanly under the sanctioned hook.
- **Gate 2 (`agy 1.5.25` live — `gate2_live_agy.py`):**
  - `SessionStart` fired live on first conversation turn and registered `agy` presence (`vendor_session_id = conversationId`).
  - `Stop` hook fired live and recorded `stop` event; `AgyAdapter.approve()` refused cleanly (`unsupported_capability`, ADR 0012).
  - **Empirical finding:** `agy 1.5.25` passes `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` only to `run_command` subprocesses, NOT to `SessionStart` or `Stop` hooks (`endpoint_addr: null`, `has_csrf_in_ram: false`). Activating Decision 1's documented fallback (`supervision-ctl wait --once --edge-id <id>`) so idle `agy` supervisors wake cleanly via native background-task notification with zero polling and zero CSRF tokens.
- **Gate 3 (`claude 2.1.332` live — `gate3_live_claude.py`) — PASS:**
  - `SessionStart` registered live `session_id` + `$CLAUDE_CODE_MESSAGING_SOCKET` (`/run/user/1000/cc-socks/973353.sock`).
  - `ClaudeAdapter.send()` delivered live (`priority: "later"`, unique `dispatch_id`, `delivery_state: "confirmed"`).
  - `supervision-claude.py` recorded live `stop` event (`last_assistant_message`).
  - `ClaudeAdapter.compact()` refused cleanly (`unsupported_capability`).
  - `GATE3_LIVE_CLAUDE_ALL_PASSED_OK`.


## 2026-12-07 — Decision 1 `wait --once` Fallback, Host Gates, & Final Fresh Verification (`167b9b3e`)

- **Committed (`167b9b3e` on `feat/any-to-any-supervision`):**
  - Added `wait_event` RPC (`threading.Condition` wake on event append, zero polling) in `service.py` and `supervision-ctl wait --edge-id <id> --once [--timeout S] [--after-event-id ID]` in `cli.py`, with unit coverage in `tests/test_supervision_daemon.py`.
  - Documented `supervision-ctl wait --once` and `supervision_retire` in `plugins/denubis-external-agents/skills/supervising-codex/SKILL.md` and trimmed frontmatter `description` to 139 chars so `tests/test_skill_descriptions.py` (`433 passed`) and full repo pre-commit `pytest` pass cleanly.
- **Host gates on `167b9b3e`:**
  - Live Postgres 18.7 (`test_supervision_schema.py`): **`4 passed in 0.29s`** (including `test_live_postgres_throwaway_schema_constraints`).
  - `claude plugin validate --strict`: **Passed** (in pre-commit on `167b9b3e`).
  - `agy plugin validate plugins/denubis-external-agents`: **Passed** (0 `SKILL.md` truncation warnings, 0 `hooks.json` warnings, 0 MCP tool-name warnings).
  - `check_durable_records.py docs/architecture/decisions/2026-12-06-bbs-any-to-any-supervision-core.md`: **exit 0**.
- **Final fresh independent verifier (`fresh-surface-verifier` `5d56d95a` on `167b9b3e`) — VERDICT: PASS:**
  - Focused pytest suite: **`815 passed, 1 skipped`**.
  - CLI probes (`supervision-ctl --help`, `wait --help`, `retire --help`, missing-socket `status`): all clean JSON/exit codes, zero tracebacks.
  - MCP stdio probe (`supervision-mcp --harness agy`): **14** `supervision_*` tools (including `supervision_retire`), max prefixed length **55 chars** (`<= 64`).
  - Static gates (`ruff check`, `ruff format --check`, `complexipy <= 15` max 14, `ty check`): all **Passed**.
  - Invariants: `0` `capture-pane` hits in `src/`, `SKILL.md` **9,392 bytes** (`< 24,000`), `python3 -I` stdlib-only import clean (`FORBIDDEN_MODS: []`), retired October docs and bare `hooks/hooks.json` absent.
- **Ready for final Human UAT sign-off** before branch normalisation and human-authorised merge.
