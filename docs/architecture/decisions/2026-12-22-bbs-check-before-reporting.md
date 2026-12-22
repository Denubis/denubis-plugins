# ADR 2026-12-22-bbs-check-before-reporting — An agent checks what can be checked before it reports, and says why beside any claim it could not check

**Status:** Accepted (2026-12-22). Records two human rulings.

## Authority evidence

Claude Code session `360d1dac-28fc-42b8-9d48-db649f5eaecf`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl`.

Line 9778, human (a `queued_command` attachment), record
`8c4af950-be7d-4ec4-816e-491d06522887` (2026-12-22T09:29:31.177Z). He was asked "Should I
add these instructions to the judgement agent?" The instructions ended: "use the epistemic
humility skill when writing up, with the answer first, then the evidence, then what was not
checked." Brian, verbatim:

> yes -- except "what was not checked" is a fucking horrible cop out. I hate it so much when
> those responses are here. If it's checkable, check it, if it's not checkable say why. And
> go find out what's causing that horrible piety of "oh here's what I didn't do" and all the
> fucking hedging. Like "I didn't read a thing" is not a good thing for me to read ever the
> whole point is to cite sources.

Line 10186, human, record `6683c08a-968c-407c-824e-8326bfd22849`
(2026-12-22T09:36:14.077Z), verbatim:

> right, let's go revise them. If the what I didn't do list involved checking files or
> cross-referencing things, then it should be done. All the not-done pieties are so
> frustrating because it's just a lack of being systematic... go do a search on that phrase?

```sh
sed -n '9778p;10186p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl
```

## Where the habit came from

**Two sentences in the global instructions.** `~/.claude-sync` records when each went in:

- 14 September 2026, commit `9774fc6`, in the rules for dispatched agents: "report what could
  not be checked rather than inferring it".
- 24 September 2026, commit `3f0b875`: "Say exactly what remains unchecked and stop work that
  depends on an unresolved fact".

On 2026-12-22 a script read the Claude Code transcripts on this machine that had changed
since 15 July 2026. It counted the assistant messages of 600 characters or more, and how many
of them had a line that opens with words such as "Not checked", "Unverified" or "I did not
check". One such sentence is enough to count, so a match is a line and not always a list.

Before the first sentence went in, 1.8% of the Opus messages counted had such a line. In the
week it went in, 40% did, and from the week after the second, 39%.

| Period (2026) | Model | Messages | With such a line |
|---|---|---|---|
| 20 July to 13 September | Opus 5 | 3,442 | 61 (1.8%) |
| 14 to 20 September | Opus 5 | 42 | 17 (40%) |
| 21 to 27 September | Opus 5.5 | 76 | 0 |
| 28 September to 20 October | Opus 5.5 | 327 | 129 (39%) |
| 28 September to 20 October | Fable 5.1 | 1,426 | 43 (3%) |

The table adds up weekly counts, and leaves out any week in which a model wrote fewer than 40
such messages. The transcript cited above holds the method at line 10424 (record
`0bbe59fb-3622-4a09-a888-d17bcb6e6d1e`) and the weekly output at line 10428 (record
`d302af8b-341e-4a2a-872d-5b9f566be1a6`).

The timing does not prove the cause. The Opus release changed in the same weeks, Opus 5.5 had
no such line in the week of 21 September although the first sentence was already in place,
and Fable had the same instructions at 3%.

**The same request throughout this repository.** At commit `46000860` the shared global
instructions told sessions to keep "unverified inferences, and genuine blockers" distinct
from verified observations, the Codex ones asked for "remaining unchecked items", and the
standing rules copied into every worker's brief ended "Say what you left unchecked." The
`general-purpose` and `deep-judgment` agents, the `epistemic-humility` and `paper-review`
skills, and eleven files of `denubis-plan-and-execute` asked for the same in other words.

Many of those files already required checks before a report. At that commit
`plugins/denubis-plan-and-execute/skills/coding-verify/SKILL.md` said "A worker runs these
checks on its own work while it works and before it reports" (line 9), and then asked the
report for "any unverified boundary" (lines 95-96). None of the files told the agent to go
back over what was left and check what it still could.

**Most of the listed work could have been done.** The session that ran the search (same
transcript, line 10491, record `b84c5ebb-e386-4edb-9363-75bb3b393041`) classified by hand a
random sample of 100 items from such lines, and from the lists under them, from September
onwards. Of these, 29 were not omissions. Of the other 71, 26 needed only reading or
cross-referencing, 27 needed a command, a test or a look-up, and 18 could not be done from
there, because they needed Brian or a live or paid service, or the brief ruled them out.

## Decision

1. Before it writes a report, an agent goes through the claims the report will make, finds
   the file, cross-reference or command each one depends on, and does every one it can. It
   reads every file it can open and follows every cross-reference it can reach: whatever it
   could still check is work to finish, not an entry for a "not checked" list.
2. Each claim carries its source: file and line, quotation, or command and result.
3. If something cannot be checked, the report says why, and what would settle it, beside the
   claim it affects.
4. A report has no closing list of what was not done or not read, and no general hedging.

These readings are the assistant's:

- No instruction asks for a list, section or heading of what was not done, even a limited
  one, because asking for one invites it.
- An inference is still named as one, once, where it is made.
- A test that was not run because it needs the human's permission or a live system has a
  reason, which goes beside the claim.
- A state that a tool or register records, such as `unverified` for a quotation in the
  bibliography skill, is data and stays. So does the uncertainty that academic writing has to
  report.
- A reviewer still claims no more than it looked at. It gives the scope of a review as what
  it examined.

## Consequences

- `denubis-extending-agents:epistemic-humility` states the rule in full. It already governs
  every presentation of results, and it has no byte limit, unlike the global instruction
  files. Other instructions state only the part they need.
- The `deep-judgment` agent carries the instructions Brian approved in the same answer, which
  now end "If something could not be checked, say why."
- `docs/review-rubrics/instruction-control.md` has reviewers look for instructions that ask
  for a list of what was not checked.
- The skill's announcement that it is in use stays. Brian asked for it on 2026-07-09, in
  record `231ee8e2-ec1f-4abf-b372-5209d04be577`: "I think I need a callout of "I'm using the
  epistemic humility skill to temper my language." Just so we know it's done?"

  ```sh
  sed -n '360p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins--worktrees-skill-skills-upstream-sync/06fcb04f-2e58-48a4-a3db-faded772032e.jsonl
  ```
- The live global instruction files take the rule only when
  `instructions/build_instructions.py --install` runs.
