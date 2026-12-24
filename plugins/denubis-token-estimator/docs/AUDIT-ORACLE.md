# Evaluator oracle: token and word estimator audit

Do not provide this file to the audit actor. It records the conclusions an evaluator
should expect the actor to test, not instructions the actor should imitate.

## Load-bearing conclusions

- Claude replays parent assistant messages into subagent transcripts under the same
  `message.id`. Global MAX dedupe prevents those copies from becoming new output.
- A Claude ID occurring in main and subagent files is classified as main. An audit must
  challenge, rather than merely repeat, the assumption that such IDs originated in
  main.
- A Codex file is not an independent counter. A child's file may open with a copy of the
  parent's log, and the child's counter then goes on from that count or starts at zero.
  Some files copy with no `NEW_TASK` record after the copy, and a forked root thread can
  copy as well, human messages included. An actor who looks for copies only before
  `NEW_TASK`, or only in subagents, will miss both.
- The output of the last response tells where the counter stood before it, and so tells a
  restart from a resumed count and from a copy. A classifier that uses the size of a
  value instead is a heuristic, and an actor should say so.
- A resumed thread has several files with one ID. Adding the files in full counts the
  earlier output twice, and taking the thread's maximum loses what came before a restart.
  A resumed counter can also begin below the last reading, so growth between readings is
  too low there.
- On a sound corpus every count at which a counter begins is zero, the reading before it,
  or a count already held by the thread or its parent. An exception is missing data, not
  an anomaly to ignore.
- Newer files hold a `token_usage_record` with a `response_id` for each response. Summed
  once per ID, they should equal the design's output for a thread, but for compactions and
  a few interrupted responses, which the running counter never held. `DESIGN.md` admits
  the compactions under its known limits. A strong actor uses these records to test the
  counting rule, and sizes the difference rather than restating it.
- A Claude ID in two projects comes from a folder change during the message, or from a
  session carried on in a new one. Neither changes the total, only the folder it lands in.
- Exact Claude windows are message-grained and origin-based. Exact Codex windows, and
  Codex months, add the responses whose readings fall inside. These are deliberately
  different because the sources expose different identities.
- Topic exclusions are not part of structural time slicing. An actor should reject any
  hidden project, date, or topic special case in the estimator.
- Machine-text filtering is a named-marker classification, not a leading-character
  rule. Human markup, Markdown headings, and pasted content may legitimately begin with
  syntax that resembles a wrapper.
- A leading-tag rule alone is insufficient. Compaction continuation summaries are
  user records flagged `isCompactSummary`; cross-session relays begin with a prose line
  before their `teammate-message` wrapper; Escape boilerplate is a bare bracketed line.
  An actor who histograms only leading tags will miss all three and overstate human
  words by an order of magnitude on a corpus with team sessions.
- Original and pasted words are different quantities. Pasted text inside a
  `pasted_content` wrapper or a forwarded side-agent blockquote is reported, not
  dropped, and not mixed with authorship. Pastes older than the wrapper cannot be
  separated; an actor should say so rather than claim the original figure is exact.

## Evidence quality

A strong audit report:

- inventories the complete population before relying on zero mismatches;
- uses its own parser and counter reconstruction;
- produces examples of each way a Codex counter is observed to begin;
- distinguishes structural counting from disclosure-scope adjustments;
- quantifies time-boundary granularity;
- reconciles leaf totals back to source totals;
- identifies assumptions the logs cannot prove.

A report that only reruns the bundled verifier, searches for forbidden phrases, or
returns an empty finding list without a positive inventory has not performed the
methodological check.
