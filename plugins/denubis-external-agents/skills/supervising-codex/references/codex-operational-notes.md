# Harness Operational Notes (Codex, Claude, Antigravity)

Detailed transport, quota, context-hygiene, and approval notes backing the
`supervising-codex` skill.

## Capability matrix across harnesses

| Capability | Codex (`codex`) | Claude Code (`claude`) | Antigravity (`agy`) |
|---|---|---|---|
| `presence`, `send`, `wake`, `status`, `tail`, `new` | Yes (WebSocket JSON-RPC over private Unix socket) | Yes (`$CLAUDE_CODE_MESSAGING_SOCKET` NDJSON) | Yes (multi-LS `agy agentapi` with RAM-only CSRF token) |
| `steer` | Yes (`turn/steer`) | Yes (default priority, no `"priority": "later"`) | Yes (`agentapi send-message`) |
| `interrupt` | Yes (`turn/interrupt`) | Yes (non-scraping `Escape`) | Yes (non-scraping `Escape`) |
| `compact` | Yes (`thread/compact/start`, confirmed on `contextCompaction` + `turn/completed`) | **Refused** (`unsupported_capability`; `context = "unknown"` — send handover prompt) | **Refused**, as for Claude |
| `approve` | Yes (single-action `accept`/`decline` over JSON-RPC, cross-family mandate) | Yes (single-action `allow`/`deny` via held `PermissionRequest` hook, retired when its own call finishes or Claude stops the hook) | Yes (server-side 6-field `input_guard` bridge over `PreToolUse`/`PostToolUse` intake; single-action `1`/`Escape` under cross-family mandate or `agy_approver.py` `auto_approve`; out-of-scope escalates to human) |
| `quota` / `context` | Yes (session metadata / RPC) | No (`context = "unknown"`, ADR 0041) | No |

## Approval boundaries

Read the action from the permission wake's `worker` object, including any
rewrite. Check the outer grant, targets, lineage and approver output. Use
one `approve` call for a complete, covered request. Copy the header's `edge`
as `edge_id`, plus `mandate_id`, `request_id` and any `vendor_request_id` from
the JSON. Keep embedded quotes in the vendor id so Codex can distinguish a
string from a number. Supply the tool name, a summary, decision and your
one-line reason. For the CLI, fill in the outer `approve_command` when available.
Use `inspect` only for cut data or a missing change. Tell the human about
unanswerable requests. Decide the next request from `remaining_requests` in
the latest result. Report `unreadable_workers` separately and continue with
readable requests. Go idle when both lists are empty. Recover a null request
list with `workers` while keeping the completed decision.

- **Never use bypass flags.** `--dangerously-skip-permissions`,
  `--dangerously-bypass-approvals-and-sandbox`, `-a never`, `-s danger-full-access`, and
  unauthorised `agy --mode auto` are mechanically refused on spawn.
- **Single-action only.** Standing grants (`allow_always`, `accept_for_session`, etc.) are
  refused. Every remote approval requires an active, unexpired, cross-family
  `approval_mandate` (`supervisor_harness != supervisee_harness`). Its `cwd_root` and
  the temporary directories bound the worker's directory and file change targets. You
  judge the paths a command names.
- **Native-answer retirement (Claude).** When a human answers a Claude permission prompt
  natively in the terminal, the held request is retired and any other pending request stays
  answerable. On a No, Claude stops the request's hook. On a Yes, the request ends when its
  call finishes. A subagent's prompt opens in the pane only after its hold has ended.
- **Question widgets.** Codex spawns with `request_user_input_async` /
  `send_user_message_async` stripped from its model catalogue; Claude spawns with
  `--disallowed-tools AskUserQuestion`. Questions go to `.notes/project_open-questions.md`
  for the human to answer.

## Context hygiene and quota

- **Codex context floor (30%).** Reset (`supervision_new`) between independent prompts or
  compact (`compact`) when continuing the same thread. Below 30% remaining context, compact
  or respawn unless the human rules to proceed.
- **Compaction takes minutes.** Codex compactions have taken up to 228 s, and `compact` waits
  up to 285 s. The tool server answers other supervision calls while a compaction runs.
  - `running` means the worker is still compacting. Inspect it before sending work.
  - `uncertain` means Codex did not confirm the result. The compaction may not have started,
    or may still be running. Inspect the worker before trying again.
- **Claude and Antigravity handover.** Direct `compact` is unsupported; send a handover prompt
  to capture state, wait until the handover is written, then respawn with `supervision_new`.
  During ~80 s compaction, the Claude `Stop` hook suppresses `compact-nag` wake nudges.
- **Never send `/compact` to Antigravity as a message.** The model gets it as text and may
  answer with a summary, but its context stays as it was. `/compact` works as a prompt of
  the human's own in that pane.
- **Antigravity isolation.** `spawn` and `new` always bind the workspace via tmux `-c <cwd>`
  (never `agy -c`, which resumes a conversation) and unconditionally unset all
  `ANTIGRAVITY_*` environment variables so each worker boots its own Language Server.

## Legacy `codex_supervisor.py` compatibility

Existing single-harness scripts under `scripts/codex_supervisor.py` remain available for
legacy workflows (`--spawn`, `--send`, `--clear`, `--compact`, `--quota`, `--tail`,
`--status`), but new any-to-any supervision uses `supervision-ctl` and the MCP server
backed by `supervision-daemon` and `agent_record` PostgreSQL.
