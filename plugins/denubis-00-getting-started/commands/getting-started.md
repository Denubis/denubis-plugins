---
description: Show the denubis-plugins README and getting started information
allowed-tools: Read
disable-model-invocation: true
---

# Getting Started with denubis-plugins

The README belongs to the marketplace, so this plugin's own folder does not hold it.

1. Read `~/.claude/plugins/known_marketplaces.json` and take `installLocation` from its `denubis-plugins` entry.
2. Read `README.md` in that directory. If the entry or the file is missing, give the user <https://github.com/Denubis/denubis-plugins#readme> and stop.
3. Show the user the README from the top to just before its first heading that begins with "Install", without changing the wording.
