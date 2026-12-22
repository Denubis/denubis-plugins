# ADR 2026-12-22-bbs-codex-defaults-to-astra-medium — Codex starts on the latest Astra at medium when nobody names a model or effort

**Status:** Accepted (2026-12-22). Records a human ruling. Amends
[ADR 0027](0027-the-default-codex-model-is-the-latest-sol-class-release-at-xhigh.md): the
family is Astra and the effort is medium; its way of finding the latest release stands.
Amends [ADR 0006](0006-astra-fable-require-explicit-model-and-effort.md): an automated
dispatcher may use Astra at medium as the default. Released as `denubis-external-agents`
0.29.0.

## Authority evidence

Brian, 2026-12-22T01:03:57.982Z, record `14415e8a-a53c-4649-aafa-b0b1a3f02083`: "honestly,
right now, codex should default 6.3 astra medium."

```sh
sed -n '4048p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl
```

An earlier ruling still governs Astra or Fable named without an effort. Asked on
2026-10-10 "Should a named Astra or Fable with no effort now launch at medium, replacing
that ask-first rule?", Brian answered "no, that's fine, it's a useful doublecheck" (record
`f8f9a942-31b4-4ef1-a143-9c9f811509dd`, quoted in ADR 0027). The new ruling is about what
happens when nothing is named and does not mention that case.

## Context

ADR 0027 made the default the latest Sol at `xhigh`. On 2026-12-22 `codex debug models`
listed `gpt-6.3-astra` at priority 1, `gpt-6.2-astra` at 2 and `gpt-6.2-sol` at 3. A
supervised Codex review pass had no default of its own: with no model named, it ran on
whatever the host's Codex configuration held.

"6.3" is read as the newest Astra on the day of the ruling, not as a pin, because ADR 0027
answers Brian's wish for a rule that needs no edit at each release.

## Decision

| Named by the caller | Codex starts on |
|---|---|
| Nothing | The latest Astra at `medium` |
| `medium` only | The latest Astra at `medium` |
| Any other effort only | Refused: name the model |
| Astra or Fable, no effort | Refused: ask for the effort |
| Any other model, no effort | That model at `xhigh` |
| A model and an effort | Both, as named |

- "Latest" is ADR 0027's method with `-astra` in place of `-sol`: the listed slug with the
  lowest `priority` in Codex's own catalogue.
- When the catalogue lists no Astra with a priority, every route below starts on the
  fallback, `gpt-6.3-astra`.
- When no catalogue can be read, `review-pass` and `codex-peer-review.sh` also start on the
  fallback. `supervision_spawn`, `supervision_new` and `codex_supervisor.py --spawn` refuse,
  even with a model named, because they need the catalogue to remove Codex's question tools.
- The rule covers `supervision_spawn`, `supervision_new`, `review-pass` with a Codex
  reviewer, `codex_supervisor.py --spawn` and `codex-peer-review.sh`. None of them takes a
  model or effort from the host's Codex configuration.
- `plugins/denubis-external-agents/src/denubis_supervision/codex_defaults.py` is the only
  code that states the rule.
- Astra at any effort other than the default, and Fable at all, still need Brian to name
  the model and effort for the task.
- Refusing any other effort without a model follows from ADR 0006, not from the ruling of
  2026-12-22. Letting it through would start Astra at an effort nobody chose for it, and
  ADR 0006 quotes Brian: "there should never be a case where automated chooses astra/fable
  without my specific invocation and a specific level to load at". The new ruling opens
  one case, Astra at `medium`.

## Consequences

- A caller that gave only an effort used to get Sol. It must now name the model it means.
- A program sees arguments, not who chose them. A caller that names Astra or Fable with an
  effort still owns checking that Brian asked for both.
- `codexw` and `codex-ponytail` are launched by hand and add no model: the first follows
  the user's Codex configuration, the second its own isolated Codex home.
- The model and effort of a Claude or Antigravity reviewer are not decided here.
