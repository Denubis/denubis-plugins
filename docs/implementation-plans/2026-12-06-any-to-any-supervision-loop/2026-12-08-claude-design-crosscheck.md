# Critical peer review: revised design (2026-12-08) and remediation plan v3

**Bottom line:** the design and plan are not ready to execute as written. The switch from MCP to `supervision-ctl` rests on a cross-Language-Server (LS) wake that has never been run, and Step 2 removes the working MCP path before Step 3 tests the replacement. Zero-remembering is designed for `agy` supervisors only, and the async `review-pass` has no way to read its result after teardown.

I had no shell here, so quotes are copied from file reads at the cited lines and were not re-run through `grep -nF`. Each finding is labelled VERIFIED (contradiction visible in the staged files) or UNVERIFIED (a missing probe or decision).

## Findings, by consequence

### 1. The load-bearing `agy` mechanism is unverified, and the plan codes it before probing it (VERIFIED)

- `docs/design-plans/2026-12-04-any-to-any-supervision-loop.md:106`
  ```text
  End-to-end cross-LS daemon wake of an idle `agy 1.5.25` supervisor after `supervision-ctl` auto-registration
  ```
- `docs/implementation-plans/2026-12-06-any-to-any-supervision-loop/worklog.md:23` and `:176`
  ```text
  PARTIAL (contract deltas recorded; live cross-LS wake deferred to O3 smoke)
  Activating Decision 1's documented fallback
  ```
- `remediation-plan.md:13` and `:26`
  ```text
  giving zero-remembering automatic idle wakes and Option A
  Remove `mcp_config.json` from `plugins/denubis-external-agents/`
  ```

**Mechanism.** The only observed `agentapi send-message` delivery is same-LS (design `:100`). The one cross-LS attempt failed (`:101`). A process outside any `agy`, using another pane's LS address and CSRF token, has been deferred twice and never run. The design lists it under "Unverified" at `:106`, yet G7, Decision 1 and plan Step 1.2 state it as an outcome.

Two details are also unprobed:
- `adapters/agy.py:146` (`env = scrub_antigravity_env(os.environ)`) strips `ANTIGRAVITY_PROJECT_ID` and never restores it.
- "Delivered into an idle conversation" is not shown to start a turn in an interactive pane with a half-typed composer.

**Consequence.** If the probe fails, Step 2 has already removed the only working `agy` transport, and every `→ agy` cell plus every idle-`agy` wake falls back to `wait --once`. That is the remembering Brian rejected.

**Correction.** Add a gate before Step 2. From a plain shell, set the three variables of an idle scratch `agy` pane, run `agy agentapi send-message`, and confirm a turn starts and the draft survives. Keep `mcp_config.json` until it passes.

### 2. "Zero approval prompts" is observed for the socket, not for running `supervision-ctl` (UNVERIFIED)

- design `:103`
  ```text
  allows read/write access to user-private (`0700`) Unix-domain sockets under `/tmp` with zero approval prompts
  ```
- `2026-12-07-sol-critical-peer-review.md:129`
  ```text
  "matcher": "run_command|read_file|write_file|edit_file",
  ```
- `plugins/denubis-external-agents/pyproject.toml:14`
  ```text
  supervision-ctl = "denubis_supervision.cli:main"
  ```

**Mechanism.** `supervision-ctl` exists only as a console script inside the plugin's uv project. Every shipped launcher reaches it with `uv run --project "$PLUGIN_ROOT"` (`mcp_config.json:7`). Neither document says what command line an `agy` model will type, or whether `uv` can resolve an environment under the installed plugin directory from inside the sandbox. Moving from MCP to `run_command` also puts every call under the global approver hook, whose matcher excluded MCP but includes `run_command`. `worklog.md:172` records that approver denying a path outside `/tmp`.

**Consequence.** This is the issue Brian was angriest about (dossier `:240–252`). The redesign could reproduce it per distinct command line. The root cause of the original MCP prompts was never diagnosed (Sol #8), so nothing shows the new path avoids it.

**Correction.** Write the exact command into the design. In a fresh sandboxed `agy 1.5.25` session, run five different verbs across two turns and record prompts and approver decisions. If an approver pin is needed, that is Brian's authorisation (design `:360`).

### 3. Zero-remembering is not designed for a Codex supervisor (VERIFIED)

- `conversation-intentions-and-issues.md:345`
  ```text
  Yeah, we don't want the supervisor to remember anything
  ```
- design `:221`
  ```text
  `Stop` hook pull (busy) + `turn/start` or `thread/inject_items` (idle)
  ```
- `src/denubis_supervision/service.py:1176`
  ```text
              or not str(sup_presence.get("endpoint_addr") or "").strip()
  ```
- `remediation-plan.md:39` and `:49`
  ```text
  register standalone Codex presence on `SessionStart`
  **automatic idle wake of an `agy` supervisor when a worker stops**
  ```

**Mechanism.** `CodexAdapter.wake` (`adapters/codex.py:1522–1529`) sends `turn/start` to an app-server socket. A Codex session Brian starts himself has no daemon-known socket, and the Codex hook registers none. Step 2.6 adds a presence, not an endpoint, so the wake push returns early at `service.py:1176`.

**Consequence.** All three Codex-supervisor cells, and `review-pass` from Codex, silently degrade to `manual_wait_required`. AC-08's "wakes the **idle** receiving supervisor" cannot pass for Codex, and Step 3 does not test idle wake for Codex or Claude supervisors at all.

**Correction.** This needs Brian's decision: either Codex supervisors must be launched through a wrapper that attaches them to a daemon-known app-server (bind refused otherwise), or Codex is declared Stop-pull-only. Add idle-wake checks for all three supervisor harnesses to Step 3.

### 4. Hook-originated events still never push a wake, and no Step 2 item owns the fix (VERIFIED)

- `service.py:1210`
  ```text
          self._push_wake_for_event(stored)
  ```
- dossier `:198`
  ```text
  well, the puing for approval stuff doesn't work at all. So ... let's go take the plan from the top because you have absolutely failed
  ```

**Mechanism.** `_push_wake_for_event` is called only from `_on_adapter_event` (the Codex watcher). `record_event` (`service.py:1749–1818`), which Claude and `agy` hooks use, only notifies the wait condition. Sol #6 reported this. Step 2.6 covers only the approval-audit half of #6.

**Consequence.** With a Claude or `agy` worker, an idle supervisor is never pushed, even with perfect credentials. Step 3.3 tests wake only "when a worker stops", so the approval-ping failure Brian named has no live check.

**Correction.** Add a Step 2 item wiring `record_event` to the push. Add a live `permission_request` wake to an idle supervisor per harness.

### 5. Auto-registration has no upsert key, so credentials land on a presence the edge does not use (VERIFIED)

- `service.py:1260`
  ```text
              "presence_id": str(uuid.uuid7()),
  ```
- `daemon.py:178`
  ```text
              presence_id = response.result.get("presence_id")
  ```

**Mechanism.** `register_presence` always creates a new row. The wake reads the row named by `edge["supervisor_presence_id"]` (`service.py:1173`). The daemon stores the CSRF token only when the RPC result carries a `presence_id`, which `send`, `inspect` and `tail` do not. Step 2.6 reconciles duplicates for "Claude/Codex rows" only.

**Consequence.** Registration on every call either mints a presence per call or attaches credentials to a row no edge points at. Either way the wake finds no endpoint.

**Correction.** State the identity key (pane plus conversation ID), make registration update the edge-bound presence, and name the daemon capture path in Step 2.2.

### 6. Option A's worker bootstrap is circular and collides with the review role and teardown (VERIFIED contradiction; delivery UNVERIFIED)

- design `:220` and `:245`
  ```text
  spawned `agy` workers execute a one-line startup registration command via `run_command`
  may call **only** `return`
  ```
- `scripts/agy_hook.py:208`
  ```text
              "terminationReason": payload.get("terminationReason"),
  ```

**Mechanism.** A fresh `agy` pane has no registered credentials, so the daemon cannot deliver the prompt that tells the model to register. `_build_agy_launch_argv` (`adapters/agy.py:77–89`) passes no initial prompt, and the design names no other channel.

For an `agy` reviewer there are three further problems:
- The registration call is refused by the role rule at `:245`.
- The bootstrap turn's `Stop` triggers the `:246` collect-and-teardown before the review is dispatched.
- The `agy` Stop payload carries no assistant text to synthesise a return from.

Whether `agy --mode plan` permits `run_command` at all is not recorded.

**Correction.** Specify and probe the bootstrap channel (for example a launch-time prompt). Count a `Stop` only after the review dispatch is confirmed. Allow `register` for review workers. State how `agy` review text is collected.

### 7. The async `review-pass` result cannot be read after its own teardown (VERIFIED)

- design `:237` and `:246`
  ```text
  Call supervision-ctl inspect to read details.
  automatically retires the edge, closes the ephemeral reviewer pane
  ```
- `service.py:2410`
  ```text
          edge = self._require_active_edge(edge_id)
  ```

**Mechanism.** `inspect` and `tail` both refuse a retired edge with `edge_expired`. `cli.py:35–98` has no verb that reads a return by `dispatch_id`. The staging tree is deleted, so the supervisor cannot re-check quotes either.

**Consequence.** The supervisor is woken with a pointer to a result it cannot fetch. That is the dossier `:374` empty-review failure in a new form.

**Correction.** Fix the order as persist findings and provenance in `returns`, then wake, then tear down. Add a read path keyed on `dispatch_id`, or allow read-only `inspect` on retired edges.

### 8. A prose or zero-finding review has no defined outcome (VERIFIED missing decision)

- design `:193`
  ```text
  synthesised by the hub from `Stop` `last_assistant_message`
  ```
- `review_pass.py:455`
  ```text
          if isinstance(raw_quotes, list)
  ```

**Mechanism.** A return synthesised from prose has no `(path, line, quote)` list, so provenance is `None`. The design forbids treating that as verified. A legitimate "no findings survive" review also has zero quotes.

**Consequence.** Either every prose return fails closed, or the implementer invents a prose parser. Step 4.1's "rejection of a fabricated quote" tests only the structured path.

**Correction.** Define three outcomes: structured and verified, explicit empty `findings: []`, and unstructured (delivered, flagged unverified, never `ok`).

### 9. The revised design still carries pre-revision statements that contradict it (VERIFIED)

- `:265` against `:98`. The stated recovery for a rotated token is impossible, and an idle supervisor loses wakes silently because `manual_wait_required` surfaces only on `send`.
  ```text
  Next `agy` hook re-registers the fresh endpoint
  does **not** pass `ANTIGRAVITY_LS_ADDRESS` or `ANTIGRAVITY_CSRF_TOKEN` to `SessionStart`/`Stop` hooks
  ```
- `:317` against `:249`. Phase 0 names the wrong version and a launcher the revision deleted.
  ```text
  Verify `agy 1.5.24`: cross-LS daemon invocation
  ```
- `:263` against the capability table at `:228`, where Claude `approve` is supported.
  ```text
  (e.g. `approve` on `agy` or `claude`)
  ```

`plan.md:105` (XDG socket) and `plan.md:167` ("Zero bash-sandbox prompts from `agy` MCP calls") are also stale, and Step 5.2 sends UAT back to `plan.md`.

**Correction.** Fix these in the Step 1 amendment, since workers will take the design as contract.

### 10. Dropped live issue: staging cannot include paths outside the repository (VERIFIED)

- dossier `:35`
  ```text
  Repo-only staging boundary: supervision_review_pass stages paths under cwd only
  ```
- `review_pass.py:185`
  ```text
              raise ReviewPassError(f"include path escapes source_root: {raw!r}") from exc
  ```

Neither document mentions it. This cross-check itself was hand-staged into `/tmp` with a dossier outside the repository, which is the case the tool refuses.

**Correction.** Fix it, or record it once as a known gap with Brian's say-so.

### 11. "Escalate to Brian" has no defined surface, so AC-13 and Step 3.4 cannot fail (VERIFIED missing decision)

- design `:307`
  ```text
  automatically halts/escalates to Brian when `review_round` exceeds the cap
  ```
- `docs/architecture/decisions/0013-a-driving-supervisor-answers-only-what-its-task-narrowly-needs.md:57`
  ```text
  - A supervisor's escalation goes to the needs-Brian list on the surface (ADR 0012) and
  ```

Sol #9 found the code sets `escalated=True` and sends nothing. The plan repeats "escalate" (`:40`) without naming where it appears.

**Correction.** Name the surface (permission-queue viewer row, open-questions ticket, or pane message) and assert on it in Step 3.4.

### 12. `/tmp` socket handling (VERIFIED in code; low observed frequency)

- `daemon.py:187`
  ```text
          self.socket_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
  ```
- `daemon.py:189` (`self.socket_path.unlink()`) and `:204–205`.

**Mechanism.**
- A pre-existing `/tmp/denubis-supervision-<uid>` directory is accepted without an owner or mode check, and clients will send the CSRF token to whatever listens there. On a single-user machine this is a known gap, not a defect.
- A second daemon start unlinks the live daemon's socket, and the first daemon's exit then unlinks the successor's. Hooks then fail open silently. Brian restarts the daemon by hand (dossier `:259–267`) and the systemd unit is opt-in, so two instances are plausible.

**Correction.** `lstat` the directory for owner and mode `0700`, and take a lock file before unlinking. Also state why `/tmp` replaces `$XDG_RUNTIME_DIR`; the design shows only that `/tmp` works, not that the runtime directory fails.

### 13. ADR drift with no owning step (VERIFIED)

- `2026-12-06-bbs-any-to-any-supervision-core.md:131`. The accepted ADR still describes a synchronous `review-pass` with teardown in `finally` and an `agy` MCP server.
  ```text
     deferred to a separate Future Mail Milestone. v1 owns synchronous, same-window,
  ```
- `0040-…private-repository.md:51` against `daemon.py:241`. Step 2.1 (`remediation-plan.md:23`) fail-closes only `permission-queue-supervision-daemon`, but Step 3 says "restarted `supervision-daemon`", and the packaged one still falls back to memory.
  ```text
  2. The daemon lives in the private repository and depends on that package. It adds only
          else InMemoryStore()
  ```

Brian's 2026-12-07/08 rulings (Option A, sockets, no remembering) live only in the design's authority table.

**Correction.** Add a step proposing an ADR amendment with the verbatim citations, for Brian's approval. Decide what the packaged daemon does without a DSN.

### 14. The dossier omits the original intentions (VERIFIED integrity gap)

- `conversation-intentions-and-issues.md:7`
  ```text
  (transcript not accessible in sandbox: /home/brian/.gemini/antigravity-cli/brain/cc454af0-b088-4122-9481-3118d89c0cb9/.system_generated/logs/transcript.jsonl)
  ```

Part 1 is empty. Step 1 claims both cross-checks include Brian's original intentions. No reviewer working from this staging can check the thirteen `cc454af0` rows in the authority table.

## Checked and consistent

- ADR 0026 authorises creating `agent_record` with three roles.
- ADR 0037 permits the three same-family matrix cells, and the mandate `CHECK` preserves ADR 0011 property 7.
- ADR 0039's "idle gets a ping" allows daemon push.
- ADR 0022 rails, ADR 0041 `AskUserQuestion` denial and ADR 0046 Decision 6 (stdlib hooks) are reflected in the design.
- The transport is multi-client: `ThreadingUnixStreamServer` at `daemon.py:69`, with one Postgres connection per call at `service.py:508–511`.

## Files inspected

- `REVIEW_PROMPT.txt` and `conversation-intentions-and-issues.md`.
- The design, in full.
- `remediation-plan.md`, `2026-12-07-sol-critical-peer-review.md`, `worklog.md:95–201` and `plan.md:66–75`; grep hits elsewhere in `plan.md` and `worklog.md`.
- ADRs 0011, 0012, 0013, 0022, 0026, 0035, 0037, 0039, 0040, 0041, 0046 and `2026-12-06-bbs-any-to-any-supervision-core.md`.
- In `plugins/denubis-external-agents/`: `cli.py`, `client.py`, `daemon.py`, `review_pass.py`, `adapters/agy.py`, `scripts/agy_hook.py`, `hooks.json`, and sections of `service.py` (490–550, 1125–1354, 1466–1535, 1740–1929, 2396–2435) and `adapters/codex.py` (1515–1559); grep hits in `pyproject.toml`, the MCP configs, `hooks/supervision-codex.py` and the skills.

## Not inspected

- Both source transcripts, `agy_approver.py`, `~/.gemini/config/hooks.json` (only Sol's quotation of it), and the `agy` permission and sandbox implementation.
- The `permission-queue` repository, including its systemd unit (so any `PrivateTmp` effect on the `/tmp` socket is unchecked).
- `tests/`, `mcp_server.py`, `adapters/claude.py`, `tmux.py`, `schema.py`, `todo.md`, ADR `2026-11-08-bbs-critiques-need-demonstrated-flaws` and ADR `2026-11-08-bbs-proposer-never-verifies` (the brief's "2026-11-08" focus), and the other ADRs not listed above.
- Nothing was run: no harness, daemon, PostgreSQL 18.7 or tmux. Hook timing against real Postgres is unmeasured: `agy_hook.py` allows 0.4 s for a `record_event` that opens several connections.

No files were edited.
