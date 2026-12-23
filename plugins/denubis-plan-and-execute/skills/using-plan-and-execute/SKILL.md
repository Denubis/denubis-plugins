---
name: using-plan-and-execute
description: Use when beginning non-trivial design, implementation, debugging, review, or acceptance work - selects the procedure that owns the next consequential decision
user-invocable: false
---

# Using Plan and Execute

Choose the procedure that owns the work before changing project state. The skill
catalogue is the index; this skill does not repeat each procedure.

## Task entry

1. State the goal and action boundary. Decompose non-trivial work around decisions that
   protect materially different consequences, not around chat turns or a fixed sequence
   of phases.
2. Read project instructions, relevant project-owned memory, accepted decisions, and the
   current implementation at that boundary. Say which findings change the work.
3. Classify the next consequential action as design, implementation planning, execution,
   debugging, review, acceptance, or branch lifecycle work.
4. Invoke the most specific applicable skill and follow its evidence and exit conditions.

If intent, scope, authority, target, or consequences remain materially unclear, stop
before mutation and ask one pointed question. Resolve it before opening another question
or dependent sub-goal.

Open-ended work needs design before implementation when the protected behavior or
trade-off is unsettled. The name of a UI mode or tool is not the gate: apply
`starting-a-design-plan` whether or not the runtime exposes a plan mode.

Routine answers and already-grounded lookups do not need workflow ceremony.

## Working ledger and tangent tracking

Bind an on-disk `todo` and `worklog` at entry whenever work spans multiple steps,
decisions, or turns (whether software, research, manuscript revision, or session
planning):

1. Reuse the active plan's (`docs/implementation-plans/.../{todo,worklog}.md`) or
   project's designated files when they exist, or create task-scoped `<task>-todo.md`
   and `<task>-worklog.md` in `.notes/` without waiting for a note-maintenance proposal
   ([ADR 2026-12-10-bbs-live-worklog-needs-no-approval](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-10-bbs-live-worklog-needs-no-approval.md)). Ephemeral harness checklist
   widgets (`TodoWrite`, `TaskCreate`, `update_plan`, `update_steps`) never substitute
   for the on-disk files.
2. Before switching to any tangent or side-question, record it in the active `todo`
   alongside the paused parent step (or park it there if staying on the current step).
3. When a sub-goal or tangent finishes, log verified outcomes and evidence in `worklog`
   (and record verbatim human rulings in `docs/decisions/` when durable), update `todo`,
   and re-read `todo` to state and resume the paused parent goal rather than following
   chat recency. Track outcomes, decisions, tangents, and blockers, not narration.

## Evidence boundary

A skill supplies a procedure. Repository state, test output, tool results, and focused
human acceptance establish whether the procedure succeeded. A skill announcement,
progress marker, commit, or model verdict does not.
