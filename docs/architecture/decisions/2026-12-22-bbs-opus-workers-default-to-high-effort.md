# ADR 2026-12-22-bbs-opus-workers-default-to-high-effort — Opus workers run at high effort by default, and at xhigh for critical evaluations and the hardest long-running work

**Status:** Accepted (2026-12-22). Records a human ruling. Amends, for Opus only, the
effort in the rule "sol-class (opus class) at xhigh" quoted in
[ADR 0027](0027-the-default-codex-model-is-the-latest-sol-class-release-at-xhigh.md).
Applied in `denubis-basic-agents` 3.1.0 and `instructions/overlays/claude.md`.

## Authority evidence

Claude Code session `360d1dac-28fc-42b8-9d48-db649f5eaecf`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl`,
line 3989, human, record `dd27e7c7-f625-4157-8bbb-fa0ae40c4b28`
(2026-12-22T01:00:37.818Z). Asked "Should Opus workers run at high effort by default
instead of xhigh?", Brian answered: "... sure, 5.6 high is... fine. xhigh for critical
evaluations please".

The question told him what a yes would do: "Opus workers run at high by default, with xhigh
kept for the hardest long-running work".

```sh
sed -n '3989p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl
```

## Evidence

On 2026-12-22, Opus 5.6 did three jobs from this repository once at each level. The xhigh
runs were that morning's original work. The medium and high runs repeated the briefs, apart
from paths and a closing note, in copies of the repository. The session that put the
question to Brian marked the results.

| Measure | Medium | High | xhigh |
|---|---|---|---|
| Documentation review: known defects found | 6 of 7 | 7 of 7 | 7 of 7 |
| Documentation review: a further broken test | found | found | missed |
| Citation repair: blocking findings, before and after | 36, 18 | 36, 18 | 36, 18 |
| Code fix: findings fixed | 4 of 4 | 4 of 4 | 4 of 4 |
| Code fix: failing inputs given a test | 1 of 2 | 2 of 2 | 2 of 2 |
| Output tokens, all three jobs | 43,886 | 47,387 | 74,848 |

High used 37 per cent fewer output tokens than xhigh, and medium 41 per cent fewer. Medium's
review also gave a false assurance: it said that nothing of the kind it had missed was lost.
The code fix was longer at medium and high than at xhigh.

One run per level shows the difference in cost and cannot settle a small difference in
quality. The calibration tested Opus 5.6 and no other model.

## Decision

1. Workers on the latest Opus run at `high` by default.
2. They run at `xhigh` for critical evaluations, meaning work whose job is to judge whether
   something holds: critical peer review, code or coherence review, a challenge, or a
   consequential judgement.
3. They also run at `xhigh` for the hardest long-running work.

These readings are the assistant's:

- "Critical evaluations" covers the kinds of work listed in item 2.
- The work decides the effort, whichever role does it. The role table of
  `denubis-basic-agents:using-generic-agents` therefore gives no effort for Claude, and a
  request for an "Opus subagent" runs at `high` unless item 2 or 3 covers the work.
- The ruling names 5.6, and the rule says "latest Opus", as the earlier one did.

## Consequences

- The `xhigh` setting for critical evaluations rests on the ruling. The calibration does not
  show that a review needs it: on the one review tested, high found everything xhigh found
  and one defect more.
- The dispatching session sets the effort. No agent definition in this repository sets one, so
  a review agent started without an effort does not get `xhigh` from its definition.
- A later Opus release takes the same default without having been calibrated.
- The live global instruction files take the rule only when
  `instructions/build_instructions.py --install` runs.
