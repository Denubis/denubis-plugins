# Byobu quota cells

Three cells for a Byobu toolbar on Linux, showing how much of the weekly Claude, Codex and
Antigravity quotas you have used:

```text
47*52 Fr 25§29 Su 32Ʌ52 Fr
```

This package also holds the status line for Claude Code and Antigravity CLI, which has
[its own guide](../../docs/workflow-status-line.md). The Claude and Antigravity cells show
the [account's figure](../../docs/workflow-status-line.md#where-the-weekly-figure-comes-from)
that the status line records, so set it up first.

## Read a cell

`47*52 Fr` means 47% used, a pace of 52%, and a reset on Friday.

- **Pace** is the percentage you would have used by now at an even rate, counting only
  07:00 to 22:00 local time. The text is green below the pace and red at or above it.
- **Reset** is a weekday (`Mo` to `Su`), then the hour (`14h`) in the last 24 hours, then
  the time (`14:30`) in the last hour.

| Cell | Mark | Background | Source |
|---|---|---|---|
| Claude | `*` | terracotta | `$XDG_CACHE_HOME/claude-statusline/quota-seven_day`, written by the status line |
| Codex | `§` | graphite | the 16 most recently updated threads in each `$CODEX_HOME/state_*.sqlite`, and their session logs |
| Antigravity | `Ʌ` | cerulean | `$XDG_CACHE_HOME/agy-statusline/quota-seven_day`, written by the status line |

`XDG_CACHE_HOME` defaults to `~/.cache`, and `CODEX_HOME` to `~/.codex`.

The cells read local files only: they ask no quota service and use no login. A cell is
empty when its data is missing, malformed, or older than the last reset. Each shows one
overall weekly quota, and leaves out the separate quotas some models have: Fable, Spark,
and the third-party models in Antigravity.

## Install

You need Byobu, `uv` and Python 3.14 or newer. From this folder, in your checkout or in
`~/.claude/plugins/marketplaces/denubis-plugins/`, link the cells you want:

```fish
mkdir -p ~/.byobu/bin
ln -sfn "$PWD/byobu/30_claude_quota" ~/.byobu/bin/30_claude_quota
ln -sfn "$PWD/byobu/30_codex_quota" ~/.byobu/bin/30_codex_quota
ln -sfn "$PWD/byobu/30_agy_quota" ~/.byobu/bin/30_agy_quota
```

Byobu runs them only while its `custom` notification is on. In `~/.byobu/status`, remove
the `#` before `custom` in the `tmux_right` line that is in use. The `30_` in each name
refreshes the cell every 30 seconds.

## Verify

Run a link to see its cell, with tmux's colour codes around it:

```fish
~/.byobu/bin/30_claude_quota
```

To test the package, run this from the repository's root:

```fish
uv run --frozen --all-packages pytest plugins/denubis-plan-and-execute/scripts/workflow_statusline/tests -q
```
