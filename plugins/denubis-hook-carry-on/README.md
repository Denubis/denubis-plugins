# Carry On

Carry On resumes a Codex session that stopped while it still had work you had already
authorised. When a session is idle, or when its workers finish, a separate reviewer reads
the conversation and decides one of three things: `continue`, `wait` for work that is still
running, or `stop` because the work is finished, cancelled, or waiting for a decision that
only you can make. The session is resumed only on `continue`, and with a named next action.
The reviewer cannot authorise new work.

## Install

This plugin is for Codex only. It needs [`uv`](https://docs.astral.sh/uv/) and a running
Codex app-server daemon, version 0.167 or later.

```bash
codex plugin add denubis-hook-carry-on@denubis-plugins
```

Then start `codex`, open `/hooks`, and trust the plugin's six hooks. Codex skips them until
you do.

## What it does

- A session is enrolled when it starts and each time it stops. A background watcher then
  checks the enrolled sessions and their workers every five seconds. It keeps running after
  the hook ends, and exits when every enrolled session has ended.
- The reviewer is the latest Terra model that Codex lists, at medium effort. Its session is
  read-only and temporary, without project instructions, hooks, plugins, skills or MCP
  servers.
- A session is left alone while it is busy, waiting for an approval or an answer, or in an
  unknown state. After you interrupt it, it is left alone until your next prompt.
- The same evidence is reviewed once. A review that fails is tried at most three times.
- After two resumptions with no new prompt, result or worker report, the watcher stops
  resuming that session. The same command failing in the same way is not a new result.
- The resumed session shows the message as output from this plugin, not as a prompt from
  you.

## Control the watcher

**Run `--stop` before you disable or uninstall the plugin.** Removing the hooks does not end
a watcher that is already running. This command finds the installed version, and works in
fish, bash and zsh:

```bash
PLUGIN_DATA=~/.codex/plugins/data/denubis-hook-carry-on-denubis-plugins uv run --script "$(printf '%s\n' ~/.codex/plugins/cache/denubis-plugins/denubis-hook-carry-on/*/ | sort -V | tail -n 1)hooks/carry-on.py" --stop
```

For regular use in fish, save it as a function once. It stays right after an update:

```fish
function carry-on --description "Control the Carry On watcher"
    set -l installed ~/.codex/plugins/cache/denubis-plugins/denubis-hook-carry-on/*/
    set -lx PLUGIN_DATA ~/.codex/plugins/data/denubis-hook-carry-on-denubis-plugins
    uv run --script $installed[-1]hooks/carry-on.py $argv
end
funcsave carry-on
```

| Command | What it does |
|---|---|
| `carry-on --status` | Prints whether the plugin is stopped, the watcher's process number, the state folder, and for each session the last decision, its reason and any error. |
| `carry-on --stop` | Stops the watcher after its current check, and keeps it stopped, for new sessions too. |
| `carry-on --start` | Undoes `--stop` and watches the enrolled sessions again. A new session is enrolled when it next starts or stops. |

If you set `CODEX_HOME`, use that folder in place of `~/.codex`.

The commands act on the daemon that `codex app-server daemon version` reports. To choose
another, give its control socket with `--socket <path>` or in `CARRY_ON_SOCKET`. Each daemon
has its own state folder and watcher, so stop each one.

## Limits

- Every review uses model tokens, including one that leaves the session idle.
- The reviewer can be wrong. It can tell a session whose work is finished to continue and
  look for more evidence.
- A Codex client must have the session open. A closed session is not resumed.
- The reviewer sees the first request, your recent decisions, recent actions and the
  worker reports, not all of a long conversation. When something is left out, it may still
  find unfinished work, but it does not call the work complete.
- The watcher checks the session again just before it resumes it. A prompt that you send in
  that moment can still be followed by the plugin's message.

## Repair

- **A session is not resumed.** Run `carry-on --status` and read that session's
  `last_outcome`, `last_reason` and `last_error`. The state folder that it names also holds
  `watcher.log`.
- **`last_outcome` is `delivery_uncertain`.** The daemon did not confirm the message. The
  watcher does not send it again until something changes in the session, so prompt the
  session yourself.
- **A command says `Codex daemon is unavailable`.** Start the daemon, or name its socket.
