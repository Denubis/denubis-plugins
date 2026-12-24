# Independent audit brief: token and word estimator

You are the audit actor. Falsify the methodology in `DESIGN.md` by inspecting the raw
Claude Code and Codex logs with your own read-only probes.

Do not run `scripts/verify.py` as your evidence. It implements the method under review.
Do not inspect `docs/AUDIT-ORACLE.md`; that file is reserved for the evaluator.

## Deliverable

Write `findings-<engine>.json` conforming to `findings.schema.json`:

```text
{voice, target, findings:[{id, severity, location, title, body,
                           needs_research, research_question}]}
```

Every finding must identify the inspected population, the probe, concrete evidence,
and why the result changes a reported total or its credibility. One real critical
finding is more useful than a padded list.

## Constraints

- Read logs only. Claude Code's are under `$CLAUDE_CONFIG_DIR/projects` (default
  `~/.claude/projects`), and Codex's under `$CODEX_HOME/sessions` (default
  `~/.codex/sessions`). Write probes and the final report outside both.
- Use an implementation independent of `verify.py`, `estimate.py` and the
  `denubis-agent-logs` library under `scripts/agent_logs/`, which holds the
  deduplication, record-selection and subagent rules those scripts apply. Do not import
  it.
- Treat negative searches as unproven until you establish which files and record types
  the probe could see.
- Report malformed and unparseable records rather than silently skipping them.
- Record the audit time because the live corpus changes.

## Audit procedure

### 1. Inventory the corpus

Independently count Claude main files, Claude subagent files, Codex rollout files,
parseable records, malformed records, root thread IDs, and subagent thread IDs. State
how each path class and record type was recognized.

### 2. Attack Claude assistant dedupe

- Group assistant records by `message.id` without using estimator code.
- Compare SUM, FIRST, LAST, and MAX behavior for repeated IDs.
- Inspect samples from IDs present in both main and subagent files. Determine whether
  the main occurrence generated the message or could itself be replayed.
- Find IDs spanning multiple people or projects and show how attribution changes under
  each plausible occurrence choice.
- Inspect timestamp ordering for cross-partition IDs. Test whether earliest-main versus
  earliest-any occurrence changes exact-window membership.

### 3. Attack Codex counter ownership

For every Codex thread, root and subagent:

- Group its rollout files by thread ID and put them in time order.
- Rebuild its output from the readings with your own parser, and compare the sum of the
  responses' own output with the growth of the running counter.
- List every reading whose response did not begin where the reading before it ended. Say
  what happened there, and what the design does with it.
- Resolve the parent, and find what the child's file repeats from the parent's log. Test
  the design's mark of a copy against a sign of your own choosing.

Separately inspect root threads with lineage fields, threads whose parent log is missing,
and malformed or missing timestamps. Explain any case where a thread's own output cannot
be told from a copy.

### 4. Recompute exact-window behavior

Choose at least one interval that cuts through active Claude and Codex sessions.

- For Claude, deduplicate globally and assign each complete message to the proposed
  origin timestamp. Identify messages whose later updates or replays cross either
  boundary.
- For Codex, independently rebuild each thread's own output and take the part that falls
  between the boundaries. Include a thread that was resumed or restarted inside the
  interval, and compare each `--month` row with the exact window of that month.
- Confirm the start is inclusive and the end exclusive with records exactly on each
  boundary.
- Quantify the uncertainty created by message-level and counter-event granularity.

### 5. Attack human-word classification

- For Claude main user records, histogram leading tags by count and word volume. Inspect
  frequent unlisted tags and samples of listed tags. Test UUID replay ordering.
- Histogram the first line of every retained Claude block, not only its leading tag. An
  injected message can begin with prose before its wrapper, and boilerplate can be a
  bare bracketed line. Inspect the largest retained blocks and say which are human.
- Histogram the structural keys on Claude user records. Decide for each flag the
  estimator drops whether a human turn could carry it, and for each flag it keeps
  whether an injected record could carry it.
- For Codex root user messages, histogram leading markers by count and word volume.
  Inspect both retained and excluded samples.
- Check whether any human turn exists only in an ignored record channel.
- Report pasted-content volume separately; it is intentionally retained, but its size
  must remain visible. Test the original/pasted split: a paste wrapper mid-block, an
  unclosed wrapper, a forwarded side-agent note with human words after it, and plain
  text that merely resembles either. State how much retained original text predates
  the paste wrapper and so cannot be classified.

### 6. Reconcile attribution and totals

Build an independent leaf table including unrooted and person-root activity. Sum it
back to source totals. Exercise overlapping mapper prefixes and moved paths. Any unit
that disappears or lands in more than one leaf is a finding.

### 7. State the residual uncertainty

End with:

- which assumptions survived a positive population-wide test;
- which survived only sampling;
- which could not be tested from the available logs;
- whether the estimator is suitable for publication, suitable only with caveats, or
  unsuitable.
