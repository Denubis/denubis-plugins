---
name: creating-a-plugin
description: Use when creating a new Claude Code plugin - covers file structure, manifest format, and component definitions for commands, agents, skills, hooks, and MCP servers
user-invocable: false
---

# Creating a Plugin

A plugin is one folder of skills, agents, hooks and tool servers that Claude Code installs
and loads as a unit. Make one to share a setup, or to use it in several projects. A setup
for one project stays in that project's `.claude/` folder, with no plugin.

Three sources, each for its own kind of question:

- **What a file looks like:** `references/example-plugin.md` holds a complete plugin, file
  by file. Read it before you write the first file, and copy its forms.
- **Every field, event and flag:** the documentation, which changes with each release. Read
  the page for each part you write; the table below names it. Do not write a field, an
  event or a variable from memory.
- **Whether the plugin is right:** the checks under "Check it".

## Name the variable, not the folder

Each installed version of a plugin has its own folder, so a fixed path to it breaks. Claude
Code gives the folder as a variable, `CLAUDE_PLUGIN_ROOT`, written with a dollar sign and
braces. The example shows it in place in a hook, a tool server and a skill.

- Claude Code puts the folder in place of that text in hook commands, in tool server
  settings, and in the text of a skill, command or agent as it loads. In a skill that has
  to *talk about* the variable, write the bare name, as here, or put the example in a file
  under `references/`, which reaches the model unchanged.
- The shell that Claude runs commands in does not have the variable. A script that Claude
  is to run needs its path written into the skill's text with the braces.
- Codex does not fill the variable in. In a skill that both programs load, start each path
  with `<skill-dir>`, and say once that this stands for the folder holding the skill.
- An update replaces the folder. Keep data in the folder that `CLAUDE_PLUGIN_DATA` names,
  which updates leave alone.

## Write it

1. Make the folder and `.claude-plugin/plugin.json`. `name` is the only field that must be
   there; give `version`, `description` and `author` too, because the strict check asks for
   them. Use lower-case words joined by hyphens. Every skill and agent is known by this
   name and its own, as in `json-check:config-reviewer`. The validator refuses a name that
   passes as one of Anthropic's own, such as one that starts with `claude-`.
2. Put only the manifest in `.claude-plugin/`. Everything else stands beside that folder.
3. Add the parts the plugin needs:

   | Part | Place | Documentation page | Also use |
   |---|---|---|---|
   | Skill | `skills/<name>/SKILL.md` | `skills` | `denubis-extending-agents:writing-skills` |
   | Agent | `agents/<name>.md` | `sub-agents` | `denubis-extending-agents:creating-an-agent` |
   | Hooks | `hooks/hooks.json` | `hooks` | |
   | Tool servers | `.mcp.json` | `mcp` | |
   | Anything else, and each manifest field | | `plugins/manifest-reference` | |

   A page's address is `https://code.claude.com/docs/en/<page>.md`.
4. Leave parts in these places and out of the manifest. A manifest entry for `agents` or
   `commands` replaces the usual folder, so files you add there later do not load. Paths in
   the manifest start with `./`.

Write a skill where you would have written a slash command. A skill runs by name in the
same way, and takes arguments, unless its front matter has `user-invocable: false`, which
keeps it for the model. `commands/` is the older form. If you keep a command, do not
give a skill the same name: both would be `/<plugin>:<name>`.

### Hooks

- The file has one `hooks` object. Each key in it is an event, holding a list of groups;
  each group has its own `hooks` list and, on the events that take one, a `matcher`.
- The hook reads one JSON object from standard input, with `hook_event_name`, `cwd` and,
  for tool events, `tool_name` and `tool_input`. No environment variable carries the
  tool's name, its input or the files it touched.
- Exit 2 blocks the action on the events that can block, such as `PreToolUse`, and gives
  standard error as the reason. After `PostToolUse` it shows the message to Claude. When a
  hook fails in any other way, the action normally goes ahead. For a hook that guards
  something, set `"onFailure": "block"` beside its `command`.
- A matcher made only of letters, digits, `_`, `-`, spaces, commas and `|` names whole
  tools: `Write|Edit`. With any other character, such as `.`, it is a regular expression
  that may match anywhere in the name. With `*` alone, or no matcher, the hook runs on
  every occurrence of the event.
- The hook runs in every session where the plugin is enabled, whether or not one of its
  skills is used. Narrow the matcher, and exit 0 at once when the event is not yours. Some
  events, such as `Stop` and `UserPromptSubmit`, take no matcher, so there the hook itself
  has to decide.
- Give the program and its arguments separately, as `command` and `args`. A path with a
  space then needs no quotes.

## Check it

1. `claude plugin validate <folder> --strict`. It reads the manifest, the front matter of
   skills, agents and commands, `hooks/hooks.json` and `.mcp.json`, without starting a
   session. It says nothing about a misspelled tool, model or field in an agent, or a
   script that is not there. Check those yourself.
2. Run each hook's command with a sample event on standard input, and look at the exit code
   and standard error. Try one event it should act on and one it should pass.
3. Start a session with it: `claude --plugin-dir <folder>`. This installs nothing. If a
   plugin of the same name is installed, this copy is used instead, unless your
   organisation's managed settings name that plugin.
4. In that session, use each part once. `/plugin` lists what loaded, with an **Errors** tab,
   and `/mcp` shows tool servers. After an edit, type `/reload-plugins`.

If a part is missing, read `https://code.claude.com/docs/en/plugins/troubleshooting.md`.

## Share it

`denubis-extending-agents:maintaining-a-marketplace` owns the marketplace file, versions,
releases and the commands that users install with. To use a plugin on your own machine
without a marketplace, `claude plugin init <name>` starts one in `~/.claude/skills/`, where
every new session loads it.
