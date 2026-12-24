# A complete example plugin

`json-check` tells Claude when a JSON file it has just written does not parse, and gives
the user a command for checking files. Each heading below is a path inside the plugin's
folder, and the block under it is the whole file.

## `.claude-plugin/plugin.json`

```json
{
  "name": "json-check",
  "version": "1.0.0",
  "description": "Checks that JSON files parse, after each edit and on request",
  "author": { "name": "Your Name" },
  "license": "MIT"
}
```

`hooks/hooks.json`, `skills/`, `agents/` and `.mcp.json` are found by their places, so
the manifest does not list them.

## `scripts/check_json.py`

```python
# /// script
# requires-python = ">=3.12"
# ///
"""Name each file that is not valid JSON, and exit 2 if there is one.

The files are the arguments. With none, the file is the one in the hook event that
Claude Code writes to standard input.
"""

import json
import sys
from pathlib import Path


def main() -> int:
    named = sys.argv[1:] or [json.load(sys.stdin)["tool_input"]["file_path"]]
    broken = 0
    for file in map(Path, named):
        if file.suffix != ".json":
            continue
        try:
            json.loads(file.read_text(encoding="utf-8"))
        except ValueError as error:
            print(f"{file} is not valid JSON: {error}", file=sys.stderr)
            broken = 2
    return broken


if __name__ == "__main__":
    sys.exit(main())
```

A hook that exits 2 has its standard error shown to Claude. After `PostToolUse` the edit
has already happened, so the message is there for Claude to repair the file.

## `hooks/hooks.json`

```json
{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Write|Edit",
        "hooks": [
          {
            "type": "command",
            "command": "uv",
            "args": [
              "run",
              "--no-project",
              "--script",
              "${CLAUDE_PLUGIN_ROOT}/scripts/check_json.py"
            ]
          }
        ]
      }
    ]
  }
}
```

With `args` there is no shell, so a path with a space in it needs no quotes. Without
`args`, `command` is a line for the shell, and the variable goes in double quotes:

```json
{ "type": "command", "command": "\"${CLAUDE_PLUGIN_ROOT}/scripts/check.sh\" | tail -5" }
```

## `skills/check-json/SKILL.md`

````markdown
---
name: check-json
description: Use when the user asks whether JSON files are valid - checks each file and explains the errors
argument-hint: "[file ...]"
---

# Check JSON files

Files named by the user: $ARGUMENTS

If none is named, check every JSON file that git tracks.

1. Run the checker on those files:

   ```bash
   uv run --no-project --script "${CLAUDE_PLUGIN_ROOT}/scripts/check_json.py" <file> ...
   ```

2. For each file it names, give the line at fault and the correction. Change a file only
   if the user asked for a repair.
````

The user types `/json-check:check-json settings.json`. As it loads the skill, Claude Code
writes the arguments in place of `$ARGUMENTS`, and the plugin's folder in place of
`${CLAUDE_PLUGIN_ROOT}`. `${CLAUDE_SKILL_DIR}` gives the folder of this one skill.

## `agents/config-reviewer.md`

```markdown
---
name: config-reviewer
description: Use when JSON configuration has changed and its settings need a second reader - reports unknown, contradictory or unsafe settings without editing
tools: Read, Grep, Glob
model: sonnet
---

You review JSON configuration files. You cannot edit files.

1. Read each file you were given, and the code or schema that reads it.
2. For each problem, report the file and line, the setting, what it does now, and what it
   should be.
3. If you find no problem, say which files and which consumers you read.
```

Claude and the user know this agent as `json-check:config-reviewer`.

## `.mcp.json`

Leave this file out unless the plugin has a tool server. This one starts `server.py`,
which you would write and put in `servers/`.

```json
{
  "mcpServers": {
    "schemas": {
      "command": "uv",
      "args": ["run", "--script", "${CLAUDE_PLUGIN_ROOT}/servers/server.py"],
      "env": { "SCHEMA_URL": "${SCHEMA_URL:-https://json.schemastore.org}" }
    }
  }
}
```

A tool `find` on this server is named `mcp__plugin_json-check_schemas__find` in permission
rules and hook matchers.

## `README.md`

```markdown
# json-check

Tells Claude when a JSON file it has just written does not parse. `/json-check:check-json`
checks files on request, and the `config-reviewer` agent reads changed configuration for
wrong settings.

It needs [uv](https://docs.astral.sh/uv/) on the `PATH`.
```
