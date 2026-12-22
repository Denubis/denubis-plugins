# Outcome 10: the record keeps only what something reads

Part of [the plan](index.md). Its own release, before outcome 4. Branch
`supervision-lean-record`, cut from the tip of `supervision-restructure`, which carries only
plan changes.

**Goal.** Brian, 2026-12-23: "um, yeah, that's not ok, 560MB of write once read never is just
bloat. Fix all of that shit."
(`ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:0a3bc989-b1fc-4fdc-b8a2-480f6dac5da5`)

Everything the supervision service stores has code that reads it, and is deleted once nothing
can read it any more. The database starts afresh.

## What is there now

Measured on the live database on 2026-12-23, read only.

| What | Rows | Size | Who reads it |
|---|---|---|---|
| Output of every Claude tool call (`tool_response`) | 53,519 | 688 MB as text, nearly all of the table's 561 MB on disk | `supervision_inspect`, `supervision_tail` and `inspect --json` returned whole rows, so a supervisor was shown it. No code used it |
| Input of every Claude tool call (`tool_input` on `completion`) | 53,519 | 44 MB as text | The same three commands showed it. No code used it |
| Last message of a turn (`last_assistant_message` on `stop`) | 3,110 | 3 MB | The same three commands show it for a supervised session. No code uses it |
| Everything else in the database | | About 2 MB | Links, grants, dispatches, returns, sessions |

- **Where it comes from.** `hooks/supervision-claude.py` maps `PostToolUse` to `completion` and
  `PostToolUseFailure` to `error`, copies ten fields of the payload, and sends them for every
  tool call in every Claude session. 97% of those rows came from sessions with no supervisor.
- **What the call is for.** `_post_record_event_side_effects` (`service.py:4366`) uses it to
  release a permission request that was answered in the pane
  ([ADR 0012](../../architecture/decisions/0012-approvals-answerable-from-the-surface-and-the-pane.md)).
  That needs to know which session made the call, and nothing else.
- **Why it matters beyond size.** The rows hold the text of files and command output from 368
  folders, so anything secret that a session printed is in there too.
- **Test copies.** Five schemas from old live tests and one rehearsal are still in the live
  database.

## Work

Each step is its own commit, and each change of behaviour starts with a failing test.

1. **Tool calls are a signal, not a record.** A Claude `completion` or `error` from a tool call
   releases a held request and stores no row. The hook sends only what identifies the session.
   The service must also discard the payload itself, because sessions keep running the
   installed hook until the plugin is refreshed.
2. **Every stored field has a reader.** Trace each column, and each key in `payload_json` for
   each kind of event and each producer (Claude, Codex, Antigravity, adapters, offers,
   reviews), to the code that reads it back. Put the table in the worklog. Stop storing what
   has none. Fields a supervisor is shown count as read: say where they are shown.
3. **Sessions nobody supervises.** The only known reader of their events is the wait for a
   session's next stop (`wait_presence_event`, used by `experiments/voice-bridge`). Store what
   that wait needs, and nothing more.
4. **Old events go.** The service deletes an event 7 days after its link or session ended,
   both when it starts and while it runs for weeks. Review results stay, because
   `supervision_review_result` promises them after the pane is gone, and so does the approval
   log. Other tables stay as they are: two weeks of them come to about 2 MB.
5. **One creation script.** Brian, 2026-12-23: "Do we need any historical data? If not, then we
   wipe as part of migration?"
   (`ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:9a3772c7-3307-4834-9ee4-063c1e1d0109`).
   Nothing needs it: a restart of the service already ends every link.
   - One migration creates everything migrations 1 to 3 add up to, less any column step 2 found
     no reader for, with its allowed values written in its own text. Any later change is a new
     migration.
   - Migrations 1 to 3 go, and so does what exists only to repair old rows: ending old
     presences, watching tmux while migrating, `PresenceEnd`, and their tests.
   - Number it 4. A database at 1 to 3 is then refused at start, as an unknown version is now,
     and the message names the rebuild steps in the README.
   - The README gives those steps, using PostgreSQL's own commands: stop the service, save the
     small tables with `pg_dump --exclude-table-data='*.events'`, drop the database, create it
     again for the same owner, run `supervision-migrate`. The saved file leaves the events out,
     because they hold other projects' text. The package gets no code that drops a database.
6. **Live tests clean up after themselves.** Find why `sup_live_matrix_*` and `sup_live_step3`
   were left behind, and make a failed or interrupted run remove its schema. The rebuild
   removes the ones there now.
7. **Decision record.** `2026-12-23-bbs-the-record-keeps-only-what-something-reads.md`: what is
   stored, for how long, and Brian's words above. Link it from the decision index.

## Left alone

- The hook still runs after every tool call, as it does now. Only what it sends changes.
- What a supervisor sees of a Claude worker through `inspect` and `tail` loses the list of tool
  calls. `workers` and `inspect` show the worker's state instead: running, idle or waiting, read
  from Claude when the supervisor asks, and not stored.

## Shows it works

- **Growth.** Through the real hook and a private service on PostgreSQL: 100 tool calls that
  each return 100 KB add no row, for a supervised session and for one with no supervisor. The
  same payload from the old hook adds none either.
- **Permission requests.** A request answered in the pane is still released, by success and by
  failure of the tool, in the existing tests and in one live run.
- **Same database.** Before the old migrations go, compare a schema built by the new script with
  one built by migrations 1 to 3: tables, columns, checks, keys, indexes and grants. The only
  differences are the columns step 2 removed.
- **New values need a migration.** A PostgreSQL test checks that a new database allows exactly
  the values in `schema.py`'s lists.
- **Rebuild.** The README steps are rehearsed on a throwaway database.
- **Nothing else changed.** All supervision tests, the voice-bridge tests and permission-queue's
  own suite pass, as the index sets out. The wire contract is unchanged, or each difference is
  explained in the worklog.

**What a person needs to judge:** nothing. The live rebuild needs Brian's go-ahead.
