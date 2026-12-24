# ADR 2026-12-22-bbs-explicit-cross-window-meta-supervisor — Explicit opt-in cross-window meta-supervision on human request

**Status:** Accepted (2026-12-22). Records a human ruling. Amends
[ADR 0014](0014-one-supervisor-many-supervisees-all-in-its-own-tmux-window.md),
decision 5 of [the supervision core](2026-12-06-bbs-any-to-any-supervision-core.md) and
clause 2 of
[ADR 0039](0039-supervision-is-per-instance-on-brians-command-over-named-panes-in-the-supervisors-window-and-nothing-re-arms.md).

## Authority evidence

Original human messages in Antigravity conversation
`/home/brian/.gemini/antigravity-cli/brain/0054e428-dd7f-4cf8-bacb-fe3df774b728/.system_generated/logs/transcript.jsonl`:

- Line 1 (`step_index` 0, 2026-12-22T00:50:19Z):
  "argh, I need you to meta-supervise tmux windows 1,2,3 I don't know why the approval
  count is so high, but for anything that is trivial work in their own worktrees or just
  scripts writing to tmp to modify their own code, please be the meta-approver. Somewhat
  conservative and also sense-check, but... go babysit"
- Line 44 (`step_index` 43, 2026-12-22T00:56:55Z), after being told ADR 0014 and
  `supervision-daemon` mechanically refuse cross-window binding:
  "go amend it, I'm really tired and frustrated"
- Line 45 (`step_index` 44, 2026-12-22T00:57:17Z):
  "this is a \"when I really specifically ask for just this\" and then it's in the
  meta-supervisor mode I required above."
- Line 85 (`step_index` 84, 2026-12-22T00:59:07Z):
  "and frankly -- it's mostly just following the rules from approver -- just in some less
  stupid way?"

Exact raw-record resolver:

```sh
sed -n '1p;44p;45p;85p' /home/brian/.gemini/antigravity-cli/brain/0054e428-dd7f-4cf8-bacb-fe3df774b728/.system_generated/logs/transcript.jsonl
```

## Context

ADR 0014 and ADR 0039 restrict every supervisor instance to driving and binding panes in
its own tmux window so ordinary multi-worker work stays easy to track. When several
separate windows run unbound workers (for example same-family Claude teams whose lead
cannot hold a cross-family approval mandate under ADR 0011), every request that `approver`
leaves to judgement reaches Brian directly. Under ADR 0014's unconditional refusal, a
cross-family session in another window cannot act as a conservative meta-approver without
either moving panes across windows or bypassing `supervision-daemon`.

## Decision

1. **Same-window supervision remains the default.** Calling `bind_edge` without an
   explicit opt-in continues to refuse any supervisee pane outside the supervisor's own
   tmux window (ADR 0014 and ADR 0039 stand for all ordinary supervision).
2. **Explicit opt-in cross-window meta-supervisor exception.** Only when the human
   specifically asks a session to meta-supervise named panes or windows across tmux
   windows ("when I really specifically ask for just this"), the supervisor may bind a
   supervisee pane in another window on the **same tmux server** by passing
   `allow_cross_window=True` (`supervision-ctl bind --allow-cross-window` or
   `supervision_bind` with `allow_cross_window: true`).
3. **Every other rail stays mechanically enforced:**
   - Cross-server supervision remains unconditionally refused in both Python and
     PostgreSQL.
   - Self-supervision remains prohibited.
   - Approval mandates remain cross-family (ADR 0011), time-bounded, and directory-bounded
     (ADR 0022 plus temporary-file allowance), with single-action `approve` and full
     `approval_audit` logging.
   - Bindings remain per supervisor instance and retire when the instance or daemon ends
     (ADR 0039).
4. **Meta-approver judgement standard.** In this mode, the meta-supervisor applies
   ADR 0013 conservatively as an intention-aware judge over requests left to judgement by
   `approver`: approving routine, safe work inside each worker's own worktree/repo and
   temporary scratch paths after sense-checking the command, and escalating anything
   ambiguous, destructive, outside scope, or policy-sensitive to Brian.

## Consequences

- `agent_record` schema migration version 5 adds `supervisee_tmux_window` and
  `allow_cross_window BOOLEAN NOT NULL` to `supervision_edges`, points the
  supervisee foreign key at `(supervisee_presence_id, supervisee_harness,
  tmux_server_pid, supervisee_tmux_window)`, and enforces
  `CHECK (allow_cross_window OR tmux_window = supervisee_tmux_window)` in PostgreSQL.
- `supervision-ctl bind` gains `--allow-cross-window` (off by default); `supervision_bind`
  MCP schema gains optional boolean `allow_cross_window`.
- `list_workers` includes each bound worker's tmux `window` and `_unlinked_panes` matches
  the worker's `supervisee_tmux_window` rather than assuming the supervisor's window.
