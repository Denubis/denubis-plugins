# agent-notice-log

A Claude Code mod (a plugin built from a hooks module) that records what reaches the main
conversation, so you can see how agent notices really arrive. Use it to check what
`denubis-hook-quiet-agents` acts on. It changes nothing: every prompt and message passes on
exactly as it came.

## It writes what you type to disk

**This plugin writes the first 300 characters of every prompt submitted to the main
conversation, including everything you type yourself, to a plain-text file on disk.** It
does the same for every message delivered to the session from another agent or session,
such as a teammate's report or idle notice. Characters are counted in UTF-16 code units,
so an emoji counts as two.

The file is never rotated, trimmed or read back. In daily use with many agents, expect it to
grow by more than a megabyte a week. Anyone who can read the file can read the start of
every prompt. Enable the plugin while you need the observations, then disable it and delete
the file.

## Install

```text
/plugin install denubis-hook-agent-notice-log@denubis-plugins
```

The [repository README](https://github.com/Denubis/denubis-plugins/blob/main/README.md#install-for-claude-code)
explains how to add the marketplace first. The plugin needs a Claude Code version that loads
mods, and `tee` on the `PATH`.

## Where the file is

By default the file is `agent-notice-log.jsonl` in the Claude config directory:

- `$CLAUDE_CONFIG_DIR/agent-notice-log.jsonl` when `CLAUDE_CONFIG_DIR` is set in the
  environment that Claude Code starts in;
- otherwise `~/.claude/agent-notice-log.jsonl`.

Set the `log_path` option to put it elsewhere, in the dialog shown at install or in the
plugin's row in `/config`. The value must be an absolute path or start with `~/`. A relative
path is refused, because it would depend on the directory that the session runs in. The
directory must already exist.

## What a line holds

Each observation is one JSON line, in the order that the messages arrived.

| Field | Meaning |
|---|---|
| `ts` | When it was recorded, in UTC |
| `door` | `prompt.submit` for a prompt, `session.receive` for a message from another agent or session |
| `origin` | What Claude Code says about the sender |
| `keys` | Every field that the event carried |
| `textLength` | The length of the whole text |
| `head` | The first 300 characters |
| `isMeta` | Prompts only: whether Claude Code marked the prompt as its own |
| `turnId` | Prompts only, when there is one |
| `agentId` | Messages only, when one went to an agent and not to the main conversation |

## Repair

When a line cannot be written, the prompt or message still passes on, and the plugin tries to
write a line with `ts`, `door` and `error` instead. If that fails too, or no path can be
worked out, the status line reads `agent-notice-log: the log is not being written (see the
debug log)`. Start Claude Code with `claude --debug` to see the reason.

## For maintainers

```bash
claude plugin validate plugins/denubis-hook-agent-notice-log
claude plugin test plugins/denubis-hook-agent-notice-log
```

To type-check, first load this folder once with `claude --plugin-dir`. Claude Code then
writes the types that `tsconfig.json` extends, and keeps them out of git.
