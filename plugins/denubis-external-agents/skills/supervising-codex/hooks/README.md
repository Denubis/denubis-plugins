# Codex hook wiring

The installer below registers `scripts/codex_supervisor.py` for a per-pane monitor.
The [plugin hooks](../../../README.md) run separately.
`hooks/supervision-codex.py` uses the bundled `denubis_supervision.client` to
reach the shared daemon and identifies a Stop by session ID.

The supervision relay is **global**, in `~/.codex/hooks.json`. Install it once per
machine, from the marketplace's own checkout:

```sh
uv run ~/.claude/plugins/marketplaces/denubis-plugins/plugins/denubis-external-agents/skills/supervising-codex/hooks/install-codex-hooks.py
```

Without Claude Code, run the same script from a clone of the repository that you keep.
`--help` says what the script writes and changes nothing.

Then run `/hooks` in Codex to trust the new entries, and restart any running Codex
session, because Codex reads its hooks at startup. Codex trusts a hook as it is written,
so it asks again whenever the installer changes one.

## Why global rather than per-project

A project-local `.codex/hooks.json` only wakes the monitor in directories somebody set
up in advance. That leaves a Codex started in a fresh directory unsupervised precisely
when nobody was thinking about supervision, which is the case that needs supervision
most.

The relay was project-local upstream for a reason that no longer applies: the script it
called lived in the project. That script now belongs to this plugin, so nothing
project-shaped is left to justify per-project wiring.

**Leaving it wired everywhere is cheap and safe.** The relay addresses a per-pane socket
derived from its inherited `$TMUX_PANE`, so it only ever reaches the monitor watching
that exact pane, and with no monitor listening it prints nothing and exits 0. Verified
2026-07-28 by piping a `Stop` payload through the exact installed command string with
nothing listening. The cost is one short-lived process per hook event, bounded by the
five-second timeout.

## What the installer does

Five events, each at `timeout: 5`: `SessionStart`, `UserPromptSubmit`,
`PermissionRequest`, `PostToolUse`, `Stop`.

It **merges**. It edits a file it does not own, which may hold hooks other tools wrote,
so it preserves everything it did not write and backs the file up before touching it.
On this machine it sits alongside a `Stop` hook firing a desktop notification.

It is **idempotent**, and it **repairs a stale path**. The relay names an absolute
path, so moving the checkout leaves a command that still looks like the relay but points
at a script that is gone. The installer rewrites those rather than seeing the marker and
skipping, because presence and correctness are different questions.

**Which copy it points at is decided by where you run it from**, since it resolves the
supervisor relative to its own location. It installs only from a git clone, and stops
with an error anywhere else: a linked worktree and the plugin cache are both deleted
sooner or later, and the hooks would break with them. Prefer the marketplace's checkout
to a clone you develop in: a working tree mid-edit can carry a syntax error, and a global
hook pointing at it breaks Codex hooks machine-wide. Re-run the installer after moving
anything.

`tests/test_codex_hooks_installer.py` checks each of these.

## Privacy

The relay sends event kinds, scope flags and opaque digests. It does not transport
prompts, commands, tool results, transcripts, or assistant messages.
`tests/test_codex_supervisor.py` pins that with a generative property test over
arbitrary text.

## Prior machine state, recorded 2026-07-28

`~/.codex/hooks.json` previously held one hook, a `Stop` firing
`session-runner/bin/notify-agent.sh`, which is the operator's own tool and is not
shipped here. Drop that entry if the tool is absent.

`~/.codex/config.toml` must carry `hooks = true` under `[features]`, or none of this
fires.

### Deliberately not restored

Until 2026-07-20 the global file also wired four events to `tmux-agent-status`. The
backup at `~/.codex/hooks.json.pre-state-glyph-disable-20260720` records what was there,
and its name records the intent: the glyph was switched off on purpose. Noted so a
rebuild can tell "deliberately disabled" from "lost".
