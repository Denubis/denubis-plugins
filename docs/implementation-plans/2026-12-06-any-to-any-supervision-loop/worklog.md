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

- **Implemented in isolated `feat/sup-o1-core` worktree**:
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

- **Live Postgres 18.7 verification (O1a):** `uv run --with 'psycopg[binary]>=3.2' pytest tests/test_supervision_schema.py -v` passed `4/4` against local Postgres 18.7 (throwaway schema DDL negative-insert checks + full `PostgresStore` round-trip). Cleaned up the `feat/sup-o1-core` worktree and deleted `feat/sup-o1-core`.
- **Outcome 1b (`/home/brian/people/Brian/permission-queue`, branch `feat/supervision-daemon`, commit `5f4e6b5`):**
  - Added `denubis-supervision[daemon]` dependency, replaced `codex_supervisor.py` `importlib` path-loader in `src/permission_queue/codex_pane_state.py` with direct `denubis_supervision.legacy_classifier` import (ADR 0040), added opt-in `src/permission_queue/supervision_daemon.py` + `systemd/denubis-supervision.service` (never auto-enabled on boot), and tests (`258 passed`, `ruff` + pre-commit green).
- **Outcome 2 (`feat/sup-o2-codex` worktree -> joined into `feat/any-to-any-supervision`):**
  - Implemented `adapters/codex.py`, `hooks/codex-hooks.json`, `hooks/supervision-codex.py`, `tests/test_supervision_codex_adapter.py`, `tests/test_supervision_review_gate.py`.
  - Independent `code-reviewer` (`a5b4c109`) caught 5 real defects (hook `presence_id` correlation, `send()` `uncertain` vs `refused` classification, post-approval wait loop, fail-closed missing `cwd` on `approve`, and `quota()`/`context()` implementation); all 5 fixed and verified (`94 passed`, `ruff`/`complexipy <= 15`/`ty` green, 0 `capture-pane` hits).
- **Outcome 3 (`feat/sup-o3-agy` worktree -> joined into `feat/any-to-any-supervision`):**
  - Implemented `adapters/agy.py`, `mcp_server.py`, `hooks.json`, `scripts/agy_hook.py`, `mcp_config.json` (server key shortened to `"sup"` after `agy plugin validate` caught 64-char tool-name prefix limit), `.mcp.json`, `tests/test_supervision_agy_adapter.py`, `tests/test_supervision_mcp.py`, and extended `tests/test_antigravity_plugins.py`.
  - Independent `code-reviewer` (`42623bfc`) caught 7 defects (MCP RPC method wiring, `supervision_review_pass` schema, `agy_hook.py` UUIDv7 `producer_key` & unset `presence_id` handling, `$PLUGIN_ROOT` anchoring, unconditional `ANTIGRAVITY_*` env scrubbing); all fixed and wired cleanly in `service.py` + `tmux.py` + `plugins/denubis-external-agents/pyproject.toml` (`supervision-mcp` entry).
  - Combined checks on `feat/any-to-any-supervision`: `144 passed, 1 skipped`, `ruff` 0 errors, `complexipy <= 15` across all modules, `agy plugin validate` passed (remaining warnings are O4's `SKILL.md` >24 KB and bare `hooks/hooks.json`).

## 2026-12-06 — Outcome 4 joined & complete-surface verification passed

- **Outcome 4 (`feat/sup-o4-claude` worktree -> joined into `feat/any-to-any-supervision`, commit `2003310d`):**
  - Implemented `adapters/claude.py`, `review_pass.py`, `hooks/claude-hooks.json`, `hooks/supervision-claude.py`, `<24 KB` `skills/supervising-codex/SKILL.md` (`8,482` bytes, down from `60,936`), `codex-peer-review` & `paper-review` transport wiring, superseding ADR `docs/architecture/decisions/2026-12-06-bbs-any-to-any-supervision-core.md` (with scrubbed November `0.163.0` summary and raw-source resolvers), `0-context.md` update, and deletion of bare `hooks/hooks.json` + superseded October docs.
  - Independent `code-reviewer` (`151b64d7`) and `test-analyst` (`86f55a99`) caught 6 defects (`SessionStart` `register_presence`, `task_statement` & `steer` `dispatch_id`, recursive `.gitignore` & `root`-confined `grep -nF`, `cli.py` `review-pass` + `service.py` live `pending_wake` pull / `plan`-edge guard / `PostgresStore` presence lookup, Codex `mcpServers`, and ADR raw-source resolvers); all 6 fixed before join.
  - Removed the `feat/sup-o4-claude` worktree (`git branch -d feat/sup-o4-claude`) and removed the stale `supervision-infrastructure` worktree (AC-12).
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
- **State:** Isolated task branches (`feat/any-to-any-supervision`, `feat/supervision-daemon` in `/home/brian/people/Brian/permission-queue`) remain unmerged pending Human UAT.

## 2026-12-07 — Human UAT #2 failure recorded (returning to implementation)

- **Observed failure (Brian live UAT #2 on `global-instructions-redesign`):**
  1. `supervision_review_pass` returned in ~2s with `{"ok": true, "review_output": {}, "edge_id": null, "supervisor_harness": "unknown"}` on both Astra (`codex`, `gpt-6.2-astra`) and Fable (`claude`, `claude-fable-5-2`), immediately tearing down the pane and staging dir without executing the prompt or collecting output. Root cause: `service._handle_review_pass` called `run_review_pass()` without passing `prompt` or an `execute_review` runner, and `run_review_pass()` defaulted `output = {}` and `ok = True` when `execute_review is None`.
  2. `supervisor_harness` reported `"unknown"` because `agy` plugin `hooks.json` used `$PLUGIN_ROOT` (unset by `agy` on hook invocations, which run with `PWD = plugin_root`) so `SessionStart` did not register presence, and `mcp_server.py` did not infer caller harness from env.
  3. `supervision_review_pass` MCP schema omitted `effort` (preventing ADR 0006 `effort="medium"` for Astra/Fable).
- **Action:** Fixing all 3 bugs on `feat/any-to-any-supervision`, re-running tests + fresh verifier, and re-installing into `agy` before re-presenting UAT #2.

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
- **Normalised task branch (`feat/any-to-any-supervision`):**
  - Squashed provisional/fix series (`0c0222ca`..`1e1b82ac`) into one coherent commit: `a8d1de2c` (`feat(external-agents): add any-to-any tmux supervision loop (denubis-supervision, adapters, MCP, review-pass, AC-12 retirement)`).
  - **Exact accepted tree verified:** `BEFORE_TREE = AFTER_TREE = 594d1d1eb2ba60420675d1d06b3e349220881078` (`EXACT_TREE_MATCH_OK`).
  - **Post-normalisation test rerun:** `uv run --frozen --offline pytest tests/test_supervision_*.py tests/test_hook_uv_script_contract.py tests/test_codex_marketplace.py tests/test_antigravity_plugins.py -q` → **`208 passed, 1 skipped in 6.68s`**, clean `git status -s`.
- **Merge blocker noted:** `main` currently has uncommitted edits from Brian's concurrent `denubis-hook-quiet-agents` session (including `docs/architecture/decisions/README.md`, which overlaps `feat/any-to-any-supervision`). Left `main` untouched to avoid clobbering that session's work; ready for `/denubis-plan-and-execute:merge-to-main` once `main` is clean.

## 2026-12-07 — Live UAT #1 approval & wake failure recorded (returning to implementation)

- **Observed live on `remed-6a` (`edge_id: 01a24e83-...`, pane `%684`):**
  - `sol` stopped on a real `npm run e2e` approval prompt.
  - `supervision_inspect` showed `live_status: {"active_flags": ["waitingOnApproval"], "thread_status": "active"}`, but `pending_approvals: []` and `events: []`, and no wake ping arrived in `agy`.
  - Root cause: `CodexAdapter` opened short-lived per-RPC WebSockets (`connect -> call -> close`) rather than maintaining a persistent subscribed watcher connection per spawned `codex app-server` socket, so `item/*/requestApproval` and `turn/completed` were never captured in real time, and no `supervision_retire` verb existed to clean up old spawned panes/servers.
- **Action:** Implementing persistent `CodexSocketWatcher`, real-time `permission_request`/`stop` event recording + idle supervisor wake push, and `supervision_retire` on `feat/any-to-any-supervision`, then verifying live against a real `gpt-6.2-sol` approval prompt.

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


## 2026-12-08 — Pre-Code Empirical Uncertainty Probes (U1–U4, zero repo edits)

- **U2 — `supervision-ctl` inside `agy 1.5.25` Standard Sandbox Mode + real `agy_approver.py`:**
  - `uv run --project /home/brian/.gemini/config/plugins/denubis-external-agents --offline supervision-ctl ...` (without `--no-sync`) **FAILED** (`Read-only file system (os error 30)` writing temp file under read-only installed plugin dir).
  - `PYTHONPATH=... python3 -m denubis_supervision.cli` **DENIED** by `agy_approver.py` (`this project routes Python through uv`).
  - **`uv run --project /home/brian/.gemini/config/plugins/denubis-external-agents --no-sync --offline supervision-ctl --socket /tmp/denubis-probe-u2/hub.sock <verb>`** **PASSED** (`ping`, `status`, `tail` from `cwd="/tmp"` over real `0700`/`0600` `/tmp` Unix socket): **0 sandbox errors, 0 `agy` prompts, 0 `agy_approver.py` prompts**.
- **U1 — External cross-LS `agy agentapi send-message` wake + half-typed draft survival (`%716`, `conv_id: 679a6060-...`, `localhost:35337`):**
  - **PASSED (`U1_SYSTEM_MSG_RESULT`):** External shell with only target pane's `(ANTIGRAVITY_LS_ADDRESS, ANTIGRAVITY_CSRF_TOKEN, ANTIGRAVITY_PROJECT_ID)` ran `agy agentapi get-conversation-metadata` (`rc=0`) and `agy agentapi send-message` (`rc=0`), **woke the idle `agy 1.5.25` pane**, executed a real turn (`marker_written: true`, `U1_WAKE_OK`), and **preserved the half-typed draft (`draft_still_visible: true`)**.
- **U3 — Option A `agy` worker & plan-mode bootstrap (`%715`, `%716`, `%717`):**
  - **U3a (`--prompt-interactive`):** Bare non-git `/tmp` dir gave empty workspace `cwd` (`invalid PreToolUse: cwd must not be empty`). With a git repo + `--add-dir <cwd>`, `--prompt-interactive` booted cleanly, ran `run_command` to capture all 5 vars (`ANTIGRAVITY_CONVERSATION_ID`, `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN`, `ANTIGRAVITY_PROJECT_ID`, `TMUX_PANE`), stayed interactive, and accepted follow-up `agentapi send-message` turns.
  - **U3b (`--mode plan`):** **FAILED as a mechanical write barrier** (`plan_cmd_file_exists: true`, `plan_write_file_exists: true` — `%717` executed both `run_command` write and `write_file` while displaying `Plan mode: research & plan only`). For `agy` `review-pass`, read-only protection must rely on `/tmp` throwaway staging + session-only `--settings` deny rules (`write_file(*)`, `edit_file(*)`) rather than `--mode plan` alone.
- **U4 — `agy` native permission prompt external visibility:**
  - `GetConversation` returned empty `state: {}` and no external waiting-for-approval signal was observed (`UNPROVEN`); record `agy` external prompt visibility as unsupported on `agy 1.5.25` rather than promising it.
- **Cleanup:** Closed leftover `%702` plus both scratch panes `%716`, `%717` (`CLEANUP_REMAINING_PANES: %588`). Also recorded Brian's layout feedback: `tmux.py` `split_window` must use side-by-side (`-h`) instead of horizontal stacked strips.

- **U3c — `agy 1.5.25` mechanical read-only barrier (`--settings`, `%720`):**
  - **PASSED:** `--settings '{"permissions":{"deny":["write_file(*)","edit_file(*)"]}}'` mechanically blocked `write_file` (`file_created: false`, `"Permission denied ... Matches user-configured deny rule"`).
- **U4 (re-run with positive control, `%721`, `conv_id: 78eea815-...`):**
  - Forced a genuine open native `agy` permission dialog (`Allow creation of this file? > 1. Yes, allow creation`) via `--settings '{"permissions":{"ask":["write_file(*)"]}}'`.
  - While the dialog was confirmed open in `%721`: `GetConversation` reported only `"runState": "RUN_STATE_RUNNING"`, `agentapi get-conversation-metadata` returned static workspace metadata only, and `transcript.jsonl` stopped at `step_index: 3` (`PLANNER_RESPONSE`, `status: "DONE"`).
  - **Verified conclusion:** `agy 1.5.25` exposes zero external non-scraping signal for an open native permission dialog (ADR 0012 shown-only stays genuinely unsupported by `agy 1.5.25`).
- **X1 + X1b — Codex `0.172.0` (`gpt-6.2-sol`) live probes (`%725`, `%731`):**
  - **PASSED across every remaining verb:** `decline` (`resolved`, marker not written), stale-retry refusal (`refused: approval request_id is stale`), `steer` (`ok`), `interrupt` (`ok` → `interrupted`), `compact` (`outcome: compacted`), `new` + follow-up `send` on the new `thread_id` (`confirmed` → `completed`), and `wake` on an idle Codex thread (`confirmed` → `completed`).
- **C1 + C2 — Claude `2.1.332` (`haiku`) live probes (`%730`, `session_id: 5d937fbb-...`):**
  - **PASSED across every remaining verb:**
    - `C1a`: Held `PermissionRequest` → central `allow` (`ClaudeState` while held: `blocked / Claude native waiting; permission prompt`; marker written; `PostToolUse` fired).
    - `C1b`: Held `PermissionRequest` → central `deny` (marker NOT written).
    - `C1c`: Held `PermissionRequest` → native pane `Yes` (`Enter`) immediately transitioned `ClaudeState` from `blocked (permission prompt)` → `running (Claude native busy)` (`native_marker: True`).
    - `C2`: Mid-turn default-priority `steer` (`confirmed`) and `Esc` `interrupt` (`interrupted`).
  - **Operational catch (same as Codex):** A brand-new untrusted `/tmp` directory pauses Claude on `"Do you trust the files in this folder?"` before `SessionStart` fires; trusted workspaces fire `SessionStart` in ~2s.
- **Cleanup:** Every probe pane closed cleanly (`REMAINING_PANES: %588`).

- **U4b — `agy 1.5.25` `PreToolUse` + `PostToolUse` hook probe (`task-1016`, `.agents/hooks.json` + `--settings ask` on `write_file(*)`):**
  - **Visibility before popup (`pre_seen_before_popup: true`):** `PreToolUse` fired with exact `(tool_id, tool_name, tool_args)` *before* the native `Allow creation of this file?` popup appeared.
  - **Hook `deny` (`file_created: false`, `saw_popup: false`):** Returning `{"decision": "deny"}` from `PreToolUse` hard-blocked the tool call before any popup appeared.
  - **Hook `allow` (`saw_popup: true`, `file_created: false`):** Returning `{"decision": "allow"}` did **not** override `agy`'s `ask` rule (`Deny > Ask > Allow`), confirming a supervision `PreToolUse` hook cannot accidentally bypass native sandbox/approver gates (ADR 0012).
  - **Conclusion:** Installing `PreToolUse` + `PostToolUse` in `plugins/denubis-external-agents/hooks.json` (no-op `{}` for unbound sessions) solves `agy` approval visibility AND out-of-scope `deny` cleanly while preserving human-in-pane `allow`.
  - **Cleanup:** `REMAINING_PANES: %588`.


## 2026-12-09 / 2026-12-10 — Steps 2–4 Implementation, Dogfooding Fixes, & Live PostgreSQL 18.7 Proofs

### Commits on `feat/any-to-any-supervision`
- `062e470d`: Steps 2.1/2.2 — `PostgresStore.find_active_presence()` `::text` casts, `/tmp/denubis-supervision-<uid>/hub.sock` shared resolver + `0700`/`0600` + `flock` before epoch/unlink, fail-closed daemon, `DENUBIS_LIVE_TESTS=1` gate.
- `09ae1ae7`: Steps 2.3/2.4 — full `supervision-ctl` CLI parity, `codexw`, `-h` tmux layout, unified exclusive-claim wake, Claude held `PermissionRequest`, `agy` `PreToolUse`/`PostToolUse` + thin `agy_approver_intake.py` + server-only 6-field `adapters/agy_input_guard.py`.
- `b61d3f19`: Steps 2.5/2.6/2.7 — Codex 64 MiB frame cap, `new` rebinding, durable `retire`, async `review-pass`, `--include-confirmed`, `AC-08`/`AC-11`/`AC-13` gates.
- `881d4e69`: Post-cutover cleanup — sandboxed daemon-side tmux upsert, `PostToolUse` `hooks.json` matcher+hooks schema fix, and `mcp_config.json` removal after live 5-verb `agy` CLI cutover passed in Standard Sandbox Mode with zero prompts.
- `1d7ce5ca`: Live approval fixes caught during Step 3.1/3.2 — `hold_permission_request`/`report_agy_*` added to `_CALLER_METADATA_METHODS`, non-UUID vendor request ID normalisation for Postgres `approval_audit.request_id UUID`, `bash -lc` quote-aware target path extraction, Codex `item/fileChange/requestApproval` correlated path checks & `grantRoot` refusal, `ClaudeAdapter.pending_approvals`, and `PermissionRequest` `matcher: ".*"`.
- `7bae8bde`: Sample Claude permission state immediately and poll every 50 ms.
- `dd8a9e54`: Dogfooding fixes — `CodexRpcWire` mid-frame deadline extension + `CodexSocketWatcher` auto-reconnect/resubscribe, 25 s CLI timeout on `record_approval`, `BrokenPipeError` handling on daemon socket writes, live adapter items on `tail`, and `agy` bootstrap project resolution.
- `02fb3b10`: Support `agy 1.5.27`'s four-option approval dialog and trailing blank pane rows.
- `03e474fe`: Durable PostgreSQL-backed bound async `review-pass` (`supervision_edges`, `dispatches`, `returns` surviving teardown and fresh service epoch), mechanical `agy` file+shell write deny, and opt-in `tests/test_supervision_live_matrix.py` (`@pytest.mark.live`).

### Commits on `permission-queue:feat/supervision-daemon`
- `2a554f8`: Shared `/tmp/denubis-supervision-<uid>/hub.sock` resolver + fail-closed Postgres startup.
- `daa790a`: `AgySupervisionBridge` (`src/permission_queue/agy_supervision.py`), `board.py` `agy/preToolUse/requestApproval` options, `ClaudeState` checker wired into `supervision_daemon.py`.
- `2cf3c2c1`: Resolve `ClaudeState` from the bound tmux pane across sessions.
- `1e6e7242`: Wire `AgySupervisionBridge` into `permission-queue`'s live TUI source loop with occurrence fencing (verified live against disposable daemon on edge `01a25d62-a8e9-71cc-bce6-4782621c2573`; `263 passed, 0 failed`).

### Live PostgreSQL 18.7 Verification Summary (Steps 3 & 4 — verified as `agent_record_reader`)
- **Step 3 `agy` 5-verb CLI cutover (`ping`, `register`, `status`, `inspect`, `tail` across 2 turns in Standard Sandbox Mode):** PASSED, `0` prompts, single upserted presence `01a25908-a13c-707f-89ce-bf7aa9d430f2`, `0` CSRF in Postgres, socket `0700`/`0600`.
- **Step 3.1 Live Codex `0.172.0` (`gpt-6.2-sol`, 43-col `-h` + `codexw`):** PASSED (`presence: 01a25a95-b238-...`, `edge: 01a25a95-b24a-...`, accept audit `01a25a95-e76b-...`, decline audit `01a25a95-ffaa-...`, stale-retry refused, outside-path `/tmp/...` refused, `steer`/`interrupt`/`compact` confirmed, >1 MiB WebSocket `tail` `1,200,435` chars, `new` + follow-up `send`, `codexw` presence `01a25a96-4daa-...` automatic idle wake delivered, clean `retire`).
- **Step 3.2 Live Claude `2.1.332`:** PASSED (`AskUserQuestion` disabled, held allow `01a25cdb-3609-...`, held deny `01a25cdb-475c-...`, outside-checkout Write refused, native `Escape` retirement + identical retry approved `01a25ce4-8bea-...`, native `Yes` retirement, `steer`/`interrupt`, Claude supervisor idle wake `01a25ce1-402b-...`).
- **Step 3.3 Live `agy 1.5.27` (43-col) & `AC-03`:**
  - `AC-03` daemon-down `<500 ms` fail-open: Claude `72.4 ms`, Codex `68.5 ms`, `agy` `68.6 ms`, `agy_approver_intake.py` `98.5 ms`.
  - Option A `→ agy` worker (`01a25d12-f969-...`, `edge: 01a25d13-82fd-...`, `dispatch: 01a25d13-8eef-...`, `0` CSRF in Postgres): `send`/`steer`/`interrupt`/`retire` PASSED.
  - Native `agy` `allow` zero-AI-turn settlement + `PostToolUse` clear + late/closed-dialog refusal (`0` false audits, `edge: 01a25d48-5133-...`) PASSED.
  - Single-wake `ask` (`edge: 01a25d77-2b45-...`, wake `01a25d77-706b-...`, audit `01a25d77-7db1-...`) PASSED.
  - Live `agy` supervisor idle wakes on `permission_request` (`01a25d36-96c8-...`) and `stop` (`01a25d36-a899-...`) + `AC-10` zero injection leak PASSED.
- **Step 3.4 Live `AC-08` / `AC-13` / `AC-11`:** Disk mutation refused (`01a25cdc-e10b-...`), vague feedback refused, 3rd rejection durable `halted` (`01a25cdc-e1b1-...`) + open-question ticket + pane notice, supervisor A replacement retiring only A (`01a25ce1-3c47-...`) while B continued (`01a25ce1-402b-...`), daemon restart expiring both while preserving all 4 Postgres edges.
- **Step 4 Full 3×3 Live Matrix (`9/9` PASSED with clean pane teardown):**
  - `claude → claude`: presence `01a25d67-d3e6-71b2-90e9-b2cc62465592`, edge `01a25d67-d53a-72bf-8401-85ce56fc8d13`, dispatch `01a25d67-d549-7767-874b-a80cb65d2fb2`
  - `claude → codex`: presence `01a25d69-5505-779b-b43a-6df670cb617a`, edge `01a25d69-5536-76bb-a2dc-17e0c8f73cb2`, dispatch `01a25d69-5544-701f-94b0-defef86526f5`
  - `claude → agy`: presence `01a25d6a-d050-742f-b141-669e3ff045c4`, edge `01a25d6b-5481-7609-948d-03a9bc6b4834`, dispatch `01a25d6b-5491-7534-a848-10bce6cf0e2c`
  - `codexw → claude`: presence `01a25d67-f66f-7155-b87e-d92c2c5d9166`, edge `01a25d67-f9e2-762c-a032-2e19c4320faf`, dispatch `01a25d67-f9f2-74cc-8117-4971812bab41`
  - `codexw → codex`: presence `01a25d69-7859-70f8-be72-9ebafe0c6a4d`, edge `01a25d69-7928-728d-8680-3497d1333b63`, dispatch `01a25d69-7951-72a9-98a3-d2a67892625f`
  - `codexw → agy`: presence `01a25d6b-95a5-751b-b552-a1d28259c55d`, edge `01a25d6c-1b42-756c-a1e7-ce38d7cef046`, dispatch `01a25d6c-1b54-74d4-b6f9-e63fbccf6925`
  - `agy → claude`: presence `01a25d69-3336-7272-9bb4-9bf27761e149`, edge `01a25d69-3539-759d-a0d4-0d4f1fff62b5`, dispatch `01a25d69-3548-77f3-a727-d4fea334b293`
  - `agy → codex`: presence `01a25d6a-b428-732c-b295-f674fd8145a1`, edge `01a25d6a-b50d-72ee-aaad-b346e4a33f2a`, dispatch `01a25d6a-b525-731d-bb0d-79f9761e6238`
  - `agy → agy`: presence `01a25d6d-5784-7078-822a-151d7d453d70`, edge `01a25d6d-dd5b-7348-b50b-d957a7da4254`, dispatch `01a25d6d-dd6c-716c-aea7-0e116bd38c41`
- **Step 4 Live Async Bound Cross-Model `review-pass` (`6/6` PASSED, durable Postgres edges/dispatches/returns + `--include-confirmed` + post-teardown & fresh-epoch retrieval + same-harness refusal + `grep -nF` rejections + mechanical `agy` file+shell refusal):**
  - `claude → codex`: edge `01a25d6e-07fc-700d-9772-16d7cce34e3c`, dispatch/return `01a25d6e-0808-707d-986b-ad16a2698e9b`
  - `claude → agy`: edge `01a25d6e-3684-75d7-a875-66aa992d0cd4`, dispatch/return `01a25d6e-3694-75af-8524-974e1bb9944d`
  - `codex → claude`: edge `01a25d76-8d1c-70b5-9645-e1b49903faee`, dispatch/return `01a25d76-8d2a-7177-872c-b9b79cb718f4`
  - `codex → agy`: edge `01a25d6e-c870-7330-9535-0804b04c1720`, dispatch/return `01a25d6e-c87e-775d-947b-002271099ebe`
  - `agy → claude`: edge `01a25d76-5966-777f-aa76-072c4cff7a91`, dispatch/return `01a25d76-597b-778b-9773-84a9389733f2`
  - `agy → codex`: edge `01a25d71-c84e-75db-a590-70bcb035fcb4`, dispatch/return `01a25d71-c85b-71c8-bcdc-909e90e80d58`
- **Test counts (reported separately):**
  - Default mocked supervision suite (`pytest tests -k supervision`): `225 passed, 0 failed, 20 skipped` (`@pytest.mark.live` gated cleanly)
  - `permission-queue` full pytest: `263 passed, 0 failed, 0 skipped`
  - Gated live suite (`DENUBIS_LIVE_TESTS=1`): full run executed `19` live tests + `3` non-live schema tests (`18/19` + `3/3`, 1 Claude review JSON-shape failure fixed and re-verified `3/3` in targeted live retest).

### Step 5.1 Fresh Independent Verifier (`a06800c6` on `03e474fe`, Standard Sandbox Mode)
- **Git state:** clean on `feat/any-to-any-supervision` (`03e474fe`); `plugins/denubis-hook-quiet-agents/` absent from `git diff main...HEAD`.
- **Mocked & plugin test suites:** `225 passed, 20 skipped` (`pytest tests -k supervision`, all 20 skipped are `@pytest.mark.live` gated on `DENUBIS_LIVE_TESTS=1`); `452 passed` (`test_antigravity_plugins.py`, `test_skill_descriptions.py`, `test_codex_marketplace.py`).
- **Static gates (production files):** `ruff check` PASS, `ruff format --check` PASS, `ty check` PASS, `complexipy <= 15` PASS.
- **Minor test-file-only static notes (to fold in on branch normalisation):** `tests/test_supervision_review_gate.py:154` (`service.store.dispatches` typed as `SupervisionStore` instead of `store.dispatches`) and `tests/test_supervision_claude_adapter.py::_start_unix_collector` (`complexipy` 19 vs 15).
- **Invariants:** `python3 -I -S` stdlib-only import PASS (`FORBIDDEN_IN_SYS_MODULES: []`, `SITE_PACKAGES_IN_SYS_MODULES: []`); `capture-pane` confined exclusively to `adapters/agy_input_guard.py:127`; `agy_input_guard` imported exclusively by `adapters/agy.py:16`; `mcp_config.json` absent; `.mcp.json` present; `SKILL.md` `10,157` bytes (`< 24,000`) with 139-char description (`<= 140`); `agy plugin validate` PASS (`mcpServers 0`, `hooks 1`, `skills 3`); `check_durable_records.py` default mode exit `0` (`claude plugin validate --strict` passed in pre-commit on `03e474fe`; `claude` binary absent from sandbox `PATH`).


### Step 5.2 Parallel Supervised Sol Polish & Real-World UAT Fixes (`2026-12-10`)
- Executed via two parallel `gpt-6.2-sol` workers (`%813`, `%814`) supervised end-to-end by `agy` over the live PostgreSQL 18.7 daemon with native push wakes, zero `BypassSandbox` prompts, and clean pane retirement.
- **`permission-queue:feat/supervision-daemon` (`0e109642`):** Changed `--watch-session` default from `"main"` to all tmux sessions (`tmux list-panes -a`, deduplicating linked windows per physical pane) while preserving exact `--watch-session NAME` filtering (`264 passed, 0 failed`; `ruff`, `ty`, `complexipy <= 15`, `bash -n` exit `0`).
- **`feat/any-to-any-supervision` (`346d1d8f`):** Applied Brian's three approved ADR amendments (`0012`, `0040`, `2026-12-06-bbs-any-to-any-supervision-core.md`, citing verbatim approval at `72fff05e` line `2264`) and resolved the two test-file static nits (`test_supervision_review_gate.py`, `test_supervision_claude_adapter.py`).
- **`feat/any-to-any-supervision` (`44eb7f3d`):** Added configurable `review-pass --timeout` (default `1800` s; `--wait` I/O budget `timeout + 60` s), excluded `kind=session_start` from `pop_undelivered_event_for_supervisor` in both `InMemoryStore` and `PostgresStore` (plus marked synthetic bound-review start events delivered), and exposed `review-result --pass-id`.
- **`feat/any-to-any-supervision` (`d88827ab`, cherry-picked from isolated worktree `28eb5006`; temporary worktree & scratch branch removed):**
  - Live-proved Codex `0.172.0` folder-trust skip via inline TOML override on the private app-server (`projects={"<cwd>"={trust_level="trusted"}}`) with `~/.codex/config.toml` and `~/.claude.json` SHA-256 + mtime unchanged before and after.
  - Added structured startup blocker diagnostics (`auth_required`, `trust_required`, `pane_exited`, `still_booting` from live Codex RPC `account/read` + `config/read`; `agy` structured `sign_in_required` in `agy_input_guard.py` with zero raw pane text; zero `capture-pane` outside `agy_input_guard.py`).
  - Fixed Codex `send` to report `system_error` honestly rather than `"thread is busy"`.
  - Live-verified Claude Code `2.1.332` skips the trust prompt cleanly via an isolated `CLAUDE_CONFIG_DIR` without mutating `~/.claude.json`.
- **Combined verification on `d88827ab` (`feat/any-to-any-supervision`):**
  - Mocked / offline supervision tests (`pytest -q tests -k supervision`): **259 passed, 0 failed, 20 skipped** (all 20 skipped are `@pytest.mark.live`).
  - Offline plugin / skill / marketplace tests (`test_antigravity_plugins.py`, `test_skill_descriptions.py`, `test_codex_marketplace.py`): **452 passed, 0 failed**.
  - Static gates across all 37 supervision production + hook + script + test files: `ruff check`, `ruff format --check`, `ty check`, `complexipy --max-complexity-allowed 15` (0 functions > 15) all PASS.
  - `check_durable_records.py` exit `0`; `agy plugin validate plugins/denubis-external-agents` PASS.
- **`permission-queue:feat/supervision-daemon` (`7eb7c6a5`, Sol `%820`, retired cleanly):**
  - Fixed `unique_panes` to upgrade `"unknown"` as well as `"unverified"` across linked windows, added live detection for `agy` panes and wrapper-hosted agents (`codexw`, versioned `claude` binaries), and filtered active supervised subpanes out while normally running/idle while surfacing paused/blocked subpanes with a `[subpane]` indicator.
  - Read-only live comparison across 23 tmux panes on `sillytavern`: visible human-launched agent panes increased from **4 → 12** (`agy` `0 → 4`, `Claude` `1 → 2`, `Codex`/`codexw` `3 → 6`), with 1 active running Codex supervisee hidden and 10 ordinary shell panes remaining under Add panes.
  - Verification: `uv run --frozen pytest -q` **282 passed, 0 failed** (including 18 focused regression tests); `ruff check` (0), `ruff format --check` (9 files), `ty check` (0), `complexipy` (234 functions, max 15), `gitleaks` PASS.


### Step 5.3 Human UAT Sign-Off & Private-Branch Normalisation (`2026-12-10`)
- **Human UAT sign-off:** Brian confirmed live UAT (`"um ... yes?"`, `2026-12-10T16:50:39+11:00`).
- **Normalised `feat/any-to-any-supervision` (Sol `%822`, retired cleanly):**
  - Rewrote the 16 private unpushed commits on base `cc1eea3aab61b2c6bc161e1bb0705026d7f32ec5` into 2 clean local commits (normal pre-commit hooks including pytest, strict plugin validation, and secret checks passed on both):
    - `4aa5c1b62d6772975e0173428934f5aedc3224e7` — `feat(external-agents): add any-to-any tmux supervision loop and cross-model review` (`plugins/`, `pyproject.toml`, `uv.lock`, `tests/`)
    - `d842c3aa3133bd3919dbd7ee3f6f692c0704b59e` — `docs(supervision): record any-to-any supervision ADRs and architecture context` (`docs/`)
  - **Exact tree equality verified:** `BEFORE_TREE == AFTER_TREE == 99b9816689388d54f131d99bae38cf31434c150d`.
  - Clean working tree, no upstream/remote tracking ref, zero paths under `plugins/denubis-hook-quiet-agents/`.
- **`permission-queue:feat/supervision-daemon` readiness check (read-only):**
  - Clean working tree, unpushed, tree `720824b9c6dc5dbe0f73867f89974cefca9b8473`, 7 local commits (still includes 2 `wip(supervision):` commits `2a554f8` and `daa790a` — ready to normalise or squash-merge when Brian merges `permission-queue`).
- **Ready for human-authorised merge handoff:** `/denubis-plan-and-execute:merge-to-main feat/any-to-any-supervision`.


### Step 5.4 Human-Authorised Local Merges & Marketplace Release (`2026-12-10`)
- Executed via supervised Sol workers (`%825`, `%826`, both retired cleanly) under Brian's explicit instruction `"merge all to main please, update marketplace."`
- **`brian-ed3d-plugins` (`main` HEAD `d8085bb1`):**
  - `ec113289`: `Merge branch 'feat/any-to-any-supervision' into main` (zero conflicts).
  - `d8085bb1`: `chore(marketplace): release denubis-external-agents 0.25.0 and denubis-academic 0.21.1` across `.claude-plugin/marketplace.json`, `CHANGELOG.md`, `plugins/denubis-external-agents/{.claude-plugin/plugin.json,.codex-plugin/plugin.json,pyproject.toml}`, `plugins/denubis-academic/{.claude-plugin/plugin.json,.codex-plugin/plugin.json}`, and `uv.lock`.
  - Verification (clean env, `CLAUDE_CONFIG_DIR` unset): full pre-commit pytest **3,277 passed, 43 subtests passed, 34 skipped, 0 failed**; `claude plugin validate . --strict` PASS; `agy plugin validate` PASS; `gitleaks` PASS.
  - Durable-record check noted 2 untouched ADR citations left for Brian's ruling: pre-existing `docs/architecture/decisions/2026-11-24-bbs-codex-question-search-runs-after-showing.md:164` (prompt-exchange directory reference) and `docs/architecture/decisions/2026-12-06-bbs-any-to-any-supervision-core.md:148` (project open-questions path reference).
- **`permission-queue` (`main` HEAD `a28a72e2`):**
  - Flipped `[tool.uv.sources]` in `pyproject.toml` back to `../brian-ed3d-plugins/plugins/denubis-external-agents`, ran `uv lock --offline && uv sync --offline` (installing `denubis-supervision 0.25.0` from `main`), fixed 4 `ty` narrowing diagnostics in `src/permission_queue/claude_state.py`, folded the 2 `wip(supervision):` checkpoints into 5 clean commits, and merged `--no-ff` into `main` (`a28a72e2`).
  - Verification on `permission-queue:main`: `denubis_supervision.__file__` resolved to `/home/brian/people/Brian/brian-ed3d-plugins/plugins/denubis-external-agents/src/denubis_supervision/__init__.py`; `uv run --frozen pytest -q` **282 passed, 0 failed**; `ruff check`, `ruff format --check`, `ty check`, and `complexipy --max-complexity-allowed 15` (`291` functions, max `15`) all passed on all 17 changed Python files.
- **Preserved boundaries:** Nothing pushed, no branch or worktree deleted, `plugins/denubis-hook-quiet-agents/` untouched, `~/.config/systemd/user/` untouched.
- **Follow-up design seed written:** `docs/design-plans/2026-12-10-any-to-any-external-peer-review.md`.


### Step 5.5 Push, Branch Cleanup, & Live Daemon Handoff Check (`2026-12-10`)
- Executed via Sol `%830` (retired cleanly):
  - **`brian-ed3d-plugins` pushed:** `origin/main` advanced `83aa1eb3` → `d8085bb19d3af621e3582a1f150e4f8197299733` (`git ls-remote origin refs/heads/main` read-back matched).
  - **`permission-queue` (`main` `a28a72e2`):** Confirmed local-only (`git remote -v` empty), verified ancestry, deleted merged branch `feat/supervision-daemon` (`git branch -d`).
  - **Feature worktree & `feat/any-to-any-supervision` intentionally retained temporarily:** Live daemon PID `3140439` (started at 14:18 before `permission-queue` cut over to `main`) is still holding `/tmp/denubis-supervision-1000/hub.sock` and serving active Ars worker `%827` in `@328`, while `permission-queue-supervision-daemon.service` is `activating (auto-restart)` hitting `Supervision daemon already running for /tmp/denubis-supervision-1000/hub.sock`. Safe to remove once PID `3140439` is stopped and the `systemd --user` unit takes over.

- **Final cutover verified (`2026-12-10T18:37+11:00`):**
  - `permission-queue-supervision-daemon.service` (`systemd --user`) took over `/tmp/denubis-supervision-1000/hub.sock` cleanly (`active (running)`, Main PID `2744236`).
  - `denubis-external-agents` reinstalled from `main` (`skills: 3`, `hooks: 1`, `mcpServers: 0`).
  - Feature worktree removed and `feat/any-to-any-supervision` deleted (`d842c3aa`).
  - All plan steps complete.
