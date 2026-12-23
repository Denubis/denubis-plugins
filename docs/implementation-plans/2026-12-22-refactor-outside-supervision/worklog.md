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
  (raw record `/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl:15137`).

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

## 2026-12-23: outcome 2 merged

- Merged to local `main` as `6004d74f` to `f2ba1fc6`. Brian: "yes"
  (raw record `/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl:15921`).
  `cc-search-chats` does not resolve this message or outcome 3's, because each was sent while
  the session was busy and is stored as a queued message. The raw record is line 15921 of
  `/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl`.

## 2026-12-23: outcome 4 implemented

- `LINT_STRICT=1 scripts/lint.sh`, at `f2ba1fc6` and after:

  | Tool | Before | After |
  |---|---|---|
  | ruff check | 25 | 22 |
  | ruff format | 35 | 3 |
  | ty | 77 | 67 |
  | complexipy | 29 | 29 |
  | vulture | 7 | 7 |

  Every finding left is in a file or group that the plan names under "Waiting on Brian" or
  "Left out on purpose".
- Full suite: 4,613 passed and 354 skipped; 4,601 and 354 before. The 12 more are the tests of
  `--other`, and the same tests are skipped.
- `tests/script_loader.py` replaces the loader in 32 of the 40 test files. Eight keep theirs:
  - the six that the plan leaves out, because their findings wait for a ruling;
  - `test_codex_supervisor_python_floor.py`, whose loader runs in another Python interpreter;
  - `test_usage_profile.py`, whose loader takes the module out of `sys.modules` again.
- `scripts/lint.sh --other` exits 0 in just under two minutes: 209 tests in the five TypeScript
  plugins, 21 shell scripts, and 227 bats cases, none skipped.
- Planted faults, all removed. The run exited 1 and named each one:

  | Language | Fault | Report |
  |---|---|---|
  | TypeScript | `expect(1).toBe(2)` in `agent-worktrees.test.ts` | `(fail) an agent is refused a worktree…` |
  | Shell | `echo $PLANTED` in `tmux-send-guard` | `tmux-send-guard:116:6: … [SC2086]` |
  | bats | A test that runs `false`, in `test_agy_wrapper.bats` | `not ok 11 planted` |

  Tests take each tool away in turn: the report says `FAIL (not found)` and the run exits 1.
- No file was left out because another open branch had changed it.
- One citation in an old review under `docs/implementation-plans/` named the design plan by a path
  that does not resolve. The commit check refuses it, so it is corrected.
- Three bats assertions could never fail, because bats ignores a failed `! command` that is not a
  test's last line (shellcheck SC2314). They were in `test_update_live_marker.bats` (two) and
  `test_crash_recovery_smoke.bats` (one). Each can now fail, and did so when the behaviour it
  guards was broken:

  | Assertion | Behaviour broken |
  |---|---|
  | The old session id leaves the `session_id=` line | The hook adds a line and keeps the old one |
  | The marker does not take the id on standard input | The hook also writes that id |
  | Lean triage leaves out "Recently concluded" | Triage always prints the full list |

  The first had expected the old id nowhere in the marker. The hook changes the `session_id=` line
  only, and the test's own `argv=` line rightly still holds the id.
- `--other` reports such assertions as `bats-negations`: SC2314 and SC2315, at error level. At note
  level SC2314 also names six assertions that are a test's last line. Those can fail, so they are
  not reported and are unchanged. A `! true` planted at the start of a test in
  `test_agy_wrapper.bats` was reported, and the suite itself still passed.
- Archiving on exit works again in `claude-wrapper.sh`. It called `archive`, which
  `claude-research-transcript` no longer has, and the refusal replaced the wrapper's exit code.
  - It now runs `generate --repo . --source claude`. Read in version 1.0.3, whose installed code
    is the same as its source: `generate` ignores `--session-id`, archives every new or changed
    session of the repository, and writes to `ai_transcripts/` at the worktree's root. The prompt
    says so.
  - Two tests with a stand-in failed before the repair and pass after it. The real tool's parser
    accepts the new arguments and refuses the old ones. No real session was archived.

## 2026-12-24: outcome 4 reviewed

- One Codex reviewer, the latest Astra at `medium`, had four findings. One was repaired: formatting
  had changed the quotes in an excerpt from a shell command, in an old review under
  `docs/implementation-plans/`. The excerpt matches its source again, and is no longer marked as
  Python.
- The other three change nothing:
  - `claudew` no longer looks for `.ai-transcripts/`. The transcript tool writes only
    `ai_transcripts/`. A search six folders deep under `~/people` and `~/zettelkasten` found 45 of
    those and none of the other.
  - Five modules that tests load now stay in `sys.modules`. Their names are unique, and nothing
    reads them from there.
  - Old plans show `except A, B:`, which needs Python 3.14.
    [ADR 0031](../../architecture/decisions/0031-ruff-formats-markdown-code-blocks-except-vendored-files.md)
    accepts that "as cosmetic".

## 2026-12-24: outcome 4 merged

- Merged to `main` as `78651533` to `8c34a501`, pushed and installed: `denubis-plan-and-execute`
  4.6.1 and `denubis-basic-agents` 3.3.2. Brian: "yes"
  (`ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:0acda700-a204-47d3-b789-0e03811c9fc2`, raw record
  `/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl:19162`).
- `scripts/lint.sh --other` exited 0 on the rebased branch. All four outcomes of this plan are done.
