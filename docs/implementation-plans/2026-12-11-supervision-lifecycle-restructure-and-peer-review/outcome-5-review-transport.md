# Outcome 5: every review takes one durable, quote-verified path with declared attribution

Part of [the plan](index.md). Release 3. Built in a worktree of its own, on
branch `external-peer-review`, cut from `main` after release 2 is merged and verified live.

**Goal:** The bound, durable, quote-verified review path is the only review path, and it
does all of the following:
- **Model and effort:** it applies each reviewer harness's declared default model and
  effort, refuses an `agy` reviewer with no model named, and gates restricted models.
- **Codex isolation:** it runs Codex reviewers with the isolation flags.
- **Attribution:** it stores and returns the harness, model and effort used.
- **Findings:** it presents only verified findings, each with a claim; it counts the
  excluded findings and keeps the reviewer's full text.
- **Method text:** it stages the review method text that the caller sends.
- **Disclosure:** it filters binaries, treats a non-git target as that file alone, and
  returns the staged manifest, with a dry run that starts no reviewer and lists the
  entries that need the caller's confirmation.
- **Request shape:** it refuses a request without a target and a one-line focus.

**Depends on:** release 2, merged; outcome 4's review-pass module.

**Owns:** AC-11, AC-12 and AC-13. It re-runs AC-02's review-timeout case on the one
remaining path.

## Files and consumers

**`service.py` and its review-pass concern module, as outcome 4 leaves them:**
- `_handle_review_pass` loses the in-memory asynchronous and synchronous paths, the
  `_review_results` map, and the `review_pass_runner` constructor seam.
- `--wait` waits on the durable result.
- The bound path today marks a whole review failed with `unverified_findings`
  (in `service.py`, before the restructure). It instead stores unverified findings as
  unverified, presents only verified ones, and returns the excluded count.
- The request the daemon writes for the reviewer (`service.py:3712-3717` before the
  restructure) asks for each finding's path, line and quote; it also asks for a claim.
- Every route that returns a review result reads the one durable reader: `--wait`, the
  MCP tool, `review_result`, and `inspect_edge`, which today reads the in-memory map
  first (`_handle_inspect_edge`, `service.py:4212-4218` before the restructure).
- Attribution and the reviewer's full text go in the review's existing records: the
  return's `summary` and `artifact_refs`, and the review event's `payload_json`. No
  migration is needed. The durable reader returns them.
- Refusals of the request (below) happen before anything is staged.

**`review_pass.py`:**
- `_parse_bound_review_return` (`:660-683`), the parser every reviewer harness's output
  goes through, checks each finding for a path, a line, a quote and a claim. A finding
  missing any of them is excluded and counted with the unverified ones. Today it checks
  only that `findings` is a list.
- `_BOUND_REVIEW_SCHEMA` (`:709-717`), which only the Claude reviewer receives, gains a
  required `claim`. The dispatch-return schema of `supervision_return` is unchanged.
- `_build_review_exec_argv` (`:523`): the Codex branch adds `--ignore-user-config` and
  `--ephemeral`, and sends the prompt on standard input. These are the flags
  `skills/codex-peer-review/codex-peer-review.sh:271-279` uses; codex-cli 0.174.0's
  `codex exec --help` lists them. Every branch with a resolved model sends `-m`.
- Staging gains, in its own module so that `review_pass.py` (906 lines) stays under
  outcome 4's ceiling:
  - the binary filter;
  - the non-git rule;
  - the method text, written into the staged tree as one file;
  - the manifest, each entry carrying its staged path, size and SHA-256, with the method
    file's entry marked as such;
  - the dry run. It walks the same includes, copies nothing and starts no reviewer, and
    returns the manifest. Where the request includes out-of-tree or ignored paths without
    confirmation, it lists them as needing confirmation instead of refusing. Today's
    collector refuses them (`review_pass.py:236-293`); outside a dry run it still does,
    before staging.

**Each adapter declares its review default:**
- Codex: the latest Astra at `medium` ([decision](../../architecture/decisions/2026-12-22-bbs-codex-defaults-to-astra-medium.md)).
  `codex_defaults.py` states the rule. It returns the lowest-priority listed `-astra`
  model, or `gpt-6.3-astra` (`FALLBACK_MODEL`) with a stated reason when the catalogue is
  empty or unreadable, so a Codex review always has a model.
- Claude: `opus` at `xhigh`, recorded as the resolved model identifier Claude reports
  (step 5).
- `agy`: none, so an `agy` reviewer needs the request to name both model and effort.

The restricted-model gate reuses the `("astra", "fable")` set that `resolve_effort`
applies (`_EFFORT_REQUIRED` in `codex_defaults.py`). A request that names a restricted
model is refused unless it carries both a model and an effort.

*What the gate can and cannot prove.* Following ADR 0006, it checks that both values were
passed explicitly. It cannot prove that the human supplied them; that rests on the
dispatching session obeying ADR 0006.

**`cli.py`:** `review-pass` takes:
- `--target`;
- `--focus`, one line;
- `--method-file`, read by the CLI and sent as text;
- `--dry-run`;
- the existing `--target-harness`, `--target-model`, `--effort`, `--cwd`,
  `--path`/`--include` (repeatable), `--include-confirmed`, `--wait` and `--timeout`
  (`cli.py:131-150`).

`--prompt` is removed. A raw request carrying a prompt but no target and focus is refused
before staging.

**`mcp_server.py`:** `supervision_review_pass` takes `target`, `focus`, `method_path`
(read by the MCP server process and sent as text) and `dry_run`, beside its existing
`paths`, `include_confirmed`, harness, model, effort, `wait` and `timeout` fields
(`mcp_server.py:194-225`), and loses `prompt`.

**`plugins/denubis-external-agents/skills/supervising-codex/SKILL.md:83` and `:118-136`:**
the table row and the review-pass section state:
- the new parameters, and the dry run followed by a confirmed request when out-of-tree or
  ignored paths are included;
- the single durable path, which replaces "Non-blocking start" and "async";
- the read-only spawn flags exactly as `review_pass.py` then enforces them, with the
  Codex isolation flags added.

**`plugins/denubis-academic/skills/paper-review/SKILL.md:70-77`:** its direct use of the
transport gains the new request shape: the manuscript as the target, the facet question
as the focus, and `references/review-lanes.md` as the method file. Outcome 6 then points
this paragraph at the new skill.

**Tests:**
- Modify `tests/test_supervision_review_pass.py`, `tests/test_supervision_review_gate.py`,
  `tests/test_supervision_step25_27.py` and the operation and contract suites.
- Rewrite the `review_pass_runner` uses at `tests/test_supervision_daemon.py:371`,
  `tests/test_supervision_mcp.py:823` and `tests/test_supervision_review_pass.py:438` onto
  the bound path, with the injected spawner and staging root from outcome 1.
- Modify `tests/test_supervision_live_matrix.py`:
  - `_native_review_pass` (`:708-729`) sends `--target`, `--focus` and `--method-file`
    instead of `--prompt`; it names no model for Codex and Claude reviewers, so their
    defaults run, and names both model and effort for `agy`;
  - the same-harness refusal probe (`:609-627`) sends a target and focus;
  - the restart case (`:684-689`) reads the result through the daemon start path and the
    public routes, not `fresh._handle_inspect_edge`.
- Regenerate `tests/fixtures/supervision_wire_contract.json` deliberately, for the changed
  review-pass parameters.

**First real consumers:** at this outcome's exit, each of these uses the new request
shape on its own:
- the CLI and MCP surfaces;
- the `supervising-codex` skill's review-pass section;
- `denubis-academic:paper-review`'s cross-model pass.

Outcome 6's skill follows.

## Work

Failing tests come first. Each one is recorded red, then made green.

1. **One path.**
   - No request returns a result that was not quote-verified, by any route: `--wait`, the
     MCP tool, `review_result`, or `inspect_edge`.
   - No test patches the deleted paths.
2. **Findings.**
   - Reviewer output with one real quote, one fabricated quote and one finding with no
     claim gives one presented finding carrying its claim, and an excluded count of 2.
     The case runs once with each harness's output shape.
   - The full text is returned by `review_result`.
   - **The AC-12 restart case.** The result is read back after a daemon start on the same
     PostgreSQL schema: a fresh `SupervisionDaemon` over a fresh service runs its start
     path, which calls `start_daemon_epoch`, before the read. It is gated as the store
     contract is.
   - Today the bound path fails the whole review on any unverified finding, and no test
     covers that (`rg unverified_findings tests/` finds nothing; the same search over
     `plugins/denubis-external-agents/src` finds one line in `service.py`, its positive control).
3. **Defaults and gates.**
   - With no model given, the stored result shows Codex's catalogue model at `medium`, and
     Claude's resolved Opus model at `xhigh`.
   - With an empty catalogue, and again with an unreadable one, a Codex review's argv
     carries `-m gpt-6.3-astra`, and the stored result records that model with the fallback
     reason.
   - These are refused before staging: the injected staging root stays empty, and the
     injected spawner is never called:
     - an `agy` reviewer with no model;
     - a restricted model without both model and effort;
     - a prompt with no target and focus;
     - a focus containing a line break;
     - outside a dry run, an out-of-tree or ignored include without confirmation.
   - The Codex argv carries `--ignore-user-config` and `--ephemeral` and no prompt
     argument.
4. **Disclosure.**
   - The manifest includes the method file, with a SHA-256 equal to that of the file the
     client read, and excludes binaries and gitignored files.
   - A non-git target stages that file alone.
   - The dry run returns the manifest; the staging root stays empty and the spawner is
     never called.
   - A dry run with an out-of-tree include and an ignored include, without confirmation,
     lists both as needing confirmation. The same request with `--include-confirmed`
     and without the dry run stages both.
5. **Claude's model attribution.** Make one live call:
   `claude -p --model opus --effort xhigh --output-format json 'Reply with OK.'`. Record
   whether its JSON reports the resolved model identifier.
   - If it does, the Claude reviewer stores that identifier.
   - If it does not, stop this outcome and ask Brian (index, Conditional stops). No alias
     is stored in its place.
6. **Consumers.** Update the `supervising-codex` text and the `paper-review` paragraph,
   and regenerate the wire snapshot.
7. **Live run.** Update the live matrix, then run it:
   - one review per reviewer harness from a caller of a different harness, with no model
     named for Codex and Claude, and with model and effort named for `agy`;
   - AC-02's review-timeout case on this path: a reviewer pane that exceeds its timeout
     leaves no member of its group.

## Verification

- **Offline suites.**
  - Run: `uv run --frozen --all-packages pytest -rxs -q tests/test_supervision_*.py`.
  - Positive signal: exit 0; the only skips are the `live`-marked and PostgreSQL-gated
    tests; and the wire snapshot diff shows only the review-pass parameter changes.
  - Failure signal: any failure, or a snapshot change elsewhere.
- **AC-12, restart survival on PostgreSQL.**
  - Run: `DENUBIS_LIVE_TESTS=1 uv run --frozen --all-packages --all-extras pytest -rs tests/test_supervision_review_pass.py tests/test_supervision_store_contract.py`.
  - Positive signal: the restart case passes on PostgreSQL through the daemon start path,
    with no skip line.
  - Failure signal: a skip line, or a failure.
- **AC-11 and AC-02, live.**
  - Run: outcome 2's live command on the updated matrix, with `codex --version`,
    `claude --version`, `agy --version` and `tmux -V` recorded.
  - Positive signal: each review's stored result names its harness, model and effort, as
    the defaults predict, with Claude's as the identifier step 5 recorded. Codex's
    recorded argv shows the isolation flags and `-m`. The timeout case leaves no group
    member.
  - Failure signal: a missing or different attribution, a missing flag, or a surviving
    process.
- **Consumer text.**
  - Run: the checker reads the `supervising-codex` section and the `paper-review`
    paragraph against the implemented CLI and MCP parameters, and runs the
    `paper-review` request as written with `--dry-run` on a sample manuscript.
  - Positive signal: every parameter named exists; the dry run's method entry has the
    SHA-256 of `references/review-lanes.md`.
  - Failure signal: a named parameter that does not exist, or a different method entry.
- **Lint.**
  - Run: `scripts/lint.sh <touched files>`.
  - Positive and failure signals: as under "Join order and combined checks" in the index;
    in addition, the module size guard still passes.

## Finished-work implication

None for this outcome alone. Release 3's judgment of whether the review reads as a
separate voice runs on outcome 6's complete surface.
