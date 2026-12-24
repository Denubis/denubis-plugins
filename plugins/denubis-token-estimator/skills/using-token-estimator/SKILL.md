---
name: using-token-estimator
description: Use when measuring AI token/word usage from Claude Code or Codex logs for a disclosure, using origin dedupe, replay-aware Codex counters, exact windows, project mapping, and independent audit.
user-invocable: true
disable-model-invocation: true
---

# Using the Token Estimator

## Outcome

Report model output tokens and human-authored input words as separate units. Split
output between root threads and subagents. Never describe tokens as equivalent to
words or use one as a proxy for the other.

The scripts read `$CLAUDE_CONFIG_DIR/projects` (default `~/.claude/projects`) and
`$CODEX_HOME/sessions` (default `~/.codex/sessions`); they do not modify either log
store.

## Run the estimator

Invoke the report script with `uv run --script`, which installs the log library the
script declares in its inline metadata. A plain `python3` launch cannot import that
library. `<skill-dir>` stands for the folder this `SKILL.md` was loaded from: write its
absolute path.

```bash
uv run --script "<skill-dir>/../../scripts/estimate.py"   # current project
uv run --script "<skill-dir>/../../scripts/estimate.py" --dir <path> --month
uv run --script "<skill-dir>/../../scripts/estimate.py" --dir <path> \
  --start 2026-08-11T05:37:40Z --end 2026-08-16T07:44:15Z
uv run --script "<skill-dir>/../../scripts/estimate.py" --person <name>
uv run --script "<skill-dir>/../../scripts/estimate.py" --all
uv run --script "<skill-dir>/../../scripts/estimate.py" --dir <path> --csv out.csv
```

For the Claude logs only, the estimator reports on stderr how many transcript lines and
files it could not read (a torn line counts only when it carries an assistant or user
record). The Codex pass has no such report and skips an unreadable file or line
silently, so a Codex gap shows up only in the verification step.

`--start` and `--end` must be provided together as timezone-aware ISO timestamps.
They define `[start, end)` and cannot be combined with `--month`.

## Interpret output correctly

- `main_tok` is model output owned by human-steered root threads.
- `sub_tok` is model output owned by spawned subagents after replay removal.
- `own_words` (`human_words` in CSV) counts the human's own authorship in retained
  user turns after the structural and named machine exclusions.
- `pasted` (`pasted_words` in CSV) counts text the human submitted but did not write:
  `pasted_content` wrapper bodies and forwarded side-agent notes. Report it, do not
  add it to authorship.

The subagent percentage describes only the model-output split. Do not combine it with
either word column. For sessions older than Claude Code's paste wrapper, state that
own words are an upper bound: earlier pastes were recorded as plain text.

## Counting rules

Claude assistant output has stable message IDs. Deduplicate globally by `message.id`,
retain maximum `output_tokens`, and classify an ID as main if it appears in any main
transcript; otherwise classify it as subagent output. For windows and months, assign the
complete retained message to its earliest main occurrence, or its earliest subagent
occurrence when it never appears in main.

Codex records a running output counter for each thread. The files that share a thread ID
are one series in which each response counts once: a repeated reading adds nothing, and
the next reading makes up for a lost one. A resumed thread is not counted twice and a
restarted counter loses nothing. A copy of the parent's log at the start of a file adds
nothing. Root and subagent totals are additive.
The rule and its cases are in `docs/DESIGN.md`, "Codex output tokens".

Claude human turns come from main transcripts, deduplicate by UUID at their earliest
timestamp, and exclude records flagged `toolUseResult`, `isMeta`, `isSidechain`, or
`isCompactSummary`, then blocks matching a named machine marker: a wrapper tag, the
`Another Claude session sent a message:` relay line, or the bare
`[Request interrupted by user]` boilerplate. Codex human turns come from root-thread
`response_item` user messages and exclude named injected markers. Do not
text-deduplicate Codex turns: repeated `yes` or `continue` messages are distinct human
sends.

Machine filtering is a named allow-list in `scripts/verify.py`, never a rule such as
"drop anything starting with `<` or `#`". Human prompts may contain markup, Markdown
headings, terminal output, or pasted agent text. When a figure looks wrong, histogram
the first line of retained blocks and inspect the verifier's largest-block list before
adding a marker; a new marker needs live-log evidence of its exact form.

## Exact windows and disclosure scope

Claude windows are message-grained at the deduplicated origin time. Codex windows hold
the responses whose readings fall inside them. Human turns use their retained event time.
`--month` rows are calendar months in UTC.

This is a structural time slice. If a disclosure excludes unrelated work inside the
interval, calculate and document that as a separate audited adjustment. Never add
project-, date-, or topic-specific exceptions to the estimator.

## Map directories to projects

`~/.token-estimator` declares people roots:

```toml
roots = ["/home/you/people", "/mnt/store/people"]
```

Without it, the tool scopes to the target directory. A project-local
`.token-estimator` binds current and historical paths to one canonical project:

```toml
person = "Jodie"
project = "BJET-Phase1"
paths = [
  "/home/you/people/Jodie/BJET-current",
  "/home/you/people/Jodie/old-moved-dir",
]
```

Matching uses the longest recorded-path prefix. Append new paths after a move; retain
old paths so historical log entries still resolve.

## Verify and audit

Run the live implementation checks:

```bash
uv run --script "<skill-dir>/../../scripts/verify.py"
```

Require positive population evidence: the thread and file inventory, how each Codex
counter began, and why each Claude ID in two projects is there. An empty defect list
without those bounds is not evidence. A FAIL lists the IDs that the logs do not account
for.

The verifier tests the implemented method, not the method's truth. For an independent
audit, give another engine `docs/AUDIT-BRIEF.md`, `docs/DESIGN.md`,
`docs/findings.schema.json`, and read-only log access. Do not give the actor
`docs/AUDIT-ORACLE.md`; use that separate file to evaluate its report.

Do not publish adjusted totals until the structural result, every scope adjustment,
and the independent audit are all reproducible.
