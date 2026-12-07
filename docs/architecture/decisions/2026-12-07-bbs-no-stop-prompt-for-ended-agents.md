# ADR 2026-12-07-bbs-no-stop-prompt-for-ended-agents — quiet-agents' reminder names no agent that has already ended, and its standing texts except one

**Status:** Accepted (2026-12-07). Records a human ruling given with hesitation ("I don't
know? but yes, …"). Applied in `denubis-hook-quiet-agents` 0.1.5, beside ADR
2026-12-07-bbs-repeated-task-notices-pass. It narrows which agents the end-of-turn
reminder names. ADR 2026-11-15-bbs-quiet-agents-names-agents-once, ADR
2026-11-15-bbs-reminder-rides-next-message, ADR 2026-11-15-bbs-person-mutes-kept-agents,
ADR 2026-11-15-bbs-waiting-agents-are-not-idle and ADR 0049 still hold.

## Authority evidence

Claude Code session `f123b768-548d-4d79-bb62-69648bff76cf`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f123b768-548d-4d79-bb62-69648bff76cf.jsonl`.
Times are UTC on 2026-12-07.

- Line 483, human, record `13125ea6-478e-4b13-8dc2-920d10c09602` (00:54:53.041Z). The
  record opens with the question the assistant asked through the question zone, quoted
  with `>`, and then the person's answer. The context, then the question:

  > Your quiet-agents plugin tells Claude to stop an agent with the stop tool whenever that agent reports its task complete. A one-shot background agent has already ended by the time its report arrives, so the stop attempt fails with the red "Task … is not running (status: completed)" error you just pasted. Only teammates that stay idle after reporting can actually be stopped. I can have the plugin's wording changed so Claude stops only agents that are still idle and leaves already-completed ones alone, as part of the same uncommitted 0.1.5 change. If you say no, the wording stays and that error keeps appearing after every finished background agent.
  >
  > Should the quiet-agents wording be changed so Claude no longer tries to stop a background agent that has already completed?

  The answer, verbatim: "I don't know? but yes, if we can avoid this double-thing so the
  alert ... knows if it's gone or not?"

Exact raw resolver:

```sh
sed -n '483p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f123b768-548d-4d79-bb62-69648bff76cf.jsonl
```

The answer opens "I don't know?": the person was unsure, and said yes on a condition, that
the alert "knows if it's gone or not". What "this double-thing" refers to is not said, and
this record does not read it.

The assistant's reading, not the person's words: the prompt to stop an agent goes by the
agent's live status from `$.agent.list()`, so an agent that has already ended is never
named for a stop, and one that can still be stopped still is. The choices under
"Decision" marked as the assistant's are further readings, not the person's words either.

## Context

`AgentStatus`, as Claude Code 2.1.327's declarations document it (the installed build is
2.1.332, whose declarations were not on disk): "`pending` (not started), `running` a turn,
`waiting` (held), `idle` (between turns, until a message wakes it), or ended. … Ended is
`completed`, `failed` or `killed` (stopped); a message may yet resume one, under the same
id." `AgentInfo.taskStatus`: "A subagent that ended its turn is `completed` here whatever
still holds it, and a teammate between turns `running`." `PromptSubmitInput` carries no
agent or task id, and the types document no text framing for a notice.

The transcripts under `~/.claude/projects` were scanned on 2026-12-07 (12,489 files, each
TaskStop call matched to its result). Which statuses TaskStop acts on:

| Listed status | TaskStop | Evidence |
|---|---|---|
| `completed` | refuses | observed: "is not running (status: completed)" as TaskStop's answer about a hundred times, most on agent ids. Two later recounts of TaskStop results alone gave 93 (74 on agent ids) and 102 (83 on agent-shaped ids); their methods differ and the exact figure is unsettled. A first count of 154 (127 on agent ids) also took in that text quoted in other tools' output and is wrong. TaskStop also answered "No task found with ID" 106 times by one recount, a failure this record does not address. The word is TaskStop's own, and the listed word at the moment of a stop is not in the transcripts. Documented: the task status is the listed status before it tells `waiting` and `idle` apart |
| `failed` | refuses | documented as ended; the refusal is observed only on shell tasks (3) |
| `killed` | refuses | documented as ended; the refusal is observed only on shell tasks (6) |
| `idle` | acts | observed for teammates: 1,516 stops of `in_process_teammate` tasks succeeded, one checked by hand an hour and a half after the teammate's report; the listed word at the moment of a stop is not in the transcripts. Documented: a teammate between turns is `idle`, its task `running` |
| `running` | acts | observed for agents not ended: 51 stops of `local_agent` tasks succeeded; the listed word is not recorded |
| `waiting`, `pending` | not known | no evidence; the plugin names neither |

No other status appeared in the error. The hand-checked stop: teammate `wt-export`
reported at 2026-08-07T01:05:57Z and TaskStop on it succeeded at 02:32:32Z (session
`7636818f-1d5c-4d3f-946e-ef420ffec7ca` under `-home-brian-people-Brian-PromptGrimoireTool`,
lines 4444 and 4873-4875).

The plugin caused the refusals twice. On 2026-11-08 the reminder named question-zone's
finished checkers (recorded in `register.tsx`; 0.1.2 then left out agents a plugin
started). On 2026-12-07, in the session above, a background agent's task notification
(line 382, 00:49:19.779Z) read `<status>completed</status>`; the plugin's framing context
beside it (line 383) said to stop a finished agent with TaskStop; the model's TaskStop on it
(00:49:23.025Z) answered "Task ad0d95471f1202093 is not running (status: completed)"
(line 396, 00:49:23.028Z). The end-of-turn reminder named completed and failed agents for
a stop in the same way, by the plugin's tests.

## Decision

1. An agent Claude Code lists as `completed`, `failed` or `killed`, the documented ended
   set, has ended, and the reminder below does not name it for a stop. `failed` and
   `killed` are in the set on the documentation alone, since the refusal has been seen
   only on shell tasks: a stop not shown to work is not asked for.
2. The end-of-turn reminder names only agents not listed as ended, at a turn end and again
   as it rides. Its text says "idle agents" where it said "idle or finished agents".
   Leaving an ended agent out of the reminder, rather than naming it with no stop, is the
   assistant's choice; the question's context offered to leave "already-completed ones
   alone".
3. The framing context beside an agent notice that arrives as a prompt cannot tell which
   agent the notice is about. It now says to stop the agent unless it has already ended,
   which its notification reports as completed, failed or killed. It does not consult the
   live list: the list cannot say which agent the notice is about, and the notice shows its
   status to the model. The system-prompt section says the same in its first sentence.
   Both are the assistant's choices.
4. `/tidy` and the status line are unchanged. Neither puts a prompt to stop before the
   model: `/tidy` is the person's command and calls TaskStop itself, and the status line
   counts the done and failed agents.

## Consequences

- Applied in `plugins/denubis-hook-quiet-agents/hooks/register.tsx` (`ENDED`, `hasEnded`,
  `isToName`, `NOTICE_CONTEXT`, `TIDY_SECTION`, `reminderText`).
- The prefix on a teammate's idle notice is unchanged, and still asks for a stop whatever
  the teammate's listed status: an idle notice arriving after its teammate is listed as
  ended has not been observed.
- A completed or failed agent is no longer named in the reminder at all. Its own
  completion notice still reaches the model, and the status line still counts it.
- An agent named while idle that ends before the reminder rides waits in the reminder's
  note, unnamed, until the main conversation messages it or it leaves the list.
- `/tidy` still calls TaskStop on completed and failed agents; by its code an error answer
  lists such an agent as failed. That has not been seen live.
- Established by the plugin's tests. Not yet observed live.
