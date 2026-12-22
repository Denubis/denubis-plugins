# To do: supervision lifecycle repair, restructure and external peer review

Plan: [index.md](index.md). Completed items move to [worklog.md](worklog.md). The
coordinating session is the only writer of this file and the worklog.

## Now (2026-12-22)

Order and roles: "Current state and order of work" in the index.

- [ ] A fresh worker checks the refreshed outcome 4 against the code.
- [ ] **Brian:** approve the refreshed outcome 4. Approval confirms that the mandate-validation
  stop is lifted (index, "Conditional stops"), and approves piece 7's table of grant cases and
  the lint-rule entries that piece 1 says will stay.
- [ ] Outcome 1 of the [other plan](../2026-12-22-refactor-outside-supervision/plan.md) merges.
- [ ] **Step A, outcome 4** (list below).
- [ ] **Step B, outcome 8.** Waits on step A and Brian's ruling on the approver's reason.
- [ ] **Step C, outcomes 5 and 6** (list below).
- [ ] **Outcome 7:** Brian's check with a real phone.

Waiting on Brian. The first two change outcome 4, as its section "Not settled" explains:
- whether to freeze the first database version;
- whether to land or drop the branch `cross-window-meta-supervisor`;
- whether the PostgreSQL store tests run in every commit check;
- whether a lost-sight wake should reach every supervisor of a worker, or only the newest;
- which shipped worktrees and branches to remove;
- whether to drop the rehearsal schema `supervision_rehearsal_outcome2_20261211_1208`.

Carried over from the list of 2026-12-17, and not checked again on 2026-12-22:
- live proof that a supervisor approves a real `/tmp` write;
- an Antigravity supervisor registering from its sandbox;
- proof that Codex and Antigravity supervisors, given a task list with one request left out,
  report the omission before they dispatch;
- merge of `quiet-agents-idle-wording`;
- an allow rule for the supervision tools in Brian's settings.

## Conditional stops

Each stops only the step named. Detail for all of them is under Conditional stops in the
index.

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

- [ ] Coordinator: create the worktree from `main` and record the baseline.
- [ ] **Outcome 4, restructure** ([outcome-4](outcome-4-restructure.md)).
  - [ ] Piece 1: guard tests and baselines.
  - [ ] Piece 2: the store.
  - [ ] Piece 3: event keys and wakes.
  - [ ] Piece 4: sessions and binding.
  - [ ] Piece 5: requests and caller identity.
  - [ ] Checker, release metadata, combined checks, and the first hand-over. This ends
    the refactoring that mail needs; mail itself also waits for tickets P2 and P3.
  - [ ] Piece 6: the rest of the service, and construction.
  - [ ] Piece 7: adapters, review file and grant rule.
  - [ ] Piece 8: one client for the hooks. Any time after piece 1.
  - [ ] Finishing checks, checker, release metadata, combined checks, second hand-over.
- [ ] The next item runs at each hand-over.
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
