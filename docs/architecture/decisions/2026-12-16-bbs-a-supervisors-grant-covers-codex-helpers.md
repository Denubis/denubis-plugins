# ADR 2026-12-16-bbs-a-supervisors-grant-covers-codex-helpers — A supervisor's grant covers the helpers its Codex worker started, and a request a reconnect hides is shown, not recovered

**Status:** Accepted (2026-12-16). Records two human rulings. Applied in
`denubis-external-agents` 0.26.0. Extends ADRs
[0013](0013-a-driving-supervisor-answers-only-what-its-task-narrowly-needs.md) and
[0022](0022-mandate-rails-are-expiry-and-directory-only-and-the-blind-approve-is-soft-retired.md),
whose limits are unchanged.

## Authority evidence

Claude Code session `e81260cb-320a-4fd6-8587-88e19943848f`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl`.
Times are UTC on 2026-12-16.

- Line 372, human, record `1731e55a-b597-46e1-abde-5b210a80ae43` (07:26:18.376Z). The
  question: "Should a supervisor's grant to answer a Codex worker's permission prompts
  also cover prompts raised by helper agents that the worker started?" Its context said
  the service would accept a helper's prompt "only when Codex's own records show that the
  helper descends from the supervised worker, under the same directory limit, expiry and
  "only obviously safe, only what the task needs" rule as the worker's own prompts". The
  answer: "yes!".
- Line 1032, human, record `5580eeee-1fbb-49a9-b2cc-3c2a2031b52d` (09:30:52.609Z), on
  requests lost when the daemon reconnects: "yeah don't prematurely fucking bugfix. Just
  make sure it's legible and recoverable".

```sh
sed -n '372p;1032p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl
```

## Context

A Codex worker can start helper threads on its own app-server. Their permission requests
arrive on the worker's connection under the helper's thread id. The daemon compared that
id with the worker's, so it hid and refused every helper request.

When the daemon's socket to the worker drops and is restored, `thread/resume` of the
worker's thread does not make Codex resend a helper's pending request (observed, Codex
0.177.1, 2026-12-16).

## Decision

1. A request belongs to a worker when its thread is the worker's own, or when Codex's
   thread records show it descends from it. Offers, listings and `approve` use that rule.
2. A helper's request is answered under the worker's grant, with the same directory
   limit, expiry and check at approval.
3. A request whose descent is not shown is marked for the human, and `approve` refuses it.
4. A helper's request hidden by a reconnect keeps its last row, marked as not visible.
   `approve` refuses it and the human answers in the worker's pane. The daemon does not
   resume helper threads to recover it.

## Consequences

A grant reaches every helper the worker starts, within the same limits. After a daemon
restart the daemon has no record of a helper's open request, so only the pane shows it.
