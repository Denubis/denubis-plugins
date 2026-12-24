# Workflow status line

A two-line status bar for Claude Code and Antigravity CLI (`agy`). It needs `uv`, `git`
and Python 3.14 or newer. [Set it up](#set-it-up) takes one entry in a settings file.

```text
ed3d@feat +2~3 | +156/-23
████████████████▒▒▒▒ 80% | 5h:23% < 40% | 7d:48% ≮ 42% | DayStop:go to sleep! | $4.56 | 12m 0s Opus
```

The weekly quota can also stand in a [Byobu toolbar](../scripts/workflow_statusline/README.md).

## Set it up

### Claude Code

Add to `~/.claude/settings.json`:

```json
{
  "statusLine": {
    "type": "command",
    "command": "uv run --frozen --project ~/.claude/plugins/marketplaces/denubis-plugins/plugins/denubis-plan-and-execute/scripts/workflow_statusline --package workflow-statusline workflow-statusline",
    "refreshInterval": 30
  }
}
```

`refreshInterval` runs the status line every 30 seconds. Without it, Claude Code runs it
only when the conversation moves, so an idle session does not show what your other sessions
have used since.

### Antigravity CLI

Add to `~/.gemini/antigravity-cli/settings.json`, with the path to your checkout of
`denubis-plugins`:

```json
{
  "statusLine": {
    "type": "command",
    "command": "uv run --frozen --project /path/to/denubis-plugins/plugins/denubis-plan-and-execute/scripts/workflow_statusline --package workflow-statusline workflow-statusline"
  }
}
```

### Verify

Run the command from your settings with this sample input, in bash or fish. It prints two
lines and ends with status 0. The sample holds no rate limits, so it leaves your recorded
usage alone.

```bash
echo '{"cwd":"'$PWD'","context_window":{"used_percentage":42,"context_window_size":1000000},"cost":{"total_cost_usd":1.23,"total_duration_ms":185000,"total_lines_added":156,"total_lines_removed":23}}' \
  | uv run --frozen --project ~/.claude/plugins/marketplaces/denubis-plugins/plugins/denubis-plan-and-execute/scripts/workflow_statusline --package workflow-statusline workflow-statusline
```

## Line 1: where you are

- **Location:** the worktree's name, or the repository's. `@branch` follows when the branch
  differs from the worktree's name, or is not `main` or `master` in an ordinary checkout.
- **`✗MAIN`:** red, on `main` or `master` outside a worktree.
- **Git changes:** the number of staged (`+N`) and modified (`~N`) files, at most 5 seconds
  old.
- **Agent or lines changed:** `agt:<name>` when an agent is active, otherwise the lines the
  session has added and removed.

## Line 2: what you have used

- **Context:** a 20-character bar and the percentage used. With a window of 500,000 tokens
  or more, the colour changes at every 20%: green, cyan, yellow, magenta, red. With a
  smaller window it is green, yellow from 70%, and red from 90%.
- **Rate limits:** `5h` and `7d` compare the percentage used with the pace, which is the
  percentage you would have used by now at an even rate. Pace advances only from 07:00 to
  22:00 local time. Green `<` is below the pace; red `≮` is at or above it. `7d` is what
  the account has used, from [all your sessions](#where-the-weekly-figure-comes-from); `5h`
  is what this session was last told.
- **`DayStop` and `WeekStop`:** the [forecast](#forecast).
- **Cost:** the session's cost in US dollars. Antigravity shows it only when it reports one.
- **Duration:** the time since the session started, when the host reports it.
- **Model:** the model's name, when the host sends one.

### Forecast

The forecast says when the 7-day quota will run out if use continues at its recent rate.
The rate is the average rise over the last 12 hours, idle time included, or since the
last reset if that is more recent. No forecast shows in the first 2 hours after a reset or
after the first reading, or when use has not risen.

- **`DayStop:9pm`:** when you will reach the pace for the next 22:00. It shows only if that
  comes before then. `DayStop:go to sleep!` means you have already passed it.
- **`WeekStop:Fri 3pm`:** when you will reach 100%. It shows only if that comes before the
  quota resets.

It does not know your habits: in the evening it expects the night to be as busy as the day,
so `WeekStop` can come too early.

### Where the weekly figure comes from

A session learns the quota only when the model answers it, so an idle session holds an old
figure. The status line therefore keeps one record for all sessions, and adds a session's
figure only when it differs from that session's last one. The latest figure added is what
every session shows.

A session that is new to the record may bring an old figure too. If its first figure is
below the account's, it waits until that figure changes. After a reset in the middle of a
week, a new session therefore shows the old percentage until its own figure moves, or until
a session already in the record gets an answer.

A fall of more than 5 points counts as a reset, and the forecast starts again from there.

The record is in `$XDG_CACHE_HOME/claude-statusline/`, or `agy-statusline/` for Antigravity.
Without `XDG_CACHE_HOME` it is in `~/.cache`. `rate-seven_day` holds the figures of the last
7 days, and `quota-seven_day` the latest one, for the Byobu cells.

## The tmux window's name

Inside tmux the status line names the window `Cl:<location>` for Claude Code or
`Ag:<location>` for Antigravity. It does so when the location changes, or 24 hours after
it last did. It leaves the name alone when:

- `/tmp/claude-statusline-tmux-lock-<pane>` exists, where `<pane>` is the tmux pane id
  without its `%`. Create this file to keep a name of your own.
- `tmux-agent-attention` owns the window's title.

The `exec-session-naming` skill names the window after the task instead, for example
`ed3:debug-hooks`. It does not create that file, so the status line replaces its name the
next time it names the window.
