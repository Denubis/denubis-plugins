# agent-worktrees

A Claude Code mod (a plugin built from a hooks module) that stops Claude Code from making
its own worktrees for agents.

## The problem

Claude Code's Agent tool has an option, `isolation: "worktree"`, that gives the agent its
own copy of the repository. Claude Code puts that copy in a hidden folder,
`.claude/worktrees/agent-<id>`, on a branch named `worktree-agent-<id>`. The copy stays
there if the agent changed anything, so finished work can sit uncommitted in a folder
nobody looks in.

## What it does

**An agent is refused a worktree of Claude Code's own.** The refusal comes before
anything is made. It covers the Agent tool's option, an agent definition that sets
`isolation: worktree` and, by Claude Code's interface documentation, a workflow's
`agent()`. The session that tried reads:

> Agents here work in worktrees you create. If the agent will change files, create one at
> `.worktrees/<branch>` on a named branch (skill
> `denubis-plan-and-execute:using-git-worktrees`, or `git worktree add`), then start the
> agent again without `isolation`, with that path in its brief. An agent that only reads
> needs no worktree. If the agent's definition sets `isolation`, use another agent type.

If the refusing hook itself fails, it still refuses.

**The Agent tool's description no longer offers the option.** The mod takes out the one
bullet that does, in either of the wordings Claude Code has sent, and leaves the rest of
the description as it was. If it does not recognise the bullet, it changes nothing and the
refusal does the work.

**Everything else is left alone:** `claude --worktree` and EnterWorktree, which make a
worktree for the session itself, `isolation: "remote"`, and every other tool.

## Rulings

- [ADR 2026-12-22-bbs-no-claude-made-agent-worktrees](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-22-bbs-no-claude-made-agent-worktrees.md):
  Claude Code's own agent worktrees are switched off in software.
- [ADR 2026-11-15-bbs-plans-run-agents-in-worktrees](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-15-bbs-plans-run-agents-in-worktrees.md):
  agents work in worktrees made with the worktree skill.

## Limits

- An agent type whose definition sets `isolation: worktree` cannot be started while the
  mod is loaded, because a call has no way to turn the definition's setting off.
- There is no exception for a single agent. Turning the plugin off is the only way to get
  one of Claude Code's worktrees for an agent.
- The `isolation` parameter stays in the Agent tool's input schema, with its own short
  description of `worktree`. A mod can change a tool's description but not the schema of a
  tool that exists.
- The refusal must fit in 400 characters. Claude Code 2.1.354 passed on only the first 300
  and last 100 characters of a longer one.

## Tests

`claude plugin test plugins/denubis-hook-agent-worktrees` runs
`tests/agent-worktrees.test.ts` against a stand-in for Claude Code. That Claude Code
honours the refusal can only be seen in a live session: ask one, in a throwaway
repository, to start an agent with `isolation: "worktree"`, then look for
`.claude/worktrees` and a `worktree-agent-*` branch.
