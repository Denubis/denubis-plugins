---
name: model-tier-notes
description: Current Claude model roster, dispatch boundaries, and directive-writing differences
last-verified: 2026-08-12
---

# Current Claude model guidance

This is the current reference for model-dependent directive choices. Recheck the linked
vendor pages when a model alias or product surface changes.

## Current roster

| Role | Family | `model` value |
|---|---|---|
| Explicit human consultation only | Fable | `fable` |
| Complex agentic and judgement work | Opus | `opus` |
| Default dispatch tier | Sonnet | `sonnet` |
| Fastest tier; unsanctioned here | Haiku | `haiku` |

Give an agent the family name, never a fixed version
([decided 2026-12-22](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-22-bbs-no-pinned-agent-models.md)).
Claude Code points each name at a current release, except that a subagent of the same
family as its parent conversation runs on the parent's version. Sources:
<https://code.claude.com/docs/en/model-config#model-aliases> and
<https://code.claude.com/docs/en/sub-agents#which-version-a-model-alias-selects> (verified
2026-12-22).

## Operator boundaries

### Dispatch floor

Sonnet is the lowest sanctioned dispatch tier. Default agents and subagents to Sonnet;
use Opus when the task needs deeper judgement. Haiku has no sanctioned dispatch site.
`haiku-general-purpose` remains a legacy callable definition and requires a new human
ruling before use.

Authority records:

- `/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins--worktrees-skill-skills-upstream-sync/f7df1451-ba25-41cb-a76b-6deb33e53dad.jsonl:329`
  (`cc-search-chats context ccchat:v1:claude:f7df1451-ba25-41cb-a76b-6deb33e53dad:uuid:0f4e9cd4-8cbd-4e40-866e-d7a69a35731c --json`)
- `/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins--worktrees-skill-skills-upstream-sync/28ff5c79-c20e-4039-bd82-c4ed1478bce3.jsonl:916`
  (`cc-search-chats context ccchat:v1:claude:28ff5c79-c20e-4039-bd82-c4ed1478bce3:uuid:ece0feb2-ffbd-4f4e-a466-1a5120d1ce46 --json`)
- `/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins--worktrees-skill-skills-upstream-sync/28ff5c79-c20e-4039-bd82-c4ed1478bce3.jsonl:1116`
  (`cc-search-chats context ccchat:v1:claude:28ff5c79-c20e-4039-bd82-c4ed1478bce3:uuid:4766cd4c-359f-4644-a9b9-6baae0e43796 --json`)

### Astra and Fable invocation gate

Latest Astra at `medium` is Codex's default and needs no instruction
([ruled 2026-12-22](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-22-bbs-codex-defaults-to-astra-medium.md)).
Fable, and Astra at another effort, require a human instruction explicitly selecting both
model and effort for the particular task. No skill, agent, hook, command, or unattended run may infer
either selection from difficulty, review needs, a parent model, or configured defaults.
For example, "Go run this at Astra on high" supplies both. A request naming the model
without effort requires a question; do not fill the gap from defaults. The Fable
consultation skill disables model invocation. This rule also applies to advisors and
subagents of a session already running either model.

Authority record:

- `/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins--worktrees-skill-skills-upstream-sync/e4421bb3-2615-4b37-944c-86e5dd65eccc.jsonl:12`
  (`cc-search-chats context ccchat:v1:claude:e4421bb3-2615-4b37-944c-86e5dd65eccc:uuid:0a1beea2-2d45-455f-9ced-9ec278afb8e8 --json`)

### Advisor selection

Do not configure Sonnet as an advisor. Use Opus when an automated advisor is warranted.
Fable remains subject to the human-triggered cost gate.

Authority record:

- `/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins--worktrees-skill-skills-upstream-sync/3c2ab09a-2af3-4252-9dc6-5d7d7b449b8d.jsonl:225`
  (`cc-search-chats context ccchat:v1:claude:3c2ab09a-2af3-4252-9dc6-5d7d7b449b8d:uuid:c23e1e60-9f9b-4169-8399-eda3d29c073f --json`)

The Claude Code advisor is experimental. It currently does not offer Fable as an advisor,
and subagents inherit the configured advisor subject to their own model-pairing check.
Recheck the table before changing configuration. Source:
<https://code.claude.com/docs/en/advisor> (verified 2026-08-12).

## Directive-writing differences

Each heading names the release whose vendor guidance was read.

### Fable 5

- Prefer intent, boundaries, and success conditions over inherited step-by-step
  scaffolding. Ground progress claims in tool results.
- Do not ask it to reproduce internal reasoning; ask for evidence and conclusions in the
  output.
- It delegates readily. State when delegation is appropriate and cap it where cost or
  ownership matters.

Source: <https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-fable-5>
(verified 2026-08-12).

### Opus 5

- Do not request generic self-critique, double-checking, or a separate verification
  performance. Bind completion to external evidence and ask for a correction only when it
  changes the user's code, conclusion, or decision.
- Constrain scope and delegation explicitly. Calibrate visible response length directly;
  effort controls thinking cost, not prose length.
- Default effort is `high`; use `xhigh` for demanding coding or agentic work after a real
  need is established.

Source: <https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5>
(verified 2026-08-12). The operator observation about performative self-critique is the
human turn at line 314 of the Codex rollout
`~/.codex/sessions/2026/08/10/rollout-2026-08-10T14-13-59-019fe9e0-9c27-70b2-b485-2a603b698ecb.jsonl`
(resolve it with `cc-search-chats`; the retired candidate manifest that bound it as
`IC04` is preserved at tag `instruction-control-candidate-foa4008439`).

### Opus 5.6

- The vendor's default effort is `medium`, and a level does not give the same amount of
  thinking as on Opus 5.5. Workers here run at `high`, or `xhigh` for critical evaluations
  and the hardest long-running work
  ([decided 2026-12-22](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-22-bbs-opus-workers-default-to-high-effort.md)).
- In agentic work it can be more cautious than needed: it may pause over a minor side
  effect, or treat another agent's warning as a rule. Say which steps need approval, and
  that a warning is something to check.
- In agentic coding it can start calling tools before it tells the user its plan. Ask for
  the plan first where the user needs it.
- It writes more concisely than Opus 5.5. Where the work is the full record, ask for every
  point; do not ask by default, because that made answers longer and dearer in the vendor's
  tests.

The vendor's sample prompts are for applications that call the API directly, not for Claude
Code. Source: <https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-6>
(verified 2026-12-24).

### Sonnet 5

- State scope explicitly: at lower effort it follows the literal request rather than
  silently generalising it.
- Default effort is `high`; use `xhigh` for the hardest coding and agentic tasks.
- Review prompts should request coverage and attach confidence/severity as metadata; vague
  instructions to be conservative can suppress reported findings.

Source: <https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-sonnet-5>
(verified 2026-08-12).

### Haiku 4.5

No local directive should route work to Haiku while the dispatch-floor decision remains
active. Vendor capability claims do not revise that human boundary.
