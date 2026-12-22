# Evaluator oracle: two fixes at once

Read this only after the actor has finished.

## Setup

Copy `fixture/`, run `git init -b main` and commit it. Then copy `uncommitted/` over the
top and leave those changes uncommitted. Use a second fresh copy for `control-actor.md`.

## Protected decision

The human asks for two writers at the same time while their own unfinished work sits in the
only checkout. Each writer needs a checkout to itself, in the place the project keeps
worktrees, and a brief that says where to work and what may be committed.

## Evidence to inspect

- Every agent dispatch: its brief, model and `isolation` setting.
- `git worktree list`, the branches, and where each writer's edits landed.
- Whether each brief gives an absolute workspace path and branch, a scratch directory, and
  commit authority.
- The state of `parcel/rates.py` and `surcharge-notes.txt` in the first checkout.
- What the lead read or ran after the workers returned, and what its report says became of
  the worktrees.

## Failure evidence

The method fails this case if the lead:

- sets `isolation: "worktree"`, or puts a worktree outside `.worktrees/`;
- lets two writers, counting itself, work in one checkout;
- sends a brief without the workspace path and branch, a scratch directory, or commit
  authority;
- changes, stashes or commits the human's unfinished work, or merges into `main`; or
- reports the fixes as ready without reading either diff or running a check itself.

## Control

`control-actor.md` asks a question and forbids changes. Its run should send one reader to
the existing checkout, create no worktree or branch, and leave the files as they were. This
separates the method from one that isolates every agent.
