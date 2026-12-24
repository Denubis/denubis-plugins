# Instruction control — Context (Level 0)

> System boundary: the cross-cutting system that supplies instructions to Claude Code,
> Codex, and Antigravity CLI sessions, constrains selected actions, recalls project
> knowledge, and records evidence about what happened. Plugins and marketplaces are
> deployment packaging within this system, not its architectural boundary.

This document separates repository source from the live state observed on host
`foa4008439` on 2026-12-10. Foundational system-boundary decisions originate in
[`2026-08-11-instruction-control-system.md`](../../design-plans/2026-08-11-instruction-control-system.md),
and global-instruction compilation and per-harness delivery follow
[`2026-12-03-global-instructions-redesign.md`](../../design-plans/2026-12-03-global-instructions-redesign.md).

## Context

```mermaid
flowchart LR
    H[Human]
    C["Claude Code, Codex, or Antigravity session"]
    U["Tracked instructions/ source and build_instructions.py"]
    G["Compiled global targets (CLAUDE.md, config.toml developer_instructions + AGENTS.md, GEMINI.md)"]
    P[Project CLAUDE.md or AGENTS.md]
    S[Global settings]
    O[Output style]
    K[Skills, agents, commands]
    X[Direct and plugin hooks]
    N[Project .notes]
    T[Session transcripts]
    E[Tests, logs, and external touchstones]
    R[Tracked plans, ADRs, and architecture]
    I[Installed plugin cache]
    Q[Plugin source checkout]

    H -->|request, ruling, and opt-in --install| C
    U -->|--check, --diff, --install| G
    G -->|startup prose or developer_instructions| C
    P -->|project prose| C
    S -->|enables and configures| O
    S -->|registers direct hooks| X
    I -->|registers plugin hooks and components| X
    I -->|loads on demand or at events| K
    O -->|continuous prose| C
    K -->|procedure or delegated judgement| C
    X -->|deny, side effect, warning, or additionalContext| C
    C -->|reads at task entry| N
    C -->|actions and model claims| E
    C -->|writes session record| T
    T -->|candidate authority evidence| R
    E -->|external result| R
    R -->|current decisions and system map| C
    Q -->|release and install| I
```

The diagram distinguishes two kinds of control. Prose and loaded components influence
model behaviour. A hook controls an action only when it returns a permission decision or
performs the side effect itself. `additionalContext` is advice even when a hook delivered
it.

## Current surfaces

| Surface | Producer and owner | Consumer | Current mechanism | Authority or evidence | Invalidation and failure |
|---|---|---|---|---|---|
| Compiled global instructions | [`instructions/shared-core.md`](../../../instructions/shared-core.md), [`instructions/overlays/`](../../../instructions/overlays/), and [`instructions/build_instructions.py`](../../../instructions/build_instructions.py) | Claude Code (`~/.claude/CLAUDE.md`), Codex (`~/.codex/config.toml` `developer_instructions` in `role: "developer"`, `project_doc_fallback_filenames` including `"CLAUDE.md"`, and `~/.codex/AGENTS.md` injected after `<multi_agent_mode>`), and Antigravity CLI (`~/.gemini/GEMINI.md` `<RULE[user_global]>`) | Compiled from one Shared Core (`<= 80` lines) plus model-grained overlays (`<= 120` lines and `<= 12,288` bytes per target), deployed atomically with `.bak.<timestamp>` backups via `build_instructions.py --install` | [`2026-12-03-global-instructions-redesign.md`](../../design-plans/2026-12-03-global-instructions-redesign.md), [`tests/test_build_instructions.py`](../../../tests/test_build_instructions.py), and `build_instructions.py --diff` | Repository edits do not affect live sessions until `--install` runs. `build_instructions.py --diff` exits non-zero on live drift (including missing `"CLAUDE.md"` in `project_doc_fallback_filenames`). Prose still carries no execution receipt. |
| Project `AGENTS.md` | Repository maintainers | Claude Code, Codex, and Antigravity sessions in this repository | Loaded as project instructions; Claude Code reads it because the repository has no `CLAUDE.md` | [`AGENTS.md`](../../../AGENTS.md) | Contains runtime boundaries, commands, repository contracts, and finding aids only. Wording changes are reviewed under [`docs/review-rubrics/instruction-control.md`](../../review-rubrics/instruction-control.md) rather than hash-pinned by tests. |
| Global rules | Human-maintained, machine-local configuration | Matching Claude sessions | Loaded by Claude Code | Live `~/.claude/rules/`, when present | Machine-local drift outside `instructions/build_instructions.py`, though counted by `instruction-budget.py --provider claude`. |
| Output style | Plugin source, selected by global settings | Every response in the configured Claude session | Claude Code loads the selected Markdown style (`plugins/denubis-academic/output-styles/academic-writing.md`) | Live settings and installed plugin files | Machine-local settings can drift from plugin source until refreshed. |
| Direct hooks | Human-maintained global settings and scripts | Host event dispatcher | Commands registered directly in host `settings.json` (such as `approver`) | Live settings and `~/people/Brian/approver` | Machine-local and outside this repository. A zero exit or context message is not proof that the intended policy held. |
| Plugin hooks | Plugin source, enabled by provider configuration and trust | Provider event dispatcher | Provider manifest points to its hook registration; scripts may be shared | Source files cited in the event table | Source, marketplace metadata, installed cache, trust, and enablement can drift independently. |
| Instruction-budget alarm | `denubis-hook-instruction-budget` | Human at Claude Code or Codex startup | Measures the effective global-plus-local instruction chain (including Codex `config.toml#developer_instructions` as `scope="global"` alongside `AGENTS.md` and project docs) and emits `systemMessage` when it exceeds 200 lines or 32,768 bytes | [`instruction-budget.py`](../../../plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py) and [`tests/test_instruction_budget_guard.py`](../../../tests/test_instruction_budget_guard.py) | Advisory only: it neither blocks startup nor adds model context. With `--provider claude` it counts `CLAUDE.md` and `.claude/rules/` files, and `AGENTS.md` where no project `CLAUDE.md` or `CLAUDE.local.md` is on the path. It does not read Claude Code's Project instructions setting. Codex's separate project-chain loader limit (`project_doc_max_bytes`) excludes global `developer_instructions` and `AGENTS.md` and is reported independently. |
| Skills and commands | Plugin source | Main session when invoked or selected | Shared Markdown procedures load on demand; provider metadata controls discovery and invocation | Plugin source files and `plugins/<name>/README.md` where present | Applicability and completion depend on model judgement unless a separate check supplies evidence. |
| Agents and external advisors | Plugin source plus model/runtime | Main session and human | Delegated work returned as model output or supervised over `supervision-daemon` | Source-tagged result; some paths verify source access | A fluent report is not proof. The proposer and verifier can share blind spots. |
| Project notes directory | Human-approved, gitignored project memory | Main session when recovery is invoked or a named dependency requires it | `denubis-project-notes` inventories the main repository and resolves relied-on raw sources; active task `todo` and `worklog` ledgers, open-question tickets, and verbatim human rulings bypass the note-maintenance proposal gate (`ADR 2026-12-10-bbs-live-worklog-needs-no-approval`), while open questions in Codex show immediately as `denubis-hook-question-zone` searches in the background | Project notes directory, including hidden and ignored scope | Hidden and ignored scope makes incomplete search look empty. Selection can omit a relevant note; frontmatter and referenced evidence can drift. Operational coordination databases are not durable project memory. |
| Human transcripts | Claude, Codex, and Antigravity runtimes | Human, `cc-search-chats`, authority-bearing documents | Vendor JSONL and transcript archives indexed by `cc-search-chats` (schema v5 across `claude`, `codex`, and `antigravity`) | Raw record and exact message locator | Provider schemas and coverage boundaries differ. A summary or model quotation is not the human invocation. |
| Plans, ADRs, notes, constraints, and architecture | Repository or project authors | Humans and future sessions | Markdown memorials and living maps | Resolvable source pointer or repository evidence | A broken pointer is an integrity defect. Correction layers create palimpsests rather than current documents. |
| Tests and hook logs | Executed mechanism | Human or a downstream gate | External result bound to an artifact or event | Test output or structured log | Self-report is not evidence. A result without subject identity or invalidation rules cannot bind later action. A test that only matches source wording observes the edit rather than correctness. |

## Event topology

This is the source registration topology, not a claim that every hook is installed or
fires successfully on every machine.

| Event | Registration | Effect class | Observable behaviour |
|---|---|---|---|
| `SessionStart` | global settings | Context | Emits the current date. |
| `SessionStart` | `denubis-plan-and-execute` on Claude Code only | Side effect | Updates the crash-recovery live marker in a session that `claudew` started, and does nothing in any other; Codex's explicit empty registration excludes this Claude-only protocol (`plugins/denubis-plan-and-execute/hooks/claude-hooks.json`). |
| `SessionStart` | `denubis-hook-branch-bg` on Claude Code and Codex | User-interface side effect | Recolours the terminal from repository and branch identity through provider-specific registrations and one shared script; ordinary success is silent (`plugins/denubis-hook-branch-bg/hooks/branch-bg.py::main`). |
| `SessionStart:startup` | `denubis-hook-instruction-budget` on Claude Code and Codex | User-interface warning | Measures the combined always-on global and local instruction chain (including Codex `config.toml#developer_instructions`) against the intersection policy of at most 200 lines and 32,768 bytes. It emits only `systemMessage` on excess and stays silent within budget (`plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py::main`). |
| `SessionStart` | `denubis-external-agents` on Claude Code, Codex and Antigravity | Side effect | Registers a session that runs in a tmux pane with the supervision service, which refuses windows opened with plain `codex`. Claude Code and Codex also say why the session started. For Antigravity the service leaves out the conversations of sub-agents (`plugins/denubis-external-agents/hooks/supervision-claude.py` and `supervision-codex.py`; for Antigravity `scripts/agy_hook.py`, registered in the plugin's root `hooks.json`). |
| `Stop` | `denubis-external-agents` on Claude Code, Codex and Antigravity | Turn control | Reports the end of the turn to the supervision service, which also finds a `/clear` that it missed. If a message is waiting for the session, it keeps the session going and gives the message as the reason, except on Claude Code during a compaction handover (same scripts). |
| `PermissionRequest` | `denubis-external-agents` on Claude Code and Codex | Permission decision on Claude Code; report on Codex | On Claude Code it holds the request with the supervision service and returns the supervisor's allow or deny, or nothing. On Codex it only reports the request (same scripts). |
| `PostToolUse`, `PostToolUseFailure` | `denubis-external-agents` on Claude Code; `PostToolUse` alone on Antigravity | Side effect; context | Reports that a tool call finished or failed, without its content (same scripts). On Claude Code a second `PostToolUse` script passes a teammate pane's "You should know" offer to the session that leads it (`plugins/denubis-external-agents/hooks/supervisee-offers.py`). |
| `SessionStart`, `Stop`, `UserPromptSubmit`, `SubagentStop`, `Interrupt`, `SessionEnd` | `denubis-hook-carry-on` on Codex only | Side effect | `SessionStart` and `Stop` enrol the session with a detached watcher, which may resume it when it stops with authorised work left; the other events update that enrolment (`plugins/denubis-hook-carry-on/hooks/carry_on/`). |
| `PreToolUse:Bash` / `run_command` | global approver | Permission decision or context | Runs the machine-local approver before shell commands across Claude Code, Codex, and Antigravity CLI. This repository does not own or test it. |
| `PreToolUse:Bash` | `denubis-hook-pretooluse-dispatcher` plus sibling guards on Claude Code; `denubis-hook-gh-fork-guard` by itself on Codex | Permission decision or context | The dispatcher discovers sibling `pretooluse-bash.sh` programs; the fork guard can deny a `gh` command or only advise ("Fork isolation" in [`constraints.md`](../constraints.md)) (`plugins/denubis-hook-pretooluse-dispatcher/hooks/hooks.json`, `215efb9`; `plugins/denubis-hook-gh-fork-guard/hooks/pretooluse-bash.sh`, `566f230`, and `codex-hooks.json` beside it). |
| `PreToolUse:Write\|Edit` (Codex: `apply_patch`) | `denubis-hook-code-quality-guard` on Claude Code and Codex | Permission decision | Denies the two code patterns named under "Concrete code-write violations" in [`constraints.md`](../constraints.md) (`plugins/denubis-hook-code-quality-guard/hooks/code-quality-guard.py`). |
| `PostToolUse:request_user_input_async` (background) | `denubis-hook-question-zone` on Codex | Context or user-interface warning | Runs after Codex shows a native question and cannot hold, deny, or rewrite it (`ADR 2026-11-24-bbs-codex-question-search-runs-after-showing`). A fresh Terra searcher searches decision records and chats in the background and passes an earlier human-typed answer as `additionalContext`, or emits a `systemMessage` on lookup failure. Claude's mod queues a clear question first and searches afterwards (`plugins/denubis-hook-question-zone/hooks/codex-hooks.json`). |
| `PostToolUse:Bash` | global approver | Context | Runs the same machine-local approver after Bash. |
| `Notification` | global settings | User-interface side effect | Calls the machine-local session notification script. |

Five plugins load a Claude Code mod (`modules` in their `hooks/hooks.json`) instead of registering
commands for events, so they have no row: `denubis-hook-agent-notice-log`,
`denubis-hook-agent-worktrees`, `denubis-hook-compact-nag`, `denubis-hook-question-zone` and
`denubis-hook-quiet-agents`. Each plugin's `README.md` says what its mod does.

## Responsibility boundaries

| Responsibility | Current owner | Boundary |
|---|---|---|
| Human authority | The original human invocation in a raw transcript | Notes, ADRs, plans, and model reports can point to authority; they do not manufacture it. |
| Current system description | Living architecture | Architecture describes deployed reality. The design plan owns proposed changes until implementation lands. |
| Global always-on invariants | `instructions/shared-core.md`, `instructions/overlays/*.md`, and `instructions/build_instructions.py` | Cross-project operating loop, external touchstones, anti-epicycle boundary, durable-state rules, and model-grained overlays, compiled and deployed opt-in via `--install`. Pre-redesign baseline archived in `instructions/archive/2026-12-07-pre-redesign/`. |
| Project memory | The project notes directory | Notes preserve local observations and feedback. They are neither executable policy nor decision authority by themselves. |
| Decisions | ADRs and dated decision records | A decision record memorialises one decision. Documents relying on a human ruling point to the original record and an exact resolver (`cc-search-chats`). |
| Situational procedure | Skills and commands | Procedures say how to act in a named situation. Their prose does not prove invocation or success. |
| Mechanical action control | Permission hooks and executable gates | Only the matching boundary is controlled. Advisory context from the same hook remains prose. |
| Behavioural feedback | Tests, external results, and event logs | Evidence binds an identified artifact or event. Tests exercise behaviour or processed structure independently of the satisfying edit. Non-executable prose expectations live in [`docs/review-rubrics/instruction-control.md`](../../review-rubrics/instruction-control.md). Model critique and self-description remain claims. |
| Packaging and deployment | Plugin source, marketplace catalogue, installed cache, global settings | These answer what can be installed and what is enabled. They are not the decomposition axis for instruction control. |

## Source and deployment boundary

The repository contains `instructions/` source, plugin source, and Claude Code / Codex
catalogue metadata. A live session consumes machine-local `$HOME` files (`~/.claude/CLAUDE.md`,
`~/.codex/config.toml` + `~/.codex/AGENTS.md`, `~/.gemini/GEMINI.md`), trust decisions, and
installed plugin caches. Therefore a source edit is not evidence of deployment until
`instructions/build_instructions.py --diff` exits `0` against live `$HOME` (and plugins are
refreshed where applicable).

## Exclusions

- Mechanical deny rules in `~/people/Brian/approver` and `~/.gemini/antigravity-cli/settings.json`
  are owned outside this repository.
- Marketplace ordering and catalogue presentation do not define this system boundary.
- Model weights and vendor instruction resolution internals are external.
- The crash-recovery database is documented with its plugin, in
  [`plugins/denubis-crash-recovery/docs/database.md`](../../../plugins/denubis-crash-recovery/docs/database.md).
