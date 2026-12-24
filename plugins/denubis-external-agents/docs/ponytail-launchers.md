# Ponytail launchers

`claude-ponytail` and `codex-ponytail` open Claude Code or Codex with
[Ponytail](https://github.com/DietrichGebert/ponytail) loaded, in a worktree of the branch that you name:

```fish
claude-ponytail BRANCH [arguments for claude]
codex-ponytail BRANCH [arguments for codex]
```

They run in the current terminal. Both use one audited commit of Ponytail, whose number stands in each
script, and fetch it when it is missing or changed. `--dry-run` before the branch shows what would
happen and changes nothing. Everything after the branch goes to Claude Code or Codex.

## Put them on your path

Once, from the root of the plugins checkout:

```fish
ln -s $PWD/plugins/denubis-external-agents/scripts/claude-ponytail ~/.local/bin/
ln -s $PWD/plugins/denubis-external-agents/scripts/codex-ponytail ~/.local/bin/
```

An update of the checkout then updates them too.

## Which folder it opens

1. The checkout that you are in, if it has that branch.
2. Otherwise the worktree under `.worktrees/` that has it, whatever its folder is called.
3. Otherwise a new worktree, `.worktrees/BRANCH`. A branch that does not exist begins at the commit
   that you are on.

For 2 and 3, Git has to ignore `.worktrees/`. The launcher stops if `.worktrees/BRANCH` holds another
branch, or if you leave out the first part of a name: for `verifier`, it asks whether you meant
`research/verifier`.

## Claude Code

Ponytail is loaded for that session only and is never installed. Your own settings apply. The launcher
starts `~/.claude/bin/claude-wrapper`, or what `CLAUDE_PONYTAIL_WRAPPER` names, and keeps Ponytail in
`~/.cache/claude-ponytail`. `CLAUDE_PONYTAIL_CONFIG_DIR` gives it another Claude Code configuration folder.

## Codex

Codex runs with a home of its own, `~/.codex-ponytail`, so your `~/.codex` is untouched. Every skill in
`~/.agents/skills` is switched off there, and `OPENAI_API_KEY` and `CODEX_API_KEY` are not passed on. It
may write in the worktree and asks for the rest (`-s workspace-write -a on-request`).

The first time:

1. Run `codex-ponytail BRANCH` and log in if it asks.
2. Open `/hooks`, look at Ponytail's hooks and trust those that you accept.
3. Close Codex and run the same command again, so that the hook at the start of a session runs.

Codex asks about the hooks again only when they change.

The launcher needs `git`, `node`, `flock`, `diff`, `readlink` and `uv`. If `node` or `codex` comes from
Volta, it looks for the Volta home that has the real program, and stops before it changes anything if
there is none.

It writes two sections into `~/.codex-ponytail/config.toml`, each under a comment with its name:

- `[tui]`: a status line and a terminal title, from which a supervisor can read the state of Codex;
- `[sandbox_workspace_write]`: network access, and write access to the caches of uv and npm.

If you write such a section yourself, without the comment, the launcher leaves it alone. In its own
section it adds a missing `status_line`, `terminal_title` or `writable_roots`.

## Complete branch names in fish

From the root of the plugins checkout, and again after an update:

```fish
plugins/denubis-external-agents/scripts/install-ponytail-fish-completions
```

Then the Tab key offers every local branch. The files go into `~/.config/fish/completions`.

## Tests

```sh
bats tests/test_codex_ponytail.bats
bats tests/test_claude_ponytail.bats
```

Both use temporary folders and touch no real state of Codex or Claude Code. The Codex suite runs a
stand-in for Codex and for Volta (`tests/fixtures/fake_codex`, `tests/fixtures/fake_volta`). It needs
`node`, `uv` and `fish`, and a package index for the tests that give uv an empty cache.
