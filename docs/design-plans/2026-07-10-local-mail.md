# Local Mail Design

**Status:** Superseded by [Mail between agent sessions](2026-12-24-mail-between-sessions.md),
which Brian accepted on 24 December 2026. Build from that design, not from this one. Never finished;
kept for its goals.

| Goal below | In the accepted design |
|---|---|
| Mail stays on this machine | Holds |
| An address survives compacting and resuming; a clear or a fresh launch makes a new one | Holds |
| Writing to one session, a project, a named list or everyone, as running when the message is sent | Holds. A path is written as `project:<folder>` |
| Text only, replies, a short notice at start and stop, and nothing when there is no mail | Holds. There is no notice at the prompt |
| Brian can see sessions and mail, write, manage lists and withdraw a message | Holds, by command. A screen comes after the first version, and a message cannot be corrected |
| Sessions opt in; Claude and Codex only | Replaced. Every session in a pane takes part, Antigravity included |
| No daemon; Markdown files with an SQLite index | Replaced by the supervision service and PostgreSQL |

**GitHub Issue:** None

## Summary
<!-- TO BE GENERATED after body is written -->

## Definition of Done

- A machine-local, explicitly opted-in bridge for Claude and Codex, exposed through plugins and one CLI, with no daemon or network transport.
- Canonical Markdown message files, atomic delivery, and a rebuildable SQLite WAL index for routing and per-session read state. Session identity survives compact and resume; a fresh launch or a clear creates a new identity ([ADR 2026-12-24](../architecture/decisions/2026-12-24-bbs-cleared-session-gets-fresh-address.md)).
- Direct, path, project, named-list, and everyone addressing snapshots currently subscribed sessions. The MVP includes basic threads, text-only messages, compact start/prompt notifications, silent empty checks, and the conditional stop-time communication prompt.
- A basic admin TUI can inspect sessions, subscriptions, queued/read mail, and threads; compose/interject; manage lists; and correct or remove messages. Attachments, future scheduling, human receipts, multi-host operation, audit-history implementation, and peer-review/k-agent integration are deferred.

## Acceptance Criteria
<!-- TO BE GENERATED and validated before glossary -->

## Glossary
<!-- TO BE GENERATED after body is written -->
