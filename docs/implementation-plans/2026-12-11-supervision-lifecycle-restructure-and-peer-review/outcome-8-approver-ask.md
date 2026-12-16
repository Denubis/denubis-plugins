# Outcome 8: the supervisor sees the approver’s ask on the first read

Part of [the plan](index.md). Draft for a separate release 1a, after release 1 is
merged and verified live and before outcome 4 takes its wire baseline.

> **Amended 2026-12-17.** The wake itself carries the request (outcome 9, on Brian's
> words quoted there). Wherever this file says to leave `format_wake_pointer` or the wake
> text "fixed and prose-free", add the approver's explanation to outcome 9's message
> through its one formatter instead. "First read" means the wake. Locators at `1df9991c`
> need re-checking against `main`.

**Goal:** one wake for a delegated question. The first ordinary read shows the action,
any rewrite and the approver’s own explanation together, or says why that explanation
is unavailable. A consultation alone never makes a Codex prompt.

**Depends on:** outcome 3’s workers listing and attribution to the request’s own edge.
Keep its last section’s requirement 1 and Antigravity forwarding (7d433ace). Replace
requirements 2–4 and their work, verification and log-related gaps below. Drop newest
log matching and log fixtures. Keep the ban on replay. Qualify the index’s approver
exclusion for the single optional Codex report only. Keep directory extraction.

**Owns:** first-read explanations across all three harnesses. Release 1 owns
one wake per permission request (`1df9991c`).
Brian’s words in the index’s planning transcript (resolve with
`sed -n '7442p;7450p;7685p;7758p;7800p;8086p;8217p' "$LOG"`) include
“why are we not passing the actual ask?!”, “please fix this shit.”,
“we should provide them by default, so we don't have multiple round trips” and
“All of this should be part of the single "hey, this is a permission ask" request”.
After “um, yes, do the cleaner design? If we need to go change the approver... fml, go have astra make a design, then let's critique it.”
and “yes, that design is fine, if we need to modify the wrappers, that's fine. and yes, if we can simplify, that's better. Clean and simple is good.”,
he answered “yes so long as we have a plan” to a supervised worker making the one
approver change on a separate branch for his review before installation.

**Index changes when this outcome is adopted**

- Add this file to the plan-file list and release 1a to the releases table.
- Qualify “The approver is not edited” and the scope exclusion for the optional
  Codex PreToolUse report. Record this exception to the design’s “Any change to
  the approver” exclusion under differences from the design.

**Proposed amendment to ADR 0012:68–69.** Brian must approve extending the wrapping
permission to Claude’s approver entry before registration changes.

> Intake hooks may wrap the existing Codex and agy approver entries and Claude’s
> PreToolUse approver entry, and add a Claude PermissionRequest registration
> (proposal 06 Q4, answered by this ruling’s “one place”; Claude entry added by
> Brian’s approval, resolver recorded here when given). Claude’s PreToolUse
> wrapper only reports the consultation; for Claude the PermissionRequest hook
> remains the sole supervisor hold.

## Files and consumers

Locators use the index’s package and plugin paths at `1df9991c`. A is
`/home/brian/people/Brian/approver`, `main` at `97cf901`. These are source readings.

- **Approver → wrapper.** Modify only A/`codex_permission.py:254–302,327–332,374–400`
  (selected result and presentation) and A/`codex_approver.py:21–70` (final publication)
  plus A/`tests/test_codex_approver.py:387–410`. Leave Claude’s
  A/`approver.py:1946–1980,2052–2133` and agy’s frontend alone.
- **Wrappers → daemon.** Add `approver_intake.py` in the package with Claude and Codex
  entry functions sharing one child runner. Register `supervision-claude-intake` and
  `supervision-codex-intake` in plugin `pyproject.toml:13–18` alongside the installed
  client. The two machine registrations below are their only policy callers.
  Follow `scripts/agy_approver_intake.py:33–34,82–89,116–171` for once-only invocation. Use the
  existing threaded socket (`daemon.py:151–192,265–280`) and service dispatch
  (`service.py:90–111,5078–5144`, including caller metadata). Add one report RPC
  for both PreToolUse wrappers. No new CLI or MCP tool.
- **Daemon → supervisor.** Add one package formatter in `permission_ask.py`. Store
  `payload_json.permission_ask` on the attributed `permission_request` event and
  include the same object on each live pending entry and workers request by default.
  Preserve existing fields. Use `service.py:1811–1889,5167–5290,5324–5451` for workers, inspect and tail.
  Include Claude in tail and apply the own-edge filter across harnesses in both
  inspect and tail, independently of history limits.
  Exercise `cli.py:346,412–420` and `mcp_server.py:305–315`. Leave
  `format_wake_pointer` (`service.py:168–198`) and its sibling marker fixed and prose-free.

**One record.** Use the following fields on every route. Absent native values are null.

| Field | Source |
|---|---|
| `harness`, `presence_id`, `edge_id`, `request_id` | Bound request and its settlement handle |
| `session_id`, `turn_id`, `tool_use_id`, `parent_tool_use_id`, `item_id` | Native identifiers, including agy conversation and tool-call id |
| `tool_name`, `tool_input`, `cwd`, `updated_input` | Original request and actual rewrite or overwrite. Keep Codex `method`, `params` and `changes` separately in `server_request`, including the server’s own reason |
| `stage`, `decision`, `reason`, `headline`, `context`, `findings`, `policy_trace` | Only what that consultation supplies. Claude’s `permissionDecisionReason` is its emitted headline and `additionalContext` its detail. agy supplies its native decision and reason |
| `unavailable_reason` | Specific reason when evidence is missing, for example “no matching PreToolUse report”. Preserve the actual request |

**Answer rule.** Show eligibility, age and grant with the request even when the
explanation is missing, giving `unavailable_reason`. The explanation never widens
authority. At intake and answer require the request’s own live binding and edge,
a current, unrevoked cross-family grant and the existing directory check
(`adapters/codex.py:800–814,892–981`). The supervisor answers only obviously safe actions its
own task narrowly needs. Anything unknown or outside goes to Brian. See ADRs 0013:39–56,
0022:32–36, 0035:62–66 and 0037:5–7,67–68.

## Work

Record the failing behaviour before each implementation. Exercise public RPCs, real
hook subprocesses with the reviewed source pair and fake adapters on both stores.

1. **Codex report in A.** Extend the silent-ask test for PreToolUse only. Compare identical
   isolated inputs with no destination, a working destination and a bad or unwritable
   one. Assert identical stdout and stderr bytes, exit, audit and session effects
   (normalise timestamps), one classification, and the actual final report. Include
   allow, no opinion, deny, first and repeat bounce, resource substitution, exception
   denial and malformed input. A silent ask must be distinguishable from no opinion.
   - Define `APPROVER_REPORT_FD` as the decimal number of an inherited writable
     descriptor above 2. The wrapper passes a fresh anonymous temporary file via
     `pass_fds` to that child only, rewinds after exit and closes on every path.
     On setup failure invoke normally without it. No pipe waiting for a reader.
   - Only for supported PreToolUse calls write one UTF-8 JSON line with
     `stage`, `decision`, `reason`, `headline`, `findings` and `policy_trace` from
     the selected result and existing presentation (A/`approver.py:664–698`).
     Carry them through bounce selection and both finalisers, reporting after native
     publication or deliberate silence. Distinguish suppression from a verdict,
     discard superseded diagnostics and emit no verdict on invalid input. Isolate
     report errors from the hook. With no variable do no export work. Never read
     the audit row, which precedes finalisation.
2. **Shared intake and Claude.** Create `tests/test_supervision_permission_ask.py`.
   Extend `tests/test_supervision_step25_27.py:691–799` and retain the Bash assertion
   in `tests/test_supervision_claude_adapter.py:719–734`. Check one invocation on
   original stdin, exact streams and status even on missing daemon, invalid output
   or lost acknowledgement, and no pre-stage wake. Test original and rewritten
   inputs, no opinion, concurrent identical calls, late reports and cleanup.
   - Both wrappers immediately forward stdout and stderr unchanged and preserve
     exit status. Send one report with session, `tool_use_id`, tool name, input and
     cwd. Include Claude’s native decision, reason, context and `updatedInput`
     from `hookSpecificOutput`, or Codex’s descriptor result and hook identifiers.
     Wait before exit only for acknowledgement after storage, using agy’s bounds
     (0.25 s connect, 0.25 s I/O). Never retry or wait for a supervisor. The
     Claude attach below relies on this: the report is stored before the wrapper
     exits, and so before a PermissionRequest for that call can fire (that Claude
     Code finishes PreToolUse hooks first is for the native run to confirm). The
     cost is at most that bound on each Bash call on the machine.
   - Keep unattached reports in memory for the bound session and edge. Drop them at turn end,
     unbind and restart. Before publishing a Claude hold, atomically attach exactly
     one unattached report matching that session, tool name and structured input
     (original or rewritten). [PermissionRequest](https://code.claude.com/docs/en/hooks.md)
     has no call id. For missing or multiple matches, including identical concurrent
     calls, set `unavailable_reason`. Never guess by time or reuse ambiguous evidence.
   - Only PermissionRequest takes a supervisor answer, including for Bash and
     no opinion. Keep the 280 s hold, pane access and first-answer retirement
     (ADR 0012:51–67, `service.py:4042–4132`, `adapters/claude.py:192–276,635–705`,
     `hooks/supervision-claude.py:35,221–257`, `hooks/claude-hooks.json:25–32`).
     Check pending visibility before wake, racing answers, expiry and late refusal.
3. **Codex.** Extend `tests/test_supervision_codex_adapter.py:1553–1598` and the new
   intake tests. Interleave identical commands with different reasons, retries,
   root and child threads, direct and intercepted patches, late, absent, conflicting
   and duplicate reports, and a silent ask that runs without an approval RPC.
   - Keep `hooks/codex-hooks.json:25–34` and `hooks/supervision-codex.py:38,135–188`.
     For attached workers the daemon stores the observer event without waking and
     shows its description on an unambiguous match (`service.py:1823–1865,3360–3376,
     5167–5195`). Preserve unattached behaviour. Label the report PreToolUse.
     PermissionRequest policy can differ (A/`codex_permission.py:350–368`).
   - Join the report to release 1’s pending record before the app-server request
     publishes its event and wake (`adapters/codex.py:690–717,1087–1103,1250–1290,
     1337–1363,1874–1921`, `service.py:2241–2269`). Match `item/commandExecution/requestApproval`
     or `item/fileChange/requestApproval` by method, tool, bound thread, `turnId` to `turn_id` and `itemId` to
     `tool_use_id`. For intercepted `apply_patch` use the patch report’s
     `parent_tool_use_id`, excluding the outer command report.
     Call-id mapping at Codex `rust-v0.177.1`: `codex-rs/hooks/src/schema.rs:296–299`
     (`tool_use_id`, `parent_tool_use_id`), `:318–333` (PermissionRequest input, no
     call id), `app-server/src/bespoke_event_handling.rs:662,667,766` (`item_id`).
     “Only root threadId equals session_id” is unverified. Require independent
     attribution for child threads. Never join by text, turn or time alone.
   - A sandbox retry reuses the call id. Keep the pre evidence through the turn,
     settle and deduplicate by actual server request, and clear on turn end,
     unbind or restart. On missing or ambiguous evidence publish immediately with
     the reason. A late report cannot wake again or change a published snapshot.
     Preserve the live RPC recheck and single-action answer
     (`adapters/codex.py:2369–2465`). Never answer by item id.
4. **Shared views and agy.** Extend `tests/test_supervision_own_edge.py:64–277` and
   `tests/test_supervision_mcp.py`. Compare all four views with a known reason,
   history limit one and a newer event. Refuse the other edge’s grant and omit
   its duplicate row. Exercise a missing reason and fixed wake text. Project
   existing `approver_output` (`scripts/agy_approver_intake.py:116–131`,
   `adapters/agy.py:75–97`, `service.py:4184–4246`) without changing intake,
   overwrite, guarded answer or human bridge. Deny stays terminal (ADR 0013:46–47). Explicit
   auto-approval takes zero AI turns (ADR 0012:70–82).
5. Regenerate `tests/fixtures/supervision_wire_contract.json` with
   `uv run --frozen --all-packages python tests/supervision_wire_contract.py --write`.
   Review each difference against step 1–4 interfaces. Update plugin README and
   `skills/supervising-codex/SKILL.md:113–136,172–191` using the index’s directive
   rules. On wake check all workers, apply the answer rule above to the effective
   action, record request, task and one-line reason and name the pane on escalation.
   Describe Claude’s hold and Codex’s pre-only evidence.

## Execution

The index’s execution, evidence, fix-round and Git rules apply. Workers are supervised
Codex sessions on `gpt-6.3-astra` at `low` (Brian’s ruling, `worklog.md:556–558`)
through `denubis-external-agents:supervising-codex`, one at a time, closed when their
work is verified. Each checker is a fresh read-only
`denubis-plan-and-execute:code-reviewer`, latest Opus at `xhigh`, reading the diff and
recorded results with narrow falsifiers only.

| Work | Implementer and worktree | Starts after | Checker |
|---|---|---|---|
| Report and tests | Worker 1 in A/`.worktrees/codex-approver-report`, new `codex-approver-report` from A’s `main` | Release 1 live, this plan approved for execution | Independent checker, then Brian reviews the branch |
| Plugin and matrix | Worker 2 in plugins `.worktrees/supervision-permission-ask` on `supervision-permission-ask` from plugins `main` | Report contract checked | Independent checker across both ends |
| Release 1a | Coordinator in plugin worktree | Joint checks passed | Fresh checker on metadata diff |

- Brief Worker 1 under A/`AGENTS.md:12–39,114–147,203–231`. Read the register index,
  applicable entries including ADRs 0002, 0014, 0059, 0073 and 0086, open questions
  and notes first. Policy belongs in Go. This is frontend reporting only. No corpus
  or production logs in review. Neither worker commits, installs or edits registrations.
- Coordinator owns checkpoints, plan todo and worklog, and the index’s six plugin
  release entries. Join by testing the reviewed pair offline. Keep the
  approver branch separate for Brian. Run the index’s combined pytest, touched-file
  lint and strict plugin validation once on the release tree, with its failure
  signals, then Brian’s judgment below. No push or automatic merge.
- After each authorised merge, only as Brian names, verify clean and fully merged,
  remove that worktree from outside and delete its branch with `git branch -d`.
  Confirm both removals with `git worktree list` and `git branch --list <branch>`
  in the owning repository. Retain any unmerged work for review.

## Verification

- **A, Worker 1.** Run `uv run pytest -q tests/test_codex_approver.py` with isolated
  state. Then from that worktree run
  `env APPROVER_RUNTIME="$PWD/.review/runtime" ./install.sh --dry-run` with a fresh
  scratch destination and normal gates (A/`install.sh:5–8,277–310`).
  - Positive signal: PreToolUse passes the byte and state comparisons with one
    valid report when enabled. Go race tests, vet, static build, full
    `uv run --frozen pytest -q` against the staged analyser and staged smoke pass.
    “dry run complete” names the scratch destination. Check stage cleanup.
  - Failure signal: a skipped required case, altered stream, extra classification,
    provisional verdict, wrong destination, skipped gate or non-zero exit.
- **Plugin, Worker 2.** Run
  `uv run --frozen --all-packages pytest -rxs -q tests/test_supervision_*.py`.
  - Positive signal: all offline cases above pass including the wire comparison.
    Only gated PostgreSQL and native cases skip. Checker compares the README and
    skill against actual CLI and MCP responses and both wrappers.
  - Failure signal: any other skip, failure, stale pending handle, changed policy
    bytes on fallback, cross-edge answer, or instruction requiring a second lookup.
- **Offline source checks, Worker 2.** Add these explicit pytest nodes in
  `tests/approver_pair.py` before wiring intake. Run from the plugin worktree.
  For both, export A’s reviewed `codex-approver-report` tip by `git archive`
  from `/home/brian/people/Brian/approver`, checking its SHA against the commit
  the coordinator supplies in `APPROVER_PAIR_SHA` (the checked tip; both nodes
  are rerun against Brian’s reviewed commit before deployment). Build its sibling analyser as in A/`install.sh:224–225`
  and use a frozen scratch environment and fresh `APPROVER_STATE_ROOT` per run.
  A missing source, wrong revision or installed path makes the node fail, never
  skip. Remove scratch
  trees after recording results.
  - **Real pair** — `uv run --frozen --all-packages pytest -q tests/approver_pair.py::test_real_pair`.
    Supply the scratch interpreter and real scripts to the wrapper runner in the
    test only. Feed a known Claude ask and silent Codex ask through a private
    socket, then issue the corresponding hold and server request. Require one
    child per input, the same stdout, stderr and exit as the same scripts run
    directly on that input without the wrapper, stored report before exit
    and the expected reason on first read. Missing, swapped or extra output,
    report or invocation fails.
  - **No destination** — `uv run --frozen --all-packages pytest -q tests/approver_pair.py::test_no_destination`.
    Repeat the same build for `97cf901`. Run both Codex frontends directly with
    `APPROVER_REPORT_FD` unset on identical sequences covering the step 1
    PreToolUse inputs and the same calls at the PermissionRequest stage (the
    change touches code both stages share), resetting the same
    scratch paths and initial state between revisions. Fix the UTC clock in the
    test process before loading each frontend (A/`codex_permission.py:130,213`).
    Require equal exit status and byte-identical stdout, stderr (source line
    numbers and quoted source text in tracebacks normalised) and raw audit rows
    in order, including expected row counts. Any difference or vacuous run fails.
- **Both stores and native matrix, Worker 2.** Extend
  `tests/test_supervision_live_matrix.py:592–650,967–1030,1389–1415,1475–1552,1730–1837`.
  Use the index’s live permissions, import controls, private daemon, scratch profiles,
  socket, tmux and throwaway schemas. In the scratch profiles
  (`tests/test_supervision_live_matrix.py:179–210,997–1010`) register the worktree
  wrappers. Use a recording stand-in child only to control native timing and
  ordering. For policy cases rebuild the reviewed scratch pair
  as above and remove it after the run. Run from
  the plugin worktree:
  `env DENUBIS_LIVE_TESTS=1 PATH="/home/brian/people/Brian/permission-queue/.venv/bin:$PATH" uv run --frozen --all-packages --all-extras pytest -rs -q tests/test_supervision_store_contract.py tests/test_supervision_own_edge.py tests/test_supervision_permission_ask.py tests/test_supervision_live_matrix.py`.
  - Claude: capture original input, `updatedInput` and actual PermissionRequest
    input to establish which arrives. Check unchanged output, Bash no opinion,
    ambiguous calls, pane access during the hold, pane-first and supervisor-first
    settlement, escalation and expiry. Confirm no pre-stage hold or wake.
  - Codex: time cold and warm launches from host invocation through wrapper
    start-up, real approver, acknowledgement and exit, including daemon timeout.
    Stop release if the total reaches 5 s or the host discards output. Trace
    storage → acknowledgement → exit → approval RPC. Capture paired session,
    thread, turn, call, parent and item ids for root and child threads, command,
    retry and both patch routes. Show where `threadId` equals `session_id` and
    how child ownership is proved. Require unavailable on uncertain identity.
    Check no-prompt and missing-report controls and a real answer. agy: run the
    actual intake through a covered ask and check its reason plus a no-wake
    auto-approval control.
  - Positive signal: both stores exercised, one matching event and delivery per
    delegated request, identical first reads, one native effect, and human fallback
    where required. Record timing, ids and outcomes. Confirm scratch cleanup.
  - Failure signal: any skip, unobserved hook, host cut-off, missed normal join,
    wrong patch reason, speculative or duplicate wake, stale answer or lost prompt.
    Stop release on failure. Fixtures cannot prove host timing, ordering or identity.

## Deployment and rollback

Every deployment step needs Brian’s go-ahead. Only Brian changes either global
registration. Save both originals and check the matchers and commands before changing
anything. Stop on drift.

1. Brian resolves A’s local edits (`AGENTS.md`, `docs/threat-model.md`,
   `rules/trusted_scripts.json`) himself. Record the previous revision
   `97cf9016f94de994276250431f6794d6a760d44e` and confirm it is the rollback
   source. After review and explicit merge approval Brian merges in A and records
   the approved merge SHA. Before `./install.sh` in A’s main checkout require
   branch `main`, `git rev-parse HEAD` equal to that SHA and empty
   `git status --porcelain --untracked-files=all` (A/`install.sh:268–271`).
   Stop on drift. `~/.claude/hooks/approver/GENERATED.md:1–7`,
   A/`AGENTS.md:41–76` and A/`install.sh:277–345` describe the gated sibling stage,
   frozen runtime venv, suite, smoke, swap and final direct-interpreter probe.
   Require “installed-path probe OK” and successful completion. A failed final
   probe restores the backup. A cleanup failure can leave the new runtime active.
   Inspect the reported path and stop. Never hand-edit the generated tree.
2. Follow the index’s deployment steps 1, 2 (plugins only), 4 and 6–8, stopping
   the editable daemon before merge. Update installed plugins and verify both
   console entry points resolve under `/home/brian/.local/bin` to this release.
   No migration or unit reinstall. Keep the original policy commands until ready.
3. After approving the ADR 0012 amendment, Brian replaces only these
   **PreToolUse** command values in place. Each wrapper invokes
   exactly the old interpreter and script with original stdin. Keep both matchers.

   | File and line | Current command | Replacement |
   |---|---|---|
   | `~/.claude/settings.json:264`, Bash | `~/.claude/hooks/approver/.venv/bin/python3 ~/.claude/hooks/approver/approver.py` | `/home/brian/.local/bin/supervision-claude-intake` with no added timeout |
   | `~/.codex/hooks.json:9`, Bash or apply_patch | `/home/brian/.claude/hooks/approver/.venv/bin/python3 /home/brian/.claude/hooks/approver/codex_approver.py` | `/home/brian/.local/bin/supervision-codex-intake` retaining the five-second timeout |

   Leave Claude PostToolUse (:275), both Codex PermissionRequest entries (:57–76)
   and agy unchanged. Reload, check trust and confirm one policy invocation and
   first read in fresh sessions. Failure or duplicate invocation triggers rollback.
4. **Rollback.** Brian restores the two saved command objects including original
   timeout state, reloads and confirms direct policy execution before removing any
   wrapper. Restore the prior plugin hooks and client with the prior daemon release
   under the same stop, authorised revert, sync, restart and doctor gates. For A,
   verify the same clean checkout and approved merge SHA, then Brian runs
   `git switch --detach 97cf9016f94de994276250431f6794d6a760d44e`. Verify that
   exact HEAD and clean status, run `./install.sh` with step 1’s gates and probe,
   then `git switch main` and verify the merge SHA and clean status.

## Finished-work implication

After combined checks Brian watches one delegated question and one escalation in
the scratch matrix. From the first workers listing he judges whether he can tell
what would run, why the approver asked and whether the supervisor’s task covers it.

**Falsifier:** he has to request the explanation, hunt through logs, distinguish two
plausible calls himself or send the same question back to the supervisor.

**Known gaps, recorded once.** A/`approver.py:664–698,746–798` presents selected
findings, trace facts and some Claude write diagnostics. A/`codex_permission.py:105–109`
even returns an empty trace for patches. None certifies every resolved read and write.
Record full target reporting for later in the plan todo. The existing pane detection remains the only
assurance available for queue discovery outside agy. No guaranteed queue handover
is added.
