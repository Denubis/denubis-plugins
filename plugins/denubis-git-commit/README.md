# denubis-git-commit

Makes local commits that each hold one outcome, and checks that a project's decision
records and notes cite files that will still be there later. It never pushes or merges.

It works in Claude Code, Codex and Antigravity. Install and update it as the
[repository README](https://github.com/Denubis/denubis-plugins/blob/main/README.md)
describes. The check needs `uv` and Python 3.14 or newer.

## Commit

Ask for a commit in your own words, or type this in Claude Code:

```text
/denubis-git-commit:commit
```

Before it commits, the agent:

1. finds which changes belong to the work you named, and leaves every other change alone;
2. looks for secrets, generated files and caches among them;
3. runs the project's own checks for what changed, and stops if a required one fails;
4. runs the [durable-record check](#the-durable-record-check);
5. puts unrelated outcomes in separate commits.

It stages files by name, follows the message style of the repository, and reads the commit
back. It adds no co-author line unless you or the project ask for one. It does not bypass a
hook, amend or rewrite history unless you name that action.

An agent also commits without being asked in two cases: while it carries out a plan you
approved, and in a worktree of its own. Both kinds of commit stay on that work's branch.
The [skill](skills/commit/SKILL.md) sets out the limits.

## The durable-record check

A decision record is no use if the file it cites was in a deleted worktree or on one
machine only. The check reads the project's decision records, its open-questions file, and
the staged Markdown under `docs/` and `.notes/`.

| Finding | What it found | Effect |
|---|---|---|
| `WORKTREE` | A path inside a Git worktree | Blocks |
| `EXCHANGE` | A path inside a `codex-prompts` folder | Blocks |
| `IGNORED` | A file that Git ignores | Blocks |
| `ABSENT` | A path that is not in the checkout | Reports |
| `TRANSITIONAL` | Wording in a decision record that may go out of date, such as "until" or "pending" | Reports |
| `OPEN_QUESTION` | A ticket without a question, or a heading that reports progress | Reports |

A citation in a quoted line, one that starts with `>`, is reported and never blocks. The
agent has to repair or justify a finding that is only reported.

The check runs as part of the skill. A commit you make by hand does not run it. To run it
yourself, start in the project's root and give the script's place in the installed plugin,
which `claude plugin list --json` shows as `installPath`:

```bash
uv run --script <installPath>/scripts/check_durable_records.py --staged
```

It exits with 0 when nothing blocks, 1 when something does, and 2 when it could not finish.
`--strict` makes `TRANSITIONAL` and `OPEN_QUESTION` block too, and `--all` reads all of the
notes and architecture documents. `--help` lists the other options.

**Where it looks.** Decision records are read from `docs/architecture/decisions/`,
`docs/decisions/` and `.notes/decisions/`. If yours are elsewhere, name the place with
`--register`, or in the project's `CLAUDE.md` or `AGENTS.md` with a line like this:

```markdown
- Design decisions: `docs/rulings/`
```

### Accept an exception

When a blocked citation is right as it stands, accept it in
`docs/durable-record-exceptions.json` and commit that file with the project. An entry names
the document, the kind of finding, the exact reference and your reason. The finding is
still shown, with the reason, and no longer blocks. An agent adds an entry only when you
have accepted that citation. The [format and examples](skills/commit/durable-record-exceptions.md)
are beside the skill.
