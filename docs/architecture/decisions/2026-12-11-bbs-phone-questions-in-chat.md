# ADR 2026-12-11-bbs-phone-questions-in-chat — State a waiting question's decision once in chat when a phone is attached

**Status:** Accepted (2026-12-11). Amends the silence rule and its exceptions in [ADR 2026-11-08-bbs-questions-go-in-question-zone](2026-11-08-bbs-questions-go-in-question-zone.md). Applied in `denubis-hook-question-zone` 0.4.0.

## Authority evidence

Claude Code session `19e62921-7dd3-47df-9510-833b0c04d1ad`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/19e62921-7dd3-47df-9510-833b0c04d1ad.jsonl`.
Times are UTC on 2026-12-11.

- Line 687, human, record `9c9c1d01-8859-8cb0-acd3-5e5af0e988eb` (05:41:36.913Z): “Yes. Add
  the small phone repair. Plan looks fine”. Line 674 is the assistant's description of the
  repair it answers.
- Line 654, human, record `7f6210fc-c96e-8042-a187-894bd9aae37a` (05:39:54.309Z): “Ask to
  draw is fine.” The assistant had said the host can tell a plugin that a phone is
  attached but cannot confirm what the phone showed. This is the authority for treating
  the host's report of an attached phone as a sufficient trigger.
- Line 2179, human, record `fe39cbf7-3b9b-4644-b721-21841cbfa4c7` (11:00:11.793Z). The
  record quotes the question “Do you approve that wording for the decision-record
  amendment covering the phone repair?” with its description of this record, and ends
  “yes”.

Exact raw resolver:

```sh
sed -n '654p;674p;687p;2179p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/19e62921-7dd3-47df-9510-833b0c04d1ad.jsonl
```

## Context

A question that passed its checks waits in a queue shown above the prompt. The standing
rule forbids the session from mentioning a waiting question in chat unless the person
asks where things stand or returns after a long absence. On 2026-12-11 a question waited
thirty minutes unseen by a person who was on a phone through Remote Control.

## Decision

Questions continue to go through the question zone. When Claude Code reports a `mobile` surface, the plugin may send the session one note about the first waiting question once it is ready for the person. A go-ahead is ready after its clarity read. For other questions, the search must have ended and the question must still be waiting.

When this note says a phone is attached and names a question that the session's standing rule still lists when it replies, the session states that question's open decision once in the conversation. It explains in plain words what the answer will change and leaves the question in the queue. When the first question leaves waiting while the phone is attached, the next ready question can be noted in its turn. The plugin opens no pane.

The standing rule's existing exceptions for asking where things stand and returning after a long absence continue to apply. A host report of an attached phone is the trigger.

## Consequences

- With a phone attached, a waiting question appears in the conversation once, in the
  session's words, as well as in the queue.
- With no phone attached, the silence rule is unchanged and nothing is added to chat.
- The plugin acts on what the host reports. It does not establish what the phone
  displays.
