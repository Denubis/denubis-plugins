# ADR 2026-12-22-bbs-no-claude-made-agent-worktrees — Claude Code's own worktrees for agents are switched off in software

**Status:** Accepted (2026-12-22). Brian asked for a software fix and approved merging this
one, on condition that a review passed. Applied in `denubis-hook-agent-worktrees` 0.1.0.
It covers every agent a session starts, whether or not a plan is running.
[ADR 2026-11-15-bbs-plans-run-agents-in-worktrees](2026-11-15-bbs-plans-run-agents-in-worktrees.md)
governs how a plan splits its work between agents; this record narrows its rule on
Claude Code's own worktrees while the plugin is loaded.

## Authority evidence

Claude Code session `360d1dac-28fc-42b8-9d48-db649f5eaecf`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl`.
Times are UTC.

- Line 1772, human, record `62e8dc59-b5fc-4367-b907-89ca4c410f31`
  (2026-12-21T23:48:11.691Z). Brian pasted an exchange from another project's session. An
  assistant there had written "41 files are changed or new and uncommitted in the worktree
  .claude/worktrees/agent-a3eb4064dcf86d246." His pasted reply includes: "That's not where
  the worktrees should go. Why is it there?"
- Line 2143, human, record `3c20d8d6-b901-4107-9248-0fd1d235ecaf`
  (2026-12-22T00:16:20.004Z), answering the question "Should Claude Code stop and ask you
  whenever a session tries to start an agent with its automatic worktree option?": "um,...
  actually can we just mod that out? Like we're able to mod claude code, can we fix this
  in software?"
- Line 2681, human, record `82be8174-80e4-48ad-aca3-7c298e35c3fb`
  (2026-12-22T00:36:05.433Z): "review, if astra 6.3 medium review passes, merge." It answers
  line 2678, assistant, record `04ed86e7-e1bf-4b55-9790-4c40b1e09c7e`, which proposed to ask
  him "about merging and accepting the "no exceptions" decision together" after the review.

Claude Code session `c06f9205-3224-4dbf-b681-82abb13bdb37`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/c06f9205-3224-4dbf-b681-82abb13bdb37.jsonl`.

- Line 1038, human (a `queued_command` attachment), record
  `36d79326-7990-4e22-8fcb-d95dc1f67e95` (2026-11-15T05:07:09.835Z): "and we should not use
  helper agent worktrees, unless there's a really really good reason for not using the
  skill's worktree".

Exact raw resolver:

```sh
sed -n '1772p;2143p;2678p;2681p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl
sed -n '1038p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/c06f9205-3224-4dbf-b681-82abb13bdb37.jsonl
```

## Context

`isolation: "worktree"` on the Agent tool has Claude Code copy the repository to
`.claude/worktrees/agent-<id>` on a branch named `worktree-agent-<id>`. The question put to
Brian (line 2143) reported that written instructions against it "already existed and were
not seen", and that the command approver cannot catch it, because Claude Code makes the
copy itself without running a shell command.

Claude Code's mod interface (2.1.354) documents an event, `vcs.isolate`, raised before a
copy is made for an agent or for a session. A hook on it may answer `{ deny: reason }`.

## Decision

1. A mod refuses every `vcs.isolate` request made for an agent, with no exception and no
   question to the person. That holds for every dispatch: one a plan calls for, a single
   helper started in passing, or an agent another agent starts. It refuses even when its
   own hook fails.
2. The refusal tells the session what to do: create a worktree at `.worktrees/<branch>`,
   start the agent again without `isolation`, and put the path in its brief.
3. The mod takes the bullet offering the option out of the Agent tool's description.
4. Requests made for a session (`claude --worktree`, EnterWorktree) and
   `isolation: "remote"` are left alone.

Refusing outright, instead of asking each time, is the assistant's reading of line 2143,
which answers a question that proposed asking. Brian was told that the mod has no exception
before he approved the merge (line 2681).

## Evidence

Observed 2026-12-22 with Claude Code 2.1.354 and Sonnet, in throwaway repositories, each
session asked for one agent that writes a file:

| Plugin | Asked for through | Result |
|---|---|---|
| not loaded | the tool's option | a worktree under `.claude/worktrees` holding the file, on a `worktree-agent-<id>` branch |
| loaded | the tool's option | refused; no `.claude` folder and no new branch |
| loaded | an agent definition with `isolation: worktree` | refused; no worktree and no new branch |

With the plugin loaded, the Agent tool's description differed from the control's by the
one bullet. The first refusal, 762 characters long, reached the session as its first 300
and last 100, so the message was shortened to fit in 400; the third session received the
shorter one whole.

## Consequences

- The exception in line 1038, "a really really good reason", has no route while the plugin
  is loaded, other than turning the plugin off. The planning skill `impl-plan-write` allowed
  the option when a plan recorded a compelling reason; `denubis-plan-and-execute` 4.5.0
  removed that.
- An agent type whose definition sets `isolation: worktree` cannot be started while the
  plugin is loaded.
- The `isolation` parameter stays in the Agent tool's input schema: the interface lets a
  mod change a description, but an entry for a tool that exists leaves its schema as it is.
- A workflow's `agent()` is refused according to the interface documentation; no live
  workflow has been run.
