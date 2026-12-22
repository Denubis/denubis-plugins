# Worklog: refactoring outside supervision

Plan: [plan.md](plan.md).

## Baseline, 2026-12-22, `4b34a7c4`

- Strict lint over the whole tree: ruff check 33, ruff format 36 files, ty 141, complexipy 39,
  vulture 7. None is in the supervision package.
- ty with the four search paths of outcome 1 given on the command line: 82. Twelve of those are
  optional packages that are not installed (`docling`, `docling_core`, `pymupdf`,
  `pymupdf4llm`, `spacy`, `torch`). With the same paths in `pyproject.toml`: 122, because ty
  does not apply them to scripts that have a `# /// script` header.
- Supervision tests with all extras installed: 920 passed, 336 skipped, in 65 seconds. The
  skipped ones include every PostgreSQL case.
- `bats`: six files pass, 123 cases in about 40 seconds. `test_claude_ponytail.bats` and
  `test_codex_ponytail.bats` were not run at this commit.
- `test_codex_ponytail.bats` at `46000860`: 60 of 60 passed in an isolated run on 2026-12-22,
  and no process was left. The coordinating session reported this run.
- `shellcheck` over tracked shell scripts: one note, SC2086 at `claude-wrapper.sh:196`.
- Not run: the full suite, the PostgreSQL cases, live tests, and `claude plugin test`.

## 2026-12-22: checked and approved

- One Codex reviewer, the latest Astra at `medium`, checked both plans against the code. Its twelve
  findings were corrected, and the coordinating session confirmed the corrections at source.
- Brian approved both plans: "yes" (`ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:6b1d996f-39a7-4daa-86fd-7ef3f678ad53`). The approval covers
  supervision outcome 4's grant table and lint-rule entries, and tickets L10 and L11.

## 2026-12-23: outcome 1 merged

- Merged to `main` and pushed as `54095de4`, `ce0d8cc6` and `25c54d3c`.

## 2026-12-23: outcome 3 implemented and reviewed

- The plan's three test folders: 524 passed, 518 before.
- `verify.py --json` on a frozen subset of the logs (1,362 Codex threads, 419 Claude files) is
  identical before and after, SHA-256
  `705939eccfde887d181716f5bb7526f4014d7606577ba029b04578b52b7d8808`. The subset stands in for
  the full logs, which total 35 GB.
- Old and new counting also agree, thread by thread, on 3,518 live Codex logs that had been
  unchanged for a day. No live log resets its counter after a replay, so only fixtures cover
  that case.
- With the clock at 23:30, the old same-day test failed and the new one passes.
- Whole-tree type findings went from 111 to 95, and complexity findings from 39 to 37.
- `verify.py` and `estimate.py` pass without their branch and statement exemptions, which are
  removed from `pyproject.toml`.
- One Codex reviewer, the latest Astra at `medium`, had two findings. ISSUE-17 left out the status
  line's 24-hour rename; corrected. A cumulative counter below zero would now count as zero in
  every mode; kept, because none of the live logs compared gives a different number.
