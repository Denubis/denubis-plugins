---
name: finishing-a-development-branch
description: Use when finished branch work must be prepared, integrated, published through the selected route, verified, and cleaned without exposing private checkpoint refs
user-invocable: false
---

# Finish a Development Branch

## Prepare work done outside a plan

An agent that committed in its own worktree outside a plan, as `denubis-git-commit:commit`
allows, does these in order before that branch merges (ruled 2026-12-22):

1. **Clean up** the branch as `denubis-plan-and-execute:exec-refactoring-rubric` sets out.
2. **Squash.** Record the tree, fold the working commits into a few coherent ones, and
   confirm that the tree is unchanged. Leave inherited and published commits as they are.

Then rerun the checks the work needs and report the branch as ready, with the clean-up's
report. The merge waits for the human.

## Establish readiness

Inspect rather than infer:

- current branch, upstream, remote, intended base, and worktree path;
- staged, unstaged, and untracked files, separated from pre-existing work;
- commits and aggregate diff relative to the intended base;
- fresh required test, build, lint, type, and operational evidence;
- the clean-up's report, for work under a plan or in an agent's own worktree;
- explicit human observations for every required finished-work UAT entry;
- the accepted tree identifier before normalization and proof that the normalized private
  series produces that exact tree; and
- any blocker or unresolved design, architecture, or documentation inconsistency.

If the clean-up, UAT, normalization, exact-tree comparison, or affected verification is
missing, return to execution, or to the steps above for work outside a plan. Do not call a
branch complete because a task label, reviewer, commit, or implementation report says so.
If the branch was published, do not rewrite it to satisfy the private-history lifecycle.

## Resolve the delivery request

Resolve project integration policy and the human's latest request. The checkout is state,
not intent; never select a publication target merely because a non-default branch is
current.

- A requested pull request invokes `denubis-plan-and-execute:make-pr` with the exact head
  and base. The branch remains until the PR lifecycle finishes.
- A requested local merge invokes `denubis-plan-and-execute:merge-to-main` without push or
  cleanup authority unless those actions were also named.
- An approved plan's final merge into the intended integration branch is never automatic
  and the plan's approval does not grant it (ruled 2026-11-15). It is a requested local
  merge only once the human authorises it at that point, after discussing the finished
  work and accepting its UAT, and that authorisation also permits the merge's commit.
  Unless the human types a direct-delivery request (next item), the human starts it by
  running `/denubis-plan-and-execute:merge-to-main`: hand the human that command, with the
  exact task branch, and do not run the merge yourself (ruled 2026-11-15). Like any
  requested local merge, it removes the task worktree or deletes the task branch only if
  the human names that too, since deleting a branch needs the human's say-so.
- For skill or plugin development, `commit, marketplace, push`, `release`, or `ship`
  authorises direct delivery when project policy permits it: finish the version and
  marketplace metadata, integrate the accepted tree into the intended default branch,
  push and read back that branch, then clean the task-owned branch or worktree.

If no integration or delivery action was specified, ask one pointed question. Leaving the
branch unchanged is safe while awaiting an answer, but it is not completed delivery.

## Verify delivery and clean task-owned isolation

For direct delivery, pass the explicit push and cleanup authority to
`denubis-plan-and-execute:merge-to-main`. Require a positive remote read-back showing the
intended default ref at the integrated commit before cleanup.

Remove only the task-owned worktree and branch, from a checkout outside the worktree being
removed. First prove the integrated branch contains the accepted tree and the task branch
has no unique commit. If an internal branch was accidentally published, delete that exact
remote ref only when the human's cleanup request includes it. Re-list worktrees and local
and remote refs afterward.

Do not discard commits, force-push, clean unrelated or untracked files, delete another
branch or worktree except as an approved plan's cleanup step names, publish a checkpoint
ref, or deploy. A failed cleanup check blocks
cleanup; it does not weaken the evidence requirement.
