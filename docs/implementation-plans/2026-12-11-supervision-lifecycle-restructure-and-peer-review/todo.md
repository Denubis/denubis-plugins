# To do: supervision lifecycle repair, restructure and external peer review

Plan: [index.md](index.md). Completed items move to [worklog.md](worklog.md). The
coordinating session is the only writer of this file and the worklog.

## Now (2026-12-17)

Order and roles: "Current state and order of work" in the index.

- [ ] **Step A, outcome 9** ([outcome-9](outcome-9-one-exchange-critical-supervision.md))
  - [x] Acceptance gate, prompt-relevance rule and red flags drafted in the skill.
  - [ ] Codex worker: permission wake carries the request; skill and README loop text.
  - [ ] Same worker, second task: one reminder when a Claude request outlives its hold.
  - [ ] Coordinator: acceptance gate on the diff; fresh Opus checker.
  - [ ] Coordinator: decision record for both rulings, 0.27.0 metadata, combined and live
    checks.
  - [ ] **Brian:** release go-ahead.
- [ ] **Step B, outcome 8.** Waits on Brian's review of `codex-approver-report`
  (`125f352`, approver repository).
- [ ] **Step C, outcome 4**, then **step D, outcomes 5 and 6** (lists below).
- [ ] **Outcome 7:** Brian's phone check, then merge (`6e8a9218`).

Waiting on Brian, blocking nothing above:
- merge of `quiet-agents-idle-wording` (`1110339e`);
- whether a lost-sight wake should reach every supervisor of a worker, or only the newest;
- an allow rule for the supervision tools in his settings;
- which shipped worktrees and branches to remove: `supervision-lifecycle-repair` in both
  repositories (squashed, so `git branch -d` refuses them), `supervision-helper-approvals`
  and `external-agents-0.26.0`;
- whether to drop the rehearsal schema `supervision_rehearsal_outcome2_20261211_1208`.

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

## Parked, outside this plan

- `test_ratelimit.py::TestFormatClockTime::test_same_day_shows_time_only` fails between
  23:00 and midnight local and blocks the commit hook in that hour. Tell Brian.
