---
name: recording-project-notes
description: Use after the user approves creating a new project-owned .notes record - writes the agreed filename, flat frontmatter, durable content, and resolvable evidence
user-invocable: false
---

# Record an Approved Project Note

Create one new durable owner only after `scanning-project-notes` has established that no
existing note, ADR, code, test, or ordinary documentation owns the knowledge and the user
has approved the exact proposal. Approval must name the path, semantic content, future
consequence, and resolvable evidence. Without that approval, return to the proposal gate
without writing.

Three categories of records are exempt from the approval gate: the session's active
task-scoped `<task>-todo.md` and `<task>-worklog.md` working ledgers in `.notes/`
([ADR 2026-12-10-bbs-live-worklog-needs-no-approval](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-10-bbs-live-worklog-needs-no-approval.md)), the open-questions ticket file, and
decision records memorialising rulings the human has already made. See *Open questions
and decisions* below. Every semantic project note (`feedback_*`, `project_*`, `user_*`,
`reference_*`) waits for approval.

## Resolve the destination

Resolve the main repository root from `git rev-parse --git-common-dir` as the scanning
skill specifies. The destination is `<main-repository-root>/.notes/`, shared by every
worktree. Re-inventory that directory immediately before creation. If the proposed path
now exists or another record owns the same knowledge, stop and propose maintenance of the
current owner instead.

Use the approved filename exactly. New note names follow:

```text
<type>_<kebab-case-slug>.md
```

The type prefix is `feedback`, `project`, `user`, or `reference`. The slug identifies the
knowledge, not the incident that exposed it.

## Write the approved record

Use flat YAML frontmatter:

```yaml
---
name: kebab-case-slug
description: one-line summary
type: feedback | project | user | reference
originSessionId: current-session-uuid
---
```

`originSessionId` is optional when no exact session identifier is available. Do not add
nested metadata, speculative keywords, timestamps, status fields, or workflow state.

Write only the approved durable claim and the context needed to apply it. A feedback note
uses `**Why:**` and `**How to apply:**` prose headings. Add an `**Evidence:**` section when
the approved proposal names paths, commands, logs, diffs, tests, ADRs, or original human
messages; preserve exact locators rather than paraphrasing them into authority.

If the evidence or wording changed after approval, stop and present the changed proposal
instead of widening the authorized write.

## Open questions and decisions

Any agent, including a dispatched subagent, that is unclear about scope, premise, or
approach pauses and records the question rather than assuming. Pausing is always welcome;
silent assumption never resolves anything. The record is a ticket appended to
`<main-repository-root>/.notes/project_open-questions.md`. Create the file, with the
frontmatter below, if it does not exist; no approval is needed for that.

```yaml
---
name: open-questions
description: Queue of questions still awaiting a human answer; answered tickets leave for the decision register
type: project
---
```

Each ticket carries the question, why it blocks, the evidence, and who raised it. A ticket
closes only when the human answers it. Compaction, `/clear`, scroll, elapsed time, or
repetition never closes a ticket.

**The file holds open questions only.** When the human answers, write the ruling into a
decision record with the question it answered and the human's words verbatim, with a
resolver to the original message, then remove the ticket from the file. A ticket that no
longer matters (the work it blocked is finished or abandoned, or it was an agent's
one-off that nobody will act on) is removed without a record. Progress notes, status
summaries, and evidence that no open question needs do not belong in the file at all.
Brian, 2026-09-28: "*human* ADRs are moved. AI chatter that is no longer relevant is
removed"; 2026-10-08: the file "is for *open* questions, not *answered* questions".
Until then an answered ticket stayed in the file, and the file became a second decision
register that nobody could read.

Anything the human rules is a decision record, and decision records are tracked in the
repository so every clone and machine has them. The default register is
`<main-repository-root>/docs/decisions/`, with an index at `docs/decisions/README.md`; a
project that already keeps a tracked register elsewhere under `docs/`, such as
`docs/architecture/decisions/` or a one-file `docs/decisions/adr-register.md`, keeps it
there. A register found inside `.notes/` moves into `docs/`, each record keeping its
original-message resolvers, with the index and project instructions repointed ([ADR 0005](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/0005-questions-are-durable-tickets-in-notes.md),
amended 2026-10-26). Follow that register's format and authority-evidence rule. Creating
a decision record needs no approval; the ruling it records did.

Name a new decision record `YYYY-MM-DD-<initials>-<slug>.md`: the date of the ruling, the
lowercase initials of the person whose ruling it records, and a kebab-case slug of at most
five words, such as `2026-11-07-bbs-adrs-named-by-date-slug.md`. Cite it by that name. If
the name already exists, change the slug. Never take "the next number": two branches
taking it from different bases collide. Records that already carry numbers keep them, and
the index lists both forms. In a one-file register, title the new entry with the same
name ([ADR 2026-11-07-bbs-adrs-named-by-date-slug](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-11-07-bbs-adrs-named-by-date-slug.md) in denubis-plugins).

The ticket file stays in `.notes/` because an open question is situational; its answer is
the durable thing and leaves for the register ([ADR 0044](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/0044-the-ticket-file-stays-in-the-notes-directory-because-open-questions-are-situational-and-answers-move-to-records-about-their-subject.md)). A project whose own
instructions name a different ticket file keeps that file.

`.notes/` holds situational memory that no tracked file cites, never transport. Content
another machine or session may need to cite lives under `docs/` ([ADR 0043](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/0043-notes-hold-nothing-durable-that-other-machines-rely-on-durable-content-lives-in-docs.md)). Prompt
exchange with an external agent, mail, and other operational state stay in their own
gitignored directories.

## Verify the new owner

- Reopen the exact file and parse its frontmatter as one flat mapping.
- Confirm the filename prefix matches `type` and the frontmatter `name` matches the slug.
- Resolve every evidence pointer on which the note relies.
- Confirm no other note, ADR, code, test, or documentation file was changed.
- Report the created owner and bounded verification; do not treat existence as proof that
  the underlying claim is true.
