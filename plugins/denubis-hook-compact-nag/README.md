# compact-nag

A Claude Code mod (a plugin built from a hooks module). When a session's context fills,
it has the session hand over: save its state, write the brief for its own compaction
summary, and only then compact.

## The problem

A conversation compacts when it reaches Claude Code's threshold, often in the middle of
work, using a generic summary. Subagents can grow very large before they reach it. What
the session knew but had not written down is lost.

## What it does

**45,000 tokens before Claude Code would compact the session by itself**, a note goes into
the conversation, and again at each further quarter of that lead. It tells the session to
finish the step it is on, start nothing new, and bring up to date what its work changed:

1. the documentation its changes affect;
2. decision records, for rulings the person has already made;
3. the todo and any plan;
4. the project's one open-questions file, which holds only questions still open: an answered
   one moves to a decision record or the document that owns the fact, and no second list is
   kept in a todo, worklog or worktree;
5. its worklog in the main checkout's notes directory: what it did, the evidence, the exact
   next step.

What needs the person's approval is written as a proposal or an open question, not applied.
The session then calls `ready_to_compact`
(`mcp__denubis-hook-compact-nag__ready_to_compact`).

**The timing follows Claude Code's own compaction point**, whatever sets it: a setting, the
model, or an experiment. The mod asks for that point at a conversation's first request and
again after every 10,000 tokens of growth. Asking sends no request. In a small window the
lead is a quarter of the point. For example:

| Compaction window | Claude Code compacts at | First note | Urgent from |
| --- | --- | --- | --- |
| 100,000 | 67,000 | 50,250 | 58,625 |
| 400,000 | 367,000 | 322,000 | 344,500 |
| 1,000,000 | 967,000 | 922,000 | 944,500 |

With automatic compaction off, or no point reported, the mod places the point 33,000 tokens
under the window.

**`ready_to_compact`** takes a `brief`, the session's own instructions for its compaction
summary, and `saved`, the paths of the handover files it updated. The tool refuses a
missing file, or one that has not changed since the first note of this cycle, and says
which. When it accepts, the main session compacts as soon as that turn ends. The
instructions are the brief, followed by a line telling the session to re-read the saved
files first. The acceptance also tells the session to end its reply by saying it is being
compacted at its own request and will carry on by itself, so nobody needs to nudge it.
For a worker in its own pane, that reply is what Claude Code's idle notice carries to the
supervising session, which otherwise reads the compaction as a pause.

**After that compaction** the mod submits a prompt, so the session carries on without
waiting for the person. The prompt tells it to re-read its saved files and take the
next step they name, or to say what it needs and stop if that step waits on the person.
It quotes the session's brief and its reply at the end of the turn in which it said it
was ready, even if the compaction ran a turn or more later. The prompt goes out 2 seconds
after the compaction, and only if no turn has begun since the compaction returned to the
mod: a message already waiting
when the compaction ends (a supervisor's, say) takes the next turn, and the session
carries on from that instead. No prompt follows a compaction that was refused, or one
the session did not ask for (`/compact`, Claude Code's own).

**In the second half of the lead** the note is urgent. The main session is still never
compacted unless it said it is ready: each of its stops leaves an urgent note instead,
which it reads at its next turn.

**Subagents** are noted at the same points, in their own conversation. The note asks a
subagent to finish and report back. If it must go on, it brings the files its task gave it
and its own worklog up to date, and adds any question for the person to the open-questions
file. Its report names that question, and carries rulings, any listed question it found
already answered, and other documentation. The main conversation gets a one-line notice
naming the subagent, so whoever dispatched it can tell it to finish, can record what it
reports, and can check a question it filed for an existing answer. A mod cannot compact a
subagent on request, so a subagent compacts only at Claude Code's own threshold. If it
called `ready_to_compact`, its brief is used then.

**Every compaction** of a conversation that saved a brief carries that brief. This
includes `/compact`, where the person's own text comes first, and Claude Code's automatic
compaction. A compaction that goes ahead starts a new cycle for that conversation.

**`/compact-nag`** lists each conversation's last context fill, the point where Claude Code
compacts it (marked when it is the mod's estimate), and whether it has been nagged or is
ready, with its saved files.

The mod does not change Claude Code's own compaction threshold
(`autoCompactWindow`, `CLAUDE_CODE_AUTO_COMPACT_WINDOW`).

## Rulings

- [ADR 2026-11-10-bbs-pre-compaction-worklog-needs-no-approval](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-10-bbs-pre-compaction-worklog-needs-no-approval.md):
  a session may write its own worklog before it compacts, without asking first.
- [ADR 2026-11-10-bbs-compact-nag-leaves-engine-threshold](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-10-bbs-compact-nag-leaves-engine-threshold.md):
  no change to Claude Code's threshold, compaction only when the session is ready, and an
  urgent note at each stop once compaction is close.
- [ADR 2026-12-22-bbs-compact-nag-follows-the-real-compaction-point](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-22-bbs-compact-nag-follows-the-real-compaction-point.md):
  the notes follow Claude Code's own compaction point, with the evidence for the lead, and
  what the handover covers.
- [ADR 0005](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/0005-questions-are-durable-tickets-in-notes.md)
  and [ADR 0041](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/0041-the-prompt-exchange-is-the-record-not-a-directory-telemetry-comes-from-hooks-and-askuserquestion-is-denied-with-questions-living-in-open-questions.md):
  a subagent files its own questions, and whoever dispatched it checks each for an existing
  answer.
- [ADR 2026-11-16-bbs-compact-nag-resumes-after-its-compaction](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-16-bbs-compact-nag-resumes-after-its-compaction.md):
  after its own compaction the mod starts the next turn, quoting the session's brief and
  its handover reply.
- [ADR 2026-11-24-bbs-compact-nag-compaction-is-not-a-pause](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-24-bbs-compact-nag-compaction-is-not-a-pause.md):
  a worker's handover reply says it will carry on by itself, and no resume prompt is sent
  once another turn has begun.

## Limits

- Context fill is measured after each model request: its input, cache and output tokens. A
  tool result that arrives after it is not counted until the next request, so one very large
  result can take a session past Claude Code's point before it reads a note.
- Claude Code reports only the main conversation's compaction point. A subagent is timed
  from that, and from 467,000 tokens at the latest, where this repository's own agent types
  compact when the session's window is larger. A subagent whose model has a smaller window
  than the session's compaction window is noted too late.
- If Claude Code gives no breakdown at all while compacting below the model's window, the
  notes come too late.
- In a window near the 100,000-token minimum, a session whose starting context is already
  past the first note's point is noted at once in every cycle.
- The lead and the intervals are constants in `hooks/register.ts`, not settings.
- Without `ready_to_compact`, the only compaction is Claude Code's own.
- The reply line is an instruction to the model: it works only as far as the session
  writes it and the supervisor heeds it.
- The resume is held back only by a turn that begins after the compaction returns to the
  mod. A waiting message whose turn begins before that, which the transcripts cannot rule
  out, still has the resume arrive after its turn, late, as in 0.1.1.
- A message queued ahead of the resume whose turn begins more than 2 seconds after the
  compaction still overtakes it.

## Tests

`claude plugin test plugins/denubis-hook-compact-nag` runs `tests/compact-nag.test.ts`
against a stand-in engine with a mocked clock, which reports a compaction point 33,000
tokens under the window a test sets, or a point the test sets itself. The stand-in holds a
plugin's prompt while a main turn runs or a message taken ahead of it waits, and starts
that message's turn after the compaction has returned to the mod. The wording the mod
gives the model is judged by review and live use, not by these tests.
