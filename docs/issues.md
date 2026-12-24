# Issues

Open work for `brian-ed3d-plugins`, used in preference to GitHub issues. An issue may say
that it needs a decision and set out the options; the question itself is asked in the
open-questions file ([ADR 0005](architecture/decisions/0005-questions-are-durable-tickets-in-notes.md)).

## Format

Each issue is an `### ISSUE-NN: Title` section with:

- **Status:** open | in-progress | deferred | closed
- **Opened:** YYYY-MM-DD
- **Origin:** where this came from (plan name, session, observation)
- **Description:** what the issue is, in enough detail for a fresh session to pick up.
- **Proposed approach:** how to address it (may say "needs design plan").
- **Related:** files, plans, PRs, prior reviews.

Issues are numbered sequentially. Add new ones at the bottom of the Open section; move to Closed when resolved with a one-line outcome note.

---

## Open

### ISSUE-03: Parts 2–4 of the upstream sync programme — design sessions not yet started

- **Status:** open (Part 1 has landed; see ISSUE-06)
- **Opened:** 2026-04-19 (thread origin: 2026-04-17 design plan scope exclusions)
- **Origin:** `docs/design-plans/2026-04-17-skill-skills-upstream-sync.md` DoD section ("Explicitly out of scope for Part 1") + Handoff section.

**Description:**

The skill-skills upstream sync is Part 1 of a planned multi-part upstream alignment programme. The three follow-on parts are named but undefined:

- **Part 2 — Other upstream innovations beyond skill-skills.** Includes the four skill-skills deferred from Part 1 (`writing-claude-md-files`, `maintaining-project-context`, `creating-a-plugin`, `creating-an-agent`) plus any other innovations obra has produced. Part 2's design also owns the "obra upstream drift" question (one-time sync vs ongoing automation).
- **Part 3 — Critique skills / agents.** Named but undefined.
- **Part 4 — PromptGrimoireTool / MELICA tuning.** Named but undefined. Both are other projects of Brian's ([ADR 0008](architecture/decisions/0008-open-questions-hold-open-questions-only.md) cites a MELICA session); what to tune for them is not recorded.

Part 1 left these open:

- **Two decision records.** The plan lists them as unwritten, calls them M2 and M6, and does not
  say what they were to record.
- **An audit of Brian's frustration messages.** It was never written, and the plan wants it done
  with Brian.
- **Five Codex reviews of 8 July**, which the plan left unread. Three judge skills that have since
  been rewritten: `writing-skills`, `testing-skills-with-subagents` and `impl-plan-write`. The other
  two, `writing-claude-directives` and `epistemic-humility`, were only edited, so their reviews may
  still apply. The one high-severity finding on `epistemic-humility` was fixed the same day
  (`cdedacdb`).
- **Helper agents that do not use a skill unless told to.** The plan found that rewording a
  skill's description no longer helped, and called this a separate design task.
- **Matching the form of advice to the way it fails.** The
  [probe of 5 July](audits/2026-07-05-form-taxonomy-probe.md) tested our skills against that idea
  from `obra/superpowers`. Importing it was approved the same day and has not been done.

The four findings it left on `testing-skills-with-subagents` no longer apply: the text they judge
is gone.

**Proposed approach:**

Read the two Codex reviews that may still apply, then design Part 2 via `/starting-a-design-plan`.
Parts 3 and 4 wait until Brian defines them.

**Related:**

- `docs/design-plans/2026-04-17-skill-skills-upstream-sync.md`
- `docs/implementation-plans/2026-04-17-skill-skills-upstream-sync/phase_05_remaining_work.md`
- `docs/implementation-plans/2026-04-17-skill-skills-upstream-sync/codex-reviews/`
- ISSUE-06 (Part 1)

---

### ISSUE-04: "Eyeball N%" → stratified-sampling skill

- **Status:** open
- **Opened:** 2026-04-19 (thread origin: 2026-04-17 parallel-session audit during impl-plan-write brainstorming)
- **Origin:** `docs/design-plans/2026-04-17-skill-skills-upstream-sync.md` Additional Considerations, "Eyeball N%" paragraph.

**Description:**

During a 2026-04-17 parallel-session audit, a validator subagent proposed "eyeball 10%" as sample size for a 7,200-item dataset — 720 items, infeasible. A researcher subagent countered with failure-rate-driven stratified sampling (140 items at ~2%) as the defensible alternative. The design plan flagged this as a follow-up skill:

> A future small skill should (a) name the "eyeball N%" cognitive pattern when a validator proposes a percentage, (b) convert to a failure-rate-driven stratified sample size... Out of scope for this implementation plan — flagged here so the finding survives into a follow-up design session.

The pattern is well-defined; the solution is demonstrated. The main design question is which plugin (`denubis-research-agents` vs `denubis-plan-and-execute`) and which skill shape (technique-type vs reference-type per obra taxonomy).

**Proposed approach:**

Could skip a full design plan — the `design-clarify` skill + `/writing-skills` may suffice. Alternative: fold into ISSUE-03's Part 2 scope if the Part 2 design session wants to bundle small deferred skills.

**Related:**

- `docs/design-plans/2026-04-17-skill-skills-upstream-sync.md` Additional Considerations

---

### ISSUE-07: `/maintaining-project-context` never invoked after any completed plan

- **Status:** open (systemic gap)
- **Opened:** 2026-04-19 (thread origin: negative-results observation from 2026-04-19 thread audit)
- **Origin:** Absence evidence: no session in the project's chat history shows the skill being invoked after any of the shipped plans (`proleptic-reasoning-uat-gates`, `shortcut-detection-hook`, `maintain-arch-docs`, `adr-enrichment`).

**Description:**

The `/maintaining-project-context` skill (in `denubis-extending-agents`) exists to run after completed development work and keep `CLAUDE.md` / `AGENTS.md` files current. It is never invoked, so the repository's one instruction file, `AGENTS.md`, can fall behind shipped plans.

Two sub-concerns:

1. **Workflow gap:** no skill or command explicitly calls `/maintaining-project-context` at plan close (checked again 2026-12-24: no other plugin names it). The plugin's own `project-claude-librarian` agent uses the skill, but nothing dispatches that agent either. The skill relies on the user (or an orchestrator) remembering to run it.
2. **Retroactive drift:** even if the workflow is fixed, the four shipped plans' contexts may not be reflected in `AGENTS.md`.

**Proposed approach:**

Discussion before retroactive work. The pointed question: is this a discovery problem (the skill's auto-trigger description isn't matching plan-close contexts), an orchestration problem (no skill explicitly calls it), or a user-habit problem (never remembered)? The fix depends on the answer. Retroactive catch-up (one invocation per shipped plan) should only happen once the trigger problem is resolved — otherwise the gap will reproduce.

**Related:**

- `plugins/denubis-extending-agents/skills/maintaining-project-context/SKILL.md`
- `plugins/denubis-extending-agents/agents/project-claude-librarian.md`
- The four shipped plans in `docs/implementation-plans/` (potential retroactive audit scope)

---

### ISSUE-08: "Fast test" sideline for `/commit` skill

- **Status:** open (needs a decision from Brian)
- **Opened:** 2026-04-19 (thread origin: 2026-03-13)
- **Origin:** Brian, 2026-03-13: *"yes, commit should also discover and run, but only unit tests. We should have a "fast test" sideline"*
  (`ccchat:v1:claude:25858764-8843-4740-b9c4-c50dd01ebff6:uuid:90991463-023f-4f7d-8942-16bc28948155`).

**Description:**

The commit skill now says to "run the smallest fresh gates needed for the changed
boundary", using the project's own configured tests and hooks. That covers running tests
before a commit. It does not discover unit tests separately from slow ones, and nothing
defines a "fast test" marker.

**Proposed approach:**

Decide whether the present rule meets the request. If it does not, settle the marker
convention, the time limit, and what happens in a repository that is not Python, then edit
the commit skill.

**Related:**

- `plugins/denubis-git-commit/skills/commit/SKILL.md`

---

### ISSUE-09: Resume-aware transcript archiving TODO (transcript-archive plugin, out-of-repo)

- **Status:** open (external plugin)
- **Opened:** 2026-04-19 (thread origin: 2026-04-08, session 59aaea81)
- **Origin:** Chat session 59aaea81, 2026-04-08, assistant message: *"Want me to handle the simple case first (fresh interactive only) and leave resume-aware archiving as a TODO?"*

**Description:**

The `transcript-archive:transcript` skill (lives in a plugin outside this repo) was designed with a scope carve-out: resume-aware archiving — handling sessions that resume from a prior session ID rather than starting fresh — was explicitly deferred as a TODO while the simple fresh-interactive case was built. A search of the installed plugin's skills, commands and source (version 1.0.4, 2026-12-24) found no mention of resuming, so the TODO still appears to stand.

**Proposed approach:**

Fix it in the plugin source, which is outside this repository.

Tracking here because the user's workflow concern crosses repo boundaries — issues tracker catches it even though the fix lands elsewhere.

**Related:**

- Chat session 59aaea81 (2026-04-08)
- `transcript-archive:transcript` skill (external source)

---

### ISSUE-11: Reflective session-history pass as part of finalisation

- **Status:** open
- **Opened:** 2026-04-22
- **Origin:** Migrated from GitHub issue #1 (opened 2026-02-08). Inspired by Martin Alderson's "Self-Improving CLAUDE.md Files".

**Description:**

The auto-memory system already captures per-session feedback, user, and project patterns. The remaining gap is **cross-session recurrence detection** — patterns that only become visible when you search multiple sessions for the same kind of friction (repeated corrections, recurring setup instructions, consistent user overrides of defaults, frustration signals). Currently this signal is latent in chat history and is never surfaced.

The natural home is a *reflective pass* invoked as part of finalisation — at phase boundaries or when finishing a development branch — that reviews the relevant session range for cross-session patterns and proposes CLAUDE.md or memory additions for user approval.

**Proposed approach:**

New user-invocable skill (tentatively `review-session-patterns`) in `denubis-extending-agents`:

- Uses `cc-search-chats` as a soft dependency (detect at runtime; instruct user to install if missing, do not crash).
- Two-pass: signal-search (pattern queries across N most recent sessions) → context-extraction on hits.
- Recurrence threshold: only surface patterns appearing in 2+ separate sessions. One-off corrections are noise.
- Groups findings by category (conventions, commands, gotchas, frustration markers).
- Presents proposals for user approval; never auto-writes.
- Optional invocation hook from `finishing-a-development-branch` and/or `maintaining-project-context` (only if `cc-search-chats` is available; fail gracefully otherwise).

Interaction with existing auto-memory: complementary, not redundant. Auto-memory captures signals within a session; this skill detects them across sessions.

**Related:**

- GitHub issue #1 (original, now closed as migrated)
- `cc-search-chats` plugin (out-of-repo; installed)
- `plugins/denubis-extending-agents/skills/writing-claude-md-files/SKILL.md`
- `plugins/denubis-extending-agents/skills/maintaining-project-context/SKILL.md`
- `plugins/denubis-plan-and-execute/skills/finishing-a-development-branch/SKILL.md`

---

### ISSUE-12: Add a "can it do it by default?" pre-check to skill-authoring guidance

- **Status:** open
- **Opened:** 2026-07-05 (idea captured 2026-06-21 in `note20260621`)
- **Origin:** Operator note `note20260621`, prompted by the Microsoft devblog "Stop overloading your skills" (https://devblogs.microsoft.com/blog/stop-overloading-your-skills). Given a home during the 2026-07-05 skill-skills-upstream-sync resume session.

**Description:**

Before authoring a skill, check whether the base model can already do the task by default. Skills that re-encode default capability are overload — they spend context and discovery budget for no behavioural gain. The captured heuristic is **"can it do it by default?"**: if yes, don't write the skill, or write only the thin part the default misses. The MS post is cited as the source of the framing but has not been read or verified in-session; confirm its actual argument before leaning on it.

Checked 2026-12-24: `writing-skills` sends a proposed skill to the `epistemic-humility` rubric, which screens its scope, and neither asks what the model does without the skill. The vendored `anthropic-best-practices.md` does, under "Identify gaps".

This is a candidate pre-flight gate for the skill-authoring skills (`writing-skills`, `writing-claude-directives`), sitting alongside the existing obra form-taxonomy guidance.

**Proposed approach:**

Small. Likely a short addition to `writing-skills` (cross-referenced from `writing-claude-directives`) framing the default-capability check as a pre-authoring question. Could fold into the Phase-4-queued obra form-guidance import — both edit the same skill-authoring surface — rather than land standalone. Read the MS post and evidence-grade its heuristics before importing any specific wording.

**Related:**

- `plugins/denubis-extending-agents/skills/writing-skills/SKILL.md`
- `plugins/denubis-extending-agents/skills/writing-claude-directives/SKILL.md`
- Phase-4-queued import work item in `docs/implementation-plans/2026-04-17-skill-skills-upstream-sync/phase_04_true_up_sweep.md` (2026-07-05 dated append) — possible fold target
- https://devblogs.microsoft.com/blog/stop-overloading-your-skills

---

### ISSUE-14: Codex supervisor suppresses or invents actionable pane states

- **Status:** open
- **Opened:** 2026-08-12
- **Origin:** Current-source reproduction during the instruction-control note-integrity
  audit. Report leads resolve with
  `ccchat:v1:claude:d05f24f2-df10-4427-b9ba-7ec887b49868:uuid:d2930fa5-b92a-43a6-8ba3-cc55f3448897`,
  `ccchat:v1:claude:0bf9a15c-983b-4329-9d48-d63676bb5aea:uuid:a1573684-64ee-4ce5-8099-372e37bfcb94`, and
  `ccchat:v1:claude:0bf9a15c-983b-4329-9d48-d63676bb5aea:uuid:819d74c4-0fa8-41b6-84a4-3d33e6032d25`.

**Description:**

Rerun on 2026-12-24 against
`plugins/denubis-external-agents/scripts/codex_supervisor.py`:

1. **Still fails.** A fresh splash screen with the title "Ready" and no assistant turn
   classifies as `done`, so the caller cannot tell "no assistant turn" from a completed
   one.
2. **Still silent.** After one approval has been announced, an identical approval that
   follows a `Working` frame returns no action. The code keeps the key on purpose, so that
   a spinner frame does not announce the same request twice, but a repeated command in a
   red-green loop can then block without a notice.
3. **Changed.** `weekly_quota()` still returns no reading when the pane lacks the
   `/status` echo. The supervisor now says that no panel was found.

This script is the older Codex-only supervisor, and new supervision work goes through
`denubis_supervision`. It still has two users in the plugin: `codex-peer-review.sh` takes its
default model from it, and `install-codex-hooks.py` registers it as a hook. Neither shows that
anyone still runs its watch loop, where the first two faults are, or `--quota`, where the third is.

**Proposed approach:**

Fix each behaviour independently with a failing test from the current rendered pane shape.
Do not preserve the old screen assumptions as wording locks: parse assistant-turn identity,
approval occurrence identity, and panel freshness as separate observable structures.

**Related:**

- `tests/test_codex_supervisor.py`
- `tests/test_codex_supervisor_classify.py`
- `tests/test_codex_supervisor_slash.py`
- `plugins/denubis-external-agents/skills/supervising-codex/SKILL.md`

---

### ISSUE-15: Show the Fable quota in the status line

- **Status:** open (designed, not started)
- **Opened:** 2026-12-22 (thread origin: 2026-10-09)
- **Origin:** a design handover written 2026-10-09, `git show 37bc034c:docs/handover-statusline-mod.md`.
- **Ruling:** Brian, 2026-10-09: *"I don't need that query to be agressive, once every 5 minutes is fine."*
  (`ccchat:v1:claude:bbd67422-3e74-45cf-a338-4b2e6b03c4d9:uuid:7aafbdf8-062d-41f4-99f6-6edc63979076`).
  Poll the usage endpoint at most every five minutes.

**Description:**

The status line gets only the overall weekly quota. The handover found the Fable quota in
the usage endpoint that `/usage` reads, and designed a Claude Code mod to collect it. The
mod's details describe Claude Code 2.1.295 and need checking against the current version.

**Proposed approach:**

Check first whether the status-line JSON now carries the Fable quota. If not, build the
mod from the handover.

**Related:**

- `plugins/denubis-plan-and-execute/scripts/workflow_statusline/README.md`
- ISSUE-16, which needs the readings this would collect

---

### ISSUE-16: Forecast when the weekly quota will run out

- **Status:** open (first measurements built; the model is not)
- **Opened:** 2026-12-22 (thread origin: 2026-10-09)
- **Origin:** a proposal written 2026-10-09, `git show 37bc034c:docs/handover-usage-forecast-model.md`.
- **Rulings:** Brian, 2026-10-09:
  - *"but it's not linear? There are trends by time of day, number of sessions running, etc. This feels like you're not shaping the right independent variables to the right kind of curve?"*
    (`ccchat:v1:claude:bbd67422-3e74-45cf-a338-4b2e6b03c4d9:uuid:c6da0f0c-837a-405e-b828-01799eba5b1c`)
  - *"again, this needs to be something that is able to manage all these covariates and generally look at trends over the last whole-number-of-windows, because there are many things that impact these trends."*
    (raw record `/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/bbd67422-3e74-45cf-a338-4b2e6b03c4d9.jsonl:507`)

**Description:**

`scripts/usage_profile.py` extracts past usage, builds a weekday-and-hour profile, and
tests it against past windows. Nothing yet fits the other covariates, gives a range
instead of a single figure, or converts tokens to a percentage of the quota.

**Proposed approach:**

Build the model in section 4 of the proposal, and keep it only if it beats the profile at
every horizon. Converting to percentages needs readings from ISSUE-15.

**Related:**

- `scripts/usage_profile.py`

---

### ISSUE-17: The status line and the naming skill both name the tmux window

- **Status:** open (needs a decision from Brian)
- **Opened:** 2026-12-22 (thread origin: 2026-10-09)
- **Origin:** `git show 37bc034c:docs/handover-statusline-mod.md`, section 5.

**Description:**

`exec-session-naming` names the window after the task. The status line renames it to
`Cl:<location>` when the location changes, or when its last rename is more than 24 hours
old, unless a lock file exists. Nothing writes that lock file: the skill says "Do not create
a cache". It also stands aside when `TMUX_AGENT_ATTENTION_OWNS_WINDOW_TITLE` is `1` and
`TMUX_AGENT_ATTENTION_RUN_ID` is set.

**Proposed approach:**

Choose one owner, then update
`plugins/denubis-plan-and-execute/docs/workflow-status-line.md`, which describes both:

- the status line owns the name, and the skill writes the lock file first;
- the skill owns the name, and the status line stops renaming; or
- a Claude Code mod names the window when a session starts or changes directory, and the
  skill may rename it after that.

**Related:**

- `plugins/denubis-plan-and-execute/skills/exec-session-naming/SKILL.md`
- `plugins/denubis-plan-and-execute/scripts/workflow_statusline/src/workflow_statusline/tmux.py`

---

### ISSUE-18: See which session is waiting for Brian

- **Status:** open (the screen exists; the gaps below are left)
- **Opened:** 2026-12-22 (thread origin: 2026-05-18)
- **Origin:** Brian, 2026-05-18: *"Right now, I've got a bunch of sessions via tmux of claude, and there's no useful way to see when they're waiting for my feedback. We must continue to run via ssh/byobu."*
  (`ccchat:v1:claude:1db0be1f-f2bb-49aa-83fa-919e30a0c872:uuid:9743687c-9aff-4af1-b081-5b0931c87ea8`).
  Section 2 of `git show 37bc034c:docs/handover-codex-watch-mod.md` gives later statements of
  the same need, with their sources.

**Description:**

The `permission-queue` command, in its own private repository
([ADR 0034](architecture/decisions/0034-permission-queue-leaves-the-plugins-repository-for-its-own-private-repository.md)), is the
screen for this. Read from its source on 2026-12-24 (commit `ba7b560`):

- **It shows** one row for each pane, in every window and session of the tmux server, where it
  recognises Claude Code, Codex or Antigravity. Rows run blocked, idle, running, then state
  unknown, each with its age. Claude Code counts as blocked for a permission prompt, an open
  dialog or a request for input. Where the screen has a direct connection to a Codex or
  Antigravity request it offers an answer; otherwise keys typed there go to the selected pane.
- **Supervised workers** are hidden while they run or sit idle, in whichever window they are.
  One appears, marked `[subpane]`, only when it is blocked or paused.

It does not show:

1. **A question waiting in the question zone.** The screen reads each session's own state and
   nothing from `denubis-hook-question-zone`, so a session with a question queued looks like any
   other idle one.
2. **Background helper agents.** An agent without its own pane has no row, and Codex helper
   threads are left out.
3. **Whether an idle session needs anything.** One that has finished and one that has stopped
   to ask in chat both read `idle`.
4. **Whether Antigravity is idle.** It reads `running` unless an approval dialog is open.

**Proposed approach:**

Build the first gap: the question zone tells the screen how many questions a session has
waiting, and the row says so. The other three wait until Brian, using the screen, misses one.
The work is in `permission-queue`, apart from whatever the question zone has to publish.

The voice bridge plan's box for an approvals queue
([todo](implementation-plans/2026-12-18-park-voice-bridge-mvp/todo.md)) belongs with this issue.

**Related:**

- [ADR 0012](architecture/decisions/0012-approvals-answerable-from-the-surface-and-the-pane.md),
  which says an approval may be answered from the screen or the pane
- `plugins/denubis-hook-question-zone/README.md`

---

### ISSUE-19: Guidance for writing that is not academic prose

- **Status:** open
- **Opened:** 2026-12-24 (thread origin: 2026-06-10)
- **Origin:** `docs/audits/2026-06-10-skill-audit-campaign.md`, "Project: writing-prose skill",
  which records Brian's approval on 2026-06-10.

**Description:**

The campaign planned one home for Brian's writing style, in place of copies scattered over
several projects. `academic-writing`, in `denubis-academic`, covers academic prose in a project's
own register. No skill here covers the other kinds the campaign named, slide bullets and technical
documents (checked 2026-12-24 against the description of every skill).

**Proposed approach:**

Start from the campaign's list of writing samples, which is in order of authority. Its design
points are still to settle: which plugin holds the skill, and whether one skill covers every kind
of writing.

**Related:**

- `plugins/denubis-academic/skills/academic-writing/SKILL.md`

---

### ISSUE-20: Three skills that the July audit found little used or incomplete

- **Status:** open
- **Opened:** 2026-12-24 (thread origin: 2026-07-02)
- **Origin:** `docs/audits/2026-07-02-skill-engagement-audit.md`, which read up to six sessions for
  each skill. The counts below are from July; the skills were read again on 2026-12-24.

**Description:**

1. **`brainstorming`** ends by handing over to `design-write`. The audit saw that handover in none
   of six sessions.
2. **`restate-our-assumptions`** had been used in one session, which skipped its written procedure.
3. **`controlled-dependency-upgrade`** covers Python only. In nearly every session Brian had to ask
   for npm as well, and for a minimum package age. `npm-install-script-policy` sets a minimum of 14
   days for npm, but the upgrade skill does not point to it.

**Proposed approach:**

Fix the third by naming npm and a minimum package age in the upgrade skill. Count the first two
again before changing them.

**Related:**

- `plugins/denubis-plan-and-execute/skills/brainstorming/SKILL.md`
- `plugins/denubis-plan-and-execute/skills/restate-our-assumptions/SKILL.md`
- `plugins/denubis-plan-and-execute/skills/controlled-dependency-upgrade/SKILL.md`
- `plugins/denubis-00-getting-started/skills/npm-install-script-policy/SKILL.md`

---

## Closed

### ISSUE-06: Skill-skills upstream sync plan never executed

- **Status:** closed
- **Closed:** 2026-12-22
- **Outcome:** Part 1 was executed and merged at `58e4dd5` on 2026-07-26. What was left of phase 5 is
  listed in
  `docs/implementation-plans/2026-04-17-skill-skills-upstream-sync/phase_05_remaining_work.md`.

### ISSUE-10: cc-search-chats query fragility — hyphens and apostrophes crashed the CLI

- **Status:** closed
- **Closed:** 2026-12-22
- **Outcome:** fixed upstream. With version 2.5.4, literal searches for `resume-aware`,
  `we don't care about`, and `project` all succeed, and `--project` finds a worktree whose
  path contains hyphens. Searches now need `--literal` or `--semantic`.

### ISSUE-01: Promote `phase_05_cross_ref_audit.py` to common Typer-based tool with architecture coverage

- **Status:** closed, superseded
- **Closed:** 2026-10-27
- **Outcome:** the script was deleted (ADR 0045; Brian's "yesa" at
  `ccchat:v1:claude:f30676a7-e08c-43cb-86f8-9dc704202a5a:uuid:fc905634-890c-4164-8eec-c0a2b73d1cb0`,
  2026-10-27T06:35Z, to "Can I delete it?"). It had not run since 2026-07-08 and failed
  on four renamed target directories. Its `plugin:name` reference check is owned by
  `tests/test_skill_reference_integrity.py`; its path and link resolution by the commit
  skill's `check_durable_records.py` (ADR 0042). Git history keeps the script at
  `fb35c1a8`. The original record, with design notes for a general cross-reference tool,
  is at `37bc034c:docs/issues.md`.
