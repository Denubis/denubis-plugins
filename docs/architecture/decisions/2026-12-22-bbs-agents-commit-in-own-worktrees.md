# ADR 2026-12-22-bbs-agents-commit-in-own-worktrees — An agent with its own worktree may commit locally on its branch outside an approved plan, and that work, like planned work, is cleaned up before it is squashed

**Status:** Accepted (2026-12-22). Records three human rulings. Amends the consequence of
[2026-11-18-bbs-plan-approval-requests-checkpoint-commits](2026-11-18-bbs-plan-approval-requests-checkpoint-commits.md)
that a commit outside an approved plan's execution needs a direct request.

## Authority evidence

Claude Code session `360d1dac-28fc-42b8-9d48-db649f5eaecf`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl`.
Times are UTC on 2026-12-22.

- Line 2070, human, record `b69e9c54-b2d1-422f-a55a-ff8d93f8960a` (00:15:45.001Z), quoting
  the question as put through the question zone. Its context, in full: "Under your current
  rules an agent may commit its work only when you ask for a commit or when an
  implementation plan you approved is being carried out. When a session hands an agent some
  work outside a plan, the agent therefore leaves everything uncommitted, which is how 41
  uncommitted files ended up in a working directory of your character-sheet project today.
  The proposed change covers only agents that have been given their own separate working
  directory on their own branch. A yes means such an agent may make local commits on that
  branch, never pushed and never merged without you, so finished work is recorded and
  easier to review; the cost is small working commits that get folded together later. A no
  means work outside a plan stays uncommitted until you ask for a commit." Its question:
  "Outside an approved plan, may an agent make local, unpushed commits on the branch of its
  own separate working directory?"
- The same line, Brian, verbatim: "yes so long as they tidy up *and* improve code quality
  and documentation before merging in, and they have to run the refactor skill properly on
  their worktree before documenting and squashing."
- Line 3628, human, record `ff4d9ddf-a626-491f-8462-2484d202e076` (00:51:23.879Z), quoting
  the question as put to him. Its context, in full: "Today you ruled that agents may commit
  in their own worktree outside a plan, as long as they run the refactoring skill on their
  work, then update the documentation, then squash, before anything is merged. Work done
  under an approved implementation plan follows a separate procedure: it is built, reviewed,
  accepted by you, then squashed. I checked the text of the three plan skills, and none of
  them has a refactoring step before that squash, so larger planned work currently gets less
  clean-up than small unplanned work. A yes means I add the same refactoring step to the plan
  procedure, placed before your acceptance check so that you test the code that will actually
  be merged. It costs some extra time and tokens on every plan. A no means planned work stays
  as it is, and I record that the refactoring rule covers unplanned work only." Its question:
  "Should work done under an approved plan also go through the refactoring skill before it is
  squashed?" Brian, verbatim: "yes"
- Line 3728, human (a `queued_command` attachment), record
  `1442db49-1598-44f3-ad6b-271227d6ad32` (00:52:13.000Z), verbatim: "especially under an
  approved plan. Code quality and documentation quality is important, it is important we
  remove redundant code, and improve stale documentation, and run the language equivalent of
  ruff, ty, pytest, complexipy, and vulture -- which are necessary but not sufficient."

Exact raw resolver:

```sh
sed -n '2070p;3628p;3728p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl
```

## Decision

1. An agent that has been given its own worktree and branch may make local, unpushed commits
   on that branch without a commit request or an approved plan. An agent that shares a
   checkout leaves its changes uncommitted unless the human's request or an approved plan
   covers them.
   Pushing, merging and deleting branches still need the human's say-so.
2. That work, and work under an approved plan, is cleaned up before it is squashed. The
   clean-up runs the project's own checks for lint and format, types, tests, complexity and
   dead code. It then judges the change, because clean checks are necessary but not
   sufficient, removing redundant code and making the refactors it warrants. Last, it
   corrects the documentation the work made stale.
3. Outside a plan, the agent cleans up its branch, then squashes it, before the branch merges.
4. Under a plan, the assembled change is cleaned up before the final checks, independent
   review and the human's acceptance, so that all three see the code that will merge.

These readings are the assistant's:

- "The refactor skill" is `denubis-plan-and-execute:exec-refactoring-rubric`, the only skill
  in this repository that assesses refactoring. It owns the clean-up steps, because lines
  2070 and 3628 are both about it, and a plan needs the steps before
  `denubis-plan-and-execute:finishing-a-development-branch` runs.
- "Before it is squashed" (line 3628) means the squash after acceptance, which is the one its
  context describes. Agents' branches are still squashed as they join, without a clean-up of
  their own.
- A later fix that changes code materially is cleaned up too, whichever check or person
  prompted it.
- The clean-up covers what the work touched or made stale. Older problems are listed for the
  human.

## Open items

- `merge-to-main` does not check that the clean-up was done. A human who starts it on a
  branch that skipped the clean-up gets no warning.

## Consequences

- `finishing-a-development-branch` puts the clean-up before the squash for work outside a
  plan, and `executing-an-implementation-plan` puts it before verification under one.
- `denubis-git-commit:commit`, `denubis-basic-agents:briefing-a-worker` and
  `instructions/shared-core.md` state the permission to commit. `instructions/shared-core.md`
  also sends both kinds of work to the clean-up.
- The agent files `task-implementor`, `task-bug-fixer`, `general-purpose` and
  `deep-judgment` allow local commits in an agent's own worktree and leave changes in a
  shared checkout uncommitted.
- The live global instruction files take the rule only when
  `instructions/build_instructions.py --install` runs.
