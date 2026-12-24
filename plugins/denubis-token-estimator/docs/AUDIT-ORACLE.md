# Evaluator oracle: token and word estimator audit

Do not provide this file to the audit actor. It records the conclusions an evaluator
should expect the actor to test, not instructions the actor should imitate.

## Load-bearing conclusions

- Claude replays parent assistant messages into subagent transcripts under the same
  `message.id`. Global MAX dedupe prevents those copies from becoming new output.
- A Claude ID occurring in main and subagent files is classified as main. An audit must
  challenge, rather than merely repeat, the assumption that such IDs originated in
  main.
- Modern Codex subagent files are not uniformly independent counters. Some replay the
  parent's token events before `NEW_TASK` and continue from that cumulative baseline;
  their owned output is the post-task counter minus the replay baseline.
- Other Codex children begin fresh or reset after replay. A classifier must distinguish
  these cases from the continued-counter case rather than use a magnitude heuristic.
- For replay-bearing children, the replay maximum should equal the parent's cumulative
  value at fork, and the owned post-task series should be monotonic. A mismatch is a
  methodology failure, not an ignorable anomaly.
- `DESIGN.md` admits two Codex miscounts under its known limits: a resumed thread is
  added twice, and output before a counter restart is lost. An actor should size both,
  in root threads as well as subagents, rather than restate them. The bundled verifier
  does not report a restart in a root thread.
- Exact Claude windows are message-grained and origin-based. Exact Codex windows are
  deltas of replay-adjusted cumulative counters. These are deliberately different
  because the sources expose different identities.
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
- produces examples for each observed Codex counter mode;
- distinguishes structural counting from disclosure-scope adjustments;
- quantifies time-boundary granularity;
- reconciles leaf totals back to source totals;
- identifies assumptions the logs cannot prove.

A report that only reruns the bundled verifier, searches for forbidden phrases, or
returns an empty finding list without a positive inventory has not performed the
methodological check.
