# reload-plugins

A Claude Code mod (a plugin built from a hooks module) that reloads the plugins in every open
session after a script has updated them.

## The problem

Updating a plugin deletes the folder of its old version. A session that is already open still
points there, so each of that plugin's hooks fails with "Plugin directory does not exist"
until somebody types `/reload-plugins` in that session.

## What it does

A script that has updated your plugins writes one file, the request. Each open session looks
for a new request once a second and runs `/reload-plugins` once for it.

- **An idle session** reloads at once. A background shell or a running subagent neither delays
  the reload nor is stopped by it.
- **A session in the middle of a turn** reloads when the turn ends. Until then the hooks of
  an updated plugin still fail there.
- **A session that starts later** has loaded the new versions already and does nothing.

It only acts on the request file. Without a script that writes one, it does nothing. It sends
no request to the model, and leaves runs with nobody at the prompt (`claude -p`, the SDK)
alone.

## What you see

After a reload, only the command's own lines in the conversation:

    ❯ /reload-plugins
      ⎿  Reloaded: 3 plugins · 0 skills · 6 agents · 5 hooks · …

If Claude Code refuses, a line stays under the prompt until the session has reloaded:

    Type /reload-plugins --force: plugins were updated and this session still has the old
    ones. Claude Code said: This reload changes MCP tools (…) …

Claude Code refuses when the reload would add or remove an MCP server's tools and so make the
next message re-read the whole conversation at full price. It does that only where
[tool search](https://code.claude.com/docs/en/prompt-caching#connecting-or-removing-an-mcp-server)
is off or unavailable. The plugin never uses `--force` itself, because that cost is yours to
accept.

## For the script

Both files are in `plugins/reload/` under the configuration folder (`CLAUDE_CONFIG_DIR`, or
`~/.claude`).

`request.json` is the script's. Write it when every install has succeeded, to a temporary
file that you then rename. A new `id` starts a reload:

    {"id": "<unique text>", "requested_at": "2026-12-24T00:12:31.123Z"}

`sessions/<session id>.json` is each session's answer:

    {"session_id": "…", "pid": 12345, "cwd": "/path", "request_id": "…", "state": "reloaded", "detail": ""}

| `state` | Meaning |
|---|---|
| `reloaded` | The session has the versions that were installed when `request_id` was written |
| `waiting` | The reload is asked for and has not happened yet |
| `refused` | Claude Code did not reload; `detail` has its words |

- The answer to a request is the file with that request's `id`. A file with an older
  `request_id` is from a session that has not noticed yet; `null` means it has seen no request.
- `pid` is the `claude` process. A session removes its file when it ends, but a killed one
  cannot, so ignore a file whose process is gone.
- `/clear` and `/resume` change a session's id. Its file moves to the new name within a second.
- A session that cannot write its file (a full disk, say) reloads all the same, and tries the
  file again every second. Until that succeeds the file is missing or out of date.
- Idle sessions answered within 1.4 seconds, and within 2.8 when the plugin was being
  installed for the first time. A file read while it is being written can be
  incomplete; read it again.

## How it knows that a reload happened

The command's answer is not taken as proof. A session writes `reloaded` for one of two reasons:

1. **A new copy of the module started after the request.** Claude Code starts one when this
   plugin itself was updated.
2. **The running copy heard Claude Code load a plugin after the request** (the event
   `plugin.register`). When this plugin did not change, Claude Code keeps its module running,
   so no new copy starts, but it loads every plugin without a hooks module again.

Claude Code 2.1.357 wrote both facts to its debug log during a reload:

    hooks modules unchanged, kept as loaded: denubis-hook-reload-plugins, …
    plugin.register: sample (user, sample@throwaway), judged by denubis-hook-reload-plugins: admitted

A refused reload had neither line.

## Limits

- If every other enabled plugin is built from a hooks module and none of them changed, a
  reload loads nothing that this plugin can hear. It then reports a refusal, with Claude
  Code's words "Reloaded: …" as the reason.
- A request less than a minute old when a session starts may be newer than the plugins the
  session loaded, so that session reloads once more.
- When this plugin itself is updated, the reload restarts the hooks modules of all plugins,
  changed or not. What they keep in `$.state` stays.

## Tests

`claude plugin test plugins/denubis-hook-reload-plugins` runs `tests/reload-plugins.test.ts`
against a stand-in for Claude Code. The test kit cannot raise `plugin.register`, so the tests
for that route call the module's hooks directly.

What a real session does was observed on Claude Code 2.1.357, on 24 December 2026, with a
sample plugin whose hooks log the folder they run from. One refresh and one request went to
four open sessions:

| Session | Result |
|---|---|
| A background shell counting seconds | `reloaded` within 1.2 seconds; the shell went on counting |
| A subagent running for 45 seconds | `reloaded` within 1.4 seconds; the subagent finished, and the sample's hooks then ran from the new folder |
| A turn in progress | `waiting`, then `reloaded` when the turn ended 15 seconds later; the sample's Stop hook had failed at the end of that turn |
| Tool search off, and the refresh gave a plugin its first MCP server | `refused`; `/reload-plugins --force` then made it `reloaded` in a second session set up the same way |

An update of this plugin, a turn stopped by another plugin while the reload was queued, a
session cleared with `/clear` before the request, and a first installation while a session
was open all ended in `reloaded` too.
