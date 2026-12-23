# ADR 2026-12-12-bbs-a-permission-wake-carries-the-approvers-reason — The message that asks a supervisor for permission also says why the approver asked

**Status:** Accepted (2026-12-12), not yet built. Records human rulings. Amends the "Decision" of
[ADR 0012](0012-approvals-answerable-from-the-surface-and-the-pane.md) on which approver entries a hook may wrap.

## Authority evidence

Brian's words on 12 December 2026, with times in UTC.

- 02:46:17: "why are we not passing the actual ask?!"
- 02:56:06, asked "May the supervision service read the approver's own log files to show a
  supervisor why the approver asked?": "yes! and we should provide them by default, so we don't
  have multiple round trips, wtf"
- 02:58:18, on matching the reason from a log: "All of this should be part of the single "hey,
  this is a permission ask" request.. I'm so confused."
- 03:02:55: "um, yes, do the cleaner design? If we need to go change the approver... fml, go have
  astra make a design, then let's critique it."
- 03:27:26: "yes, that design is fine, if we need to modify the wrappers, that's fine. and yes, if
  we can simplify, that's better. Clean and simple is good."
- 03:36:35, asked "May a worker I supervise make that one change to the approver, on a separate
  branch in the approver's repository, for you to review before anything is installed?": "yes so
  long as we have a plan"
- 04:38:28, asked "Do you approve amending ADR 0012 with that sentence so the Claude approver may
  be wrapped for reporting only?", of the sentence quoted in item 3 below: "yes"

```sh
sed -n '7442p;7685p;7758p;7800p;8086p;8217p;9925p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/19e62921-7dd3-47df-9510-833b0c04d1ad.jsonl
```

## Context

The approver decides first, and leaves some requests to a person or a supervisor. The supervisor
then sees the request without the approver's reason for leaving it.

## Decision

1. A permission wake carries the approver's decision, reason and findings by default, in the same
   message as the request. When they are missing, it says why.
2. They come from the approver's own output, handed on by a wrapper. No log is searched for a match.
3. ADR 0012 now says: "Intake hooks may wrap the existing Codex and agy approver entries and
   Claude's PreToolUse approver entry, and add a Claude PermissionRequest registration. Claude's
   PreToolUse wrapper only reports the consultation; for Claude the PermissionRequest hook remains
   the sole supervisor hold."
4. The approver changes once, for Codex: when a wrapper asks, it also writes its final decision and
   reason where the wrapper says. That change is made on a branch in the approver's repository and
   installed only after Brian has looked at it.

## Consequences

[Outcome 8](../../implementation-plans/2026-12-11-supervision-lifecycle-restructure-and-peer-review/outcome-8-approver-ask.md)
of the supervision plan builds this.
