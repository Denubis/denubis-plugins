# Outcome 1: the package's behaviour is pinned by tests that survive code movement

Part of [the plan](index.md). Release 1. Worktree:
`/home/brian/people/Brian/brian-ed3d-plugins/.worktrees/supervision-lifecycle-repair`,
branch `supervision-lifecycle-repair`.

**Goal:** Tests pin the following, and package behaviour is unchanged:
- one store contract runs against both stores, with each divergence between them marked as
  a strict expected failure;
- every operation the design lists as untested or singly tested is exercised through
  `SupervisionService.handle_request`;
- no test patches a name on a package module or hard-codes a module path;
- a branch-coverage baseline is recorded;
- a generated wire-contract listing is committed as a snapshot;
- the four mandate validators are characterised side by side.

**Depends on:** nothing.

**Owns:** no acceptance criterion. It builds:
- the contract and operation suites, the unpinned tests and the red-first records that
  AC-07's evidence run at outcome 2's exit uses (the index explains why AC-07 belongs to
  outcome 2);
- the wire-contract listing that AC-08 compares;
- the mandate table that the mandate-validation stop in the index reads.

## Files and consumers

- Create `tests/test_supervision_store_contract.py`. One contract, parametrised over
  `InMemoryStore` and `PostgresStore`.
  - The PostgreSQL parameter is gated as in `tests/test_supervision_schema.py:478-522`
    (`DENUBIS_LIVE_TESTS=1`).
  - It creates and drops a throwaway schema on the local `agent_record` instance as
    `agent_record_owner`, as plan approval covers (index).
- Create `tests/test_supervision_operations.py`. Tests through
  `SupervisionService.handle_request` for:
  - the untested operations: `compact_edge`, `retire_held_permission` and
    `human_answer_agy_approval`;
  - the singly tested ones: `restart_supervisor`, `replay_dispatch`, `restart_daemon`,
    `reconcile_live_panes` and `settle_dispatch`.
- Modify `tests/test_supervision_codex_adapter.py`. It adds tests for the Codex adapter's
  `wake` and `tail` (`adapters/codex.py:2034`, `:2043`), reached through `tail_edge` and
  through the event path that wakes a Codex supervisor (`service.py:1703`).
  - Both use the existing `FakeCodexAppServer` (`tests/test_supervision_codex_adapter.py:124`).
- **The eight module patches.** Each moves to a constructor or function seam:
  - `tests/test_supervision_codex_adapter.py:1374`, the module path
    `denubis_supervision.adapters.codex._WATCH_FRAME_TIMEOUT`;
  - `tests/test_supervision_step25_27.py:300-302`, the module path
    `denubis_supervision.service.spawn_bound_reviewer`;
  - `tests/test_supervision_step23_24.py:701-704`, `svc_mod._safe_query_tmux_pane`;
  - `tests/test_supervision_review_pass.py:254-256`, `review_pass.time`, which
    `BoundReviewer.wait` reads for its clock and sleep;
  - `tests/test_supervision_review_pass.py:289`, `tempfile.tempdir` reached through the
    `service` module;
  - `tests/test_supervision_review_pass.py:333` and `:334-336`, `TmuxController` and
    `spawn_bound_reviewer` on the `service` module;
  - `tests/test_supervision_agy_adapter.py:120-122`, the module path
    `denubis_supervision.adapters.agy.send_guarded_agy_decision`.

  These are every such site in `tests/test_supervision_*.py`; the search under
  Verification lists them on `main`. Patches of class attributes (for example
  `TmuxController.kill_pane` at `tests/test_supervision_step25_27.py:298`) and of
  standard-library modules follow the object, not a module path, and stay.
- Modify `tests/test_supervision_tmux.py:107-131`. The hard-coded
  `forbidden_guard_importers` set becomes an allow-list of the modules permitted to
  import the guard. Every other module the package contains is checked, so a module
  created by a later split is covered without editing the test.
- Create `tests/test_supervision_mandate_characterisation.py`. One table of mandate cases
  is fed to the four sites listed under Conditional stops in the index. Each site's
  present verdict is asserted. Each site is reached through its public caller where one
  exists:
  - `grant_approval_mandate` and `record_approval` through `handle_request`;
  - the Claude and `agy` permission decision paths;
  - the Codex approval path.

  It reaches a site directly only where it has no public caller.
- Create `tests/supervision_wire_contract.py`, the generator, and
  `tests/test_supervision_wire_contract.py`, which compares its output with the committed
  `tests/fixtures/supervision_wire_contract.json`. The listing holds:
  - **Each RPC verb with its parameters**, from the `_dispatch_rpc` table
    (`service.py:4107-4167`):
    - where the table forwards keyword arguments to a method, as in
      `lambda p: self.register_presence(**p)`, the method's keyword parameters from
      `inspect.signature`, each marked required or with its default. `caller_presence_id`,
      which the router supplies itself, is left out;
    - where the handler ignores its parameters (`lambda _p: ...`, as for `ping`,
      `status`, `restart_daemon` and `reconcile_live_panes`), an empty list;
    - where the handler reads its parameters from the mapping it is given (the
      `_handle_*` handlers, such as `_handle_retire_edge` at `service.py:3160`), the keys
      it reads, found by parsing the handler's source with `ast`. `params["key"]` is listed
      as required, and `params.get("key", default)` as optional with its literal default.
      A default that is not a literal, as `params.get("presence_id", call.presence_id)`
      in `_handle_human_answer_agy_approval`, is listed as optional with its source
      expression as text, marked as an expression. A key read through a loop variable is
      expanded to the loop's keys when the loop iterates over a literal tuple or list, or
      over a local name bound once to one, as in `_build_spawn_kwargs` and
      `_extract_approval_mandate_spec`. Any other use the generator cannot read fails it.
      Where the handler passes the mapping on to another function in the package, as to
      `_ensure_supervisor_presence` (`service.py:2868-2870`) and `_build_spawn_kwargs`
      (`:2880`), the generator follows it into that function and reads it the same way;
    - the keys the router reads on every request, listed once, the same way: those read
      by `_auto_upsert_caller_presence` (`service.py:4279`), and `vendor_session_id` and
      `tmux_pane`, which `handle_request_with_context` reads to resolve the caller and
      strips before dispatch for verbs outside `_CALLER_METADATA_METHODS`. The listing
      records which verbs keep those two keys.

    Any use of a mapping the generator cannot read, such as iteration or a call outside
    the package, makes it fail and name the handler and line, so no verb's parameters go
    unlisted.
  - **Each MCP tool** with its name and input schema, taken from the MCP server's
    `tools/list` response, and the RPC verb it maps to (`_TOOL_TO_RPC`,
    `mcp_server.py:289`).
  - **Each CLI verb** with its arguments (option strings, destination, required,
    choices, default), and the RPC verb and parameter keys it sends. These come from the
    CLI's command-to-RPC function applied to each verb's minimal parsed arguments, with an
    empty environment and an injected tmux query.
- Modify `plugins/denubis-external-agents/src/denubis_supervision/service.py`. It gains
  constructor seams whose defaults keep today's behaviour:
  - a tmux observer, used by the six `TmuxController()` constructions at `:1444`, `:3097`,
    `:3532`, `:3644`, `:3691` and `:4065`, and in place of `_safe_query_tmux_pane`;
  - a bound-reviewer spawner;
  - the review staging root;
  - a public read-only tuple of RPC verb names, taken from the `_dispatch_rpc` table at
    `:4107`, for the generator.
- Modify `plugins/denubis-external-agents/src/denubis_supervision/review_pass.py`,
  `adapters/codex.py` and `adapters/agy.py`. Each gains the constructor or function
  parameters the rewritten tests inject, with today's defaults: the review clock for
  `BoundReviewer`, the watcher frame timeout for the Codex adapter, and the guarded
  decision sender for the `agy` adapter.
- Modify `plugins/denubis-external-agents/src/denubis_supervision/mcp_server.py`. A public
  read-only view of the tool-to-RPC mapping is added for the generator.
- Modify `plugins/denubis-external-agents/src/denubis_supervision/cli.py`.
  - A public `build_parser()` replaces `_build_parser` (`:161`), and a public
    `command_to_rpc()` replaces `_command_to_rpc` (`:338`). `main` calls both. The
    generator is their second consumer.
  - `command_to_rpc()` takes the tmux query that `register` uses (`_query_tmux_identity`,
    `:190`) as a parameter, defaulting to today's.
  - Update the existing imports of both names in `tests/test_supervision_review_pass.py`
    at `:500`, `:549-551` and `:575`.
- Modify the root `pyproject.toml` and `uv.lock`. `pytest-cov` joins the root `dev`
  dependency group through `uv add --dev pytest-cov`.
- First real consumers:
  - outcome 2's red-first cases, which extend the contract and operation suites;
  - outcome 4's moves, which run under these suites and the wire snapshot;
  - permission-queue's `tests/test_supervision_daemon_wrapper.py`, which must keep
    passing unmodified in this outcome.

## Work

1. Record the baselines. The coordinating session writes them into the worklog:
   - Full suite: `uv run --frozen --all-packages pytest -q` (coordinator, at branch
     creation).
   - Supervision subset: `uv run --frozen --all-packages pytest -q tests/test_supervision_*.py`.
     Expect 220 collected.
   - Lint baseline: `scripts/lint.sh` naming every file listed above. The main checkout's
     2026-12-11 report shows no findings in them.
2. Add the coverage tool.
   - Run `uv add --dev pytest-cov`.
   - Check `git diff uv.lock`: only added packages may appear. A changed version of any
     existing package is a failure. Revert and stop, because the plan forbids a dependency
     upgrade.
   - Record the baseline with
     `COVERAGE_FILE=/tmp/supervision-coverage/.coverage uv run --frozen --all-packages pytest -q --cov=denubis_supervision --cov-branch --cov-report=term-missing --cov-report=json:/tmp/supervision-coverage/baseline.json tests/test_supervision_*.py`.
   - Repeat it with `--all-extras` and `DENUBIS_LIVE_TESTS=1` for the PostgreSQL half.
     Coverage data stays under `/tmp`, because `.coverage` is not ignored by Git.
   - Record per-module branch coverage. Coverage shows what is untested. It is not a
     target.
3. Add the seams with their defaults, then rewrite each of the eight patched tests to
   inject through them, and rename the two CLI functions with their test imports.
   - Every rewritten test must first be shown failing against a deliberately broken
     implementation (AC-07's failure check). Record the break and the red output, then
     restore.
4. Write the store contract.
   - It covers every `SupervisionStore` method each consumer uses. Where today's stores
     agree, it pins that agreement.
   - Where they differ, it records the difference as an `xfail(strict=True)` case naming
     outcome 2, which turns it green. The known differences are lookup order in
     `find_active_presence` (`service.py:306` against `:798`) and `end_review_presence` on
     an unknown id (`:609` against `:1246`).
   - Search the two stores' other methods for differences, and record each one found the
     same way.
5. Write the operation tests through `handle_request`. Each is red against a broken
   implementation first.
6. Write the mandate characterisation. Record the case-by-site table. It settles the
   mandate-validation stop's condition.
7. Write the wire-contract generator and commit its first snapshot.
   - Show the generator failing once: add to a scratch copy of a handler a use of its
     mapping that the generator cannot read, run it, record the failure naming the
     handler, and restore.
   - The snapshot changes only by
     `uv run --frozen --all-packages python tests/supervision_wire_contract.py --write`,
     in outcomes 3 and 5, as their own deliberate interface additions.

## Verification

These checks show this outcome's work is done. AC-07's evidence run is outcome 2's.

- **Supervision suite.**
  - Run: `uv run --frozen --all-packages pytest -rxs -q tests/test_supervision_*.py`.
  - Positive signal: exit 0. The collected count exceeds 220 by the new tests. Every
    `xfail` line is one of the recorded store divergences and names outcome 2. The only
    skips are the `live`-marked and PostgreSQL-gated tests.
  - Failure signal: any failure, including an `XPASS(strict)`; an `xfail` that is not a
    recorded divergence; or a collected count at or below 220.
- **PostgreSQL half of the contract.**
  - Run: `DENUBIS_LIVE_TESTS=1 uv run --frozen --all-packages --all-extras pytest -rxs tests/test_supervision_store_contract.py tests/test_supervision_schema.py`.
  - Positive signal: the `PostgresStore` parameter runs, every case passes or is a
    recorded divergence marked `xfail`, and no skip line appears.
  - Failure signal: any skip line, which is treated as a failure, or any failure.
- **No module patching left.**
  - Run: `rg -n -U 'monkeypatch\.setattr\(\s*("denubis_supervision\.|(svc_mod|implementation|service|review_pass|schema)\b)' tests/ -g 'test_supervision_*.py'`,
    and `rg -n '^\s*import denubis_supervision|from denubis_supervision(\.adapters)? import \(?\s*(service|review_pass|daemon|cli|tmux|codexw|schema|client|protocol|mcp_server|codex|claude|agy|agy_input_guard|legacy_classifier)\b' tests/ -g 'test_supervision_*.py'`.
  - Positive control: on `main` before step 3, the first search lists the eight sites
    above, by their first lines: `step25_27.py:300`, `step23_24.py:701`,
    `codex_adapter.py:1374`, `agy_adapter.py:120`, and `review_pass.py:254`, `:289`, `:333`
    and `:334`. The second lists the four names the suite binds to package modules:
    `schema` (`test_supervision_schema.py:10`), `svc_mod` (`step23_24.py:698`),
    `review_pass` (`review_pass.py:242`) and `implementation` (`review_pass.py:286`).
  - Positive signal: the first search prints nothing on the branch. Any module name the
    second search shows on the branch is in the first search's name list.
  - Failure signal: any line from the first search, or a module name bound in a test that
    the first search's list does not cover.
- **The red-first evidence is recorded.**
  - Run: no command. The worklog shows one red output per new or rewritten test.
  - Positive signal: every new or rewritten test has its red output recorded against a
    deliberately broken implementation.
  - Failure signal: a test with no recorded red output is not accepted.
- **Permission-queue unaffected.** Run its suite unmodified against this branch, as the
  index's Environment section sets out ("Running permission-queue's unmodified suite
  against a plugins worktree").
  - Positive signal: all pass.
  - Failure signal: any failure.
- **Lint on the touched files.**
  - Run: `scripts/lint.sh <every touched file>`.
  - Positive and failure signals: as under "Join order and combined checks" in the index.

## Finished-work implication

None: automated evidence settles it.
