# ADR 2026-12-17-bbs-supervised-claude-workers-start-in-accept-edits-mode — A Claude worker opened by a supervisor starts in accept-edits mode

**Status:** Accepted (2026-12-17). Records a human ruling.

## Authority evidence

Asked "Should Claude workers opened by a supervisor start in manual mode, so that they ask
the supervisor before acting?", Brian answered at 2026-12-17T04:10:20Z: "I don't care about
auto mode, honestly, approve edits is fine".

```sh
sed -n '9383p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl
```

## Context

A supervisor sees a Claude worker's action only when Claude stops to ask. A worker opened
without a mode takes the human's own default. In auto mode Claude's classifier lets most
shell commands through, so the supervisor is not asked about them.

## Decision

A Claude worker that a supervisor spawns, or restarts with `new`, starts in Claude's
`acceptEdits` mode, whatever the human's default is. Bound read-only reviews keep their own
flags. Workers a human opened and the human's own sessions keep their mode.

## Consequences

File edits in the worker's folder go through without asking, and the supervisor judges
them from the diff. Shell commands that Claude would ask about reach the supervisor. Reads
and anything the human's allow rules permit still do not.
