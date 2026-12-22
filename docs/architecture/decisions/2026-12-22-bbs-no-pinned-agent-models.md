# ADR 2026-12-22-bbs-no-pinned-agent-models — Nothing shipped here fixes an agent to one release of a model

**Status:** Accepted (2026-12-22). Records a human ruling. Extends to every agent the aim
of [ADR 0027](0027-the-default-codex-model-is-the-latest-sol-class-release-at-xhigh.md),
which covered Codex's default model.

## Authority evidence

Both messages are in session `360d1dac-28fc-42b8-9d48-db649f5eaecf`.

- Brian, 2026-12-21T21:18:15.351Z, record `51e6fc1b-a0b5-4ec3-b55a-b957a7d7a96c`: "oh, and
  I hope we use opus 5.6 for this, and I home specific versions aren't hardcoded"
- Told that "The `deep-judgment` agent is fixed to Opus 5.5, so it wouldn't move to 5.6 by
  itself", Brian, 2026-12-22T04:40:18.390Z, record `9807860b-8125-4175-94c2-bcae410eac37`:
  "yes, that's not acceptable. no hardcoded agents"

```sh
sed -n '71p;5571p;5643p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl
```

The ruling is read as covering everything shipped here that chooses the model an agent
runs on: agent definitions, programs that start an agent, and instructions that tell a
session which model to start.

## Decision

1. An agent definition, and any instruction that chooses a model, names a family, such as
   `opus`. The provider or the session finds its latest release.
2. A program that starts an agent finds the family's latest release when it runs.
3. `FALLBACK_MODEL` in
   `plugins/denubis-external-agents/src/denubis_supervision/codex_defaults.py` is the one
   exception. Brian accepted it on 2026-10-10 (ADR 0027). It is used only when no Codex
   catalogue can be read or none lists the family.
4. Dated evidence in records, changelogs, comments and tests may name a release.

## How the Codex hooks find the latest Terra

The continuation reviewer in `denubis-hook-carry-on` and the history searcher in
`denubis-hook-question-zone` start on the first visible Terra that the Codex daemon lists,
reading further pages when the daemon returns them. Hooks do not take a shared library
([ADR 0046](0046-installed-plugins-take-shared-libraries-as-commit-pinned-git-dependencies-and-the-release-skill-owns-the-pin-step.md),
item 6), so they cannot import `codex_defaults.py`. They do not need its ordering rule:
both already hold a connection to the daemon, whose `model/list` call leaves out hidden
models and returns the rest in priority order. On 2026-12-22 a running codex-cli 0.179.0
daemon returned its nine visible models on one page, in the order of the priorities in its
catalogue, with `gpt-6.1-terra` as the only Terra. The source of that version does the same
([order](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/models-manager/src/manager.rs),
[hidden models](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/app-server/src/models.rs));
the order is not documented.

## Consequences

- `tests/test_no_pinned_agent_models.py` fails when an agent definition, or a program under
  `plugins/` or `scripts/`, names a release. It does not read skill or instruction text.
- In Claude Code, a subagent whose family is that of its parent conversation runs on the
  parent's version. `deep-judgment` therefore stays on an older Opus when the parent does
  ([documented](https://code.claude.com/docs/en/sub-agents#which-version-a-model-alias-selects),
  read 2026-12-22).
- A new Terra is used from the first review or search after Codex lists it, with nobody
  having tried it in that role.
- When the list cannot be read or holds no Terra, neither hook starts an agent. The
  continuation reviewer records a review error, and the history searcher warns the person.
