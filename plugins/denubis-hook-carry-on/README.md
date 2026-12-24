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
  checks the enrolled sessions and their workers, one session after another, and pauses five
  seconds between rounds. It keeps running after the hook ends. It exits when every enrolled
  session has ended, or when three rounds in a row get no valid answer from the daemon. The
  next start, stop, prompt or finished worker in any session starts it again.
- The reviewer is the latest Terra model that Codex lists, at medium effort. Its session is
  read-only and temporary, without project instructions, hooks, plugins, skills or MCP
  servers. A review may take up to three minutes.
- A session is left alone while it is busy, waiting for an approval or an answer, or in an
  unknown state. After you interrupt it, it is left alone until your next prompt.
- The same evidence is reviewed once. After `wait` or `stop`, the session is reviewed again
  only when something in it or its workers has changed.
- A review that fails is tried at most three times, 10 and then 20 seconds apart, until
  something in the session changes.
- After two resumptions with no new prompt, result or worker report, the watcher stops
  resuming that session. The same command failing in the same way is not a new result.
- The resumed session gets the message as output from this plugin, not as a prompt from you.
  It begins `[carry-on] An independent completion check found authorized work remaining`, and
  gives the reviewer's evidence and the next action.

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
| `carry-on --stop` | Stops the watcher, and keeps it stopped, for new sessions too, until `--start`. A review that is already running ends first, and its result is not used. |
| `carry-on --start` | Undoes `--stop` and watches the enrolled sessions again. A new session is enrolled when it next starts or stops. |

If you set `CODEX_HOME`, use that folder in place of `~/.codex`.

**After an update,** a watcher that is already running keeps the old version. Run
`carry-on --stop`, wait until `carry-on --status` shows `"watcher_pid": null`, then run
`carry-on --start`.

The commands act on the daemon that `codex app-server daemon version` reports. To choose
another, give its control socket with `--socket <path>` or in `CARRY_ON_SOCKET`. Each daemon
has its own state folder and watcher, so stop each one.

## What is kept

The state folder that `--status` names holds two files that the plugin never empties:

- `state.json` has a record for each session it has enrolled, ended ones included: the
  session's id and project folder, and the last decision with its reason, evidence and next
  action. These can quote your conversation.
- `watcher.log` has the watcher's errors and each session's changes of outcome.

You can delete the folder once the watcher has stopped. That also undoes `--stop`, so uninstall
the plugin first if you do not want the watcher back.

## Limits

- Every review uses model tokens, including one that leaves the session idle.
- The reviewer can be wrong. It can tell a session whose work is finished to continue and
  look for more evidence.
- A Codex client must have the session open. A closed session is not resumed.
- While one session is being reviewed, the others wait.
- The reviewer sees the first request, your recent decisions, recent actions and the
  worker reports, not all of a long conversation. When something is left out, it may still
  find unfinished work, but it does not call the work complete.
- The watcher checks the session again just before it resumes it. A prompt that you send in
  that moment can still be followed by the plugin's message.

## Repair

- **A session is not resumed.** Run `carry-on --status`. `last_decision` and `last_reason`
  say what the reviewer last decided. `last_outcome` says what the latest check did:

  | `last_outcome` | Meaning |
  |---|---|
  | `continued` | The session was resumed. |
  | `wait`, `stop` | The reviewer's decision. |
  | `unchanged` | Nothing has changed since the last review. |
  | `inactive` | The session is busy, interrupted, ended, closed or waiting for you. |
  | `workers_running` | Its workers are still running. |
  | `no_progress` | It was resumed twice without a new result. Prompt it yourself. |
  | `review_failed`, `retry_limited` | The review failed. `last_error` says why. |
  | `stale` | Something changed during the review, so its result was not used. |
  | `insufficient_context` | The session has no prompt from you yet, or its history is empty. |
  | `unreadable` | The daemon refused to give the session. `read_error` says why. The other sessions are still checked. |
  | `delivery_uncertain` | The daemon did not confirm the message. It is not sent again until something in the session changes, so prompt the session yourself. |

- **`watcher_pid` is `null`, or names a process that has gone.** No watcher runs. Look in
  `watcher.log` for `daemon error`, and prompt any session to start a watcher again.
- **A command says `Codex daemon is unavailable`.** Start the daemon, or name its socket.
