# quiet-agents

A Claude Code mod (a plugin built from a hooks module) that keeps subagents and agent-team
teammates from filling the conversation with turns that say nothing new.

When a teammate finishes, it sends its report, then goes idle. Its idle notice starts a turn
of its own, in which the model tends to repeat the report. Finished agents also tend to stay
idle, because nothing asks the model to stop them. This plugin hides the notice when the
agent has already reported, and reminds the model once to stop each idle agent. It never
stops an agent by itself.

## Install

```text
/plugin install denubis-hook-quiet-agents@denubis-plugins
```

The [repository README](https://github.com/Denubis/denubis-plugins/blob/main/README.md#install-for-claude-code)
explains how to add the marketplace first. The plugin needs a Claude Code version that loads
mods. The parts about teammates need agent teams. Install `denubis-hook-question-zone` too:
the reminder tells the model to ask you questions through its `ask` tool.

## Commands

| Command | What it does |
|---|---|
| `/tidy` | Stops every idle, completed or failed agent, one at a time, each through the usual permission check. It then says which were stopped, refused or failed. Running or waiting agents, muted agents and agents that a plugin started are left alone. |
| `/quiet-agents mute <agent>` | Stops the naming of an agent that you keep, such as one that wakes and goes idle on its own. Give its name or id. |
| `/quiet-agents unmute <agent>` | Ends the mute. The agent can then be named like any other. |
| `/quiet-agents mute` | Lists the muted agents. |

Claude Code cannot stop an agent that has already ended, so expect `/tidy` to list completed
and failed agents as failed. The model has no tool for muting. `/quiet-agents` works while a
turn is running; `/tidy` waits for the turn to end.

## When an idle notice is hidden

- **The agent has sent the main conversation a message since the main conversation last
  messaged it.** Its idle notice is taken out: the model never sees it and no turn starts.
  The next prompt tells the model, once, that the agent went idle, unless the reminder below
  names it first or the agent is by then waiting or muted. Every later idle notice from that
  agent is taken out too, until the main conversation messages it.
- **It has not.** The notice reaches the model, because the agent's answer may be only in
  that notice. It has this line in front:

  ```text
  [quiet-agents] An agent went idle. If this adds nothing the human has not been told, it gets no reply; do not restate pending decisions. If its task is complete and you have no further work for it, stop it with TaskStop in this turn.
  ```

A message from the main conversation to the agent starts this again, because the agent then
has something new to work on.

Another session's message, or an unlabelled notice from Claude Code, can arrive as a prompt.
The model is then told that an agent started the turn and not you. If the same words arrive
again in this way, they are dropped, however much later that is. The notice of a background
task, such as a monitor's event or the end of a shell command, is never changed or dropped.

## When the model is reminded to stop an agent

At the end of each turn that the model answered in the main conversation, the plugin notes
the agents that are idle. The reminder waits for whichever comes first:

- the next prompt, whether you typed it or a background task's notice started it. The
  reminder goes beside the prompt and leaves its words as they are;
- the next message from an agent or another session. The reminder is put in front of it.

It never starts a turn.

```text
quiet-agents: idle agents: <names>. Stop each with TaskStop, unless its work is unfinished: then continue it instead. Ask the person any question through the question zone's mcp__denubis-hook-question-zone__ask tool, never in chat.
```

Each agent is named once. If the model keeps it, later reminders leave it out until the main
conversation next sends it a message. The reminder also leaves out:

- an agent that Claude Code lists as `waiting`, which is one that waits for its own
  background work, for a plan's approval, or for another agent;
- an agent that has already ended;
- an agent that a plugin started;
- a muted agent;
- an agent that is no longer idle when the reminder goes in. It is named after it next
  stops.

A turn that you interrupted, or that ended in a refusal or an API error, names no agent.

## What is added to the system prompt

The main conversation's system prompt ends with one more paragraph. It tells the model to:

- stop a finished agent in the turn that acknowledges its report, and return faulty work to
  the agent that did it;
- give no reply to a notice with nothing new, and tell you only about changed results,
  important corrections and decisions you must make;
- answer you directly when you ask for a status;
- when you come back after a long break, set out the open decisions in full and ask the first.

## What a mute changes

A muted agent is left out of the names beside the next prompt, the reminder and `/tidy`. Its
messages and idle notices are handled as before, so its answers still arrive. A notice that
does reach the model has the line above without its last sentence. The mute belongs to that
one agent: a new agent with the same name is not muted, except as "Limits" says. It ends when
you unmute the agent, or at the next turn end after the agent is stopped.

## The status line

The status line names each idle agent whose notice was hidden or that has been noted for a
reminder, names the muted agents, and counts those that finished or failed, for example
`agents idle: helper; muted: shepherd; 1 done, 1 failed`. So an agent that the model keeps
stays in view, until the main conversation messages it or it is stopped. The counts include
agents that a plugin started. With nothing to show, there is no line.

## Limits

- An idle agent is not brought up until something else wakes the session.
- A teammate in its own terminal pane is never listed as `waiting`, so the plugin cannot tell
  that its shells or monitors still run. It can be named as idle.
- An agent that wakes by itself after its hidden notice can still be named, because Claude
  Code's list of agents can lag behind the notice.
- A teammate in its own terminal pane is known by its name and team. If it is started again
  under the same name, it may not be named again until the main conversation messages it, and
  it may still be muted. If its pane closes while it is idle, it can still be listed as idle.
- A teammate in its own terminal pane writes to a file that Claude Code cannot verify.
  Anything that can write that file can use the name of a listed agent, and so hide that
  agent's idle notices until the main conversation next messages it.
- The end of a background agent arrives in the same form as the end of any background task,
  so it also passes as it came.
- When a muted agent's notice arrives as a prompt, it names no agent. The model is still told
  there to stop a finished agent.
- What the plugin remembers, mutes included, survives a plugin reload and is gone in a new
  session.

## Repair

The reasons for what the plugin could not do go to the debug log: start Claude Code with
`claude --debug` and look for lines that begin `quiet-agents:`.

## For maintainers

```bash
claude plugin validate plugins/denubis-hook-quiet-agents
claude plugin test plugins/denubis-hook-quiet-agents
```

To type-check, first load this folder once with `claude --plugin-dir`. Claude Code then
writes the types that `tsconfig.json` extends, and keeps them out of git.

The rules above follow these decisions:
[a report hides the idle notice](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/0048-quiet-agents-report-received-rule.md),
[only an answered turn names agents](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/0049-quiet-agents-nudges-only-after-an-answered-turn.md),
[each agent is named once](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-15-bbs-quiet-agents-names-agents-once.md),
[the reminder goes in with the next message](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-15-bbs-reminder-rides-next-message.md),
[a waiting agent is not idle](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-15-bbs-waiting-agents-are-not-idle.md),
[you can mute an agent](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-15-bbs-person-mutes-kept-agents.md),
[ended agents are not named](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-07-bbs-no-stop-prompt-for-ended-agents.md) and
[task notices pass as they came](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-07-bbs-task-notices-left-alone.md).
