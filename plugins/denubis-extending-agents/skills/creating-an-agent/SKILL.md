---
name: creating-an-agent
description: Use when creating specialized subagents for Claude Code plugins or the Agent tool - covers description writing for auto-delegation, tool selection, prompt structure, and testing agents
user-invocable: false
---

# Creating an Agent

An agent is a Markdown file: front matter that says when to use it and what it may touch,
then the prompt it works from. Claude starts it with the Agent tool. It works in its own
context and hands back a report.

Read `denubis-extending-agents:writing-claude-directives` for how to word the prompt, and
`https://code.claude.com/docs/en/sub-agents.md` for every front matter field. This skill
covers what an agent needs beyond those.

## Decide whether to write one

Write an agent for work that returns often and gains from its own context, a restricted set
of tools, or the same instructions each time. For one task, give a general agent a brief
(`denubis-basic-agents:briefing-a-worker`). For a procedure that the main conversation
should follow itself, write a skill (`denubis-extending-agents:writing-skills`).

## Know what it starts with

- It gets its own prompt and the task message and, unless a setting leaves them out, the
  project's instruction files and the git status. It does not see the conversation, the files already read, or the skills already
  loaded.
- It cannot ask the user anything. Say in the prompt what it does when the task is unclear:
  finish what it can, and put the question in its report.
- It usually runs in the background, where it has the file, search, shell, web and skill
  tools and any tool servers, but not the task list tools (`TaskCreate` and its relatives),
  even if the file lists them.

## Write the file

It goes in a plugin's `agents/`, in a project's `.claude/agents/`, or in
`~/.claude/agents/`. This one is complete:

```markdown
---
name: migration-reviewer
description: Use when a database migration has been written or changed, before it is applied - reads it against the schema and the code, and reports data loss, long locks and missing rollbacks without editing
tools: Read, Grep, Glob
model: sonnet
---

You review database migrations. You cannot edit files or run commands.

## Work

1. Read the migration you were given, then the schema and the code that use its tables.
2. Look for: rows or columns lost, a lock held while a large table is rewritten, a new
   constraint that existing rows may break, and a rollback that does not restore the
   earlier state.
3. Before you report a fault, find the line that shows it. Leave out what you cannot show.

## Report

For each fault, the most serious first:

- **Where:** file and line
- **What happens:** the statement, and its effect on existing data
- **Fix:** the change you recommend

Then list the files you read. If there is no fault, say so. If you were not told which
migration to review, say that and stop.
```

Only `name` and `description` are required.

| Field | How to choose |
|---|---|
| `name` | Lower-case words joined by hyphens, with no colon. In a plugin, the agent is known as `<plugin>:<name>`. |
| `description` | See below. |
| `tools` | The tools it needs, and no others. Without the field, it gets every tool that agents can have. |
| `disallowedTools` | For an agent that needs most tools: the ones to take away. `Bash(git push *)` here takes away all of `Bash`. |
| `model` | A family, such as `sonnet` or `opus`, never one release, which goes out of date. Without the field, it normally runs on the conversation's model. `denubis-basic-agents:using-generic-agents` says which family suits which work. |

Two warnings:

- Claude Code ignores `permissionMode`, `hooks`, `mcpServers` and `initialPrompt` in a
  plugin's agent. Put hooks and tool servers in the plugin itself.
- Leave out `isolation: worktree`. The `denubis-hook-agent-worktrees` plugin refuses to
  start such an agent. Whoever starts the agent makes the worktree and names it in the
  task.

An agent with `Bash` can change files, whatever else its list leaves out. Take `Bash` away
from an agent that must not write.

## Write the description

Claude chooses an agent by its description, which it sees in every session. Write it in the
third person: when to use the agent, then what it does and what it leaves alone.

```yaml
# Says nothing about when
description: Helps with code

# Names the moment, the work and the limit
description: Use when a database migration has been written or changed, before it is applied - reports data loss, long locks and missing rollbacks without editing
```

Use the words that a request for this work would use. Add "use proactively" if Claude
should start the agent unasked. Keep it to a sentence or two, because the descriptions of
all agents share the conversation's context.

## Write the prompt

The prompt replaces Claude Code's own system prompt, so nothing there is assumed. Give, in
this order: what the agent is for and what it may not do, the steps, and the form of its
report. The report is all that its caller sees, so ask for the evidence the caller needs,
such as file and line. Tell the agent to check whatever can be checked before it reports,
and to say why beside anything that cannot.

## Check it

1. For a plugin, run `claude plugin validate <folder> --strict`; for another folder of
   agents, `claude plugin validate <path to agents folder>`. This finds front matter that
   does not parse. It accepts a misspelled tool, model or field name, so compare those with
   the documentation yourself.
2. Start a session where the agent loads (`claude --plugin-dir <folder>` for a plugin). Ask
   for the work in ordinary words, without the agent's name, and see whether Claude chooses
   it. If not, change the description.
3. Start it by name on a task with a known fault, on one with none, and on one with too
   little information. Compare each report with what you know, and with what a general agent
   returns for the same task. If the general agent does as well, delete the file.
