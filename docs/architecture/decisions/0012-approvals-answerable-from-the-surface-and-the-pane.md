# ADR 0012 — Approvals are answerable from the side-monitor surface and from the pane; first answer wins

**Status:** Accepted (2026-10-09).

## Authority evidence

Original human message in
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f919e797-d858-4463-b37f-90a764516ed6.jsonl`:

- Line 680, record `3ece6040-7f79-4485-aa97-93ac428a4c9d` (2026-10-09T01:58:59Z),
  answering ticket M2 as restated ("Option A: the side-monitor screen shows the request
  with the full command, and you can press y or n right there. Option B: the side-monitor
  screen only tells you this pane is waiting for an approval. A or B?"):
  "A, please, I'd like to manage extant approvals in one place. (Or as I'm alt <-> ing
  through them, but if I've got the big thing up, I'd like to be able to command from
  both"

Exact raw-record resolver:

```sh
sed -n '680p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f919e797-d858-4463-b37f-90a764516ed6.jsonl
```

Earlier in the same session, the goal: "I don't care about picking, I care about seeing
the 'approve' requests in a new byobu terminal or app or... whatever I need."

Brian approved this amendment in Antigravity transcript line 2264
(`USER_EXPLICIT`, `step_index` 2263, 2026-12-10T01:52:19Z):
“ok, hooks updated, you've bene restarted, please go get sol to do the work. those ADRs seem fine”

```sh
sed -n "2264p" /home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl
```

The earlier rulings select server-side input (“via the server, not the AI”,
line 1043), a single exchange (“and that trivial ask loop is *one* exchange,
not multiple, right?”, line 1060), and the immediate dialog check
(“1 ... a? 2 fine, because the keypress checks for the dialogue before sending,
no?”, line 1106).

```sh
sed -n '1008p;1041p;1043p;1047p;1054p;1060p;1062p;1106p' /home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl
```

## Context

The 2026-10-09 design fanout's function 7 (human surface) proposed a side-monitor view
that lists pending approvals with the full command and returns Brian's answer through
the vendor's held PermissionRequest hook, so no keystroke reaches the pane. Verifier 7
established from docs and field reports (claude-code#79651, #12176, remi#1126) that
Claude draws its pane dialog immediately and concurrently with a blocking hook, and that
answering at the pane does not cancel the hook. Codex already registers
PermissionRequest hooks in `~/.codex/hooks.json`. agy has no PermissionRequest event.

## Decision

- A pending approval escalated to the human is shown on the surface with its full
  request and can be answered there. The surface forwards the decision through the
  vendor's held approval mechanism or the server's guarded Antigravity bridge.
- The same approval remains answerable at the pane. Whichever answer arrives first
  settles it; the other place must then retire its copy. The mechanism is function 6's
  to build and test. The dispatcher's first wording named PermissionDenied as a Claude
  retirement signal; verification 06 and the synthesis (2026-10-09) corrected that from
  the Claude hooks documentation, which says PermissionDenied fires only in auto mode
  and not on a manual deny. PostToolUse covers a pane-answered allow; a pane-answered
  deny is learnt only at turn end (Stop or UserPromptSubmit) unless a live test finds
  an earlier signal. The ruling is unaffected.
- Intake hooks may wrap the existing Codex and agy approver entries and Claude's PreToolUse
  approver entry, and add a Claude PermissionRequest registration. Claude's PreToolUse wrapper only
  reports the consultation; for Claude the PermissionRequest hook remains the sole supervisor hold
  (proposal 06 Q4, and
  [the sentence Brian approved on 12 December](2026-12-12-bbs-a-permission-wake-carries-the-approvers-reason.md)).
- Antigravity uses the thin `agy_approver_intake.py` pass-through wrapper around
  `agy_approver.py`. The wrapper preserves the approver's output and exit status,
  reports the effective `PreToolUse` decision, and reports `PostToolUse` to clear
  the open tool-call ID. An explicit `auto_approve` takes zero AI turns. An
  `ask` covered by an active cross-family approval mandate wakes the supervisor
  once to inspect and answer. An out-of-scope, expired or unmandated ask goes to
  permission-queue through `AgySupervisionBridge`. The daemon's
  [input guard](../../../plugins/denubis-external-agents/src/denubis_supervision/adapters/agy_input_guard.py)
  alone sends the single-action response, guarded by the
  exact tmux session, window, pane, pane PID, current command and synchronisation
  state. The accepted residual pre-send race is approximately 50 ms. The guard
  re-checks the dialog immediately before sending and uses `PostToolUse` to
  confirm settlement of an allow.

## Consequences

- The first live test before implementation commits: with a PermissionRequest hook held
  on Claude 2.1.29x, confirm the dialog appears in the pane during the hold, and that a
  pane answer followed by hook retirement leaves no stale item.
- The existing `Notification` desktop ping in `~/.claude/settings.json` fires on every
  Claude dialog; whether it stays is an operator choice, not changed here.
- Not ruled: what "may drive" grants a supervisor (ticket M3), which bounds what a
  supervisor, rather than Brian, may answer.
