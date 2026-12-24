# PreToolUse:Bash dispatcher

Runs your Bash hooks one after another before each shell command in Claude Code, and joins
their answers into one. Claude Code itself runs
[all the hooks for an event in parallel](https://code.claude.com/docs/en/hooks), so two
hooks that both rewrite the command need this to run in a known order.

It needs `uv`, and Linux or macOS. It starts each hook file directly, which Windows cannot
do with a shell script.

## Set it up

1. Install the plugin:

   ```text
   /plugin install denubis-hook-pretooluse-dispatcher@denubis-plugins
   ```

2. For a hook that comes with a plugin, do nothing more. The dispatcher runs the
   `hooks/pretooluse-bash.sh` of every plugin that is turned on in
   `~/.claude/settings.json`.
3. For a hook of your own, link an executable script into the drop folder. The number at
   the front of the name is its [priority](#priority):

   ```text
   mkdir -p ~/.claude/hooks/pretooluse-bash.d
   ln -s /path/to/hook.sh ~/.claude/hooks/pretooluse-bash.d/50-my-hook
   ```

4. If that hook has its own `PreToolUse` entry in `~/.claude/settings.json`, remove the
   entry, or the hook runs twice. Leave the entry of the command approver, `approver.py`:
   it stays registered on its own and does not go into the drop folder.
5. See which hooks run, and in what order:

   ```text
   uv run --script ~/.claude/plugins/marketplaces/denubis-plugins/plugins/denubis-hook-pretooluse-dispatcher/hooks/pretooluse-bash-dispatcher.py --list
   ```

## Add a hook to a plugin

Add an executable `hooks/pretooluse-bash.sh`, with its priority in the first five lines:

```bash
#!/usr/bin/env bash
# dispatcher-priority: 10
```

The script reads Claude Code's `PreToolUse` JSON on standard input. It prints its answer as
JSON, or nothing, and ends with status 0. If it starts a Python hook, use the launch line in
the [hook launcher contract](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/constraints.md#python-runtime).

## Priority

Lower numbers run first. A hook that gives no number has 50.

| Number | Use it for |
|---|---|
| 00–19 | Safety: hooks that deny |
| 20–49 | Checks and advice |
| 50–79 | Hooks that rewrite the command |
| 80–99 | Logging |

To change the priority of another plugin's hook, turn that plugin off and put a script in
the drop folder, under the number you want, that runs the plugin's `pretooluse-bash.sh`.

## How the answers are joined

| Field in a hook's answer | What the dispatcher returns |
|---|---|
| `permissionDecision: "deny"` | That answer alone, at once. Later hooks do not run. A deny without a reason takes its `systemMessage` as the reason, or a general sentence. |
| `permissionDecision: "allow"` | `allow`, if any hook says it, with the last reason given |
| `updatedInput` | The last hook's value |
| `additionalContext`, `systemMessage` | All of them, in order |

Everything else is dropped, including the decisions `ask` and `defer`.

## When a hook fails

A hook fails when it cannot be started, or when it ends with a status other than 0 and gives
no JSON answer. The command goes ahead without that hook, the other hooks still run, and you
see a message such as:

```text
denubis-hook-gh-fork-guard: pretooluse-bash.sh failed (exit 1) and did not check this command; run /denubis-00-getting-started:setup to check and repair plugin environments
```

The setup command repairs what `uv` can repair. To see the hook's own error, run its file by
hand:

```text
echo '{"tool_name":"Bash","tool_input":{"command":"true"}}' | ~/.claude/plugins/marketplaces/denubis-plugins/plugins/denubis-hook-gh-fork-guard/hooks/pretooluse-bash.sh
```

For a hook in the drop folder, the message gives the path of its file and no repair command.
Run that file in the same way.

If the message says that `pretooluse-bash-dispatcher could not run`, the dispatcher itself
did not start, and none of its hooks ran. The setup command checks that too.

## Settings

Each is an environment variable that replaces a path:

| Variable | Default |
|---|---|
| `DISPATCHER_DROP_DIR` | `~/.claude/hooks/pretooluse-bash.d` |
| `DISPATCHER_MARKETPLACE_DIR` | `~/.claude/plugins/marketplaces` |
| `DISPATCHER_SETTINGS_FILE` | `~/.claude/settings.json` |
| `DISPATCHER_CACHE_FILE` | `~/.claude/hooks/.pretooluse-bash-cache` |

The cache holds the list of hooks. The dispatcher makes the list again when a hook file, the
drop folder or the settings file changes, and you can delete the cache at any time.

## Limits

- Every hook reads the original command, not an earlier hook's rewrite.
- Exit status 2 does not block a command here, as it does for a hook that Claude Code runs
  itself. Only a JSON `deny` blocks.
- A plugin turned on only in a project's own settings is not found.
- The dispatcher runs the plugin's copy in the marketplace folder, so updating the
  marketplace changes the hook even before you update the plugin.
- All the hooks together have 15 seconds. After that Claude Code stops the dispatcher and
  the command goes ahead.
