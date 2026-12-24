---
description: Check and repair a denubis-plugins installation — uv, plugins, status line, script environments and Bash hooks
allowed-tools: Read, Edit, Write, Bash, Glob, Grep, mcp__denubis-hook-question-zone__ask
disable-model-invocation: true
---

# denubis-plugins setup

Check this machine's denubis-plugins installation, repair what each step says to repair, and report the rest. Take the steps in order. `<marketplace>` is the absolute path of `~/.claude/plugins/marketplaces/denubis-plugins`. Change `~/.claude/settings.json` only where a step says so, and tell the user each change.

Each time a step needs an answer from the user, ask through the question zone's `ask` tool (`mcp__denubis-hook-question-zone__ask`). If it is missing, follow the fallback in the global instruction files.

## 1. Platform and uv

Run `uname -s`. `Linux` is Linux, `Darwin` is macOS, and a name containing `MINGW` or `MSYS` is Windows with Git Bash. On Windows, skip steps 5 and 7.

Run `uv --version`. If `uv` is missing, tell the user that the Python hooks, the status line and many skills need it, and to install it from https://docs.astral.sh/uv/getting-started/installation/. On Windows, a `uv` installed from PowerShell may only be missing from Git Bash's path: its folder is usually `%USERPROFILE%\.local\bin`. Without `uv`, take steps 2 to 4 and 8, and report steps 5 to 7 as skipped.

## 2. Marketplace folder

Check that `<marketplace>/.claude-plugin/marketplace.json` exists and is valid JSON. If it does not, stop, and tell the user to add the marketplace inside Claude Code:

```text
/plugin marketplace add https://github.com/Denubis/denubis-plugins.git
```

## 3. Plugins

A plugin's key is its name in `marketplace.json` followed by `@denubis-plugins`. Look each key up under `plugins` in `~/.claude/plugins/installed_plugins.json`, and under `enabledPlugins` in `~/.claude/settings.json`. Report each plugin as one of these:

- **on**: installed, and `true`;
- **off**: installed, and not `true`;
- **enabled but not installed**: `true`, with no entry under `plugins`. Give the user the command that installs it, `/plugin install <key>`;
- **not installed**: neither. This is a choice, not a fault.

Do not turn a plugin on or install one yourself.

If `denubis-hook-gh-fork-guard` is on and `denubis-hook-pretooluse-dispatcher` is not, warn the user that the guard does nothing in Claude Code without the dispatcher.

On Windows, `denubis-hook-pretooluse-dispatcher`, `denubis-hook-gh-fork-guard` and `denubis-hook-branch-bg` cannot work. If any is on, ask whether to set it to `false`.

## 4. Versions

For each plugin in `marketplace.json`, compare its `version` with the `version` in `<marketplace>/plugins/<name>/.claude-plugin/plugin.json`. Report each difference as a fault in the marketplace. Do not edit either file.

## 5. Status line (Linux and macOS)

Skip this step if `denubis-plan-and-execute` is not on.

`<marketplace>/plugins/denubis-plan-and-execute/docs/workflow-status-line.md` gives the `statusLine` setting in its "Claude Code" section. Compare it with `statusLine` in `~/.claude/settings.json`:

- **No `statusLine`:** ask whether to add the one from the guide.
- **A command that runs a missing file under `<marketplace>`**, such as `workflow-statusline.py`: replace the whole entry with the one from the guide.
- **The guide's command:** add `refreshInterval` if it is missing.
- **Any other command:** the user chose it. Leave it and report it.

Then run the configured command with the sample input from the guide's "Verify" section. It prints two lines and ends with status 0. Report anything else with its error.

## 6. Script environments

A hook that `uv` cannot start shows `<plugin>: <hook> could not run (uv exit N); run /denubis-00-getting-started:setup to check and repair plugin environments`. This step finds the script environment that fails, shows `uv`'s error, and repairs what a download can repair. It changes only `uv`'s cache. Do not delete, move or redirect that cache, and do not edit any script. Run every `uv` command in this step from the session's working directory, as hooks and skills are run.

### 6a. List the copies that run

For each plugin that step 3 found on, take the `installPath` of every record under its key in `installed_plugins.json`. If a path does not exist, report "install record points at a missing directory" and leave it out. If `<marketplace>/plugins/<name>/hooks/pretooluse-bash.sh` exists, also take `<marketplace>/plugins/<name>`: the dispatcher runs that copy.

### 6b. Find and group the scripts

In each copy, use the Grep tool with pattern `^# /// script$`, glob `*.py`, path set to the copy, and output mode `files_with_matches`. Report how many scripts each plugin has. A count of zero means that no `.py` file in that copy has a PEP 723 header line; files without the `.py` suffix are not scanned.

Put each script in one group by its path inside the copy:

- **Hook and tool scripts:** the path starts with `hooks/` or `scripts/`. They are light, and hooks must work at every session or tool call, so step 6c resolves them without asking.
- **Skill scripts:** every other path, for example `skills/using-bibliography/ingest.py`. Some declare large dependencies; the bibliography scripts include `docling`, `easyocr` and `pymupdf`, which can take gigabytes on a fresh cache. Step 6d resolves them only after the user agrees.

`uv sync --script` builds or updates a script's cached environment without running the script. `--offline` restricts it to locally cached data, and `--check` exits with an error when the environment is not up to date, without changing anything.

### 6c. Resolve hook and tool scripts: offline, then online

For a script directly in the copy's `hooks/` folder, use the flags that its launcher uses:

```bash
uv sync --project "<copy>" --script "<script>" --python '>=3.14' --offline
```

For every other hook or tool script:

```bash
uv sync --script "<script>" --offline
```

Exit 0 means that the environment builds from the local cache. For each script that fails offline:

1. Run the same command without `--offline`. This fetches what is missing.
2. If that online run fails, keep `uv`'s complete stderr for the report. The script is still failing.
3. If it succeeds, run the offline command once more. Passing now means that the environment was repaired. Failing again means that it resolves only with network access; [ADR 0046](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/0046-installed-plugins-take-shared-libraries-as-commit-pinned-git-dependencies-and-the-release-skill-owns-the-pin-step.md) records a git dependency pinned by a short hash as one cause.

### 6d. List skill scripts, then resolve them only with consent

1. Read each skill script's `# /// script` block and note its `dependencies`. Then check its environment without building it:

   ```bash
   uv sync --script "<script>" --check --offline
   ```

2. Classify each script from that command's exit status and output:
   - **ready**: exit 0. `uv` prints `Would make no changes`.
   - **needs download**: non-zero exit, and the output has a `Would download N packages` line (`package` when N is 1).
   - **builds from cache**: non-zero exit, a `Would install` line, and no `Would download` line.
   - **cannot resolve offline**: any other non-zero exit. Keep `uv`'s error.
3. If every skill script is ready, report that and skip the question.
4. Otherwise ask the user once. In the context, list every script that is not ready, with its plugin, path, `dependencies` and classification. Ask one question: which of the listed scripts setup should resolve now.
5. For each script the user chose, run `uv sync --script "<script>"` without `--offline`. Report a failure with `uv`'s complete stderr.

Report every skill script the user did not choose as "not resolved: skipped by choice", with its classification. It can still fail the first time its skill runs.

### 6e. Check shared-library pins

If `<marketplace>/pyproject.toml` has no `[tool.uv.workspace]` table, report "pin check skipped: the marketplace checkout has no uv workspace".

1. Read the `members` list from that table. Each member is a path relative to `<marketplace>`.
2. Use the Grep tool with glob `*.py`, path `<marketplace>` and output mode `files_with_matches` twice: once with pattern `^# /// script$` to count the checkout's PEP 723 scripts, and once with pattern `^# .*\bsubdirectory\s*=` to find candidate consumers. Report both counts, so that zero consumers is distinguishable from a scan that saw no scripts.
3. Read the `# /// script` block of each candidate. A `[tool.uv.sources]` entry is either an inline table, `name = { git = "...", rev = "...", subdirectory = "..." }`, or a `[tool.uv.sources.<name>]` table with the same keys. Keep the entries whose `subdirectory` equals one of `members`. List every other entry that has a `subdirectory` as outside this check.
4. For each kept entry, print the last commit that touched the library:

   ```bash
   git -C "<marketplace>" log -1 --format=%H -- "<subdirectory>"
   ```

5. Classify the entry:
   - **current**: `rev` has 40 characters and equals the printed hash.
   - **short hash**: `rev` has fewer than 40 characters. ADR 0046 records that `uv` fetches such a pin on every run, so it fails offline.
   - **stale pin**: the printed hash does not start with `rev`.
   - **missing rev**: the entry has no `rev` key.
   - **no library history**: the git command printed nothing.

   A short `rev` that is also not a prefix of the printed hash is both short and stale. Report every entry that is not current with the consumer path, `rev`, and printed hash. Do not edit pins here. A pin moves only through the release procedure in `denubis-extending-agents:maintaining-a-marketplace`.

## 7. Bash hooks (Linux and macOS)

Skip this step if `denubis-hook-pretooluse-dispatcher` is not on. `<dispatcher>` is `<marketplace>/plugins/denubis-hook-pretooluse-dispatcher`; its `README.md` is the guide to setting up and repairing Bash hooks.

1. List the hooks that the dispatcher runs, with the path of each hook's file:

   ```bash
   uv run --script "<dispatcher>/hooks/pretooluse-bash-dispatcher.py" --list
   ```

   Report each plugin that is on, has `hooks/pretooluse-bash.sh` in its marketplace copy, and is not in the list. Report each file in `~/.claude/hooks/pretooluse-bash.d/` that is not in the list: it is not executable.
2. Run each listed file with a harmless command:

   ```bash
   echo '{"tool_name":"Bash","tool_input":{"command":"true"}}' | "<path>"
   ```

   It must end with status 0. If a file under `<marketplace>` is not executable, run `chmod +x` on it and try again. Report any other failure with its complete error.
3. Find the `PreToolUse` entries in `~/.claude/settings.json` whose `matcher` covers `Bash`. Leave the command approver, `approver.py`: it is registered there on purpose. For each other entry, ask whether to move it into the drop folder, as "Set it up" in the guide describes. Do not remove an entry without moving its hook.

## 8. cc-search-chats

If `~/.claude/plugins/marketplaces/cc-search-chats-marketplace/` exists, report whether `cc-search-chats@cc-search-chats-marketplace` is `true` under `enabledPlugins` in `~/.claude/settings.json`.

## 9. Report

Start with what still needs the user's attention, then what you changed, then one line for each step, including each step you skipped and why. For step 6, give:

- for each plugin, the number of hook and tool scripts and of skill scripts;
- each hook or tool script that was repaired, resolves only online, or still fails, with `uv`'s complete error for a failing script;
- each skill script's classification, the user's answer, and the result for each script that was resolved;
- the two counts of the pin check, and every pin that is not current, with its classification.
