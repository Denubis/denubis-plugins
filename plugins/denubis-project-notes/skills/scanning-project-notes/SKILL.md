---
name: scanning-project-notes
description: Use before consequential project work to inspect relevant project-owned .notes, and after durable findings to propose evidence-linked note or ADR changes; prior-chat recovery stays conditional
---

# Scanning Project Notes

Use project memory as a task loop: inspect it before the first consequential project
action, apply relevant records during the work, and maintain a durable owner only when
the work changes what future work should know. Keep local retrieval bounded: inventory
every note, read enough frontmatter to select by the current task, and open only relevant
bodies. Prior-chat recovery is a separate, conditional action.

Ordinary repository instructions, current code, and an accepted plan remain the first
owners of implementation facts. Notes carry situational memory: feedback, local
preferences, and working context. Durable facts, references, and evidence that another
machine or session may need to cite live under tracked `docs/` ([ADR 0043](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/0043-notes-hold-nothing-durable-that-other-machines-rely-on-durable-content-lives-in-docs.md)).

Notes do not create authority or decisions: resolve any human instruction they rely on to
the original human record. Do not dispatch an advisor and do not wait for a SessionStart
reminder.

## 1. Inventory frontmatter

Run the bundled inventory helper before selecting any note body. Do not substitute a
filename listing, keyword search, or remembered inventory.

```bash
PLUGIN_DIR="${PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:?plugin root unavailable}}"
uv run --no-project python3 "$PLUGIN_DIR/skills/scanning-project-notes/scripts/inventory.py" --cwd "$PWD"
```

The helper resolves the main repository root through Git's common directory so linked
worktrees share the main checkout's `.notes/`. It reads each project-memory Markdown
entry only through the closing frontmatter delimiter even when `.notes/` is hidden or
ignored. It reports missing, malformed, unreadable, and symlink entries without emitting
note bodies or following links outside the project. The reserved `.notes/local-mail/`
subtree is reported as excluded operational state, not treated as project memory.

Require one complete JSON document and confirm `markdown_count` equals the number of
returned note entries before selection; a truncated prefix is not an inventory. A
`symlink` or `not-directory` notes-root status is an unresolved boundary, not an absent
notes set. Outside Git the helper treats the requested working directory as the project
root. If `.notes/` is absent, record that bounded result and continue unless prior-chat
recovery is independently required.

## 1a. Rediscover open tickets

If the inventory lists `.notes/project_open-questions.md`, open it before anything else
and read every ticket without an answer. An open ticket that bears on the current task
blocks the dependent work until the human answers it; the task's other parts proceed.
Losing a question from context never settled it, so this rediscovery runs on every task
entry and after every compaction or clear.

## 2. Read before selecting

Consider every returned frontmatter block before choosing which bodies could change the
task, then open those bodies completely. Select from the metadata's meaning, not the
filename. For a missing, malformed, or unreadable entry, inspect enough of that file to
determine whether it is a project note and whether it could change the task; do not
silently exclude it. Do not follow a symlink entry. Ignore reported local-mail state
unless the task independently concerns that mailbox. Keep the inventory and selection
boundary available as working evidence without turning the scan into a ceremonial
report.

Do not select notes with a keyword grep. Keywords are finding aids written for an earlier
task, not the boundary of the current task's subject.

## 3. Search prior chats

Search prior chats only when the user requested prior-work recovery or the current task
depends on a historical decision that notes and repository artifacts do not resolve. Run
one narrowly scoped search first. Reframe or widen it only when a concrete unresolved
question remains; do not search the whole task in several ways by default. Use `--all`,
which searches every project, only when the required source is known to be in another one.
Treat an empty result as bounded by the command's reported coverage.

Resolve a relevant message with `cc-search-chats context <locator> --json` before using
it. The locator is the search result's `identity.canonical_locator`, which starts
`ccchat:v1:`; a message ID on its own is refused. A ranked search hit is a lead, not the
authority record itself.

## 4. Check reference integrity

Open every note or document pointer on which the task would rely. For a human-derived
claim, the pointer must resolve to the original human message; a note, ADR, quotation, or
paraphrase does not substitute for it.

If a pointer is missing, ambiguous, stale, or resolves to the wrong role, stop the
dependent action and repair the reference. If the source cannot be recovered, write a
focused prompt for the human to open in a new session, resolve, and return with a new
authority record.

## 5. Use the result

Carry relevant findings into the work itself. Do not produce a ceremonial advisory report
unless the user asked for one. If sources disagree or a note is stale, raise the one
decision that changes the next action.

## 6. Close the memory loop

After a failure, correction, or newly verified constraint, decide whether the evidence
changes durable project knowledge. Routine debugging, transient state, and facts already
owned by code or tests do not earn a memory record.

Choose the current semantic owner:

- revise an existing `.notes/` record for feedback, a local preference, or working
  context;
- revise an existing document under `docs/` for a durable fact or reference that another
  machine or session may cite;
- revise an existing ADR for a current architectural decision and its rationale; or
- when no existing owner fits, propose one new path, `.notes/` for situational memory or
  `docs/` for durable content, and use `denubis-project-notes:recording-project-notes`
  for a `.notes/` record only after the user approves it; or
- use code, tests, or ordinary documentation when they already reveal the fact.

Prefer revising the existing owner over appending a new lesson. Before changing a note or
ADR, present one maintenance proposal containing:

1. the exact owner path and whether it exists;
2. the exact semantic change or proposed wording;
3. why the change would alter future work; and
4. the resolvable evidence to link, such as a focused test result, log, diff, current
   source, or original human instruction.

Wait for the user to approve that proposal before editing the note or ADR. After approval,
apply only the agreed change and verify every evidence pointer. If no durable change clears
this gate, finish without proposing or writing project memory.

Three writes bypass the proposal gate, because they keep live working state, open
questions, and human rulings current rather than stalling on a separate approval turn:
creating or updating the session's active task `<task>-todo.md` and `<task>-worklog.md`
in `.notes/` (or updating an already-designated task `todo`/`worklog` per
[ADR 2026-12-10-bbs-live-worklog-needs-no-approval](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-10-bbs-live-worklog-needs-no-approval.md)), appending a ticket to
`.notes/project_open-questions.md` when the work is unclear, and recording a ruling the
human has already made in the tracked decision register (`docs/decisions/` by default, or
the project's existing register under `docs/`). `recording-project-notes` owns ticket and ADR formats. Only
the session talking with the human asks the human; a supervised worker writes its question
as a ticket for its supervisor. In Claude Code, that session puts open tickets to the human
through the question zone's `mcp__denubis-hook-question-zone__ask` tool, one question per
entry, never in chat. In Codex, it asks one clear question at a time through Codex's own
question tool while `denubis-hook-question-zone` searches decision records and chat logs
in the background afterwards. If the session's question tool is missing, it follows the
fallback in the global instruction files. An indifferent answer is not delegation, so think its implications through with
the human before recording anything.

## Completion check

- The helper reported the main-repository notes path, every project-memory Markdown
  entry, and any excluded operational Markdown count.
- Open tickets in `.notes/project_open-questions.md`, if present, were read before the
  work, and any that bear on the task were raised rather than assumed away.
- Every returned frontmatter block was considered before body selection.
- Relevant note bodies were opened.
- Prior chats were searched only when independently required, with reported coverage.
- Every relied-on pointer resolves exactly.
- An absent or irrelevant notes set did not stop the ordinary task.
- Any note or ADR maintenance proposal names its owner, change, consequence, and evidence.
- The user approved the maintenance proposal before its owner was edited.
- Routine failures did not produce performative memory records.
- No advisor or SessionStart request stands between the task and retrieval.
