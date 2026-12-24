# denubis-project-notes

Gives a project a memory that its agents read before they work. Without it, a preference you
state in one session is lost to the next.

It works in Claude Code, Codex and Antigravity. Install and update it as the
[repository README](https://github.com/Denubis/denubis-plugins/blob/main/README.md)
describes. It needs `uv`.

## How it works

You type nothing. Two skills start by themselves:

- **`scanning-project-notes`** runs before work that matters. It lists every note in the
  project's `.notes/` folder, opens those that bear on the task, and reads the open
  questions. After the work it may propose a change to a note or a decision record.
- **`recording-project-notes`** writes a new note once you have approved it.

A proposal gives the file, the wording, what it would change in later work, and the evidence.
Nothing is written until you agree, with three exceptions: a task's own `todo` and `worklog`,
a question that needs your answer, and a decision you have already made.

To make an agent read the notes, ask it to, or type
`/denubis-project-notes:scanning-project-notes` in Claude Code.

## What goes where

| What | Where |
|---|---|
| Feedback, local preferences, the context of current work | `.notes/` |
| A task's working files | `.notes/<task>-todo.md` and `.notes/<task>-worklog.md` |
| A question that waits for your answer | `.notes/project_open-questions.md` |
| A decision you made | The project's decision records, by default `docs/decisions/` |
| A fact, reference or piece of evidence that another person or machine may need | `docs/` |

`.notes/` sits in the main checkout, and every worktree of the project shares it. It is the
memory of one machine: keep it out of Git with your ignore file, which the plugin does not
change, and cite nothing in it from a tracked file.

**Open questions.** An agent that is unsure of the scope writes a ticket in the
open-questions file instead of guessing. The file holds only questions that are still open.
When you answer one, your words go into a decision record and the ticket is removed.

**The format of a note** is set out in
[Write the approved record](skills/recording-project-notes/SKILL.md#write-the-approved-record),
and its file name in
[Resolve the destination](skills/recording-project-notes/SKILL.md#resolve-the-destination).

## See what an agent sees

The inventory prints the header of every note as JSON, and names each file whose header is
missing or cannot be read. From the project's folder, give the script's place in the
installed plugin, which `claude plugin list --json` shows as `installPath`:

```bash
uv run --no-project python3 <installPath>/skills/scanning-project-notes/scripts/inventory.py
```

## Limits

- The agent chooses which notes to open from their headers. A note with a vague
  `description` may stay unread.
- Whether the skills start is the agent's judgement. Nothing forces them to.
- Earlier chats are searched only when you ask, or when the task turns on a decision that no
  note or document holds. That search needs `cc-search-chats`, which is a separate tool.
