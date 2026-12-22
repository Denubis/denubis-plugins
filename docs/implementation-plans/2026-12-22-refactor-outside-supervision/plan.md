# Refactoring outside supervision

Repairs two confirmed faults, then removes duplicated and tangled code from the bibliography
scripts, the token estimator and the lint set-up. The supervision package has its own plan:
[outcome 4](../2026-12-11-supervision-lifecycle-restructure-and-peer-review/outcome-4-restructure.md).

- **Authority.** Brian, 2026-12-22, session `360d1dac-28fc-42b8-9d48-db649f5eaecf`:
  - "yes, no, we're going to be doing proper refactoring before we do any proper code, we
    have horrible lint, we have horrible code smells."
    (`ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:130b1556-acf8-43c3-aaf1-f0070e7046a1`)
  - "Code quality and documentation quality is important, it is important we remove redundant
    code, and improve stale documentation, and run the language equivalent of ruff, ty, pytest,
    complexipy, and vulture -- which are necessary but not sufficient."
    (`ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:1442db49-1598-44f3-ad6b-271227d6ad32`)
- **Working root.** `/home/brian/people/Brian/brian-ed3d-plugins`. Work merges to `main`.
- **Approved.** Brian, 2026-12-22, for this plan and the refreshed supervision outcome 4: "yes"
  (`ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:6b1d996f-39a7-4daa-86fd-7ef3f678ad53`).
- **Measured at** `4b34a7c4`, 2026-12-22. Every line number below is the same at `46000860`,
  the `main` this plan starts from.
- **Records.** Pending work is in [todo.md](todo.md), finished work and evidence in
  [worklog.md](worklog.md).

## The work at a glance

| # | Outcome | Starts after | Can run beside |
|---|---|---|---|
| 1 | The lint check finds the scripts' own modules; `compact` tells the truth | Now | Nothing |
| 2 | Bibliography scripts share one connection and one library lookup | 1 | 3, and all supervision work |
| 3 | Token estimator is readable; three small repairs | 1 | 2, and all supervision work |
| 4 | The lint report means something in every language | 2 and 3 | All supervision work |

Mail waits for outcome 1, because the supervision split starts from it, and for nothing else
here. What else mail waits for is in supervision outcome 4, under "Order".

## Rules for every outcome

- A refactoring step changes no behaviour. The two fault repairs do, and each starts with a
  failing test. The commit hook runs the whole offline suite, so a failing test cannot be
  committed alone: run it, record the failure in the worklog, then commit it with its repair.
- Tests for untested code come before the change to that code, and pass on the old code.
- The commit hook blocks a commit for any lint, type or complexity finding in a file it
  touches. Each outcome therefore clears the findings in its own files, in or before the first
  commit that touches each file. The only new exemption is the one outcome 2 names. Files whose
  findings need a ruling are not touched; see "Waiting on Brian".
- A red check means reverting that commit. Each commit is a rollback boundary.

## Outcome 1: the lint check finds the scripts' own modules; `compact` tells the truth

**Goal.** A commit that touches a bibliography or token-estimator script is not blocked by a
false finding, and the MCP `compact` tool reports what happened.
**Cost it removes.**
- 59 of the 141 type findings exist only because the checker cannot find the modules beside a
  script. They block a commit to most of those scripts today.
- The `compact` tool reports failure every time, even when compaction worked. Codex allows 30
  seconds for it. The MCP server gives up after 5, because `compact_edge` is missing from its
  list of slow requests (`mcp_server.py`, near line 490). The command line has it. All three
  recorded real calls timed out.

**Depends on.** Nothing. It merges before outcomes 2 and 3 and supervision outcome 4 start.
**Owns.** Confirmed fault 1, and the type checker's search paths.

**Files.**
- `scripts/lint_report.py`, and the `[tool.ty.environment]` table in the root `pyproject.toml`.
- `plugins/denubis-external-agents/src/denubis_supervision/mcp_server.py` and
  `tests/test_supervision_mcp.py`. First user: a supervisor calling `supervision_compact`.

**Work**, one commit for each step.
1. *Search paths.* Give ty its folders with `--extra-search-path` in `lint_report.py`: the two
   hook folders listed in `pyproject.toml` now, the `using-bibliography` skill folder and the
   token estimator's `scripts` folder. Then remove `root` from `pyproject.toml`, so that there
   is one list.
   - Adding the folders to `pyproject.toml` is not enough. ty gives a script with a
     `# /// script` header [no search paths of the project's own](https://docs.astral.sh/ty/reference/configuration/),
     so `copy_item.py` would stay blocked.
   - Trial on 2026-12-22: `pyproject.toml` alone takes 141 findings to 122; the option takes
     them to 82, with or without `root`.
2. *Record every wait.* Add a test that lists, for every MCP tool, the wait it gives its
   client. `review_pass` has two rows: 600 seconds when it does not wait for the result, and
   its timeout plus 60 when it does. The test passes on today's code, where `compact_edge` has
   no wait of its own.
3. *Fault 1.* Change the `compact_edge` row to 30 seconds, as the command line gives. See it
   fail, then add `compact_edge` to the 30-second list.

The other waits that differ between the two clients have not been seen to fail. Supervision
outcome 4, piece 5, gives every request one wait for both clients.

**Verification.**
- Run: `scripts/lint.sh plugins/denubis-token-estimator/tests/test_token_estimator_passes.py`,
  which is blocked today; and
  `uv run --frozen --all-packages pytest -q tests/test_supervision_mcp.py tests/test_lint_report.py`.
- Passes when: that lint run exits 0; the whole report has 82 type findings, or fewer; and
  step 3 changes exactly one row of step 2's list.
- Fails when: any other request's wait changes, or a wrong import planted in `copy_item.py` is
  not reported.

**What a person needs to judge.** None: automated evidence settles it.

## Outcome 2: bibliography scripts share one connection and one library lookup

**Goal.** Connecting to Zotero, reading settings and finding a library are each written once.
The long `main` functions read as a list of steps.
**Cost it removes.**
- The Zotero address appears 22 times in eight scripts. The call helper, the "is Zotero
  running" check and the settings loader each exist two or three times, with different
  waits and errors.
- Library lookup exists twice. `update_item.py` records that a hand-written copy broke once.
- `resolve.main` has a complexity of 66 and `ingest.main` 32, against a limit of 15.
- `copy_item`, `fetch` and `annotate` have no test that runs `main()`.

**Depends on.** Outcome 1. Until its search paths are in, the hook blocks a commit to most of these
scripts.
**Owns.** Confirmed fault 2.

**Files.** In `plugins/denubis-academic/skills/using-bibliography/`:
- Create `zotero_connection.py`.
- Modify `copy_item.py`, `fetch.py`, `annotate.py`, `ingest.py`, `resolve.py`,
  `zotero_auth.py` and `zotero_local_api.py`.
- Tests: `tests/test_bibliography_copy.py`, `_fetch.py`, `_annotate.py`, `_ingest.py`,
  `_resolve.py`, `_zotero_local_api.py` and `_update.py` (step 3 only).
- Root `pyproject.toml`: one line giving the new file the Python 3.11 floor its users have,
  and the exemptions for `fetch.py` and `ingest.py`, which go.

Not touched: `collection.py`, `register_export.py`, `update_item.py` and `renderer.py`, whose
findings need rulings. `update_item.py` therefore keeps its one copy of the address. Most of
them import `copy_item` as a library, so its public names stay.

**What each file must clear.** These are the findings left once outcome 1 is in, from the real
lint check on 2026-12-22. Every other file listed above has none.

| File | Findings | Repair |
|---|---|---|
| `copy_item.py` | Three imports inside functions (lines 274, 308, 322) | `httpx` moves to the top |
| | `find_items` skips an error silently (338) | A helper makes one library's request and returns nothing when it fails |
| | `main`: complexity 19, 14 branches, 51 statements; `find_library`: 24 | Split |
| `fetch.py` | `main` 25, `_find_library` 20 | Split the first; step 4 removes the second |
| `annotate.py` | `pymupdf` not found (315) | The exemption below |
| `ingest.py` | `main` 32 | Split |
| `resolve.py` | `main` 66, `enrich_paper` 18, `matches_query` 17 | Split |
| `zotero_local_api.py` | Four type errors (387, 566, 573, 578) | Pass a list at 387. Correct the return type at 566, which also clears the last two |
| `tests/test_bibliography_copy.py` | Two long lines, formatting | Reformat |
| `tests/test_bibliography_resolve.py` | Two type errors (566, 677) | Give the test data a type |

**Imports and exemptions.** `httpx` is always installed: every script that uses it declares it,
and so does the workspace. It moves to the top of `copy_item.py`, `fetch.py`, `annotate.py`,
`ingest.py` and `resolve.py`. In a trial all 488 bibliography tests passed that way, and
`--help` took about a tenth of a second longer. `pymupdf` is optional, so it stays inside its
function. Approving the plan approves this list:

| Exemption | Now | After |
|---|---|---|
| `annotate.py`, import inside a function | In `pyproject.toml`, as for its neighbours | Stays, for `pymupdf` only |
| `annotate.py`, module not found | None, so the file cannot be committed | **New:** `allowed-unresolved-imports = ["pymupdf.**"]` in a `[tool.ty.analysis]` table in the script's own header. In the trial ty ignored the same setting in `pyproject.toml` for this script, and still reported a wrong import planted beside it |
| `fetch.py`: import, branches, statements | In `pyproject.toml` | Removed |
| `ingest.py`: branches, statements | In `pyproject.toml` | Removed |
| `ingest.py` and `resolve.py`: five inline `noqa` marks | In the files | Removed |
| `zotero_auth.py` in `pyproject.toml`; three `noqa` marks in `zotero_local_api.py` | Imports of `httpx` inside functions | Stay. Their tests swap `httpx` after the module has loaded |

**Work**, one commit for each step.
1. Add tests that run `main()` of `copy_item`, `fetch` and `annotate` against a stand-in
   Zotero: output, exit code and what is sent. They include every rule in step 4's table.
2. Clear `copy_item.py`'s findings with no change of behaviour. The hook blocks the fault's
   repair until this is done, so the repair comes next and not first.
3. *Fault 2, failing test first.* `copy_item.py --find` skips a library that errors and says
   nothing, so a paper can look absent when it was never searched (`find_items`, line 315).
   - The search itself stays as it is: `qmode=fields`, at most 25 items a library, 20 seconds
     each, the same libraries and the same result fields. Only the record of failures is new.
     The sweep in `zotero_local_api.py` searches differently, so it is not used.
   - A new function returns the hits, the names of the libraries that failed, and whether any
     answered. `find_items` calls it, writes any failures to stderr and still returns the list
     of hits, because `update_item.py:435` calls it too and cannot be edited yet.
   - Test both commands:

   | | `copy_item.py --find` | `update_item.py --find` |
   |---|---|---|
   | Some libraries fail | Hits on stdout as now; stderr names each failed library; exit 0 | The same, in its own output format |
   | Every library fails | No hits; stderr names each one and says the result is inconclusive, not a confirmed absence; exit 1 | The same on stderr; **exit 0, as now** |

   `resolve.py` already does what the `copy_item` column says (lines 989 to 999, and 1379).
   `update_item.py`'s exit code can follow when its own ruling lets that file be edited.
4. `zotero_connection.py` takes the address, the call helper, the running check and the
   settings loader, starting with `copy_item` and `fetch`. Each script passes its present wait.
   Both library lookups become one function in `copy_item.py` with two modes:

   | Asked for | Any library (`copy_item`, and those that import it) | Groups only (`fetch`) |
   |---|---|---|
   | No name, or "My Library" | The user library | The user library |
   | A number | A group id, then a library id | A group id only |
   | A name, in any case | Any library | Groups only |
   | A name that matches twice | Error | Error |

   Each script keeps its present error text.
5. Move `annotate` to the shared module. It still raises `ResolveError`.
6. Move `ingest`, and split its `main` along the steps its comments already mark.
7. Move `resolve` and `zotero_local_api`. Split `resolve.main` into: read the query, check the
   options, search, filter, choose the library, enrich, print, make citeable. Remove
   `resolve.collection_names`, which only a test calls.

**What approving this plan settles.** Two open tickets in the project notes ask Brian about
this work. Approving the plan gives these answers:

| Ticket | Question | Answer in this plan |
|---|---|---|
| L10 | Should `fetch.py` use `copy_item.find_library`, or keep its own group-only lookup? | One shared lookup with a groups-only mode, so `fetch` accepts what it accepts now. |
| L11 | When one library's search fails in `copy_item.find_items`, should stderr name it? | Yes, from both commands that use it. |

**What must not change.** Exit codes, including `resolve`'s 0, 1 and 2, except
`copy_item.py --find` when every library fails (step 3). `copy_item` accepts a numeric library
id. A citekey that only nearly matches is never rendered.

**Verification.**
- Run: `uv run --frozen --all-packages pytest -q tests/test_bibliography_*.py`, then
  `scripts/lint.sh` naming every touched file.
- Passes when: all tests pass, with step 1's tests unedited since step 1 except for the
  deliberate change in step 3, and lint exits 0.
- Fails when: a step 1 test needs editing to pass.

**What a person needs to judge.** None: automated evidence settles it.

## Outcome 3: token estimator is readable; three small repairs

**Goal.** Reading Codex logs is separate from working out who produced which tokens. The
guides describe what the code does.
**Cost it removes.**
- `codex_threads` in `verify.py` (complexity 91) reads files and decides where a sub-agent's
  replayed history ends, in one loop over untyped dictionaries. That rule decides the
  published token numbers. The dictionaries cause 12 of the type errors.
- `scan_db.py` declares its database connection as `object`, which causes four more.
- `test_same_day_shows_time_only` adds an hour to the real time, so it fails, and blocks
  every commit, between 23:00 and midnight.
- Two guides are wrong, below.

**Depends on.** Outcome 1, for the search paths that `test_token_estimator_passes.py` needs.
**Owns.** Those files.

**Files.**
- `plugins/denubis-token-estimator/scripts/verify.py`, `README.md` and
  `tests/test_token_estimator_passes.py`.
- `plugins/denubis-crash-recovery/scripts/crash_recovery/src/crash_recovery/scan_db.py`.
- `plugins/denubis-plan-and-execute/scripts/workflow_statusline/tests/test_ratelimit.py`.
- `plugins/denubis-plan-and-execute/docs/workflow-status-line.md`.

**What each file must clear.** Once outcome 1 is in: `verify.py` has 12 type errors and two
functions over the complexity limit (`codex_threads` 91, `codex_pass` 31), all cleared by step
2; `scan_db.py` has four type errors, cleared by step 3. The other files have none.

**Work.**
1. The tests name two of the five ways a thread can be counted. Add the other three: a main
   thread, an older file with no boundary, and a new counter with no replay. Add an
   unreadable line and a thread whose parent is missing.
2. Split `codex_threads` into a reader that returns typed records and a function that only
   counts, and split `codex_pass` the same way. This is one commit, because the hook blocks
   `verify.py` until both are under the limit.
3. Give `scan_db.WriteContext.conn` its real type.
4. Give the flaky test a fixed midday time.
5. Correct the guides:
   - the estimator README says "WIP (0.3.0)" while the plugin is 0.4.0. Drop the number and
     keep the warning that the audit is pending;
   - the status line guide says the naming skill starts a Sonnet agent, writes a lock file
     and uses a `Cl:` prefix. The skill does none of these.

**Verification.**
- Run: `uv run --frozen --all-packages pytest -q plugins/denubis-token-estimator/tests
  plugins/denubis-crash-recovery plugins/denubis-plan-and-execute/scripts/workflow_statusline`,
  then `scripts/lint.sh` naming every touched file.
- Run `uv run --script plugins/denubis-token-estimator/scripts/verify.py --json` before and
  after against one frozen copy of the logs, with `CLAUDE_CONFIG_DIR` and `CODEX_HOME`
  pointing at it. The copy and the output hold private data, so both stay in `/tmp`.
- Passes when: the two JSON outputs are identical, and lint exits 0.
- Fails when: any number differs.

**What a person needs to judge.** None: automated evidence settles it.

## Outcome 4: the lint report means something in every language

**Goal.** A finding in the report is a real problem, and TypeScript, shell and `.bats` files
have a check that people and agents can run.
**Cost it removes.**
- 40 test files each carry their own code for loading a script by path.
- Formatting and long-line findings in ordinary files hide the ones that matter.
- Nothing runs the TypeScript or `.bats` tests, or `shellcheck`, unless someone remembers.

**Depends on.** Outcomes 2 and 3, because it edits test files outcome 2 owns.
**Owns.** `scripts/lint.sh` and `scripts/lint_report.py` after outcome 1, and their tests.

**Files.**
- Create `tests/script_loader.py`. Modify the test files with their own loader, except these
  six. Each has findings that wait for a ruling, so the hook would block it:
  `test_academic_literature_helpers.py`, `test_bibliography_mocr_server.py`,
  `test_bibliography_write_credentials.py`, `test_branch_bg.py`, `test_gh_fork_guard.py` and
  `test_codex_supervisor_slash.py`.
- Thirteen files with formatting findings: `python-developer.md`, the `coding-fcis` skill, four
  crash-recovery tests, `update_codex_profile.py` and its test, `scripts/test_quality.py` and
  its test, `test_antigravity_projection.py`, `test_paper_review_skill.py` and
  `test_skill_reference_integrity.py`.
- `scripts/lint_report.py`, `scripts/lint.sh`, `tests/test_lint_report.py`,
  `plugins/denubis-plan-and-execute/scripts/claude-wrapper.sh`, and the Commands section of
  `AGENTS.md`.

**Work.**
1. Move the loaders to one helper. Convert a file only when its loader does nothing special,
   and list the rest in the worklog.
2. Format the thirteen files. In a trial, six findings then remained, and the hook would block
   on them: four long lines in three crash-recovery tests, to be wrapped by hand, and
   `tomlkit.exceptions` used without being imported in `update_codex_profile.py` and its test.
   Fix them in the same commit.
   - Leave the 15 old plan documents and 4 evaluation fixtures.
   - Leave `inventory.py`, `test_instruction_delivery.py` and
     `test_hook_launcher_cwd_independence.py`. Formatting would not clear their other findings.
3. Add `scripts/lint.sh --other`. It runs `claude plugin test` on the five TypeScript plugins
   that have tests, `shellcheck` on tracked shell scripts, and `bats` on the test files.
   - The report names a missing tool as a failure, never as a pass.
   - The one existing shell finding (`claude-wrapper.sh:196`) is fixed here.
4. Test each new check with one planted fault per language, then remove the fault.

**Verification.**
- Run: `uv run --frozen --all-packages pytest -q -rs`, `scripts/lint.sh --other`, and
  `LINT_STRICT=1 scripts/lint.sh`.
- Passes when: pytest exits 0, with no fewer tests and no test skipped that was not skipped
  before; the other-language run exits 0; and every remaining strict finding is in a file or
  group that "Waiting on Brian" or "Left out" names.
- Fails when: a planted fault is not reported.

**What a person needs to judge.** None: automated evidence settles it.

## Execution

Each outcome is its own branch and worktree from `main`, and merges alone.

| Work | Implementer and worktree | Starts after | Checker |
|---|---|---|---|
| Outcome 1 | One worker; worktree and branch `refactor-lint-paths-and-compact` | Start | Fresh reviewer |
| Outcome 2 | One worker; worktree and branch `refactor-bibliography` | 1 merged | Fresh reviewer |
| Outcome 3 | One worker; worktree and branch `refactor-token-estimator` | 1 merged | Fresh reviewer |
| Outcome 4 | One worker; worktree and branch `refactor-lint-report` | 2 and 3 merged | Fresh reviewer |

- **Models.** Workers are the latest Opus at `high`. The reviewer is a fresh session that did
  not write the work, on the latest Opus at `xhigh` or Codex's default.
- **Shared files.** The coordinating session alone edits version files, `marketplace.json`,
  `CHANGELOG.md` and `uv.lock`, one branch at a time. Apart from those, no two pieces that run
  side by side edit the same file, tests included. Outcomes 1 and 2 edit `pyproject.toml`, one
  after the other. Outcomes 3 and 4 and supervision outcome 4 do not.
- **Merge order.** 1, then 2 and 3 in either order, then 4. After each merge the coordinator
  runs the full suite once on `main`.
- **Set-up.** `uv sync --all-packages --all-extras` in each worktree. Without the extras, 19
  supervision tests fail.
- **Before the checker.** The implementer runs a refactor pass over the whole diff under
  `denubis-plan-and-execute:exec-refactoring-rubric`.
- **Merging.** Approval of this plan covers local commits on these branches. Brian starts each
  merge with `/denubis-plan-and-execute:merge-to-main`. Outcome 1 changes the supervision
  package, so its merge follows the stop and start steps in that plan's index.
- **Clean-up.** After each merge the coordinator removes that worktree and branch, as Brian
  names, and confirms with `git worktree list` and `git branch --list`.

## Waiting on Brian

None of these is assumed above, and none stops the four outcomes.

| Question | What it holds up |
|---|---|
| Should TypeScript, shell and `.bats` failures block a commit? | Adding step 4 of outcome 4 to the commit hook. Until then it is run by hand. |
| May a TypeScript linter be added as a dependency? | Any TypeScript lint beyond the plugins' own tests. |
| Retire `scripts/codex_supervisor.py`, or keep it over the package? | Its own copy of the screen classifier, and the findings in it and in `test_codex_supervisor_slash.py` and `_width.py`. Also open: whether scripts whose hash the approver pins may import library code. |
| Should a missing Zotero version or library id be an explicit error? | Five type errors in `collection.py` and `register_export.py`. |
| Ignore the "too many positional arguments" rule, or change four functions? | `update_item.py`, `renderer.py`, `cache.py`. |
| Delete, keep or use `ratelimit.is_fast_burn`? | Any edit to `ratelimit.py`, including deleting its unused `RateLimitDisplay`. |
| Check tests as strictly as other code for types? | The type findings left in five test files, and moving those five to the shared loader. |

## Left out on purpose

- `render()` in crash recovery and `check()` in annotated-bibliography. They are long but flat,
  and splitting them would scatter one readable page.
- Other functions over the complexity limit in files this plan does not touch. Nobody has
  reported trouble with them.
- Imports inside functions of the large optional packages: `pymupdf`, `docling`, `torch` and
  `spacy`.
- Findings in files this plan does not otherwise touch: `inventory.py` and its test,
  `test_instruction_delivery.py`, `test_hook_launcher_cwd_independence.py`,
  `gh-fork-guard.py`, and a crash-recovery test fixture.
- Small copies between plugins. Each plugin installs alone.
- The long hook launch commands, and splitting the large TypeScript plugins.
