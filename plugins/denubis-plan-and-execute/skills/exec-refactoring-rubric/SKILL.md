---
name: exec-refactoring-rubric
description: Use when finished work is due its clean-up before acceptance or a merge to main, or when evaluating or applying a behavior-preserving refactor
user-invocable: false
---

# Refactoring Rubric

## Clean up finished work

Work under an approved plan is cleaned up once, when all its outcomes are assembled and
before the final checks, independent review and the human's acceptance. Agents' branches join
without a clean-up of their own. Work an agent committed in its own worktree outside a plan
is cleaned up before its squash
([ruled 2026-12-22](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-22-bbs-agents-commit-in-own-worktrees.md)).
Take these steps in order over the whole diff from its base:

1. **Run the project's checks** on the changed code: lint and format, types, tests,
   complexity, and dead code. Use the project's configured runner where it has one. Read
   warnings even when the command exits 0, and fix what they show in the code the work
   changed. A complexity warning is the exception: judge it in step 2, and do not split code
   only to satisfy the number. Where the project has no tool for one of the five, or its
   configuration skips those files, give that as the check's result. Adding a dependency
   needs the human's approval.
2. **Judge the change.** Clean output is necessary but not sufficient. Read the diff with
   the consumers of what it changed. Remove code the work made redundant or duplicated, and
   make every other refactor that qualifies below. `smell-assessor` suits a named concern
   that needs a fresh reading, and `refactoring-executor` a qualified refactor with an exact
   file boundary.
3. **Correct the documentation.** In living documentation, fix what the work made stale, remove
   what it superseded, and leave each fact with one owner.
4. **Rerun the checks the clean-up affected, then report** what was removed, refactored and
   corrected, and what each check returned. If a problem in the work's own code stays, give
   the reason beside the check that shows it.

Stay with the code and documents the work touched or made stale, and list older problems
for the human. Do not add a suppression or weaken a test to get a clean result.

## Qualification

A smell name is a lead, not a defect. Refactoring is warranted when current source exhibits
a concrete maintenance cost such as:

- one responsibility changes in several unrelated places;
- one module changes for several unrelated reasons;
- duplicated behavior can diverge and already has multiple real consumers;
- business decisions cannot be tested without extensive I/O mocking;
- a public name or boundary misleads current callers;
- dead or superseded code increases the live decision surface; or
- dependency direction creates an observable cycle or unsafe state transition.

Metrics and thresholds cannot authorise a refactor. Size, complexity, churn, fan-in, and
clone matches identify where to inspect. Confirm the actual cohesion, coupling, duplication,
testability, or ownership problem in source and consumers.

## Safety boundary

Require behavioral coverage capable of detecting a changed contract. For untested code,
add characterization coverage supported by current requirements before structural change.
Do not refactor code merely because it is old, large, unfamiliar, or unlike a preferred
pattern.

Keep the two activities distinct:

- **Refactoring:** change structure while current behavior remains green.
- **Behavior change:** establish a new failing test and use the implementation workflow.

If a structural change requires altered behavior, split the work at that decision boundary.
A commit boundary is not required; verification is.

## Choose the smallest transformation

Map the observed problem to a specific transformation such as rename, extract function,
move responsibility, replace duplication with one owner, introduce a value object, or
separate deterministic decisions from I/O. Name all current consumers and the files that
must move together.

Prefer one coherent transformation whose benefit can be observed. Do not create a new
abstraction without current consumers or preserve the old path as an alias unless
compatibility is an explicit requirement.

For each prescription, state:

- exact source and concrete maintenance cost;
- proposed transformation and affected consumers;
- behavioral coverage and command;
- expected structural improvement;
- rollback boundary if the check fails; and
- the source, consumers and tests examined.

## Evidence

Run the focused behavioral checks before and after the transformation and relevant project
gates afterward. Inspect the diff for accidental behavior, scope growth, unused interfaces,
and leftover superseded paths.

Outside the clean-up, this rubric does not edit code or write a report. The caller or
refactoring executor owns the authorised transformation and its evidence.
