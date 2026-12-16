# To do: supervision lifecycle repair, restructure and external peer review

Plan: [index.md](index.md). Completed items move to [worklog.md](worklog.md). The
coordinating session is the only writer of this file and the worklog.

## Where this stands (end of 2026-12-12)

- 2026-12-17: release 1 is shipped as supervision 0.26.0, main `b41566db`, pushed and
  running (worklog, last entry). Outcomes 1–3 and review findings 1–5 are done; base
  further work on main. Left over, for Brian to name: the release worktrees and branches
  `supervision-lifecycle-repair` (plugins `3324c187`, permission-queue `ccd289e`), which
  were squashed, so `git branch -d` will refuse them.

- Release branch `supervision-lifecycle-repair` is at `3324c187`, clean, unmerged. The
  one-offer-per-pending-request design is built and passes the coordinator's offline,
  PostgreSQL, wire and native runs (worklog, last entries).
- The fresh review of `3324c187` found no defect against the requirement (release
  worktree, `codex-prompts/out/47-checker-one-offer.md`).
- 2026-12-16: the session fixing Codex helper-thread approvals has taken the item below
  together with its own fix, in one worker, on branch `supervision-helper-approvals`
  (worktree `.worktrees/supervision-helper-approvals`, cut from `3324c187`; its records
  are `.notes/codex-helper-approvals-{todo,worklog}.md`). Do not dispatch it from here.
  That session tells this one before its branch rejoins `supervision-lifecycle-repair`;
  this session tells it before editing the release worktree. Main has since moved to
  `b4a3e6cf` (two docs commits), so the release branch needs bringing up to date.
- [ ] One worker, once, for that review's findings 1–5: tests that fail for the
  surviving mutants (once-per-outage guard; supervisor restart re-offering to a
  surviving edge; the others it lists), one reconnect loop per worker however often
  `inspect` or `tail` runs, no retry loop for a worker with no active edge, and the
  SKILL's single-wake-turn sentence restored. Coordinator reruns offline, PostgreSQL,
  wire and the native case; the reviewer's probes are in
  `codex-prompts/context/checker-one-offer-probes/`; re-check of those fixes only.
- [ ] Ask Brian whether a lost-sight wake should reach every supervisor attached to the
  worker; it reaches only the newest edge's now.
- [ ] Then the release 1 items below (squash, integration, Brian's judgments, deployment).
- No worker is open. `.worktrees/lm` is removed; recreate it detached at the commit under
  test for the next native matrix.
- Waiting on Brian, independent of release 1: review of the approver branch
  `codex-approver-report` (`125f352`, in the approver's repository); merge of
  `quiet-agents-idle-wording` (`1110339e`); phone check, then merge of
  `question-zone-phone-repair` (`6e8a9218`); whether to add an allow rule for the
  supervision tools to his settings file.
- Outcome 8 (the approver's ask shown to the supervisor): plan written and reviewed, ADR
  0012 amendment approved (worklog); plugin side not started, and it follows Brian's
  review of the approver branch.

## Conditional stops

Each stops only the step named. Detail for all of them is under Conditional stops in the
index.

- **Mandate validation.** If outcome 1's table shows the four validators disagree, Brian
  rules which behaviour is the contract. Outcome 4's mandate step waits, and release 2 is
  not handed over for merge until the ruled owner is in place and checked.
- **Claude's resolved model identifier.** If Claude's JSON output does not report it
  (outcome 5, step 5), outcome 5 stops for Brian's ruling.
- **The installed host's declarations.** If 2.1.341 differs from the 2.1.321 declarations
  at the points outcome 7 relies on (outcome 7, step 2), outcome 7 stops for Brian.
- **A phone reported as a `mobile` surface.** If Brian's phone check (outcome 7, step 8)
  shows no `mobile` attach or surface in the debug log, outcome 7 stops for his ruling
  and makes no release.
- **ADR amendment wording.** If Brian declines the question-zone amendment, release 4
  stops for his ruling. If he declines the ADR 0027 amendment, ADR 0027 stays as it is.
- **The install command refuses** at release 1's deployment: stop the deployment with the
  unit stopped and report to Brian, with the recovery the index gives.

## Release 1 (branch `supervision-lifecycle-repair` in both repositories)

- [ ] **Outcome 2, lifecycle repair** ([outcome-2](outcome-2-lifecycle-repair.md)). In progress:
  Sol worker in pane `%65` (fresh session), edge `01a2649b-d643-72bf-b57b-6ec19d6128a0`,
  plugins part only; its return goes to `codex-prompts/out/03-outcome-2-return.md`. A
  second worker in the permission-queue worktree does the wrapper-test change afterwards.
  - [ ] Process ownership with the starter and reader rules, legacy owner records, and
    its four consumers.
  - [ ] One identity function; remove the nine substitution sites and the hook overrides;
    add the shared fake observer to the existing test files.
  - [ ] Presence lifecycle, server-scoped lookup, crash event delivered to the supervisor,
    and live-window binding.
  - [ ] Migration 2, the per-version runner, `supervision-migrate`, and its README
    section.
  - [ ] permission-queue wrapper test injects a fake observer; commit there.
  - [ ] Rehearsal on a throwaway schema copied from the live rows, with one seeded live
    row; keep it for the `doctor` judgment.
  - [ ] AC-07 evidence run, the AC-03 search, live checks for AC-01, AC-02 and AC-05, and
    the AC-04 rehearsal check.
  - [ ] Checker pass.
- [ ] **Outcome 3, diagnostics and unit** ([outcome-3](outcome-3-diagnostics-and-unit.md)).
  - [ ] Draft design for the approver handing its ask to supervision (`codex-prompts/out/15-approver-ask-design.md`); critique with Brian and a fresh reviewer; then rewrite requirement 2 of the last outcome 3 section, whose log-reading mechanism Brian replaced.
  - [ ] Live matrix result for `7d433ace` (`.worktrees/lm`), then remove that worktree; fresh checker for `7e09b72d..7d433ace` together with the `doctor` fixes.
  - [ ] One wake per permission request (hook and adapter events for one Codex request wake the supervisor twice): repair in release 1, same owner as the stop rule; then checker.
  - [ ] Return checker findings A-1, A-2, B-1, B-2 and the lost `doctor` test assertion to the worker (worklog 2026-12-12), then narrow re-check.
  - [ ] `test_live_supervision_workers` failed once in the full native run on `b569ab85` and passed twice alone: worker to find the cause and make the case reliable; then full native matrix on the next commit and remove `.worktrees/lm`.
  - [ ] Results owed: native matrix on `b569ab85`; `checker-o3-unit`; fresh review of `outcome-8-approver-ask.md`, then Brian's reading of it.
  - [ ] Outside the plan, for Brian: the approver reporting every read and write target so the directory check can bound shell commands.
  - [ ] `doctor`: RPC, CLI, MCP, grouping by tmux server, and the startup self-check;
    regenerate the wire snapshot.
  - [ ] Live matrix `doctor` case; README and `supervising-codex` text.
  - [ ] permission-queue template, install command with an injected runner, tests and
    prose.
  - [ ] Checker pass.
- [ ] Coordinator, release 1, in the index's release sequence:
  - [ ] bring both branches up to date with `main`;
  - [ ] write the `denubis-external-agents` release metadata;
  - [ ] checker pass on the metadata diff;
  - [ ] run the combined checks.
- [ ] **Brian:** `doctor` judgment against the rehearsal schema, through the worktree's
  client, on that tree.
- [ ] **Brian's go-ahead steps, in one sitting, in the index's deployment order:**
  1. stop the unit;
  2. Brian runs `/denubis-plan-and-execute:merge-to-main` for plugins, then authorises the
     permission-queue merge;
  3. run `supervision-migrate` on the live schema from the plugins main checkout, inside
     tmux;
  4. run permission-queue `uv lock` and `uv sync` in its main checkout, and commit its
     `uv.lock`;
  5. run `.venv/bin/permission-queue-install-unit`, then `--check`, from the
     permission-queue main checkout;
  6. start the unit, and read its properties and the journal (outcome 3);
  7. run `uv tool install --force` of the package;
  8. run `supervision-ctl doctor`.
- [ ] Coordinator: drop the rehearsal schema; remove the release 1 worktrees, branches and
  link as Brian names.

## Release 2 (branch `supervision-restructure`)

- [ ] Coordinator: create the worktree from `main` after release 1 is verified live, and
  record the baseline.
- [ ] **Outcome 4, restructure** ([outcome-4](outcome-4-restructure.md)).
  - [ ] Public-surface test, and the coverage check of the code being moved.
  - [ ] Private-reach guard and construction test, each shown red on the unmoved code.
  - [ ] Moves in order: store, service concerns, construction (after Brian's
    confirmation), public replacements, Codex split. Then mandate validation, as the
    table or Brian's ruling decides.
  - [ ] Probe the ruff negation, enable `PLR0913` and `PLR2004`, and fix the findings;
    remove the suppression.
  - [ ] Version from metadata, with the source-path import test.
  - [ ] Size guard, shown red once.
  - [ ] AC-08 and AC-09 evidence; permission-queue's unmodified suite; PostgreSQL contract
    run; live matrix.
  - [ ] Checker pass.
- [ ] Coordinator, release 2: bring the branch up to date with `main`; release metadata;
  checker pass on the metadata diff; combined checks. Hand-over waits for the mandate
  ruling if one is pending.
- [ ] **Brian's go-ahead steps, in one sitting, in the index's deployment order:** stop the
  unit; the merge; permission-queue `uv lock`, `uv sync` and the `uv.lock` commit; start the unit;
  `uv tool install --force`; `supervision-ctl doctor`.
- [ ] Coordinator: remove the release 2 worktree and branch as Brian names.

## Release 3 (branch `external-peer-review`)

- [ ] Coordinator: create the worktree from `main` after release 2 is verified live.
- [ ] **Outcome 5, review transport** ([outcome-5](outcome-5-review-transport.md)).
  - [ ] One durable path on every route, `inspect_edge` included; findings with claims
    through the shared parser; excluded count; full text; restart survival through the
    daemon start path on PostgreSQL.
  - [ ] Declared defaults with the full Codex model rule, the restricted gate, the `agy`
    refusal, and Codex isolation flags.
  - [ ] Method text, binary filter, non-git rule, manifest with hashes, dry run listing
    entries that need confirmation, and target and one-line focus.
  - [ ] One live Claude call to settle the stored model identifier.
  - [ ] `supervising-codex` and `paper-review` text; regenerate the wire snapshot.
  - [ ] Live matrix updated; live reviews per harness, and the bound-path timeout case.
  - [ ] Checker pass.
- [ ] **Outcome 6, external peer review skill** ([outcome-6](outcome-6-external-peer-review-skill.md)).
  - [ ] Searches on `main`, as positive controls.
  - [ ] Skill with the dry-run and confirmation sequence and a method file option,
    method file and `agents/openai.yaml`; daemon-down path; the two method dry runs.
  - [ ] Coverage, then the six complexity fixes in `codex_supervisor.py`. Remove
    `--default-model` and its two tests if no other caller exists, and fix the two ty
    findings.
  - [ ] Remove the old skill, the bats test and the seed design.
  - [ ] Repoint `paper-review`, `supervising-codex` and the 0-context document; draft the
    ADR 0027 amendment.
  - [ ] Live checks from all three harnesses, counting only harness-invoked packaged
    skills as evidence.
  - [ ] Checker pass.
- [ ] Coordinator, release 3, in the index's release sequence:
  - [ ] put the ADR 0027 wording to Brian; on approval, outcome 6's implementer writes it
    on the task branch;
  - [ ] bring the branch up to date with `main`;
  - [ ] release metadata for `denubis-external-agents` and `denubis-academic`, and the
    manifest descriptions;
  - [ ] checker pass on the ADR edit, the metadata and the descriptions;
  - [ ] combined checks, and the AC-14 searches on that tree.
- [ ] **Brian:** the review-voice judgment, on that tree.
- [ ] **Brian's go-ahead steps, in one sitting, in the index's deployment order:** stop the
  unit; the merge; permission-queue `uv lock`, `uv sync` and the `uv.lock` commit; start the unit;
  `uv tool install --force`; `supervision-ctl doctor`; update the installed plugins;
  re-authorise the approver hash for `codex_supervisor.py`; any AC-14 live check left to
  the installed plugin.
- [ ] Coordinator: remove the release 3 worktree and branch as Brian names.

## Release 4 (branch `question-zone-phone-repair`, alongside releases 1–3)

- [ ] Terminal run on `fa6f2d02`, with the phone check: one band and one `ask` tool under
  `--plugin-dir`, where debug lines land, and no phone note with only the terminal
  attached.
- [ ] **Brian:** the phone check, with the timeliness judgment in the same sitting, on
  that tree. No `mobile` surface in the debug log stops the outcome for his ruling.
- [ ] Coordinator: hand Brian the merge command.
- [ ] **Brian's go-ahead step after the merge:** update the installed plugins.
- [ ] Coordinator: remove the release 4 worktree and branch as Brian names.

## Worker model

- From the next dispatch after the running turn on edge `01a26731-ccbd-76d3-9259-106e6fc64e7a`
  returns: `supervision_new` with `gpt-6.3-astra`, effort `low` (Brian, 2026-12-12).

## Parked, outside this plan

- `test_ratelimit.py::TestFormatClockTime::test_same_day_shows_time_only` fails between
  23:00 and midnight local and blocks the commit hook in that hour. Tell Brian.
