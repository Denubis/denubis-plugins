# denubis-external-agents — Context (Level 0)

> System boundary: any-to-any tmux supervision hub (`denubis_supervision`), capability-negotiated
> harness adapters (Codex, Claude Code, Antigravity `agy`), and cross-model peer-review
> procedures that obtain work from a separate session and return it as a source-labelled claim.

## Context

```mermaid
flowchart LR
    H[Human]
    S[Supervisor harness: Claude / Codex / agy]
    D[supervision-daemon + MCP / supervision-ctl]
    DB[(agent_record PostgreSQL)]
    W[Supervised worker: Claude / Codex / agy]
    G[Git worktree and /tmp staging]
    T[tmux window]

    H -->|authorises supervision or approval mandate| S
    S -->|MCP or CLI| D
    D -->|durable state and audit| DB
    D -->|adapter transport, zero scraping| W
    W -->|fail-open hooks or RPC events| D
    D -->|stage gitignore-filtered review tree| G
    T <-->|same-window pane lifecycle| D
```

## External entities

| Entity | Role at the boundary |
|---|---|
| Human | Authorises supervision, grants time-boxed cross-family approval mandates, judges results, and owns commits. |
| Supervisor harness (`claude`, `codex`, `agy`) | Stages tasks, dispatches under explicit mandates, verifies returns, and records review dispositions. |
| Supervised worker (`claude`, `codex`, `agy`) | Executes bounded prompts in a joined tmux pane; self-report is never evidence. |
| `agent_record` PostgreSQL | Durable authority for presences, supervisor instances, edges, approval mandates/audit, dispatches, returns, and deduplicated events. |
| Fable advisor | Supplies judgement from another model on explicit human request naming both model and effort. |
| Git worktree and `/tmp` staging | Bounds the working and disclosure surface for launchers and cross-model review passes. |
| tmux | Hosts same-window pane lifecycle (`split-window`, `respawn-pane`, `kill-pane`, non-scraping `Escape`) with zero screen scraping. |

## What the plugin ships

| Component | Current responsibility |
|---|---|
| `denubis_supervision` (`supervision-daemon`, `supervision-ctl`, `mcp_server`) | Unix-socket NDJSON hub (`/tmp/denubis-supervision-<uid>/hub.sock`), `agent_record` PostgreSQL service, epicycle review gate, CLI transport (`supervision-ctl`, primary surface for `agy` without `mcp_config.json`), and MCP server for Claude (`.mcp.json`) and Codex (`codex-mcp.json`) (`plugins/denubis-external-agents/src/denubis_supervision/`). |
| Harness adapters (`adapters/codex.py`, `adapters/claude.py`, `adapters/agy.py`) | Capability-negotiated transports: Codex WebSocket JSON-RPC, Claude `$CLAUDE_CODE_MESSAGING_SOCKET` + held `PermissionRequest` coordinator, and Antigravity multi-LS `agy agentapi` with RAM-only CSRF tokens and scrubbed `ANTIGRAVITY_*` spawn env. |
| `review_pass.py` | Ephemeral cross-model proposer/verifier split (`mandate = "review"`): refuses same-harness passes, stages a gitignore-filtered `/tmp` tree (gating gitignored `--include` behind `--include-confirmed`), enforces mechanical read-only spawn flags per harness, verifies quotes with `grep -nF`, and tears down edge/pane/staging in `finally`. |
| Provider hooks (`hooks/claude-hooks.json`, `hooks/supervision-claude.py`, `hooks/codex-hooks.json`, `hooks/supervision-codex.py`, `hooks.json`, `scripts/agy_hook.py`) | Stdlib-only PEP 723 fail-open (`<500 ms` connect) hooks correlating Claude by stdin `session_id`, Codex by stdin `session_id` (falling back to `CODEX_THREAD_ID`), and Antigravity by stdin `conversationId` / `ANTIGRAVITY_CONVERSATION_ID` plus `TMUX_PANE`; suppressing Claude `compact-nag` during compaction handover and forwarding `PermissionRequest` decisions. |
| `supervising-codex` | Any-to-any supervision procedure covering `supervision-ctl`, MCP tools, mandate boundaries, epicycle gate, `review-pass`, and verification (`plugins/denubis-external-agents/skills/supervising-codex/SKILL.md`). |
| `codex-peer-review` | Falsification-first external peer review with mandatory `grep -nF` quote provenance (`plugins/denubis-external-agents/skills/codex-peer-review/SKILL.md`). |
| `consulting-a-fable-advisor` | Handles human-triggered Fable consultation (`plugins/denubis-external-agents/skills/consulting-a-fable-advisor/SKILL.md`). |
| `codex_supervisor.py` / `tmux-send-guard` | Legacy single-harness Codex wrapper and send guard retained for backwards compatibility (`plugins/denubis-external-agents/scripts/`). |

## Boundary and failure modes

- **Zero AI-accessible terminal scraping:** unsupported capabilities return explicit
  `refused (unsupported_capability)` (for example, `compact` on Claude directing a
  handover prompt with `context = "unknown"`). The package's only `capture-pane` calls are
  the two server-only Antigravity pane checks inside
  `plugins/denubis-external-agents/src/denubis_supervision/adapters/agy_input_guard.py`:
  `check_agy_dialog_open` (backing `Capability.APPROVE` in
  `plugins/denubis-external-agents/src/denubis_supervision/adapters/agy.py` via atomic
  6-field validation) and `check_agy_sign_in_required` (startup sign-in detection in the
  same adapter).
- **Antigravity transport boundary:** Antigravity intentionally ships without
  `mcp_config.json` (enforced by `tests/test_antigravity_plugins.py`) and calls
  `supervision-ctl` over the `/tmp/denubis-supervision-<uid>/hub.sock` Unix socket.
- **Bypass and standing-grant refusal:** `--dangerously-skip-permissions`,
  `--dangerously-bypass-approvals-and-sandbox`, `-a never`, `-s danger-full-access`,
  unauthorised `agy --mode auto`, and standing approval grants (`allow_always`,
  `accept_for_session`) are mechanically refused.
- **Same-family approval prohibition:** remote approval requires an active, unexpired,
  cross-family `approval_mandate`. Its `cwd_root` and the temporary directories bound the
  worker's directory and file change targets; paths in a command's text are named to the
  supervisor, who judges them. On Claude, native terminal answers
  (`claude_state != "blocked"`) retire the held request immediately while leaving
  concurrent/subsequent requests answerable.
- **Cross-model review boundary:** `review-pass` refuses same-harness runs and rejects
  fabricated quotes via `grep -nF`.
- **Future Mail Milestone split:** asynchronous cross-session local mail and offline
  queues are deferred outside v1 (see ADR 2026-12-06).

## Cross-references

- **Superseding ADR:** [`../../decisions/2026-12-06-bbs-any-to-any-supervision-core.md`](../../decisions/2026-12-06-bbs-any-to-any-supervision-core.md).
- **Plugin manifest:** `plugins/denubis-external-agents/.claude-plugin/plugin.json` and `plugins/denubis-external-agents/.codex-plugin/plugin.json`.
- **Cross-cutting instruction control:** [`../../instruction-control/0-context.md`](../../instruction-control/0-context.md).
- **Shared constraints:** [`../../constraints.md`](../../constraints.md).
