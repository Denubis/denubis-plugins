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

## 2026-12-23: outcome 3 merged

- Merged to local `main` as `e9a1c1b8` to `e1d7e337`. Brian: "yes"
  (`ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:308bfbe0-b7fb-4b03-86e1-cfb2b755fe1b`).

## 2026-12-23: outcome 2 implemented and reviewed

- `tests/test_bibliography_*.py`: 602 passed, 488 before. Step 1's tests are unedited, except the
  two `--find` failure tests that step 3 changes.
- Lint findings in the 19 touched files went from 35 to 0.
- The Zotero address went from 22 copies in eight scripts to one in `zotero_connection.py` and one
  in `update_item.py`, which waits for its own ruling.
- `zotero_connection.py` does not import `httpx`: each script passes in `httpx.get` or
  `httpx.post`, so a test that replaces a script's `httpx` replaces it there too.
- One fault outside the plan was found and repaired: `copy_item.py --find` crashed on an
  institutional first author.
- Every script's header declares each library that it and the modules beside it import when they
  load. This was read from the files. `copy_item`, `fetch`, `annotate` and `update_item` were also
  started in their own environments. `resolve`, `ingest` and `register_export` were not, because
  the permission checker refused the command.
- One Codex reviewer, the latest Astra at `medium`, had three findings. An unreadable reply from
  one library stopped the whole `--find`; repaired, with a test for each command. One sentence in
  `troubleshooting.md` was too broad; corrected. Three constants removed from `copy_item.py` stay
  removed, because nothing in this repository imports them.
