# Crash-recovery database

`scripts/crash_recovery/src/crash_recovery/db.py` is the authority for the schema: its DDL
constants define the tables, columns, and allowed values. This page records the reasons
and rules that the DDL cannot show.

The database holds the state of Claude Code sessions across scans. It is the source of
truth, and `~/llm-resume.md` is a view regenerated from it.

## Tables

- **`sessions`** has one row per session UUID. `uuid` is declared `NOT NULL` explicitly
  because SQLite does not enforce that on a `TEXT PRIMARY KEY`. `pane_title` and
  `last_substantive` are display fields and are `NULL` on rows older than those columns.
- **`scan_runs`** has one row per scan.
- **`classification_history`** gains a row only when a session's classification or reason
  changes, and at most one per session per scan. Two markers can resolve to one session,
  so `scan.py::_walk_sessions` removes duplicates by UUID before the write. It keeps the
  strongest match, then a live process over a dead one, then the first marker path.
- **`uncorrelated_markers`** holds markers from abnormal exits that match no session. Each
  scan deletes the table's rows and inserts the current set in the same transaction. A
  marker whose process is alive on the current boot is a running session whose transcript
  has not been found yet, so it is left out.

## Relationships

- Deleting a session deletes its history (`ON DELETE CASCADE`). `prune` relies on this and
  issues no separate delete.
- A scan run with history cannot be deleted (`ON DELETE RESTRICT`). Nothing deletes scan
  runs today, and a future retention feature would have to deal with their history first.

SQLite enforces foreign keys only on a connection that sets `PRAGMA foreign_keys = ON`;
`init()` and `open_db()` both set it.

## Changing the schema

`crash-recovery init` is the only command that changes a schema. `open_db()` refuses a
database that lacks an added column or the `uncorrelated_markers` table, and names that
command. It does not notice an outdated `CHECK`. `render` opens the database read-only
and treats missing columns and a missing `uncorrelated_markers` table as empty.

**A new nullable column** goes in `_ADDITIVE_SESSION_COLUMNS`. `init` adds it with
`ALTER TABLE ADD COLUMN` when it is absent. This does not touch `CLASSIFIER_VERSION`,
because a display column does not change what a classification means.

**A new classification value** changes a `CHECK` constraint, which SQLite can only do by
rebuilding the table:

1. Add the value to `CLASSIFICATION_VALUES`.
2. Write a migration that rebuilds both `sessions` and `classification_history`: create the
   table with the new `CHECK`, copy the rows, drop the original, and rename the copy. Set
   `PRAGMA foreign_keys = OFF` before the transaction: with it on, dropping `sessions`
   deletes all of `classification_history` through the cascade. `init` does not do this
   migration. Without it, a scan that writes the new value fails with an `IntegrityError`.
3. Bump `CLASSIFIER_VERSION`. Its docstring in `classify.py` says when a bump is needed and
   what one does. A bump does not migrate the schema or the stored rows.

A new marker reason (`MARKER_REASON_VALUES`) changes the `CHECK` on `uncorrelated_markers`
and needs a rebuild too, but no version bump.

The schema does not tie `classifier_version` to the allowed values: a row could carry an
old version with a newer value and still pass the `CHECK`. The classifier is what prevents
that.

## Deliberately left out

- **Secondary indexes.** Full scans are fast at hundreds to thousands of sessions. Check
  the stale-row and prune queries with `EXPLAIN QUERY PLAN` if the tables pass about
  100,000 rows.
- **`PRAGMA synchronous = NORMAL`.** The default, `FULL`, suits a personal database, and a
  lost scan is quick to repeat.
