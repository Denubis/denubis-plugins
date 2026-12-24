---
name: briefing-a-worker
description: Use before dispatching any subagent, teammate, or Codex or Antigravity worker - writes its brief, assigns its workspace, and checks what comes back
---

# Briefing a Worker

A worker starts without your conversation. It has its brief, whatever instruction files
its harness loads, and the skills the brief names, so everything it must know or obey goes
in the brief.

Choose the role, model and effort with `denubis-basic-agents:using-generic-agents`, and
set them on the dispatch call, because an agent definition may carry a different default.

## Write the brief

Cover each of these in plain sentences:

1. **Goal.** What the human wants, in their own words where you have them, and what will
   exist when the work is done.
2. **Acceptance.** The outcome first, then the check that shows it: "every cited value is
   in the repository, and the citation checker then passes". A worker given only the check
   may find a shorter way to pass it.
3. **Sources.** Absolute paths, decision records, and human rulings quoted with the
   question they answered. Mark which statements you verified and which you infer.
4. **Scope.** The files the worker owns, who else is working nearby, and each exclusion as
   a concrete file, port or action. A blanket ban such as "no git" collides with commands
   the task needs.
   State that the worker does this work itself. The global instructions tell Fable and Astra
   sessions to hand non-trivial work to workers unless told to do it directly, and a default
   Codex worker is an Astra session, so without that sentence it may hand the job on again.
5. **Workspace, scratch and commit authority**, as set out below.
6. **Skills to load**, by full name, including this one if the worker will dispatch others,
   and `denubis-git-commit:commit` if it may commit.
7. **Standing rules**, copied in:

   > Follow the human rulings quoted here and flag anything that contradicts them. When
   > the brief, the repository and your tools disagree, stop that part and report the
   > conflict. Check a second way before you report something absent. Leave policy choices
   > to the human and report any gap you find. File each question for the human in the
   > project's open-questions file, as `denubis-project-notes:recording-project-notes` sets
   > out, and name it in your report. If you may not write there, put the question in the
   > report. Before you report, check everything your report depends on that can be
   > checked, and give each claim its source. If something cannot be checked, say why, and
   > what would settle it, beside the claim.

8. **Report.** What to return and how long it may be: files changed, commands run with
   their results, and findings with file, line and quotation, keeping what was observed
   apart from what was inferred. A long report goes in a scratch file and the reply gives
   its path.

For an **investigation**, ask the question. If you already hold a hypothesis, label it as
yours and ask for the evidence that would refute it, since a bare hypothesis tends to come
back confirmed. For a **review**, give the claims and criteria to test and let the reviewer
find the flaws (ruled 2026-11-08).

In Claude Code, give a worker that judges or reviews a `name` on the dispatch call. Claude
Code can copy the human's latest message into an unnamed worker's context, so an opinion you
kept out of the brief reaches it anyway. While agent teams are enabled, a name also makes the
worker a teammate, which reads your messages only when its turn ends, so leave a worker
unnamed if you may have to redirect it while it works.

## Give it one workspace

- **One writer per checkout, counting yourself.** Writers in one checkout share its index,
  and a pre-commit hook run by one can set aside another's unstaged edits until it ends.
  Readers can share.
- **Place.** Use an existing checkout the worker has to itself, or first create a worktree
  with `denubis-plan-and-execute:using-git-worktrees`. Give the absolute path and branch,
  and ask the worker to run every command there.
- **Runtime worktrees.** Never set Claude Code's `isolation: "worktree"` option, or use an
  agent type whose definition sets it. It puts the worktree in `.claude/worktrees/`, by
  default from the remote's default branch, where the human does not expect work to be.
  Where loaded, the `denubis-hook-agent-worktrees` plugin refuses it for every agent
  ([decided 2026-12-22](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-22-bbs-no-claude-made-agent-worktrees.md)).
- **Scratch and output.** Name one directory, `/tmp/<project>-<task>/`. Commands with long
  output write there and the worker reads back the lines it needs. Otherwise the harness
  saves the overflow in its own session storage. Tell the worker to leave the directory in
  place and name it in the report, because deleting it can raise a permission prompt that
  nobody sees, and the worker waits there.
- **Commit authority.** State it every time. A worker in its own worktree may make local,
  unpushed commits on that worktree's branch (ruled 2026-12-22). In a checkout it shares,
  it leaves changes uncommitted unless the human or an approved plan granted commits.
  Pushing, merging and deleting branches stay with the human.
- **Before that branch merges**, a worker outside a plan cleans up and squashes its own work
  (ruled 2026-12-22). Name `denubis-plan-and-execute:finishing-a-development-branch` in the
  brief; it owns the steps. Under a plan, the change is cleaned up once it is assembled, as
  `denubis-plan-and-execute:executing-an-implementation-plan` sets out.

## Check the result, then close the worker

1. Read the diff or report. Open the cited lines, and run the narrowest check that would
   fail if the claim were false. Tell the human what held up and which parts you checked.
2. Look for an existing ruling that answers each question the worker raised, before the
   question reaches the human
   ([decided 2026-10-24](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/0041-the-prompt-exchange-is-the-record-not-a-directory-telemetry-comes-from-hooks-and-askuserquestion-is-denied-with-questions-living-in-open-questions.md)).
3. Return corrections to the same worker while it is open. Before non-trivial work reaches
   the human, have a fresh worker check it.
4. Once the result is verified and any corrections are in, close the worker, and say what
   became of its worktree: joined, kept, or removed with the human's authority.

## What differs by harness

- **Claude Code.** Subagents load the global and project instruction files, except the
  built-in `Explore` and `Plan` agents, whose briefs need the relevant rules in full.
  Teammates share your checkout. A stopped teammate is out of reach, so later work needs
  a new, complete brief.
- **Codex and Antigravity.** Dispatch through the native agent call, as
  `using-generic-agents` describes.
- **A worker on another harness.** `denubis-external-agents:supervising-codex` owns the
  dispatch, approvals and acceptance gate. This skill supplies the text of the brief, and
  the workspace is the directory given at spawn.
