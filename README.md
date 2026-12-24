# denubis-plugins

A shared source repository for customised Claude Code, Codex, and Antigravity CLI
plugins, plus workspace experiments under `experiments/`. Provider-neutral skills live
once under `plugins/<name>/skills/`; provider manifests, hook registrations, invocation
metadata, commands, and agent adapters express only the provider-specific transport.

The repository is forked from [ed3d-plugins](https://github.com/ed3dai/ed3d-plugins).

## Core workflow

`denubis-plan-and-execute` routes non-trivial design, implementation, debugging, review,
verification, human acceptance, and Git integration work to the procedure that owns the
next consequential decision.

Its [README](plugins/denubis-plan-and-execute/README.md) describes the workflow from
design to delivery, and what each approval authorises.

## Provider support

Every skill is exposed from one `SKILL.md` tree to Claude Code, Codex, and Antigravity.
Provider manifests and invocation metadata are adapters; they do not copy the procedures.

The tables below say what each plugin is for. The catalogues a harness installs from are
[`.claude-plugin/marketplace.json`](.claude-plugin/marketplace.json) and
[`.agents/plugins/marketplace.json`](.agents/plugins/marketplace.json). Setup, limits, and
behaviour are described by each plugin's own README, where it has one.

### Skill-bearing plugins (Claude Code, Codex, and Antigravity)

| Plugin | Shared behaviour |
|---|---|
| `denubis-plan-and-execute` | Design through implementation, verification, UAT, and Git lifecycle ([README](plugins/denubis-plan-and-execute/README.md)) |
| `denubis-00-getting-started` | Onboarding, package-install safety policy, and `/denubis-00-getting-started:setup`, which [checks and repairs](#check-an-installation) a Claude Code installation |
| `denubis-basic-agents` | Provider-native delegation by functional role, and the brief every worker gets |
| `denubis-research-agents` | Codebase, internet, combined, remote-code, and academic research routing |
| `denubis-extending-agents` | Plugin, agent, skill, directive, and project-context maintenance |
| `denubis-academic` | Academic revision, manuscript review, and Zotero-backed source work ([README](plugins/denubis-academic/README.md)) |
| `denubis-git-commit` | Intentional local commits and durable-record checks ([README](plugins/denubis-git-commit/README.md)) |
| `denubis-crash-recovery` | Deterministic Claude session-state triage ([README](plugins/denubis-crash-recovery/README.md)) |
| `denubis-external-agents` | Mail between agent sessions, any-to-any tmux supervision, Codex review, and Fable consultation ([README](plugins/denubis-external-agents/README.md)) |
| `denubis-project-notes` | Project-owned notes inventory and relevant prior-chat retrieval ([README](plugins/denubis-project-notes/README.md)) |
| `denubis-token-estimator` | Reproducible Claude Code and Codex usage measures ([README](plugins/denubis-token-estimator/README.md)) |

### Hook and continuation plugins (Claude Code and Codex)

| Plugin | Claude | Codex | Role |
|---|---|---|---|
| `denubis-hook-branch-bg` | Yes | Yes | Colours the terminal by repository and branch (needs an OSC 11 terminal and `/proc`; [details](docs/architecture/plugins/denubis-hook-branch-bg/0-context.md)) |
| `denubis-hook-code-quality-guard` | Yes | Yes | Blocks two unsafe kinds of code in file edits; code written by a shell command is not checked ([README](plugins/denubis-hook-code-quality-guard/README.md)) |
| `denubis-hook-gh-fork-guard` | Yes | Yes | Blocks `gh` commands that name a repository other than yours, and at most advises when a command names none ([README](plugins/denubis-hook-gh-fork-guard/README.md)); on Claude Code it runs through the dispatcher below |
| `denubis-hook-instruction-budget` | Yes | Yes | Warns when the always-loaded instructions grow too long ([README](plugins/denubis-hook-instruction-budget/README.md)) |
| `denubis-hook-question-zone` | Yes | Yes | Queues questions for you and looks for an answer you already gave ([README](plugins/denubis-hook-question-zone/README.md)) |
| `denubis-hook-pretooluse-dispatcher` | Yes | — | Runs several shell-command guards in order and merges their results; Codex merges hook results itself ([README](plugins/denubis-hook-pretooluse-dispatcher/README.md)) |
| `denubis-hook-quiet-agents` | Yes | — | Quietens repeated notices from idle agents ([README](plugins/denubis-hook-quiet-agents/README.md)) |
| `denubis-hook-compact-nag` | Yes | — | Prompts a handover shortly before Claude Code would compact the session, and resumes after the compaction it asks for ([README](plugins/denubis-hook-compact-nag/README.md)) |
| `denubis-hook-agent-worktrees` | Yes | — | Stops Claude Code from making its own worktrees for agents ([README](plugins/denubis-hook-agent-worktrees/README.md)) |
| `denubis-hook-reload-plugins` | Yes | — | Has each open interactive session reload its plugins when your refresh script asks, and records the ones that could not ([README](plugins/denubis-hook-reload-plugins/README.md)) |
| `denubis-hook-agent-notice-log` | Yes | — | Logs prompts and agent notices ([README](plugins/denubis-hook-agent-notice-log/README.md)) |
| `denubis-hook-carry-on` | — | Yes | Resumes a session that stopped with authorised work left ([README](plugins/denubis-hook-carry-on/README.md)) |

Hook-only plugins are not claimed for Antigravity; `denubis-external-agents` ships its
own Antigravity `hooks.json` alongside its shared skills. Provider boundaries and runtime
evidence are recorded in the
[Codex compatibility matrix](docs/audits/2026-08-16-codex-plugin-compatibility-matrix.md).

## Install for Codex CLI

Codex reads `.agents/plugins/marketplace.json`. From a local checkout:

```bash
codex plugin marketplace add /absolute/path/to/brian-ed3d-plugins
codex plugin list --marketplace denubis-plugins --available --json
```

Install the plugins you want with `codex plugin add <name>@denubis-plugins`: any
skill-bearing plugin, or a hook plugin marked "Yes" for Codex above.
Codex applies its normal hook-trust boundary: start `codex`, inspect `/hooks`, and trust
an installed hook only after verifying its source and command.

Per-skill `agents/openai.yaml` files provide discovery metadata. Pull-request creation,
local main merges, upstream synchronisation, crash triage, usage measures, session naming,
and external-agent operations are explicit-only. Every other procedure, committing
included, may be selected when the task matches.

## Install for Claude Code

Inside Claude Code, add the marketplace:

```text
/plugin marketplace add https://github.com/Denubis/denubis-plugins.git
```

Install only the components you need, for example:

```text
/plugin install denubis-plan-and-execute@denubis-plugins
/plugin install denubis-academic@denubis-plugins
/plugin install denubis-git-commit@denubis-plugins
/plugin install denubis-project-notes@denubis-plugins
/plugin install denubis-token-estimator@denubis-plugins
```

Install `denubis-hook-pretooluse-dispatcher` with the Claude `gh` fork guard, which does
nothing without it. Read [what the guard covers](docs/architecture/constraints.md#hook-boundaries)
before relying on it.

If an older installation reports `denubis-bib` or still has `denubis-bibliography`,
follow the
[academic setup and migration runbook](plugins/denubis-academic/skills/using-bibliography/references/setup-and-migration.md).

## Install for Antigravity CLI

Every skill-bearing plugin carries a native `plugin.json` manifest beside its shared
skill tree. The installer uses this repository's Python environment, so run `uv sync`
first if you have not. Validate and install the plugins with:

```bash
scripts/install_antigravity_plugins.sh
```

The installer projects each bundle to a temporary Antigravity copy, validates every copy
before installing any, and installs those copies. Agent model tiers are set to `inherit`
in the copy and Claude tool names are translated to Antigravity tool names while keeping
shared skills intact. Antigravity does not load the `commands/` files. Start a new `agy`
session to use the plugins, and run `agy plugin list` to inspect the imported set.

The installer does not remove renamed plugins. If an older install still has
`denubis-extending-claude`, run `agy plugin uninstall denubis-extending-claude`.

`denubis-external-agents` intentionally omits `mcp_config.json` on Antigravity and uses
`supervision-ctl` over `/tmp/denubis-supervision-<uid>/hub.sock` instead. See
[plugins/denubis-external-agents/README.md](plugins/denubis-external-agents/README.md)
for setting up `supervision-ctl`, `agent_record` PostgreSQL, and `supervision-daemon`.

## Check an installation

Inside Claude Code, type:

```text
/denubis-00-getting-started:setup
```

It checks the marketplace, which plugins are enabled, their versions, the status line, the
shell-command dispatcher, and the Python environments of the plugins' scripts, and repairs
what it finds wrong. Run it after installing, and when a plugin's hook reports an error.

## Updating

Nothing here updates by itself unless you turn that on. Each section says how to update and
what a session that is already open then needs. The command-line tools of
`denubis-external-agents` are installed apart from the plugin, so
[install them again](plugins/denubis-external-agents/README.md#2-install-the-denubis-supervision-cli-tools-non-editable)
after you update it.

### Claude Code

Inside a session, run `/plugin`, go to **Marketplaces**, select `denubis-plugins`, and
choose **Update marketplace**. That updates every plugin you installed from it. The same
menu turns on automatic updates, which are off at first.

From a shell, refresh the marketplace, then update each plugin by name:

```bash
claude plugin marketplace update denubis-plugins
claude plugin update denubis-git-commit@denubis-plugins
```

Closing the `/plugin` menu reloads the plugins in that session. In every other open session,
type `/reload-plugins`; until you do, the hooks of an updated plugin fail there. If Claude
Code refuses because the reload changes the tools it has sent, either type
`/reload-plugins --force`, which makes the next message read the whole conversation again at
full price, or start a new session.

To have open sessions reload without typing in each, install
`denubis-hook-reload-plugins`. It acts when your own update script writes
[a request file](plugins/denubis-hook-reload-plugins/README.md#for-the-script).

### Codex

From the checkout you added as the marketplace, fetch the new version and install each
plugin again:

```bash
git pull
codex plugin add denubis-git-commit@denubis-plugins
```

When any file of a plugin changes, Codex withdraws its trust from that plugin's hooks. Every
new window then stops at "Hooks need review" and starts no conversation until you answer. Look
at what changed, then trust the hooks there, or continue without them and approve them later
in `/hooks`.

An open session keeps failing on those hooks, even after you approve them elsewhere. Quit it
and continue the conversation with `codex resume`.

### Antigravity

From the checkout, fetch the new version and run the installer again:

```bash
git pull
uv sync
scripts/install_antigravity_plugins.sh
```

Open `agy` sessions run updated hook scripts at once. Start a new session if a plugin is
new or its `hooks.json` changed.

## CLI wrappers and standalone approver

| Wrapper | Harness | Install source |
|---|---|---|
| `claudew` | Claude Code | Symlink `plugins/denubis-plan-and-execute/scripts/claude-wrapper.sh` to `~/.local/bin/claudew` ([details](plugins/denubis-plan-and-execute/README.md#claudew-scriptsclaude-wrappersh)) |
| `agyw` | Antigravity (`agy`) | Symlink `plugins/denubis-plan-and-execute/scripts/agy-wrapper.sh` to `~/.local/bin/agyw` ([details](plugins/denubis-plan-and-execute/README.md#agyw-scriptsagy-wrappersh)) |
| `codexw` | Codex | Installed to `~/.local/bin/codexw` via `uv tool install --force ./plugins/denubis-external-agents` ([details](plugins/denubis-external-agents/README.md#2-install-the-denubis-supervision-cli-tools-non-editable)) |

The standalone command approver lives in a separate repository (deployed to
`~/.claude/hooks/approver/`) and owns its base Claude Code, Codex, and Antigravity hook
installations. See
[Approver wiring across harnesses](plugins/denubis-external-agents/README.md#6-approver-wiring-across-harnesses-optional-separate-repo)
for how this repository connects to it.

## Requirements

- Git for repository and worktree operations.
- Python 3.14+ and `uv` for hook scripts, supervision tooling, bibliography helpers, and token-estimator scripts (ADR 0038).
- Zotero with Better BibTeX for bibliography resolution and rendering.
- `gh` only for requested pull-request operations.

Language versions, test runners, cache locations, database conventions, and architecture
ownership come from the project being changed. The plugins do not replace those decisions
with universal defaults.

## Working on this repository

[AGENTS.md](AGENTS.md) gives the repository layout, commands, and contributor rules.
[docs/architecture/README.md](docs/architecture/README.md) covers cross-cutting
boundaries, constraints, and decision records.

## Attribution and license

Derived from [`ed3dai/ed3d-plugins`](https://github.com/ed3dai/ed3d-plugins) by Ed Ropple,
which derives from [`obra/superpowers`](https://github.com/obra/superpowers) by Jesse
Vincent. Original Superpowers material is MIT-licensed. Other content is
[CC-BY-SA-4.0](http://creativecommons.org/licenses/by-sa/4.0/).
