# gh fork guard

Blocks a `gh` command that names somebody else's repository. It checks each shell command
before it runs, in Claude Code and in Codex.

Your repository is the one in `ALLOWED_GH_REPO`, or else the `origin` remote. With
neither, the guard does nothing. On Claude Code, install
`denubis-hook-pretooluse-dispatcher` as well: the guard runs through it. If the guard
fails there, the command goes ahead and you see a message;
[its guide](https://github.com/Denubis/denubis-plugins/blob/main/plugins/denubis-hook-pretooluse-dispatcher/README.md#when-a-hook-fails)
says how to repair it.

## What it blocks

A `gh` command is blocked, whether it reads or writes, when it names another repository:

- in a `GH_REPO=` in front of `gh`;
- in `--repo` or `-R`;
- in a `repos/OWNER/REPO` path given to `gh api`, or as its `{owner}/{repo}` placeholders,
  which `gh` fills from its own default repository;
- as the first argument of a `gh repo` command;
- in a github.com URL given to `gh pr` or `gh issue`.

Text in a title or body is not a repository, so mentioning one there is fine. A command
that names no repository runs, and for `gh pr`, `gh issue` and similar commands the agent
is reminded to check `gh repo set-default`.

## What it reads

The guard reads a `gh` at the start of a line, after an operator such as `&&` or `|`, and
after a `$(` inside a word, as in `url="$(gh pr view --json url)"`. It does not tell
single quotes from double there, so it also blocks a single-quoted `$(gh ...)` that names
another repository.

It does not read:

- text given to `bash -c`, or a `gh` after another word, as in `env gh ...`;
- a command with a quote that never closes, which the shell does not run. It also takes
  `$'it\'s'`, and some quotes nested in a quoted `$(...)`, for unclosed;
- here-documents;
- an exported `GH_REPO`, or a repository named inside a GraphQL query.

It is a guard against mistakes. An agent that sets out to avoid it can.
