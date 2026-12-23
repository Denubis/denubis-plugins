# Implementation plan: supervision lifecycle repair, restructure and any-to-any external peer review

- **Design:** `docs/design-plans/2026-12-11-supervision-lifecycle-restructure-and-peer-review.md`
  (Status: Current design). Its authority table holds Brian's rulings; this plan applies
  them and reopens none.
- **Working root:** `/home/brian/people/Brian/brian-ed3d-plugins`, `main` at `e001b221`,
  clean apart from this untracked plan directory. Its remotes are `origin`, `upstream`
  and `obra`.
- **Second repository:** `/home/brian/people/Brian/permission-queue`, `main` at
  `33e750d`, clean, no remote, no `CLAUDE.md`. It owns the daemon wrapper and the user
  unit (ADR 0040).
- **Integration branch:** `main` in both repositories. All work happens on task branches
  in task worktrees (see Git lifecycle). Nothing is committed on `main` except the merges
  Brian authorises.
- **Planning transcript:** Brian's rulings on this plan are in
  `LOG=/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/19e62921-7dd3-47df-9510-833b0c04d1ad.jsonl`.
  Each resolver below prints one record.
- **Plan files:**
  - this index;
  - one file per outcome, each readable on its own:
    [1](outcome-1-test-bedrock.md), [2](outcome-2-lifecycle-repair.md),
    [3](outcome-3-diagnostics-and-unit.md), [4](outcome-4-restructure.md),
    [5](outcome-5-review-transport.md), [6](outcome-6-external-peer-review-skill.md),
    [7](outcome-7-question-zone-phone-repair.md),
    [8](outcome-8-approver-ask.md), [9](outcome-9-one-exchange-critical-supervision.md),
    [10](outcome-10-lean-record.md);
  - [todo.md](todo.md) for pending and blocked work;
  - [worklog.md](worklog.md) for completed work and evidence.
- **How paths are written.** Paths are relative to the working root, with these
  shorthands:
  - **Package modules** such as `service.py`, `daemon.py` and `adapters/codex.py` are
    under `plugins/denubis-external-agents/src/denubis_supervision/`.
  - **Plugin paths:** `hooks/…`, `skills/…`, and the plugin scripts
    `scripts/agy_hook.py`, `scripts/codex_supervisor.py` and `scripts/supervision_ctl.py`
    are under `plugins/denubis-external-agents/`.
  - **Repository-root scripts:** `scripts/lint.sh`, `scripts/lint_report.py` and
    `scripts/project_antigravity_plugin.py`.
  - **permission-queue paths** are named as such, and are relative to
    `/home/brian/people/Brian/permission-queue`.

## Current state and order of work (2026-12-24)

This section governs wherever the older text below differs from it.

- **Shipped:** outcomes 1, 2, 3, 7, 9 and 10. `denubis-external-agents` is at 0.30.1. Outcome 7
  is in the question-zone plugin's 0.4.0; Brian's check with a real phone is not recorded.
- **Next: the split, before any new feature.** It includes one piece of new behaviour that
  Brian asked for, workers in other tmux windows (outcome 4, piece 5b). Brian, 2026-12-22:
  "yes, no, we're going to be doing proper refactoring before we do any proper code, we have
  horrible lint, we have horrible code smells."
  (raw record `/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl:380`)
  Refactoring outside this package has [its own plan](../2026-12-22-refactor-outside-supervision/plan.md).
- **Rules every outcome below keeps:**
  - One permission request is one wake and one `approve`, with no other supervision
    command ([decision](../../architecture/decisions/2026-12-17-bbs-one-approve-per-permission-request.md)).
    `approve`'s result lists what else is waiting. This replaces the instruction, from
    outcome 3, to check every worker after each wake.
  - Temporary files are inside every live grant
    ([decision](../../architecture/decisions/2026-12-17-bbs-temporary-files-are-inside-every-grant.md)).
  - A supervisor owns the outcome, works from the human's own words, keeps the documents
    true and judges work before accepting it
    ([decision](../../architecture/decisions/2026-12-17-bbs-supervisors-judge-work-before-accepting-it.md)).
  - A release that changes the database opens its notes with the upgrade steps, and the
    upgrade is rehearsed on copies with and without the dedicated roles.
- **Order of the remaining work**, one implementer at a time:

| Step | Outcome | Release | Branch | Starts after |
|---|---|---|---|---|
| A | [4](outcome-4-restructure.md), the code split | 2 | `supervision-restructure` | Now |
| B | [8](outcome-8-approver-ask.md), the approver's reason in the same message | Its own | `supervision-permission-ask` | A shipped. Brian has agreed to it ([decision](../../architecture/decisions/2026-12-12-bbs-a-permission-wake-carries-the-approvers-reason.md)) |
| C | [5](outcome-5-review-transport.md) then [6](outcome-6-external-peer-review-skill.md) | 3 | `external-peer-review` | A shipped |

  Agent mail has no plan yet. The refactoring it needs ends at outcome 4's first hand-over,
  after piece 5b. Mail itself also waits for one ruling, whether the first version has shared
  mailboxes (ticket P3). Outcome 4, under "Order", says what can be built without it, and records
  Brian's answer that a session gets a new address after `/clear`.
- **Roles.** Codex does the work and a Claude session supervises it critically. Brian,
  2026-12-17: "right, well, go... update the implementation plan and go critically supervise
  codex doing the work please"
  (`ccchat:v1:claude:e81260cb-320a-4fd6-8587-88e19943848f:uuid:8e5806eb-440d-4e35-8562-4eef8de009fe`).
  - *Implementer:* one Codex worker on the latest Astra at `medium`. Brian, 2026-12-22:
    "honestly, right now, codex should default 6.3 astra medium."
    (`ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:14415e8a-a53c-4649-aafa-b0b1a3f02083`;
    [decision](../../architecture/decisions/2026-12-22-bbs-codex-defaults-to-astra-medium.md)).
    This is later than the ruling of 2026-12-12 for `low`, in lines 556 to 558 of
    `8c34a501:docs/implementation-plans/2026-12-11-supervision-lifecycle-restructure-and-peer-review/worklog.md`.
  - *Supervisor:* the coordinating Claude session, which also owns this plan.
  - *Checker:* a fresh Opus, the latest, at `xhigh`.
  - A worker commits in its own worktree
    ([decision](../../architecture/decisions/2026-12-22-bbs-agents-commit-in-own-worktrees.md)).
- **Acceptance of every outcome** goes through the acceptance gate in
  `skills/supervising-codex/SKILL.md`: the coordinator reads the whole diff and answers
  yes to fit for purpose, better code, on the goal, and honest records. No outcome adds
  to `service.py` or `adapters/codex.py` what can live in a module of its own; step A
  splits both.
- **Where the plan lives.** Plan, `todo.md` and `worklog.md` are tracked, and edited only
  by the coordinator on the current task branch. The main checkout stays clean, because
  `plugin-refresh` refuses a checkout with any change or untracked file in it.

## Scope

**In scope.**
- Design sections 1–8 and 10, goals G1–G8, and AC-01 to AC-14, delivered as outcomes 1–6,
  numbered after the design's phases 1–6, and shipped as releases 1–3.
- Design section 9: the chat-once statement, its silence-rule exception and the ADR
  amendment, for goal G9 and AC-15. This is outcome 7, shipped as release 4 alongside
  the others. Brian added it: "Yes. Add the small phone repair. Plan looks fine".
  Resolver: `sed -n '687p' "$LOG"`, the `user` record of 2026-12-11T05:41:36.913Z.
- One wake to the supervisor per worker turn, which the design does not contain. It is
  part of outcome 3 and ships in release 1. Brian added it, answering "Should I add "one
  wake to the supervisor per worker turn" to the supervision lifecycle repair that is
  being built now?" with "yes". Resolver: `sed -n '4387p' "$LOG"`, the record of
  2026-12-11T22:37:43.990Z.
- Three further additions the design does not contain, part of outcome 3 and release 1:
  the supervisor's instruction to check every worker, one call listing all of a
  supervisor's workers with their waiting requests, and a default pane layout. Brian
  added them, answering "Should I add those two things, the instruction to check every
  worker and the command listing all workers with waiting requests, to the supervision
  repair being built now?" with "yes please, and for layout, I only need to see if
  they're stalled, not have equal columns, there should be a sensible layout default for
  this". Resolver: `sed -n '4974p' "$LOG"`, the record of 2026-12-11T23:19:09.788Z.
- Not added: a guaranteed hand-over of requests a supervisor cannot answer from the
  daemon to the permission queue.
- **An approval answers its own task, and the supervisor sees the approver's ask**
  ([outcome 3](outcome-3-diagnostics-and-unit.md), last section). The first follows
  ADR 0013. For the second Brian said "please fix this shit." (`sed -n '7450p' "$LOG"`)
  and, answering "May the supervision service read the approver's own log files to show
  a supervisor why the approver asked?", "yes! and we should provide them by default, so
  we don't have multiple round trips, wtf" (`sed -n '7685p' "$LOG"`, the record of
  2026-12-12T02:56:06.724Z). The approver is not edited.

**Out of scope.**
- **A pane showing the question on the phone, and a diagnostics-only outcome for the
  phone.** Brian excluded them: "out of scope, that's... out of scope."
  - Resolver: `sed -n '598p' "$LOG"` gives the queued-command record of
    2026-12-11T04:36:42.521Z. It quotes the question whether the phone part should be cut
    to a diagnostic step, and ends with those words.
  - Design section 9 states the same: the plugin opens no pane.
- The design's exclusions: the approver, `zz_go_snap_current.fish`, vendor behaviour,
  lint policy outside the package, and dependency upgrades.
- Upgrades of the lint tools. They are made on `main`. A piece of this plan takes the versions
  in `main`'s `uv.lock` at its rebase, and repairs what they report in the files it touches.
- Codex quota parsing stays where it is (ticket L5d in `.notes/project_open-questions.md`).

## Decisions taken in planning

The shape of the installed unit is decided here on its merits. The fields and their
reasons are in [outcome 3](outcome-3-diagnostics-and-unit.md):
- one template, rendered and installed by command, with a drift check;
- the restricted application role;
- the repository environment's console script as the start command;
- the name `permission-queue-supervision-daemon.service`;
- enabled at login by the install command;
- a refusal to install while a unit file under the retired name exists;
- a stop timeout sized for the process-group shutdown.

Running the install command on this machine is one of the go-ahead steps below.

## Differences from, and readings of, the accepted design

- **AC-07's evidence is taken at outcome 2's exit, not at phase 1's.** AC-07 includes
  "an exact vendor session match outranks a pane match", which is section 4 behaviour,
  yet the design's phase 1 "leaves the package unchanged in behaviour". Neither store
  implements that order today:
  - `InMemoryStore.find_active_presence` (`service.py:306-323`) walks the rows in reverse
    insertion order and returns the first active row matching either the vendor session
    or the pane, without comparing `seen_at`;
  - `PostgresStore.find_active_presence` (`service.py:798-810`) returns the matching
    active row with the latest `seen_at`.

  A second divergence: `end_review_presence` raises `KeyError` in memory
  (`service.py:609-613`) but does nothing in PostgreSQL (`service.py:1246-1253`).
  Outcome 1 therefore builds the contract and operation suites, pins what both stores
  share, and marks each divergence as a strict expected failure. Outcome 2 adds the
  ranking and scoping cases red-first, aligns the stores, and owns AC-07. Outcome 1 owns
  no acceptance criterion.
- **How goal G3's "on the caller's tmux server" is read.** The plan follows design
  section 4's resolution order: presence id, then exact vendor session, then pane scoped
  to the caller's tmux server. Only the pane step is scoped by server, and that is the
  case AC-05's failure check names ("a pane id that exists on two servers resolves only
  to the caller's"). An explicit presence id, or a vendor session id, that names an
  active row on another tmux server still resolves to it. With one tmux server per login,
  the design's universe, no such row is live; outcome 2 records the case once as a known
  gap.
- **Two additions to design section 6's unit.** Section 6 asks for rendering,
  installation, a drift check and a stop timeout long enough for the shutdown. Outcome 3
  adds two planning decisions, which the planning session set out before Brian answered
  "Yes. Add the small phone repair. Plan looks fine" (resolver under Scope):
  - the install command enables the unit at login;
  - the install command refuses while `~/.config/systemd/user/denubis-supervision.service`
    exists. No such file exists today (`ls ~/.config/systemd/user/`, 2026-12-11). The
    recovery is under Conditional stops.
- **Daemon construction (outcome 4).** Today `SupervisionDaemon` completes the service it
  is handed: it installs `adapters=`, or default adapters when the service has none, wires
  their callbacks, and sets a permission coordinator when the service has none
  (`daemon.py:202-244`). Some tests rely on that, and `daemon.main` hands the daemon a
  service built without adapters. Design section 5 ends
  it ("Post-hoc attribute assignment and calls to private methods end"), and AC-08 tests
  that the daemon sets no service attribute after construction. The plan reads this as a
  deliberate change to `SupervisionDaemon`'s constructor contract inside an otherwise
  behaviour-preserving restructure, as the design's "The daemon builds the service
  through its constructor" directs. Outcome 4 sets out the change.

## Conditional stops

Each stops only the step it names. None blocks work before that step.

- **Mandate validation: lifted on 2026-12-22.** Brian confirmed it when he approved the
  refreshed outcome 4 ("yes", `ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:6b1d996f-39a7-4daa-86fd-7ef3f678ad53`).
  - *What it said:* if outcome 1's table showed the mandate checks disagreeing, "Brian rules
    which behaviour is the contract", and release 2 was not handed over for merge until he had.
    The table does show them disagreeing.
  - *Why it was lifted:* accepted decision records already settle which grants are refused.
    - Same model family: refused. ADR 0011 quotes Brian: "I would yes, like that same-model
      family just use their normal infra, this is for cross-provider."
    - No task statement: refused. ADR 0013 says "A mandate without a task statement grants
      nothing."
    - No expiry, expired, or no folder: refused, from ADR 0022. This rests on the record
      alone. He was asked about expiry, folder and a decision count together, and his answer
      addressed only the count.
    - A file change outside the folder and the temporary directories: refused, from ADR 0022
      and the decision on temporary files. The folder limit rests on the record in the same
      way.
  - *What the records do not settle:* whether an expiry may be a `datetime` as well as text,
    and which code a refusal carries. Outcome 4, piece 7, has a table of every case with a
    proposal for these two. Approving outcome 4 approves that table.
  - *Effect:* no grant that can be stored today is treated differently. Piece 7 links the
    records and gives the reasoning.
  - *If he disagrees with any case:* piece 7's grant rule waits for his ruling, and pieces 1
    to 6 and 8 go on.
- **Claude's resolved model identifier.** Outcome 5 step 5 makes one live call. If
  Claude's JSON output does not report the resolved model identifier, outcome 5 stops for
  Brian's ruling. No alias is stored in its place.
- **The installed host's declarations.** If the declarations the installed host writes
  under `--plugin-dir` differ from the 2.1.321 declarations at `session.attach`,
  `session.surfaces`, the surface name `mobile` or `$.ui.mount`, outcome 7 stops before
  writing tests on them, records both, and asks Brian.
- **A phone reported as a `mobile` surface.** It stops outcome 7's release. Outcome 7
  assumes that the app reports a Remote Control phone as an attached `mobile` surface.
  Brian's phone check (release 4, after its combined checks) tests it. If the debug log
  shows no `mobile` attach or surface, outcome 7 stops for Brian's ruling and makes no
  release.
- **ADR amendment wording.** If Brian rejects the wording of an amendment, its
  implementer redrafts it.
  - If he declines to amend the question-zone ADR at all, release 4 stops for his ruling,
    because design section 9 requires that amendment.
  - If he declines the ADR 0027 amendment, ADR 0027 stays as it is; AC-14 lets decision
    records keep the old name.
- **The install command refuses (release 1 deployment).** If
  `permission-queue-install-unit` refuses, the coordinating session stops the deployment
  at that step, leaves the unit stopped, and reports the refusal to Brian.
  - For the retired unit file, the recovery on his go-ahead is:
    `systemctl --user disable --now denubis-supervision.service`, removing
    `~/.config/systemd/user/denubis-supervision.service`,
    `systemctl --user daemon-reload`, then running the install again.
  - For a missing console-script binary, the recovery is running `uv sync` again in the
    permission-queue main checkout, then the install again.

## Brian's go-ahead and what plan approval covers

**Steps that need Brian's explicit go-ahead.** None runs without it:
- each merge to `main`;
- stopping the systemd user unit before a release 1–3 merge, starting it afterwards,
  running `permission-queue-install-unit` on this machine, and the retired-unit recovery;
- running migration 2 against the live `agent_record` schema, and later dumping, dropping and
  rebuilding that database (outcome 10), and the migration in outcome 4, piece 5b;
- `uv lock` and `uv sync` in the permission-queue main checkout, and the commit of its
  `uv.lock` there;
- `uv tool install --force` of the package, whose `~/.local/bin` copies are not editable
  (`~/.local/share/uv/tools/denubis-supervision/uv-receipt.toml` names a `directory`
  requirement);
- updating the installed plugins;
- re-authorising the approver's hash pin for `codex_supervisor.py`;
- approving the wording of the ADR 0027 amendment (release 3);
- approving the wording of the question-zone ADR amendment (release 4).

**What plan approval covers for live checks.** The design requires live operational
checks against the installed harnesses and local PostgreSQL. Approving this plan covers,
for those checks only:
- the live matrix copying the local Claude credentials (`~/.claude/.credentials.json`)
  and, when present, Codex's `~/.codex/auth.json` into scratch profiles in its temporary
  directory, and running real harness sessions with them
  (`tests/test_supervision_live_matrix.py:120-171`);
- creating throwaway schemas on the test run's own temporary PostgreSQL server: the live
  matrix's (`tests/test_supervision_live_matrix.py:455-470`), the schema test's
  (`tests/test_supervision_schema.py:478-522`) and the store contract's PostgreSQL
  parameter (outcome 1);
- creating and dropping outcome 2's rehearsal schema in the local `agent_record` database
  as `agent_record_owner`;
- the rehearsal reading the live rows as `agent_record_reader`.

Any change to the live schema or its rows stays behind the go-ahead above.

## Unverified assumptions and the checks that settle them

| Assumption | Owner | Check |
|---|---|---|
| `uv run --frozen` in the permission-queue worktree resolves the package through the `brian-ed3d-plugins` link described under Environment | Coordinator, outcome 2 | The import control under Environment. On failure, stop and ask Brian where that worktree may live |
| `--all-extras` brings `psycopg` into a worktree's environment | Coordinator, each worktree | `python -c 'import psycopg'` under Environment |
| Claude's JSON output reports the resolved model for `--model opus` | Outcome 5 | One live call, step 5; on failure, the stop under Conditional stops |
| Codex or `agy` can discover and load the unreleased packaged skill for one session | Outcome 6 | Step 5: each harness's own help for a per-session plugin or skill path, then a session whose record shows the harness invoking the skill by name. If a harness cannot be shown to do so before release, its AC-14 evidence is taken after the installed-plugin update (outcome 6) |
| Every supported Codex install keeps its app-server in the launcher's process group (design) | Outcome 2 | The live AC-01 case on codex-cli 0.174.0 is the only install checked |
| The app reports a Remote Control phone as an attached `mobile` surface | Outcome 7 | Brian's phone check; on failure, the stop under Conditional stops |
| The `claude plugin test` kit's engine keeps a roster that `session.attach` updates for `surfaces()` | Outcome 7 | Not relied on: the kit tests stub `session.surfaces` in every case |
| The installed 2.1.341 host matches the 2.1.321 declarations for `session.attach`, `session.surfaces`, the surface name `mobile` and `$.ui.mount` | Outcome 7 | The declarations the host writes into the worktree's `.claude-plugin/types/` under `--plugin-dir`, read before the tests; a difference stops outcome 7 (Conditional stops) |
| A planning research report said 2.1.341 declares the question band raised on every surface | Outcome 7 | Read in the same declarations and recorded. The plan relies on neither answer: its trigger is an attached `mobile` surface |
| A `--plugin-dir` copy of the question-zone plugin replaces the installed 0.3.0 copy rather than running beside it | Outcome 7 | The terminal run, step 5; a duplicate band, hook set or `ask` tool stops it |

## Current repository evidence

Every item below was checked on 2026-12-11 by source line or command. Commands and
results are under "Evidence established while planning" in
`8c34a501:docs/implementation-plans/2026-12-11-supervision-lifecycle-restructure-and-peer-review/worklog.md`.

**The package.** `denubis_supervision` lives at
`plugins/denubis-external-agents/src/denubis_supervision/`.
- It is a uv workspace member, with console scripts `supervision-ctl`,
  `supervision-daemon`, `supervision-mcp` and `codexw`.
- Its optional `daemon` extra pulls in `psycopg[binary]>=3.2`. The root environment does
  not import `psycopg` without extras.

**Module sizes.**

| Module | Lines |
|---|---|
| `service.py` | 4,377 |
| `adapters/codex.py` | 2,820 |
| `review_pass.py` | 906 |
| `cli.py` | 502 |
| `schema.py` | 420 |
| `daemon.py` | 371 |
| `codexw.py` | 226 |
| `tmux.py` | 212 |

**Tests.** The 14 `tests/test_supervision_*.py` files collect 220 tests. No test asserts
the bound review's whole-review failure: `unverified_findings` appears at `service.py:3664`
and nowhere in `tests/`. Eight sites in those files patch a name on a package module or
hard-code a module path (outcome 1 lists them).

**Lint.** The main checkout's lint report of 2026-12-11 (`.git/lint-report.txt`) shows no
findings in the supervision package or its tests.
- `scripts/codex_supervisor.py` has six functions over the complexity limit of 15:
  `_confirm_clear` 17, `held_sessions` 17, `run_slash_command` 18, `select_codex_pane`
  18, `_approval_options` 20 and `rollout_context` 24.
- `tests/test_codex_supervisor_default_model.py:140,156` has two ty
  `invalid-argument-type` findings.

**Release metadata.** `denubis-external-agents` is 0.25.2 in six places:
- `plugins/denubis-external-agents/pyproject.toml:3`;
- `plugins/denubis-external-agents/.claude-plugin/plugin.json:4`;
- `plugins/denubis-external-agents/.codex-plugin/plugin.json:3`;
- the root `.claude-plugin/marketplace.json`;
- the top `CHANGELOG.md` entry;
- `uv.lock`.

`__init__.py:14` and `mcp_server.py:20` report 0.24.5. permission-queue's `uv.lock:60-62`
records `denubis-supervision` 0.25.2 as an editable source.

The other plugins this plan releases:
- `denubis-academic`, 0.21.1;
- `denubis-hook-question-zone`, 0.3.0 in its `.claude-plugin/plugin.json`, its
  `.codex-plugin/plugin.json` and the root `.claude-plugin/marketplace.json`.

**The question-zone plugin.** `hooks/register.tsx` (1,028 lines) uses no surface list and
no attach or detach event. Its injected rule, the `ask` tool's result and its README each
state the one existing exception to the silence rule. Its kit tests are
`tests/question-zone.test.tsx` (1,585 lines, 50 `test(` call sites; one of them sits in a
loop, so the kit runs more cases than that).

**The host declaration file.**
`plugins/denubis-hook-compact-nag/.claude-plugin/types/claude-code/index.d.ts`, written by
Claude Code 2.1.321, exists in the main checkout's working tree and is ignored by Git. The
host generates `.claude-plugin/types/` when it loads a plugin folder with `--plugin-dir`
(question-zone README `:503-507`), so no task worktree contains it until the host writes
one there.

**Installed copies.** The installed Claude, Codex and Antigravity copies of the plugin each
contain `src/denubis_supervision`:
- `~/.claude/plugins/cache/denubis-plugins/denubis-external-agents/0.25.2/src`;
- `~/.codex/plugins/cache/denubis-plugins/denubis-external-agents/0.25.2/src`;
- `~/.gemini/config/plugins/denubis-external-agents/src`.

**Harness versions, 2026-12-11.**

| Tool | Version |
|---|---|
| codex-cli | 0.174.0 |
| agy | 1.5.28 |
| claude | 2.1.341 |
| tmux | 3.8 |
| psql | 18.7 |
| uv | 0.13.12 |
| bats | 1.13.0 |

## Acceptance criteria ownership

Each criterion has exactly one primary evidence owner.

| Criterion | Owner | Primary evidence |
|---|---|---|
| AC-01 Codex worker retire leaves no group, socket or owner record | Outcome 2 | Live check against codex-cli 0.174.0; the failure case runs in an automated test |
| AC-02 Same after failed spawn, review timeout, `codexw` exit, daemon stop, restart sweep | Outcome 2 | Live checks; the review-timeout case runs again in outcome 5 on the one remaining path; the start-time case runs in an automated test |
| AC-03 Unobservable tmux refuses or skips; `pid` is the pane process | Outcome 2 | Automated tests through the RPC entry point and the hook programs, plus the placeholder search with its positive control |
| AC-04 No unconfirmed active row after migration; partial unique index | Outcome 2 | Operational: migration rehearsal on a throwaway schema; the duplicate insert is refused by the new index |
| AC-05 Presence ends on retire, replacement, pane loss and dead server; crash event delivered; server-scoped pane lookup | Outcome 2 | Automated tests on both stores, plus a live check of a closed worker pane |
| AC-06 Binding checks live windows | Outcome 2 | Automated tests with an injected tmux observer |
| AC-07 Store contract suite on both stores; operation tests; no `service` patching; red-first record | Outcome 2 | Automated, at outcome 2's exit: both stores with the PostgreSQL half run explicitly, the operation tests, the no-patching search with its positive control, and the red-first record of outcomes 1 and 2 |
| AC-08 Wire listing identical; permission-queue suite unmodified; no private imports or private reach; no post-construction assignment; size guard | Outcome 4 | Automated |
| AC-09 ruff with the agreed rules, ty and complexipy pass with no suppression; version equals plugin version | Outcome 4 | Static checks, plus a version test |
| AC-10 `doctor` from CLI and MCP; failure conditions; `--repair`; journal line; install check flag | Outcome 3 | Automated tests; the journal line by the start-up test together with the installed unit's standard-error routing; a live `doctor` case in the matrix |
| AC-11 Declared default model and effort, isolation flags, stored attribution, refusals before staging | Outcome 5 | Automated tests, plus one live review per harness |
| AC-12 One presented finding with a claim, an excluded count of one, survives daemon restart; no unverified result on any route | Outcome 5 | Automated, against PostgreSQL, through daemon start-up |
| AC-13 Manifest includes the method and excludes binaries and ignored files; dry run; out-of-tree refusal | Outcome 5 | Automated |
| AC-14 New skill works from each harness; daemon-down report; old name gone; `--default-model` kept only if another caller exists | Outcome 6 | Live check per harness, plus the searches with positive controls. For Codex or `agy`, if the harness cannot be shown to load the unreleased packaged skill, that harness's live evidence is taken after the installed-plugin update |
| AC-15 With a phone attached, a queued question becomes visible on it without asking; with no phone, nothing is added to chat and no pane opens | Outcome 7 | Brian's phone check for the positive case; kit tests for the deterministic triggers and the failure case |

## Releases and the version-change contract

Each release is a coherent, runnable state. Releases 1–3 are each merged and verified
live before the next one's branch is cut, following design Decision 3. Release 4 runs
alongside them. It shares only `CHANGELOG.md` and `.claude-plugin/marketplace.json` with
them, which the coordinating session alone edits, one release at a time (Shared files).

| Release | Outcomes | Plugins released | Task branch |
|---|---|---|---|
| 1 | 1, 2, 3 | `denubis-external-agents` | `supervision-lifecycle-repair` in both repositories |
| 0.26.1 | Database upgrade fix and temporary files | `denubis-external-agents` | `external-agents-0.26.1` |
| 0.27.0 | 9 | `denubis-external-agents` | `supervision-critical-engagement` |
| Its own | 8 | `denubis-external-agents` | `supervision-permission-ask` |
| 2 | 4 | `denubis-external-agents` | `supervision-restructure` |
| 3 | 5, 6 | `denubis-external-agents`, `denubis-academic` (the `paper-review` text) | `external-peer-review` |
| 4 | 7 | `denubis-hook-question-zone`, 0.3.0 to 0.4.0 | `question-zone-phone-repair` |

**What every version change updates.** All in one release change:
- the plugin's `.claude-plugin/plugin.json`;
- its `.codex-plugin/plugin.json`, whose version `tests/test_codex_marketplace.py:85-92`
  requires to equal the Claude manifest's version;
- the matching entry in `.claude-plugin/marketplace.json`;
- a new top-of-file `CHANGELOG.md` entry.

For `denubis-external-agents` it also updates `plugins/denubis-external-agents/pyproject.toml`
and the `uv.lock` entry, through `uv lock` in the task worktree.

**Who writes them.** The coordinating session writes this metadata on each task branch,
after bringing the branch up to date with `main`. In release 4 the two question-zone
`plugin.json` files are outcome 7's own, since no other branch edits them; the
coordinating session writes that release's `CHANGELOG.md` and
`.claude-plugin/marketplace.json` entries.

**The release sequence.** Every release goes through these steps in this order, so the
tree Brian judges is the tree handed over for merge:
1. its outcomes are implemented and each passes its checker;
2. releases 3 and 4: the ADR amendment's wording is put to Brian and, once he approves
   it, its implementer writes it on the task branch;
3. the coordinating session brings the branch up to date with `main` and writes the
   release metadata (in release 3, also the manifest descriptions);
4. a checker pass over everything written since the outcomes' checker passes: the
   metadata, the descriptions and the ADR edit. The checker is the role named for the
   outcomes, and it reads that diff only;
5. the combined checks below, on that tree;
6. Brian's judgment (Human judgment, below), on that tree. A fix after it goes back
   through steps 4–6;
7. the merge hand-over. For releases 1–3 it follows the deployment order below, whose
   first step, stopping the unit, comes before the merge itself.

**Deploying releases 1–3.** permission-queue's environment installs the package editable
from the plugins main checkout. The running daemon keeps the code it has loaded, but it
loads any module it has not yet imported from that working tree. So the unit is stopped
before the merge that changes it. Each step needs Brian's go-ahead, and they run in one
sitting, in this order:
1. stop the unit: `systemctl --user stop permission-queue-supervision-daemon.service`;
2. Brian runs the merge: the plugins repository first, then, in release 1, the
   permission-queue merge;
3. the release's database step, where it has one: in release 1, migration 2 on the live schema
   (outcome 2, step 7); in outcome 10's release, save the small tables of `agent_record`, then
   rebuild it empty; at release 2's first hand-over, the migration from outcome 4, piece 5b;
4. in the permission-queue main checkout, `uv lock` and then `uv sync`, so the editable
   distribution reports the new version. `uv lock` rewrites the package's version in the
   tracked `uv.lock`; that one-file change is committed on permission-queue `main` as its
   own commit, as `1b482d8` did for 0.25.2, and `git status` there is clean afterwards;
5. release 1 only: from the permission-queue main checkout, run
   `/home/brian/people/Brian/permission-queue/.venv/bin/permission-queue-install-unit`,
   then the same command with `--check`;
6. start the unit: `systemctl --user start permission-queue-supervision-daemon.service`;
7. run `uv tool install --force /home/brian/people/Brian/brian-ed3d-plugins/plugins/denubis-external-agents`,
   which replaces the non-editable `supervision-ctl` on `PATH`;
8. run `supervision-ctl doctor` with that reinstalled client. The client on `PATH` before
   step 7 has no `doctor` verb; release 1 adds it;
9. release 3 only: update the installed plugins, re-authorise the approver's hash pin for
   `scripts/codex_supervisor.py`, and take any AC-14 evidence that outcome 6 leaves to
   the installed plugin.

Release 4 does not touch the daemon. Its one post-merge step, on Brian's go-ahead, is
updating the installed plugins.

## Execution

| Work | Implementer and worktree | Starts after | Checker |
|---|---|---|---|
| Outcome 1, test bedrock | Sol at `xhigh`, a Codex worker supervised by the coordinating session through `denubis-external-agents:supervising-codex`; the plugins worktree on `supervision-lifecycle-repair`, cut from `main` | Start | A fresh `denubis-plan-and-execute:code-reviewer` on the latest Opus at `xhigh` |
| Outcome 2, lifecycle repair | Same role, fresh session; same plugins worktree, plus the permission-queue worktree on `supervision-lifecycle-repair`, cut from permission-queue `main` | Outcome 1 checked | Same as outcome 1 |
| Outcome 3, diagnostics and unit | Same role, fresh session; same two worktrees | Outcome 2 checked | Same as outcome 1 |
| Release 1 integration: metadata, combined checks | Coordinating session, in the release 1 worktrees | Outcome 3 checked | Same role as outcome 1, on the metadata diff |
| Outcome 4, restructure | One Codex worker on the latest Astra at `medium`, supervised by the coordinating Claude session; the plugins worktree on `supervision-restructure`, cut from `main`. Piece 8 may go to a second worker in its own worktree on `supervision-hook-client`, cut from the task branch | Outcome 1 of the [other plan](../2026-12-22-refactor-outside-supervision/plan.md) merged | A fresh Opus, the latest, at `xhigh`, at each of the two hand-overs |
| Release 2 integration: metadata, combined checks | Coordinating session, in the release 2 worktree | Outcome 4 checked | Same role as outcome 1, on the metadata diff |
| Outcome 5, review transport | Same role; the plugins worktree on `external-peer-review`, cut from `main` | Release 2 merged and verified live | Same as outcome 1 |
| Outcome 6, external peer review skill | Same role, fresh session; same worktree as outcome 5 | Outcome 5 checked | Same as outcome 1 |
| Release 3 integration: ADR 0027 wording to Brian, metadata, manifest descriptions, combined checks | Coordinating session, in the release 3 worktree; the approved ADR edit is written by outcome 6's implementer | Outcome 6 checked | Same role as outcome 1, on the ADR edit and the metadata and description diff |
| Outcome 7, question-zone phone repair | Same role; the plugins worktree on `question-zone-phone-repair`, cut from `main` | Start, alongside outcome 1 | Same as outcome 1 |
| Release 4 integration: question-zone ADR wording to Brian, metadata, combined checks, phone check | Coordinating session, in the release 4 worktree; the approved ADR edit is written by outcome 7's implementer | Outcome 7 checked | Same role as outcome 1, on the ADR edit and the metadata diff |

**Roles and models.**
- Brian named the implementers: "I'd like you to use the external agents and supervise
  sol to do the work please." Resolver: `sed -n '1697p' "$LOG"`, the queued-command record
  of 2026-12-11T10:13:37Z.
- A worker commits in its own worktree. The coordinating session inspects each return before the
  next piece starts.
- Model and effort are checked when each worker is dispatched, and recorded in the
  worklog together with the harness version.
- No Fable worker, and no Astra worker at an effort other than `medium`, runs unless Brian
  names its model and effort.
- Checkers read the diff and the implementer's recorded results. Each runs only the
  narrowest check that could falsify a claim it doubts, and edits nothing. Findings go back
  to the writer of the diff.

**Coupling.** Outcomes 1–6 are coupled, and none of them runs concurrently with another.
One implementer works at a time, in order, in the release's task worktree.

Their worktrees are kept, even with no concurrent sibling among them, because the running
daemon loads the package editable from the plugins main working tree. Editing that tree
would change the live daemon's code.

Outcome 7 runs concurrently with outcomes 1–6, in its own worktree. It edits only files
under `plugins/denubis-hook-question-zone/` and, after Brian's approval, a new decision
record and the question-zone ADR's Status line. No outcome 1–6 edits any of those. Its
own checks, the kit tests and Brian's phone check, can fail independently of theirs.

**Shared files and their owner.**
- The coordinating session owns these at release time:
  - `CHANGELOG.md`;
  - `.claude-plugin/marketplace.json`;
  - every `plugin.json` that carries a version, except the two question-zone manifests,
    which only outcome 7 edits;
  - `plugins/denubis-external-agents/pyproject.toml` and `uv.lock`, for the version line
    only.
- It edits `CHANGELOG.md` and `.claude-plugin/marketplace.json` for one release at a
  time: it writes a release's entries only after the previous release's merge has landed
  on `main`, and only after bringing that release's branch up to date with it. It writes
  another release's entries only once that release has merged, or its entries have been
  removed from its branch.
- The exception is outcome 1, which adds the coverage tool to the root `pyproject.toml`
  and `uv.lock` in its own work.
- The plan's `todo.md` and `worklog.md` have one writer, the coordinating session. They
  live in this plan directory in the main checkout, which no task worktree contains.
  Implementers and checkers send it their commands, outputs, red records and findings,
  and it records them.

**Join order and combined checks.**
- Releases 1–3 merge into `main` in order: 1, then 2, then 3.
- For release 1, the plugins merge comes before the permission-queue merge.
- Release 4 merges whenever outcome 7 and its release sequence are done, before, between
  or after the others, subject to the one-release-at-a-time rule for the shared files. The
  coordinator then tells any implementer still working what has landed.

Before handing over a release's merge command, the coordinator runs these on the tree from
step 3 of the release sequence:
- `uv run --frozen --all-packages pytest -q`.
  - Positive signal: exit 0.
  - Failure signal: any failed or errored test, or a non-zero exit.
- `scripts/lint.sh` naming every file changed since the branch point.
  - Positive signal: exit 0, and every tool's summary line reads `ok`, or `FAIL` with a
    non-zero finding count. Those counted findings lie outside the named files and are
    warn-only.
  - Failure signal: exit 1, which means a finding in a named file. Also a failure: a
    `FAIL` line with zero findings. That tool did not run to completion, and
    `scripts/lint_report.py:110-130` still exits 0 for it.
- `claude plugin validate . --strict`.
  - Positive signal: exit 0. Failure signal: non-zero exit.
- For release 1, permission-queue's `uv run --frozen pytest -q` in its worktree.
  - Positive signal: all pass. Failure signal: any failure.
- For release 4, `claude plugin test plugins/denubis-hook-question-zone`.
  - Positive signal: every case passes. Failure signal: any failure.

**Test runs.**

| Who | Runs | When | What it proves |
|---|---|---|---|
| Coordinator | Full suite `uv run --frozen --all-packages pytest -q` | Once at each task branch's creation, as the baseline; once per release state | The combined tree |
| Implementers | Their outcome's narrow suites | Repeatedly | Their own work in progress |
| Implementers | The gated PostgreSQL and live suites, within what plan approval covers for live checks | Once per outcome, at exit | The live criteria, recorded with harness versions and outputs |
| Outcome 7's implementer | `claude plugin test plugins/denubis-hook-question-zone`, and the instruction-delivery and manifest tests | At baseline, then repeatedly | The triggers, the once-per-question rule and AC-15's failure case; no unpermitted delivery door |
| Coordinator, with Brian | The phone check | Once, on release 4's tree after its combined checks | AC-15's positive case on a real phone |
| Checkers | No full suite | Never | They rely on the recorded results |

**Cleanup.** After each release's merge, and only as Brian names at that merge, the
coordinating session runs `git worktree remove <path>` and then `git branch -d <branch>`,
from outside the worktree. It confirms each removal with `git worktree list` and
`git branch --list <branch>`, then records it in the worklog.

| Repository | To remove | Removed after |
|---|---|---|
| plugins | Branch `supervision-lifecycle-repair` and its worktree | Release 1's plugins merge |
| permission-queue | Branch `supervision-lifecycle-repair` and its worktree | Release 1's permission-queue merge |
| permission-queue | The `brian-ed3d-plugins` link, an untracked symbolic link in the ignored folder that holds that repository's worktrees (see Environment) | Release 1's permission-queue merge, with `rm` and then `ls -la` on that folder |
| plugins | Branch `supervision-restructure` and its worktree | Release 2's second merge |
| plugins | Branch `supervision-hook-client` and its worktree, if a second worker built piece 8 | Its join into `supervision-restructure` |
| plugins | Branch `external-peer-review` and its worktree | Release 3's merge |
| plugins | Branch `question-zone-phone-repair` and its worktree | Release 4's merge; or, if outcome 7 stops at its phone check, as Brian names at his ruling |

The rehearsal schema from outcome 2 is dropped after release 1's `doctor` judgment, and
the drop is recorded. The plan creates no other worktree, branch or schema that outlives
its check. The names avoid the existing `supervision-infrastructure` and
`question-history-warning` branches and the four existing worktrees.

## Environment

**Creating worktrees.** Each worktree is created through
`denubis-plan-and-execute:using-git-worktrees`. Setup follows `.ed3d/worktree-setup.md`:
`uv sync --all-packages --all-extras`, then one narrow check:
`uv run --frozen --all-packages pytest -q tests/test_supervision_protocol.py`. In the
release 4 worktree the narrow check is
`claude plugin test plugins/denubis-hook-question-zone` instead.

**Loading the worktree's source.** `uv run` in a plugins worktree installs that
worktree's workspace member as editable.
- *Positive control:* `uv run --frozen --all-packages python -c 'import denubis_supervision; print(denubis_supervision.__file__)'`
  prints a path under the worktree.
- *Failure signal:* a path under the main checkout's own `plugins/` folder.

**PostgreSQL and live runs** need the `daemon` extra:
`DENUBIS_LIVE_TESTS=1 uv run --frozen --all-packages --all-extras pytest -rs ...`.
- *Positive control:* `uv run --frozen --all-packages --all-extras python -c 'import psycopg'`
  exits 0.
- *Failure signals:* any skip line naming PostgreSQL. In addition,
  `tests/test_supervision_schema.py:484` fails outright when `psycopg` or PostgreSQL is
  unreachable.

**The daemon executable for the live matrix.** `tests/test_supervision_live_matrix.py`
requires `permission-queue-supervision-daemon` on `PATH`, and `which -a` does not find it
there today.
- Live runs prepend `/home/brian/people/Brian/permission-queue/.venv/bin` to `PATH` for
  that command only.
- The matrix sets `PYTHONPATH` to the worktree's `plugins/denubis-external-agents/src`.
  A probe with that venv's Python placed a `PYTHONPATH` entry ahead of the editable
  `.pth` entries, so the matrix's daemon runs the worktree package under permission-queue
  main's wrapper.
- No outcome changes a permission-queue module the wrapper executes at run time.
- The live matrix runs its own tmux server, socket and throwaway schema. It never touches
  the live daemon.

**Running permission-queue's unmodified suite against a plugins worktree.** Outcomes 1
and 4 need this, and must not change permission-queue.

Run it from the permission-queue main checkout:

`cd /home/brian/people/Brian/permission-queue && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<plugins worktree>/plugins/denubis-external-agents/src uv run --frozen pytest -q -p no:cacheprovider`

The two settings stop the run writing bytecode or a cache into that checkout. The
`PYTHONPATH` ordering is the one verified above.

- *Positive control:* the same environment with
  `uv run --frozen python -c 'import denubis_supervision; print(denubis_supervision.__file__)'`
  prints the worktree path.
- *Failure signal:* any failure, or a path outside the worktree.
- *Afterwards:* `git -C /home/brian/people/Brian/permission-queue status --short` prints
  nothing.

**Running permission-queue in its worktree.**
permission-queue's `pyproject.toml` loads the package from
`plugins/denubis-external-agents` in a folder named `brian-ed3d-plugins` beside the
checkout. For the `supervision-lifecycle-repair` worktree, that is a `brian-ed3d-plugins`
folder among permission-queue's worktrees. Both `uv run --frozen pytest -q` and
permission-queue's pre-commit pytest hook use that path.

*Planned mechanism.* The coordinating session creates an untracked symbolic link named
`brian-ed3d-plugins` beside that worktree, pointing at the plugins release 1 worktree.
Release 1's permission-queue suite and commit hook then run against the plugins task
branch.

*Unverified assumption.* `uv run --frozen` accepts the linked path. To check, in the
permission-queue worktree:
`uv run --frozen python -c 'import denubis_supervision, permission_queue; print(denubis_supervision.__file__, permission_queue.__file__)'`.
- *Positive signal:* the two paths are under the plugins release 1 worktree and the
  permission-queue worktree respectively.
- *Failure signal:* a uv resolution error, or a path in either main checkout.

On failure the coordinating session stops and asks Brian where the permission-queue
worktree may live. It does not commit with hooks bypassed.

**Lint per file.** `scripts/lint.sh [FILE...]` in the plugins repository runs ruff check,
ruff format, ty, complexipy and vulture over the whole tree. It prints one summary line
per tool and exits 1 only on findings in the named files.
- It writes the full report to `lint-report.txt` in the checkout's Git directory, as
  `git rev-parse --path-format=absolute --git-path lint-report.txt` names it
  (`scripts/lint_report.py:178-181`). In a linked worktree that is
  `.git/worktrees/<name>/lint-report.txt` under the main checkout, not `.git/lint-report.txt`.
- Every lint check in this plan reads its result with the signals under "Join order and
  combined checks".

permission-queue's `scripts/lint.sh` is whole-tree and warn-only, so outcomes 2 and 3 run
that repository's tools on their touched files directly:
`uv run --frozen ruff check <files>`, `uv run --frozen ruff format --check <files>`,
`uv run --frozen ty check <files>` and `uv run --frozen complexipy --failed --plain <files>`.

## Boundary changes

| Boundary | Change | Producer owner | Consumer owner |
|---|---|---|---|
| Hooks and `codexw` → daemon registration | Registration is sent only when tmux has been observed. A session outside tmux or with tmux unreachable makes no call, exits zero and prints its harness's output. | Outcome 2 (hooks, `codexw`) | Outcome 2 (service registration path) |
| Daemon → tmux | The service observes identity through one injectable observer. It refuses to create or refresh a presence it cannot observe, and checks liveness at start and on use. | Outcome 2 | Outcomes 2 and 3 (`doctor`) |
| Daemon and `codexw` → child process groups | Every long-lived child leads its own group and has an owner record holding the group id and, where the platform gives one, the leader's start time. Stop signals the group and confirms it is empty. Start sweeps surviving records under outcome 2's signalling rule. | Outcome 2 | Outcome 3 (`doctor --repair`) |
| Migration command → `agent_record` | Migration 2, applied as `agent_record_owner` from inside tmux, ends unconfirmed and duplicate active rows and adds the partial unique index. | Outcome 2 | The daemon's PostgreSQL store |
| Migration command → `agent_record` | One creation script builds an empty record. The daemon refuses a database built by the earlier migrations and names the rebuild steps. | Outcome 10 | The daemon's PostgreSQL store |
| Operator and sessions → `doctor` | A new RPC verb, CLI verb and MCP tool. Read-only, except under `--repair`. | Outcome 3 | Outcome 6 (skill's daemon-down path) |
| Install command → systemd user unit | It renders, installs and enables the one unit, and `--check` reports drift. | Outcome 3 (permission-queue) | systemd; Brian |
| Review request → staged tree → reviewer → stored result | Request: target, one-line focus, method text, include paths and their confirmation. Staging: binary filter, manifest and dry run. Reviewer: default model and effort, Codex isolation flags. Result: harness, model and effort stored, findings with claims, unverified findings excluded and counted, the full text durable. | Outcome 5 | Outcome 6 (skill); `paper-review` |
| Skill → transport | `external-peer-review` replaces `codex-peer-review.sh`. | Outcome 6 | — |
| Host surfaces → question-zone plugin → session | The plugin reads `$.session.surfaces()` and `session.attach`. With a `mobile` surface attached, it appends one note through `session.append` naming the first waiting question, once per question, and wakes an idle session with its existing prompt. When that question leaves the queue and another becomes first while a phone is attached, that one is noted in its turn. The note asks the session to state that question in chat once. With no `mobile` surface, nothing new crosses. | Outcome 7 | Outcome 7 (the standing rule's exception); the model; Brian on his phone |

## Human judgment (UAT)

These checks happen on the tree that will be handed over for merge, after that release's
combined checks pass (release sequence, step 6). They cover only what automation cannot
settle.

- **Release 1 — does `doctor` answer what Brian would otherwise ask a session to dig
  for?** Brian runs the worktree's client,
  `uv run --frozen --all-packages supervision-ctl --socket <private socket> doctor`,
  against the worktree daemon on that private socket. That daemon reads the migration
  rehearsal's throwaway schema, a copy of the live rows (outcome 2), and observes the
  live tmux server, so the live rows stay untouched. The `supervision-ctl` on `PATH` has
  no `doctor` verb until release 1's deployment.
  - *Falsifier:* a question about supervision health that he would still need a session to
    answer after reading the output.
- **Release 3 — does a review from the new skill read as a separate voice he can
  weigh?** Brian invokes the skill on a target he chooses and reads the presented review.
  He judges whether he can tell the reviewer's statements from the calling session's own
  judgment. The tags, quote verification and excluded count are not part of this
  judgment: AC-11, AC-12 and AC-14's automated and live evidence owns them.
  - *Falsifier:* he cannot tell which statements are the reviewer's and which are the
    calling session's.
- **Release 4 — is a question arriving on the phone timely and not intrusive?** Brian
  makes this judgment in the same sitting as the phone check, once that check has passed,
  away from the terminal with his phone attached through Remote Control.
  - *Falsifier:* the statement came too late to be useful, or it intruded on what he was
    doing on the phone.

## Git lifecycle

Approving this plan and instructing its execution authorises, without further prompts,
what the planning skill's lifecycle (ruled 2026-11-15) sets out:
- local private checkpoint commits on the task branches named above;
- the commits and squashes on each task branch that keep it to a few coherent commits
  following its outcomes, before its combined checks;
- removing the worktrees and safely deleting (`git branch -d`) the branches named under
  Cleanup, after their merge, as Brian names at that merge.

**Merges.**
- No merge into `main` in either repository happens without Brian.
- For the plugins repository he runs `/denubis-plan-and-execute:merge-to-main` when the
  coordinator hands it over. If he instead types a delivery request such as `ship`, that
  orders the whole delivery, merge included.
- For permission-queue he authorises the merge explicitly in the same sitting.
- Plan approval authorises no push (the plugins repository has the remote `origin`;
  permission-queue has none), publication, deployment, installed-plugin update,
  rewriting of `main` or of any inherited or published history, machine-global change, or
  change to the live schema or its rows.

**Fix rounds.**
- Fix rounds and superseded checkpoints fold into their owning outcome's commits on the
  task branch as they land, including any fix round after Brian's judgment. Each rewrite
  preserves the exact tree it starts from, and is followed by the relevant diff audit and
  verification before the merge hand-over.
- After three consecutive failed fixes for one condition, the implementer stops, restores
  the last verified state, records the evidence and asks.
