# ADR 2026-12-07-bbs-repeated-task-notices-pass — quiet-agents never drops a background task's notice as a repeat, for now

**Status:** Accepted (2026-12-07). Records a human ruling, "yes for now". The words "for
now" mark it as provisional; the answer does not say what would end it. Applied in
`denubis-hook-quiet-agents` 0.1.5. The repeat rule for the other agent notices that arrive
as prompts is unchanged; this ruling does not cover them. Amended 2026-12-07 by ADR
[2026-12-07-bbs-task-notices-left-alone](2026-12-07-bbs-task-notices-left-alone.md),
applied in 0.1.6: a task notice also gets no framing context, and its exemption from the
repeat rule is now a special case of that record.

## Authority evidence

Claude Code session `f123b768-548d-4d79-bb62-69648bff76cf`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f123b768-548d-4d79-bb62-69648bff76cf.jsonl`.
Times are UTC on 2026-12-07.

- Line 265, human, record `2b4ab3ad-4105-43e8-b21e-553e948817c1` (00:33:27.470Z). The
  record opens with the question the assistant asked through the question zone, quoted
  with `>`, and then the person's answer. The question: "May I have the quiet-agents
  plugin stop dropping background-task notices that repeat the previous notice's text?"
  Its context said the plugin "drops a background-task notice when its text is identical
  to the last one it let through", that the rule had discarded two genuine events from a
  Codex pane monitor, and: "If you approve, a worker removes the rule for background-task
  notices, adds a test that two identical monitor events both arrive, and bumps the plugin
  version; if not, the plugin stays as it is." The answer: "yes for now".

Exact raw resolver:

```sh
sed -n '265p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f123b768-548d-4d79-bb62-69648bff76cf.jsonl
```

## Context

Since 0.1.0 the plugin's `prompt.submit` hook dropped an agent notice that arrives as a
prompt (origin `task-notification`, `peer-send-message`, or `unclassified` with `isMeta`)
when its text, ignoring whitespace, matched the last notice let through under the same
key. The key is the origin kind and a hash of the notice's first line, because the types
document no text framing for a notice. No ADR recorded that rule.

A background task's notice opens with the line `<task-notification>` (all 16 task notices
queued in the transcript below up to line 1253, 2026-12-07T00:19:39.817Z, do; 11 enqueue
records there carry no text and are not counted; the session was still running), so all
of them went by one key, `task-notification:54808168`, and a
repeat was any task notice whose text matched the last one let through, however long
before. Claude Code session
`ddf16193-94d2-4f84-a9d3-8054bcfadc87`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-PromptGrimoireTool/ddf16193-94d2-4f84-a9d3-8054bcfadc87.jsonl`:

- Line 841 (2026-12-06T23:59:39.356Z) queued a Monitor task's notice whose event was
  `codex %673 — DONE: compact, clear, or quit?`. No drop line follows it before line 1248.
- Lines 1248 (2026-12-07T00:19:31.732Z) and 1251 (00:19:39.810Z) queued notices with the
  same text, byte for byte, as new events from the same monitor.
- Lines 1250 (record `fbcb4e21-157b-4f52-8bff-d918e7932b8b`) and 1253 (record
  `c139ff03-e413-46bd-a3b2-8dba26901ef9`) record, for each: "Prompt dropped by a hook:
  quiet-agents: repeat notice from task-notification:54808168, muted". Neither notice
  entered the conversation.

```sh
sed -n '841p;1248p;1250p;1251p;1253p' /home/brian/.claude/projects/-home-brian-people-Brian-PromptGrimoireTool/ddf16193-94d2-4f84-a9d3-8054bcfadc87.jsonl
```

## Decision

A notice that arrives as a prompt with origin `task-notification` is never dropped as a
repeat. It passes with the same framing context (`NOTICE_CONTEXT`) as any other agent
notice, and the plugin no longer records it for the repeat rule.

A notice with origin `peer-send-message`, or `unclassified` with `isMeta`, is still dropped
when it repeats the last one under its key. The question asked only about background-task
notices, so keeping the rule for those kinds is the scope of the ruling, not a ruling on
them.

## Consequences

- Applied in `plugins/denubis-hook-quiet-agents/hooks/register.tsx` (the `prompt.submit`
  hook). The stored record of the last notice per key keeps its shape tag
  `fnv1a32-first-line-1`. An entry an earlier version stored under
  `task-notification:54808168` stays in it, unread.
- A monitor or other background task that reports the same text twice reaches the model
  twice. The framing context and the system prompt's hygiene section, which tells the
  model to give a notice that carries nothing new no reply, are what remain against a
  notice that adds nothing.
- Established by the plugin's tests. Not yet observed live. No `peer-send-message` or
  `unclassified` notice has been seen arriving as a prompt, so the rule kept for them is
  also unobserved.
