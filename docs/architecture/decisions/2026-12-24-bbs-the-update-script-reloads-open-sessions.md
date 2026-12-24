# ADR 2026-12-24-bbs-the-update-script-reloads-open-sessions — An update reaches the sessions that are already open

**Status:** Accepted (2026-12-24). Applied by `denubis-hook-reload-plugins` 1.0.0 in this
repository and by `plugin-refresh`, Brian's own update script, which is kept in the private
`claude-sync` repository.

## Authority evidence

Claude Code session `360d1dac-28fc-42b8-9d48-db649f5eaecf`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl`.
Times are UTC.

- Line 20305, human, record `0237d31b-266e-4852-8e61-50e8e64a9153`
  (2026-12-23T21:55:55.437Z), answering the question "Should I repair plugin-refresh so
  that updating no longer breaks the hooks in sessions you already have open?": "no, but we
  should do proper automatic repair if we can".
- Line 24880, human (a `queued_command` attachment), record
  `80935987-4e9b-41fe-8953-9eb968e074b4` (2026-12-23T23:13:35.028Z), answering the question
  "May the update script renew Codex's approval for hooks from your own plugins that you
  have already approved?": "yes, also why is shit sending tmux send-keys here? What is
  going on?"

Antigravity conversation `95779842-827a-4320-aad5-6eb8a04113c0`, log
`/home/brian/.gemini/antigravity-cli/brain/95779842-827a-4320-aad5-6eb8a04113c0/.system_generated/logs/transcript.jsonl`.

- Line 101, human, step 100 (2026-12-23T22:52:27Z): "and um, as a matter of urgent
  priority, let's get the reload plugins done as part of the plugin refresh script for all 3
  harnesses please, because this is fucking broken". It is later than line 20305 above and
  settles where the repair goes: in the script.

Exact raw resolver:

```sh
sed -n '20305p;24880p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl
sed -n '101p' /home/brian/.gemini/antigravity-cli/brain/95779842-827a-4320-aad5-6eb8a04113c0/.system_generated/logs/transcript.jsonl
```

## Context

An update used to reach only sessions started after it. What an open session did instead,
observed on 24 December 2026:

- **Codex 0.179.0.** `codex plugin add` deletes the old folder. At the next turn each hook of
  that plugin fails with "plugin contents changed; hook approval required", until a person
  approves it again.
- **Claude Code 2.1.357.** A session keeps the old version until somebody types
  `/reload-plugins` in it.
- **Antigravity.** A plugin's folder keeps its path, so an open session runs the new hook
  scripts at once.

## Decision

1. After its installs `plugin-refresh` has each open session of the three programs load the
   plugins that changed, and prints one line for each session: it has reloaded, it will when its
   turn ends, it was asked to and gives no proof, or what a person must do and in which tmux pane.
   It tells nobody when no plugin changed.
2. It types into no terminal. Claude Code sessions read a request file, through
   `denubis-hook-reload-plugins`. Codex is asked over its app server's socket. Antigravity needs
   no telling; the script checks that each session watches the new folders.
3. "Reloaded" is printed only on proof. An answer of "ok" is none, because both Claude Code and
   Codex can give it without having reloaded. For Codex the proof is that the hooks a conversation
   has loaded differed from those installed before the request and match them after it.
4. The script renews Codex's approval for a hook only if all of these hold: Codex had it as
   approved just before the install; this refresh changed its plugin; its event, matcher and
   command are the same. The script installs only from the repositories in its own list, which are
   Brian's. A hook that is new, changed or was not approved waits for Brian, and is named.
5. A session that cannot reload makes the script end with an error. It never undoes an install.

## Evidence

The trials used a scratch Codex configuration with a stand-in model, and throwaway Claude Code
sessions. The finished script then ran from end to end against such a Codex, with 0.179.0 and with
0.180.0: a session in the middle of a turn, two plain `codex` windows and one with a server of its
own.

| Step | Codex 0.179.0 |
|---|---|
| Update from 1.0.0 to 1.1.0, then `config/batchWrite` with `reloadUserConfig` | Skills, hooks and the tool server come from 1.1.0; both hooks of the next turn fail for want of approval |
| The new hashes stored as approved, then the same request | The hooks of the next turn run, from 1.1.0 |
| The same while a turn runs | The turn completes, and its Stop hook already runs from 1.2.0 |
| A session that is not asked | Its hooks fail on the next two turns, although the hashes are approved |

A hook's hash has two halves. Across four versions the first stayed the same for a hook whose event
and command did not change, and the second changed with any file of the plugin. A Stop hook put in
front of the old one took over its key (`stop:0:0`), so the script compares the first half and
never the key. Of the hooks a conversation has loaded, Codex lists only the first half and the
folder. So changed files under an unchanged version number cannot be proven as loaded, and the
script says that it asked.

Idle Claude Code sessions had reloaded within 1.4 seconds of a request, and one in the middle of a
turn when that turn ended. The plugin's
[README](../../../plugins/denubis-hook-reload-plugins/README.md) lists these trials and says how it
knows that a reload took place.

## Consequences

- Codex asks for approval so that a person looks at changed hook code. For Brian's own plugins
  that look no longer happens at an update; it happens when the change is reviewed and merged.
- Plain `codex` windows share one server, which the first of them starts, and are told through it.
  A window started with `--no-daemon`, or with most options that change the configuration, has a
  server inside itself that nothing else can reach. The script names its pane, and the person quits
  it and runs `codex resume`.
- An Antigravity session is named for a restart when a `hooks.json` or `mcp_config.json` changed,
  because whether it reads those again is not known.
- Claude Code refuses a reload that would change the tools it has already sent, if its tool
  search is off. The plugin does not force it, because that costs a full reading of the
  conversation. The person types `/reload-plugins --force`.
