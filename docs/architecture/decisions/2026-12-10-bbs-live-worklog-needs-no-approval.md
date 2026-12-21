# ADR 2026-12-10-bbs-live-worklog-needs-no-approval — A session may create and update its active task list and worklog continuously during work without asking first

**Status:** Accepted (2026-12-10). Records a human ruling widening
[2026-11-10-bbs-pre-compaction-worklog-needs-no-approval](2026-11-10-bbs-pre-compaction-worklog-needs-no-approval.md).

## Authority evidence

Antigravity CLI session `8023cb16-92c8-4b6e-8fe9-8c584ffa3a21`, raw transcript
`/home/brian/.gemini/antigravity-cli/brain/8023cb16-92c8-4b6e-8fe9-8c584ffa3a21/.system_generated/logs/transcript.jsonl`.
Timestamps in the JSONL are UTC on 2026-12-09, which was the morning of 2026-12-10 in
Sydney (`+11:00`).

- Line 737 (`step_index: 736`, `2026-12-09T23:27:02Z`) holds the policy question put to
  Brian, and lines 738–739 (`step_index: 737` and `738`, `2026-12-09T23:29:44Z` and
  `23:29:52Z`, `source: "USER_EXPLICIT"`) hold Brian's verbatim reply:

  > Are you happy to widen ADR 2026-11-10 so a session may create and update its active task `todo` and `worklog` in `.notes/` (as well as updating an already-designated project `todo`/`worklog` for the active task) continuously during work without asking first, while keeping durable project notes, ADRs, and deliverables behind their existing approval gates?
  >
  > Brian, verbatim: "yep, it can absolutely maintain its own todo and worklog" / "yeah, these seem reasonable."

Exact raw resolver:

```sh
sed -n '737,739p' /home/brian/.gemini/antigravity-cli/brain/8023cb16-92c8-4b6e-8fe9-8c584ffa3a21/.system_generated/logs/transcript.jsonl
```

## Context

Under [2026-11-10-bbs-pre-compaction-worklog-needs-no-approval](2026-11-10-bbs-pre-compaction-worklog-needs-no-approval.md),
the approval exception for writing a session's own worklog in the main repository's
notes directory applied only right before compaction (triggered at 40% context use in
Claude Code by `denubis-hook-compact-nag`). Codex and Antigravity CLI have no
`compact-nag` hook, and during ordinary multi-step conversations across all three
harnesses, requiring a formal maintenance proposal before touching a task list or
worklog in the notes directory caused sessions to rely on ephemeral in-session UI
checklists and volatile chat recency instead of keeping an on-disk working ledger and
tangent stack.

## Decision

Throughout multi-step or multi-turn work, a session may create and update its active
task-list and worklog files in the main repository's notes directory, as well as update
an already-designated project task-list or worklog file for the active task, without
first presenting a note-maintenance proposal or asking for approval.

## Consequences

- Global instructions (`instructions/shared-core.md`), `denubis-project-notes`
  (`scanning-project-notes` and `recording-project-notes`), and
  `denubis-plan-and-execute` (`using-plan-and-execute`) treat the active on-disk task
  list and worklog as live working state bound at multi-step task entry and updated
  whenever tangents open or sub-goals finish.
- Ephemeral harness checklist tools do not substitute for the on-disk task list and
  worklog.
- Semantic project notes (`feedback_*`, `project_*`, `user_*`, `reference_*` other than
  the open-questions queue and task-scoped working ledgers), architectural decision
  records (other than recording verbatim rulings the human has already made), and
  project deliverables retain their existing approval and pre-mutation gates.
- The notes directory remains uncited situational memory under
  [0043](0043-notes-hold-nothing-durable-that-other-machines-rely-on-durable-content-lives-in-docs.md):
  durable facts and human rulings that other sessions or machines must cite belong in
  tracked `docs/`.
