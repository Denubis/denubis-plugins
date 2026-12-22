# ADR 2026-12-22-bbs-compact-nag-follows-the-real-compaction-point — compact-nag times its notes from the point at which Claude Code really compacts, and the handover covers documentation, decision records, todo, the one open-questions file and worklog

**Status:** Accepted (2026-12-22). Records three human messages. Replaces the 40% and 50%
figures of ADR 2026-11-10-bbs-compact-nag-leaves-engine-threshold, which stands for
everything else. The 45,000-token lead (decision 2) is the supervising session's choice
under Brian's "or whatever is apt".

## Authority evidence

Claude Code session `360d1dac-28fc-42b8-9d48-db649f5eaecf`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl`.
Times are UTC on 2026-12-22. Brian, verbatim:

Line 2704, `attachment` record `589ea2c6-a4a4-4a02-afb8-8b02119582c1`, a `queued_command`
with origin `human` (00:37:26.046Z):

> oh, and we need to tune the auto compact to go at like 380, since the context window setting has been dropped to 400. Part of that should also be maintaining documentation, ADRs, todo, open questions (Which should exist only once, and only hold open questions, answered ones go to ADRs or documentation) and worklog.

Line 4365, `user` record `e907f753-18a4-4192-80b4-0ea3c3785c27` (01:09:34.116Z):

> right, ... 20k under the auto-compact

Line 4398, `attachment` record `504f0d4d-592f-4273-a422-97a5bb66664f`, a `queued_command`
with origin `human` (01:09:47.561Z). It holds the question, "May I add the setting to your
global Claude Code settings that makes sessions compact at 380,000 tokens?", then his
answer:

> no, just... we should do the proper work at 20k under or whatever is apt

Exact raw resolver:

```sh
sed -n '2704p;4365p;4398p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl
```

So a session hands over shortly before Claude Code's own point, and that point is not moved
to 380,000. Reading the messages as replacing the 40% and 50% figures is the supervising
session's.

## Context

The mod noted a session at 40% of its model's window, 400,000 tokens of 1,000,000. From
11 December 2026 Claude Code compacted these sessions by itself at about 367,000 tokens,
so the note never came: compactions carried a generic summary and no handover.

Observed in build 2.1.354 on 2026-12-22, with a probe mod logging
`$.session.usage({ breakdown: 'summary' })` under `claude -p`, and the `effectiveWindow`
line of its debug log:

| Settings | Window (`rawMaxTokens`) | `autocompactSource` | Claude Code compacts at (`autoCompactThreshold`) |
| --- | --- | --- | --- |
| Brian's own | 400,000 | `experiment` | 367,000 |
| `autoCompactWindow: 413000` | 413,000 | `settings` | 380,000 |
| `autoCompactWindow: 1000000` | 1,000,000 | `settings` | 967,000 |
| `autoCompactWindow: 100000` | 100,000 | `settings` | 67,000 |
| `autoCompactEnabled: false` | 1,000,000 | `auto` | none reported |

- The 400,000 is an experiment in Claude Code, not a setting of Brian's. It can change
  without notice.
- The experiment is not known when a session starts: `session.start` reported 967,000 and
  the first request 367,000 in the same session.
- The breakdown sends no request. It took 7 to 13 ms on a 380,000-token conversation.
- It reports the main conversation's point only. A subagent whose file sets
  `autoCompactWindow: 500000` got `effectiveWindow=380000` under Brian's settings, the
  same as a built-in agent type, and `480000` against `980000` when the session's window
  was 1,000,000.

From this machine's transcripts since 2026-11-10:

- 348 main-session handovers went from the first note to `ready_to_compact` in 9,302
  tokens at the median, 25,756 at the 90th percentile and 35,308 at the 95th.
- Replaying the token counts of about 570 real main-session cycles against a point of
  367,000, and pairing each with each past handover, gives the share of handovers that
  would have finished before Claude Code compacted:

  | Lead | As they were | Half as long again | Twice as long |
  | --- | --- | --- | --- |
  | 20,000 | 70% | 51% | 42% |
  | 30,000 | 87% | 74% | 60% |
  | 40,000 | 94% | 87% | 77% |
  | 45,000 | 96% | 90% | 82% |
  | 50,000 | 97% | 93% | 86% |
  | 60,000 | 98% | 95% | 91% |

- Claude Code often writes its summary ahead of time: 294 of 357 automatic compactions
  without a brief were marked `precomputed`. None of the 376 compactions that carried a
  brief was, so a brief written close to the point is still used.

Method, rerunnable from the transcripts: a cycle ends at each `compact_boundary` row. Its
fills are the token counts of its assistant rows (input, cache and output). A handover runs
from the first compact-nag note to the call of `ready_to_compact`.

## Decision

1. The mod asks Claude Code where it will compact, at a conversation's first request in
   each cycle and again after every 10,000 tokens of growth, and times its notes from the
   answer.
2. The first note comes 45,000 tokens before that point. Another follows at each further
   quarter of that lead. In its second half the note is urgent, and each stop of the main
   session leaves one. Where a quarter of the point is less than 45,000, the lead is that
   quarter. With Brian's window the first note comes at 322,000 tokens and the urgent
   stage starts at 344,500. The supervising session chose 45,000 because three in ten past
   handovers would not have finished within the 20,000 Brian named; the urgent stage, 22,500
   tokens before the point, is close to his figure.
3. When Claude Code reports no point (automatic compaction is off, or the figure is
   missing), the mod places it 33,000 tokens under the window, where every reported point
   lay.
4. A subagent's point is taken as no later than 467,000 tokens, where one of this
   repository's agent types compacts when the session's window is larger.
5. The note asks the main session to bring up to date, where its work changed them: the
   documentation; decision records for rulings already made; the todo and plan; the one
   open-questions file, holding open questions only (ADRs 0008 and 0044); and its worklog.
   What needs the person's approval is written as a proposal or an open question, not
   applied.
6. A subagent is asked to finish and report. If it must go on, it updates the files its
   task gave it and its own worklog. It adds any question for the person to the one
   open-questions file, as ADRs 0005 and 0041 require, and names it in its report; whoever
   dispatched it checks that question for an existing answer (ADR 0041). Its report also
   carries, for the dispatcher to record, rulings, any listed question it found already
   answered, and other documentation.

## Consequences

- Applied in `denubis-hook-compact-nag` 0.2.0. Its tests fail if the first note would come
  after Claude Code's point, for windows of 400,000 and 1,000,000 tokens.
- A median past handover from the first note puts the mod's own compaction near 336,000
  tokens under Brian's window. Claude Code's own point stays at 367,000 there, or wherever
  Claude Code moves it, and the notes follow it: Brian declined `autoCompactWindow: 413000`
  in his global settings, which would have made it 380,000.
- When the breakdown is missing altogether and Claude Code compacts below the model's
  window, the notes come too late, as they did before. `/compact-nag` marks a point the mod
  placed itself as estimated.
- In a window near the 100,000-token minimum, a session whose starting context already
  passes the first note's point is noted at its first request in every cycle.
- `autoCompactWindow: 500000` in the agent files changes nothing while the session's window
  is 400,000 (ADR 2026-11-10-bbs-own-agents-compact-at-half).
- The wording of the notes is judged by review and live use. On 2026-12-22, in a throwaway
  repository with a 100,000-token window, a main session noted at 53,000 tokens did all
  five items and called `ready_to_compact` at 61,000, before Claude Code's point of 67,000.
  A subagent noted at 54,000 did the same within its own files. Neither of its two
  automatic compactions was precomputed, and their summaries kept what its briefs asked
  for. Its final report did not say that an answered question was still listed as open, so
  the subagent's note asks for that. The note has not been run live with that request, nor
  with the request to file its own questions.
