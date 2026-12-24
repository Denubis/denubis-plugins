---
name: commit
description: Use when the human asks to commit, or an approved plan or task worktree authorises a private checkpoint - stages owned changes and records coherent outcomes without publishing
user-invocable: true
---

# Create Git Commits

## Authority

An explicit commit request authorises local commits for the named work. Executing an
approved implementation plan authorises private checkpoint commits on its isolated task branch
without routine prompts when that plan's lifecycle says so. An agent given its own
worktree and branch may make local, unpushed commits on that branch without either
([ruled 2026-12-22](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-22-bbs-agents-commit-in-own-worktrees.md)).
Outside a plan, the agent cleans up and squashes that work before the branch merges, as
`denubis-plan-and-execute:finishing-a-development-branch` sets out. Under a plan,
`denubis-plan-and-execute:executing-an-implementation-plan` owns both steps. An agent sharing
a checkout leaves its changes uncommitted unless the human's request or an approved plan
covers them. No route authorises pushing, publishing, deploying, force-rewriting published
history, or committing unrelated work.

Before the first project edit, a session on the default branch must warn the human and
obtain assent to work there; concurrent agents, overlapping files, or unrelated dirty
state instead require task-owned isolation. At commit time, do not invent a feature branch
to relocate work already completed on the default branch. Disclose the branch, preserve
pre-existing changes, and apply the authority the human actually granted.

A combined skill/plugin request such as `commit, marketplace, push`, `release`, or `ship`
is broader than this local commit procedure. Complete the release metadata here following
the release checklist in `denubis-extending-agents:maintaining-a-marketplace` (manifest
and marketplace versions, changelog, and the shared-library pin step: a release that
changes a uv workspace member another plugin consumes is two commits, the pushed library
change first and the consumers' full-hash `rev` moves with their own version bumps
second), then hand the accepted tree to the integration workflow; never interpret it as
permission to push the current non-default branch.

## Inspect the real scope

Resolve repository root, branch, base, upstream, worktree, status, staged and unstaged
diffs, untracked files, and recent message style. Determine which changes this task owns.
Inspect likely secrets, generated binaries, caches, and editor files before staging.

Read project instructions and configured test or commit-hook guidance. Run the smallest
fresh gates needed for the changed boundary. Do not invent a fallback language command:
if no gate is configured, state the evidence available rather than running an unrelated
suite. A failing required gate blocks the commit.

From the repository root run
`uv run --script "<skill-dir>/../../scripts/check_durable_records.py" --staged`, where
`<skill-dir>` stands for the folder this `SKILL.md` was loaded from: write its absolute
path. Use `--register` and `--records` when project locations differ from labelled
finding aids in `CLAUDE.md` (or the `AGENTS.md` fallback, including one level of
standalone `@file` includes) or defaults. Default registers are `docs/architecture/decisions/`, `docs/decisions/`, and
`.notes/decisions/`; a Markdown file may also be a one-file register. It checks
staged Markdown only under `docs/`, `.notes/`, or configured register/records locations,
along with explicitly named Markdown, whole decision registers, and the open-questions file; `--all` audits
whole records locations (by default `.notes/` and `docs/architecture/`), plus
Markdown directly under `docs/` and `docs/decisions/`. Register and records scans include
tracked and non-ignored untracked Markdown; notes also include ignored Markdown except
`.notes/local-mail/`. Staged paths use working-checkout contents.
In every checked document, `ABSENT` (a cited path missing from the checkout) is advisory:
read and repair it, but it never blocks. `WORKTREE`, `EXCHANGE`, and `IGNORED` block,
except on blockquote lines (first non-space character `>`), where every citation kind is
advisory and keeps its prefix. The summary counts all
citations and separately counts all advisory citations as `advisory`. `--strict` also
blocks wording/ticket findings, but leaves advisory citations advisory.
Human-accepted citation exceptions live in tracked
`docs/durable-record-exceptions.json` in the current checkout. Each entry matches the
source Markdown path, finding kind, and emitted reference exactly, and records the
reason. Accepted findings stay visible with that reason, count as advisory and
`accepted`, and do not block, including with `--strict`. Reuse an existing matching
entry without asking for the same acceptance again. Add an entry only for an actual
human ruling; the checker finding alone does not authorise an exception. See
[the format and examples](durable-record-exceptions.md), including DVC cache paths
and intentional command arguments. Invalid configuration leaves the check incomplete.
A usage or Git error leaves the check incomplete.
Justify or fix each transitional-wording and open-questions finding before committing; never silently
wave one through. Rerun after staging or changing a checked record. Confirm that rulings
made during the work are in the decision register
with original-record resolvers, answered tickets have left the open-questions file, and
decision records carry no unexplained transitional state
([ADR 0042](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/0042-citation-and-memory-checks-belong-to-the-commit-skill-and-run-in-every-repository.md)).

Update current architecture, directives, runbooks, or user documentation only when the
implemented contract changed and those files own it. Historical plans do not need
palimpsest edits.

## Choose coherent boundaries

A durable commit is one independently understandable and reversible outcome. Keep its
behavior, first consumer, tests, migration, and documentation together. Split unrelated
outcomes even when they share a file; do not split design, setup, implementation, fixes,
tests, and docs merely because they occurred at different times.

There is no target count. Private checkpoints may be frequent. Fix rounds, review-response
commits, and superseded checkpoints fold into the outcome they serve during the
post-acceptance normalization lifecycle. Accepted design plans normally land with their
implementation; an accepted ADR may stand alone because the decision is itself durable.

Ask one pointed question only when ownership or the intended split would materially change
what is committed. A direct request with one coherent owned outcome needs no ceremonial
confirmation.

## Stage and commit

Stage exact owned paths or patch hunks. Never use broad staging when unowned, untracked, or
sensitive files could be included. Inspect the staged diff and staged name/status list
before committing.

Match the repository's message convention. Name the outcome concisely; put design
reasoning, alternatives, review findings, and verification narratives in project
documentation rather than the subject line. Do not add a provider-specific co-author
unless the project or human requires it.

Pass the message as literal data. In a Bash execution tool, use a quoted heredoc directly
on Git's standard input:

```bash
git commit -F - <<'COMMIT_MESSAGE'
Describe the coherent outcome
COMMIT_MESSAGE
```

Choose a delimiter that does not occur as a complete line in the message. Quoting it
preserves backticks, dollar signs, and command substitutions as text. Do not embed the
message in an interpolated shell argument. This Bash example is for the execution tool;
fish has no heredoc syntax. For a fish terminal or a runtime without stdin support, write
the literal message to a task-owned file using an available editor or quoted heredoc in
Bash, then use `git commit -F <path>`. Preserve a pre-existing file, and remove only your
own message file after success.

Heredocs, patches, and native file editors are valid authoring routes under the host's
destination permissions. No particular provider's Write/Edit tool is required. Loading
this discoverable skill supplies a procedure, not permission to commit.

Do not bypass hooks, disable signing, amend, or rewrite history unless the human named that
action. A rejected commit never existed; fix the demonstrated cause, restage, and create
the intended commit normally.

## Read back

Inspect the new commit, its tree and diff, and current status. Confirm only intended files
landed and report any remaining staged, unstaged, or untracked work. A commit proves a tree
was recorded; it does not replace tests, UAT, or integration evidence.
