# Outcome 4: the same behaviour, in modules under the ceiling, with no private reach

Part of [the plan](index.md). Release 2. Worktree:
`/home/brian/people/Brian/brian-ed3d-plugins/.worktrees/supervision-restructure`, branch
`supervision-restructure`, cut from `main` after release 1 is merged and verified live.

**Goal:** `service.py` and `adapters/codex.py` are divided along their existing concerns,
and these hold:
- every module in the package is under 1,000 lines;
- the wire-contract listing is unchanged;
- every name an external consumer imports stays importable from its current location;
- no package module imports a private name from another module, or reaches a private
  attribute of an object other than itself;
- the daemon sets no service attribute after construction;
- ruff, with `PLR0913` and `PLR2004` enabled for the package, plus ty and complexipy, pass
  with no inline suppression;
- the reported version equals the plugin version.

**Depends on:** release 1, merged and verified live; outcome 1's suites; outcome 3's wire
snapshot. Two conditional stops in the index govern single steps here: the
mandate-validation stop (the mandate step, and release 2's hand-over for merge) and the
daemon-construction stop (the construction move).

**Owns:** AC-08 and AC-09.

## Files and consumers

- **Store.** Create store modules under `plugins/denubis-external-agents/src/denubis_supervision/`:
  the `SupervisionStore` protocol, `InMemoryStore` and `PostgresStore`, now
  `service.py:163-1385`. `service` re-exports `InMemoryStore`, `PostgresStore` and
  `SupervisionStore`.
- **Service.** Create one module per concern the class already has:
  - presence and instances;
  - edges, mandates and approvals;
  - dispatch, return and review;
  - event notification and wake;
  - spawn, bind and retire;
  - held permissions;
  - review passes;
  - inspection;
  - a request router that owns the RPC table and caller resolution.

  `service.py` keeps `SupervisionService`, composed from them. Each concern owns its lock.
  The condition variable becomes the event-notification component the others call. Today's
  shared state is three locks and one condition variable; the design's "four locks" counts
  the condition variable.
- **Construction.** This move changes `SupervisionDaemon`'s constructor contract, as
  design section 5 directs (index, "Daemon construction").
  - *Today.* `SupervisionDaemon.__init__` (`daemon.py:195-225`) completes the service it
    is handed:
    - it assigns `adapters=` onto the service (`:214`), or, when the service has none,
      builds the default adapters with the service's private event callback and assigns
      them (`:216-219`);
    - it calls the service's private `_wire_adapter_callbacks()` (`:221`);
    - it assigns a permission coordinator when the service has none (`:223`).

    `daemon.main` relies on this: it hands the daemon a service built without adapters
    (`:358-359`). So do `tests/test_supervision_daemon.py:343-350`, which asserts that a
    bare service gains the default adapters and a coordinator, and
    `tests/test_supervision_step25_27.py:680`, which passes `permission_coordinator=`.
  - *After.* A public factory in the service's construction module creates the
    event-notification component first, then the default adapters with it, the permission
    coordinator, and the service with all of them. `daemon.main` builds its service with
    the factory.
  - `SupervisionDaemon(socket_path, service, *, secret_store=, adapters=, permission_coordinator=)`
    keeps accepting those keywords, because permission-queue's wrapper test passes
    `secret_store=` and `adapters=`
    (`/home/brian/people/Brian/permission-queue/tests/test_supervision_daemon_wrapper.py:106-108`).
    It takes the service as built and assigns nothing onto it. It uses `adapters=` and
    `permission_coordinator=` only for its own lifecycle, such as stopping adapters at
    shutdown, and refuses at construction, naming the keyword, a value that is not the one
    the service already holds. permission-queue passes the same `agy` adapter to both, so
    its suite stays unmodified.
  - The plugins tests that hand the daemon a service and rely on it to complete the
    service change to build it with the factory. `rg -c 'SupervisionDaemon\('` on `main`
    finds 33 constructions across `tests/test_supervision_daemon.py` (21),
    `tests/test_supervision_mcp.py` (5), `tests/test_supervision_step23_24.py` (3),
    `tests/test_supervision_claude_adapter.py` (2), `tests/test_supervision_agy_adapter.py`
    (1) and `tests/test_supervision_step25_27.py` (1).
    `tests/test_supervision_daemon.py:343-350` is rewritten to assert the factory's
    defaults, and a new case asserts the refusal of a mismatched keyword.
  - These are the move's only test changes beyond imports. They are listed in the
    worklog with the reason for each.
- **Codex adapter.** Split `adapters/codex.py` into:
  - the wire and RPC client: `CodexRpcWire` `:376`, `CodexRpcClient` `:556`;
  - the socket watcher: `CodexSocketWatcher` `:1105`;
  - path scoping together with approval execution;
  - the adapter proper.

  Process ownership already lives in `process_owner.py` (outcome 2).

  *Why approval execution moves with path scoping.* `CodexAdapter` (`:1478`) alone is
  1,311 lines. Its approval methods total about 340 lines:
  - `_execute_approval`;
  - `pending_approvals`;
  - `_approve_via_watcher`;
  - `_validate_pending_approval`;
  - `approve`;
  - `_send_approval_and_capture`;
  - `_wait_request_resolved`.

  Approval handling is an existing concern, and the class would otherwise stay over the
  ceiling.

  *What stays.* Codex quota parsing stays in the adapter proper (ticket L5d).
- **Public replacements for private reach between modules.** Each owner exposes a
  public name or seam for:
  - `tmux._default_runner`, imported at `adapters/codex.py:31` and compared at
    `:1598-1614`, including the read of another object's private runner,
    `self._tmux._run`, at `:1606`;
  - `adapters/claude.py`'s `_validate_approval_mandate`, imported by `adapters/agy.py:28`;
  - `review_pass._default_execute_review` and `review_pass._evaluate_review_output`,
    imported at `service.py:36-37`;
  - `schema._validate_identifier`, used at `service.py:701`;
  - the `agy` secret store, read by `getattr(adapter, "_secret_store", None)` at
    `service.py:1637`;
  - the service's `_on_adapter_event` and `_wire_adapter_callbacks`, reached from
    `daemon.py:219` and `:221`, which the construction move removes.
- **Mandate validation.** Outcome 1's table across the four sites decides this step.
  - If the four agree, they get one owner, and the other three call it.
  - If the table shows any disagreement, this step waits for Brian's ruling on which
    behaviour is the contract (index, "Mandate validation"). The other moves continue.
    Once he rules, the one owner implements the ruled behaviour, with red-first tests for
    each site whose verdict changes. Release 2 is not handed over for merge before then.
- **Lint configuration.** Modify the root `pyproject.toml`. `PLR0913` and `PLR2004` move
  from the global `ignore` (`:107`) to a negated `per-file-ignores` entry that exempts
  everything except `plugins/denubis-external-agents/src/**`.
  - Probe first that ruff 0.16.9 honours the negation: a package file then reports
    `PLR0913`, and a file elsewhere does not.
  - If it does not, give `plugins/denubis-external-agents/pyproject.toml` a `[tool.ruff]`
    section that extends the root configuration without those two ignores. Probe it the
    same way.
  - `S603`, `S607` and `S404` stay ignored.
- **Lint fixes.** Parameter groups become small typed records, and magic numbers become
  named constants. Every keyword an external consumer passes stays accepted. Remove the
  inline suppression at `daemon.py:166`.
- **Version.** `__init__.py:14` and `mcp_server.py:20` stop carrying literals. The version
  is read from distribution metadata when it is reported, and importing the package does
  not read it. The hooks and `scripts/supervision_ctl.py` import the package from a source
  path with no installed distribution.
- **Tests.**
  - Create `tests/test_supervision_public_surface.py` before the first move. It imports
    every name external consumers use from its current location, and asserts the keyword
    parameters they pass. The names:
    - `client.default_socket_path`, `client.SupervisionClient` and `client.call_fail_open`;
    - `daemon.main`, with `claude_state_checker=`;
    - `daemon.SupervisionDaemon`, with `secret_store=` and `adapters=`;
    - `daemon.EphemeralSecretStore`;
    - `adapters.agy_input_guard.is_agy_permission_dialog_visible`, and
      `foreground_identity` as a patch target;
    - the `legacy_classifier` members permission-queue uses, including `_main_rollout`;
    - `service.InMemoryStore` and `service.SupervisionService`, with `adapters=`;
    - the `agy` adapter classes `AgyAdapter` and `AgyApprovalCoordinator`;
    - the five console-script targets: `supervision-ctl`, `supervision-daemon`,
      `supervision-mcp`, `codexw` and `supervision-migrate`;
    - the four RPC verbs permission-queue calls: `status`, `list_pending_agy_approvals`,
      `human_answer_agy_approval` and `retire_held_permission`.
  - Create `tests/test_supervision_module_size.py`, the 1,000-line ceiling over every
    module in the package.
  - Create `tests/test_supervision_private_imports.py`. It parses every package module
    and fails on:
    - an import of an underscore name from another package module;
    - an attribute access whose name starts with one underscore, on any object other than
      a bare `self` or `cls`. Dunder names such as `__file__` are not private;
    - a `getattr`, `setattr` or `hasattr` call whose name argument is a string literal
      starting with one underscore.
  - Create `tests/test_supervision_construction.py`. A `SupervisionService` subclass
    records every attribute assignment made on it after its own `__init__` returns, with
    the module of the frame that made it. The test builds a daemon each way the daemon is
    constructed (bare, with `adapters=`, with `permission_coordinator=`, and through the
    path `daemon.main` uses) and fails when any recorded assignment came from outside the
    service's own modules.
  - Create a version test asserting the reported version equals
    `plugins/denubis-external-agents/.claude-plugin/plugin.json`'s version.
  - Update test imports of moved private names, move by move.
- **First real consumers:**
  - permission-queue's unmodified suite;
  - the console scripts;
  - outcome 5, whose transport changes land in the review-pass module rather than the
    monolith.

## Work

1. **Before any move.** Record the baseline on this branch:
   - the wire snapshot test passes;
   - the public-surface test passes;
   - the coverage of the code each move touches. Where a moved unit has uncovered
     branches, write the tests first, red against a broken implementation, as the design
     requires.
   - **Guard controls on `main`'s code.** Write the private-reach guard and the
     construction test first, and run them against the unmoved code:
     - the private-reach guard must report exactly the nine sites listed under the
       public replacements: `adapters/agy.py:28`, `adapters/codex.py:31`,
       `service.py:36`, `service.py:37`, `service.py:701`, `daemon.py:219`, `daemon.py:221`,
       `adapters/codex.py:1606` and `service.py:1637`. Any further site it reports is
       added to the public replacements before the moves start;
     - the construction test must record the assignments of `adapters` and
       `permission_coordinator` from `daemon.py`.

     Record both red outputs.
2. **One behaviour-preserving move at a time**, under
   `denubis-plan-and-execute:exec-refactoring-rubric`, in this order:
   1. the store;
   2. each service concern;
   3. construction, once Brian has confirmed;
   4. the public replacements;
   5. the Codex split;
   6. mandate validation, as the table or Brian's ruling decides.

   After each move, run the supervision suite and the wire snapshot and record the result.
   If either goes red, revert that move; the tests are not weakened.
3. **Lint.** Probe and enable the two rules. Fix their findings as each file is moved.
   Remove the suppression.
4. **Version.** Derive it from metadata. A test imports `denubis_supervision.tmux` from a
   source path in an interpreter with no installed distribution. It must pass before and
   after.
5. **Size guard.** Add it. Show it failing once: pad a module past 1,000 lines, run the
   guard, record the red output, restore.

## Verification

- **AC-08, wire listing identical.**
  - Run: `uv run --frozen --all-packages pytest -q tests/test_supervision_wire_contract.py`.
    Also run `git diff main -- tests/fixtures/supervision_wire_contract.json`.
  - Positive signal: the test passes and the diff is empty.
  - Failure signal: the test fails, or the fixture changed.
- **AC-08, permission-queue unmodified.** Run its suite unmodified against this worktree,
  as the index sets out.
  - Positive signal: all pass, and the reported `denubis_supervision.__file__` is under
    this worktree.
  - Failure signal: any failure.
- **AC-08, guards.**
  - Run: `uv run --frozen --all-packages pytest -q tests/test_supervision_module_size.py tests/test_supervision_private_imports.py tests/test_supervision_construction.py tests/test_supervision_public_surface.py`.
  - Positive signal: all pass. The worklog holds the recorded red runs from step 1 (the
    nine private-reach sites and the two daemon assignments) and step 5 (the padded
    module).
  - Failure signal: any failure, or a missing red record.
- **AC-09, lint, types and complexity.**
  - Run: `scripts/lint.sh $(find plugins/denubis-external-agents/src/denubis_supervision -name '*.py') <touched tests>`,
    plus `rg -n 'type: ignore|noqa|ty: ignore' plugins/denubis-external-agents/src/denubis_supervision`.
  - Positive signal: `lint.sh` meets the signals under "Join order and combined checks"
    in the index, with no finding in the named files; the search prints nothing. Its
    positive control is the same search on `main`, which finds `daemon.py:166`. One
    function given a sixth parameter makes ruff report `PLR0913`: recorded red, then
    restored.
  - Failure signal: exit 1, a `FAIL` line with zero findings, or any suppression found.
- **AC-09, version.**
  - Run the version test, and `uv run --frozen --all-packages supervision-mcp --harness claude`
    with an `initialize` request on standard input.
  - Positive signal: both report the version in `plugin.json`.
  - Failure signal: `0.24.5`, or any other mismatch.
- **Store contract on PostgreSQL.**
  - Run: `DENUBIS_LIVE_TESTS=1 uv run --frozen --all-packages --all-extras pytest -rs tests/test_supervision_store_contract.py`.
  - Positive signal: both stores pass, with no skip line.
  - Failure signal: a skip line, or a failure.
- **Live matrix.**
  - Run outcome 2's live command once, at the end, with harness versions recorded.
  - Positive signal: every case passes.
  - Failure signal: any failure or skip line.

## Finished-work implication

None: automated evidence settles it. The unit stop and start and `doctor` are Brian's
go-ahead steps, in the index's deployment order.
