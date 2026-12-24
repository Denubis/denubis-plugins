# ADR 2026-12-23-bbs-the-record-keeps-only-what-something-reads — The supervision record keeps only what something reads, and drops events a week after nothing can wait for them

**Status:** Accepted (2026-12-23). Records two human rulings. Applies to the `agent_record`
database of [ADR 0026](0026-the-record-lives-in-its-own-database-agent-record-with-three-roles.md).
Mail has its own tables and times. The events table holds no mail
([ADR 2026-12-24, mail](2026-12-24-bbs-mail-between-sessions.md)).

## Authority evidence

Claude Code session `360d1dac-28fc-42b8-9d48-db649f5eaecf`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl`,
both human:

- Line 13792, record `0a3bc989-b1fc-4fdc-b8a2-480f6dac5da5` (2026-12-22T22:47:15Z): "um, yeah,
  that's not ok, 560MB of write once read never is just bloat. Fix all of that shit."
- Line 13613, record `9a3772c7-3307-4834-9ee4-063c1e1d0109` (2026-12-22T22:43:39Z): "Do we need
  any historical data? If not, then we wipe as part of migration?"

```sh
sed -n '13613p;13792p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl
```

## Context

On 2026-12-23 the `events` table took 561 MB on disk. Nearly all of it was the output of 53,519
Claude tool calls, 97 per cent of them from sessions that nobody supervised. No code used that
output. It also held the text of files and commands from 368 folders, so anything secret that a
session printed was in there too. Nothing ever deleted an event. The other tables came to about
2 MB.

## Decision

1. Everything the supervision service stores has code that reads it. A field shown to a
   supervisor counts as read.
2. Events are kept as follows:

| Event | Stored | Kept for |
|---|---|---|
| A Claude tool call, supervised or not | Nothing. It releases a permission request that was answered in the pane | Not kept |
| Any other event of a supervised session | The event and its text | 7 days after the link or the session ends |
| A stop or an error of an unsupervised session | That it happened, without its text, for `wait_presence_event` | 7 days after the session ends |
| Any other event of an unsupervised session | Nothing. A waiting caller still wakes | Not kept |
| The notice to a supervisor that an unbound review has finished | The event, naming the review | 7 days after the supervisor's session ends |
| A bound review's start and result | The event and its text, for `supervision_review_result` | Always |

3. Sessions, links, grants, dispatches, returns and the approval log are always kept.
4. One creation script builds the database, and its allowed values are written in its own text. A
   later change of any kind is a new migration.
5. A record built by the three migrations before that script is not upgraded. It is dropped and
   built again, by steps in the plugin's README that save every table except the events first.

These readings are the assistant's: the seven days, the exceptions for review results and the
approval log, and saving the small tables before the rebuild. Brian gave the principle and asked
whether the old rows were needed. A restart ends every link, so what the old rows can still
answer is `supervision_inspect` on an ended link and `supervision_review_result` for a past
review. The rebuild gives up both.

## Consequences

- `supervision_inspect` and `supervision_tail` no longer list a Claude worker's tool calls.
  `workers` and `inspect` show whether the worker is running, idle or waiting, read from Claude
  when the supervisor asks and not stored.
- The service discards tool output that a hook sends, because a session keeps running the hook it
  started with.
- A wake that nobody collected is deleted with the other events of its link.
- The package holds no code that drops a database.
- Adding an allowed value to a list in `schema.py` without a migration fails a PostgreSQL test.
