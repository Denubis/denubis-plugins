# denubis-plan-and-execute

Design, outcome planning, implementation, verification, architecture, and Git-lifecycle
procedures.

    human intent
        ↓
    accepted design
        ↓
    stable plan + pending todo + completed worklog
        ↓
    coherent implementation outcomes in task-owned isolation
        ↓
    mechanically verified finished surface
        ↓
    human implication-level UAT
        ↓
    normalized private history and selected integration

Stage boundaries exist only where authority, evidence, recoverability, or safe next actions
change. They are not a required narration format.

## Main workflow

### Design

    /denubis-plan-and-execute:starting-a-design-plan <request or topic>

The design workflow inspects project evidence, resolves one material decision at a time,
and writes one current design under docs/design-plans/. Living architecture changes only
when implementation changes the system.

### Outcome planning

    /denubis-plan-and-execute:starting-an-implementation-plan <absolute-design-path>

Planning creates one directory with `plan.md`, `todo.md`, and `worklog.md`. The plan owns
stable outcomes, the todo owns unresolved work, and the worklog owns completed work and
evidence. The plan's execution layout says which work runs at the same time (only work
that shares no file), which agent implements each piece in which worktree, which other
agent checks it, the order in which the pieces join the task branch, which agent runs
which tests, and when each worktree is removed. It splits outcome files only when independently resumable loading makes that
useful. Boundary-flow, verification, and UAT appendices exist only when they have a real
cross-outcome consumer.

### Execution and acceptance

    /denubis-plan-and-execute:executing-an-implementation-plan <absolute-plan-path> <absolute-working-directory>

Before editing, execution applies an isolation rubric. Concurrent agents, overlapping
files, or unrelated dirty state require a task-owned worktree. An existing task-owned
branch or worktree is suitable. Work on the default branch begins only after a warning and
human assent.

Whether the main session executes directly or delegates follows the global instruction
files, and the plan's execution layout says how the work divides. Concurrent implementers
work in worktrees created from the task branch; each piece is checked by an agent that
did not write it before it joins, and its worktree is removed once the join's combined
checks pass. Behavior changes use the project-native red-green-refactor cycle; operational work
uses a real consumer or positive probe. Once the outcomes are assembled, the whole change is
cleaned up as `exec-refactoring-rubric` sets out. Mechanical gates, documentation
reconciliation, complete diff/status inspection, and verification by a second fresh worker,
never the proposer, then precede human UAT.

Executing an approved plan authorises, without routine prompts, private checkpoint commits
on its isolated task branch and agent branches, the joins, and the commits and squashes
that keep the task branch to a few coherent commits. These come before integration
testing, because the combined tree cannot be tested without merging, nor merged without
committing. Fix rounds and superseded checkpoints fold into coherent outcomes, including
any fix round after UAT. Each rewrite preserves the exact tree it starts from and is
reverified before integration. Executing a plan does not authorise the final merge,
pushing or publication. A delivery route the human selects after discussing the finished
work and accepting UAT integrates the accepted tree,
pushes the intended branch when authorised, verifies the remote ref, and removes only the
task-owned branch or worktree. Skill-development requests such as `commit, marketplace,
push` mean that complete delivery, not publication of the current feature ref.

During execution, finished items move from `todo.md` to `worklog.md`; the files never
become a mixed checked-task ledger. A resume instruction points to the plan, todo, worklog,
and working root rather than copying their contents.

## Explicit lifecycle skills

- using-git-worktrees: create and verify one isolated checkout.
- systematic-debugging: establish a cause and fix only the demonstrated mechanism.
- maintain-architecture: reconcile current implementation and living architecture.
- controlled-dependency-upgrade: audit or upgrade one direct dependency at a time.
- critical-peer-review: falsify a bounded artifact against current evidence.
- restate-our-assumptions: test a scoped assumption.
- make-pr: verify, push, create, and read back one pull request.
- merge-to-main: perform and verify one local integration.
- exec-refactoring-rubric: clean up finished work, or judge one refactor.
- finishing-a-development-branch: clean up and squash work an agent committed in its own
  worktree outside a plan, then deliver a finished branch by the selected route.
- exec-session-naming: optional tmux-window naming.

An approved plan's cleanup step covers removing the agent worktrees it creates and safely
deleting the agent branches it names once they have joined. The final merge into the
intended integration branch is never automatic and the plan's approval does not cover it:
the human authorises it after discussing the finished work and accepting its UAT, and
that authorisation also permits its commit. Unless the human types a delivery request
such as `commit, marketplace, push` or `ship`, which has the session run the whole
delivery, the human starts the merge by running `/denubis-plan-and-execute:merge-to-main`;
the session hands over that command and does not run the merge itself. The task worktree and branch are removed only as the human
names then. Other
worktree cleanup, other branch deletion, history rewriting outside the private feature
series, destructive discard, publication, and deployment retain separate authority.

## Agents and project guidance

Bundled agents are provider-specific role adapters for bounded implementation, review, and
analysis. Their report is a lead; the main session inspects their diff or cited evidence
and reruns relevant checks.

A project can shape this work with three optional files in `.ed3d/` at its root. A skill
that finds no file carries on without it.

- `design-plan-guidance.md`: `starting-a-design-plan` reads it before it clarifies the
  request. Put in it the project's terms and what they mean here, architectural
  constraints, the technologies to use or avoid, choices already made that a design should
  not reopen, who the work is for, and what is in or out of scope by default.
- `implementation-plan-guidance.md`: `starting-an-implementation-plan` reads it before the
  plan is written. Put in it the coding standards, testing requirements, commit
  conventions, and local patterns that a plan should build in. Code review does not open
  this file: a reviewer is given the plan's requirements, so a rule that reviews should
  check has to reach the plan.
- `worktree-setup.md`: `using-git-worktrees` reads it after it creates a worktree and runs
  the steps that apply. Put in it the install command if a plain lockfile sync is not
  enough, databases to create or migrate, which services all worktrees share and which
  need their own copy, and the exact name of any local configuration file to copy. Files
  that every worktree needs can be listed in `.worktreeinclude` instead.

## Runtime wrappers and statusline

The Claude package includes a `SessionStart` adapter (`hooks/update-live-marker.py`) that
keeps the crash-recovery plugin's live-transcript marker current in sessions started
through `claudew`, and does nothing in any other. This plugin does not inspect code as it
is written: its skills run the project's own linter, type checker and tests, and
`denubis-hook-code-quality-guard` denies two kinds of code before they reach a file.

### `claudew` (`scripts/claude-wrapper.sh`)

Wraps `claude` to disable conflicting built-in tools (`NotebookEdit`, `EnterPlanMode`,
`ExitPlanMode`, `EnterWorktree`, `ExitWorktree`, `ListMcpResourcesTool`,
`ReadMcpResourceTool`, `RemoteTrigger`, `CronCreate`, `CronDelete`, `CronList`), enable
agent teams (`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`, `--teammate-mode=auto`), manage
the crash-recovery liveness marker (`$CRASH_RECOVERY_RUN_DIR/$$.live`, default
`~/.claude/run`, exported as `CR_LIVE_FILE`), and prompt to archive on clean exit when
`ai_transcripts/` exists. Enter archives every new or changed Claude Code session of the
repository, from all its worktrees, into `ai_transcripts/`. Requires `uuidgen` on `PATH`
on every launch. Archiving also needs `claude-research-transcript` on `PATH`, and Gitleaks.

Install from a local checkout (or from `~/.claude/plugins/marketplaces/denubis-plugins/`):

```bash
ln -sf /absolute/path/to/brian-ed3d-plugins/plugins/denubis-plan-and-execute/scripts/claude-wrapper.sh ~/.local/bin/claudew
```

Override the underlying binary path with `CLAUDE_REAL_BINARY` (default `~/.local/bin/claude`).

### `agyw` (`scripts/agy-wrapper.sh`)

Wraps `agy` so interactive and print sessions inside a Git working tree launch from
`git rev-parse --show-toplevel` (mapping the session to the repository project rather than
a subdirectory), resolving relative paths for `--add-dir`, `--log-file`, and file-backed
`--settings` / `--json-schema` against the caller's original directory. Help flags
(`-h`, `--help`) and management subcommands (`help`, `plugin`/`plugins`, `mcp`,
`conversations`, `models`, `changelog`, `update`, `install`, `agent`/`agents`,
`remote-control`, `mic-serve`, `acp`) run without switching directories; set
`AGY_NO_GIT_ROOT=1` to skip switching for a single invocation.

Install from a local checkout:

```bash
ln -sf /absolute/path/to/brian-ed3d-plugins/plugins/denubis-plan-and-execute/scripts/agy-wrapper.sh ~/.local/bin/agyw
```

Override the underlying binary path with `AGY_REAL_BINARY` (default `~/.local/bin/agy`).

For the third wrapper, `codexw` (attaching hand-opened Codex supervisors to a private
`codex app-server` socket for idle supervision wakes), see
[denubis-external-agents/README.md](https://github.com/Denubis/denubis-plugins/blob/main/plugins/denubis-external-agents/README.md).

### Status line

A two-line status bar for Claude Code and Antigravity CLI shows the branch, context, rate
limits, a forecast of when the weekly quota runs out, and cost. Follow
[the status line guide](docs/workflow-status-line.md) to set it up.

[Byobu quota cells](scripts/workflow_statusline/README.md) show the weekly Claude, Codex
and Antigravity quotas in a Byobu toolbar.
