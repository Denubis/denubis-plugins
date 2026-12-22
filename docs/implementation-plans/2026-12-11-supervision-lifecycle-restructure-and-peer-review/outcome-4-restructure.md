# Outcome 4: the same behaviour, in modules a person can read

Part of [the plan](index.md). Release 2. Branch `supervision-restructure`, cut from `main`
after outcome 1 of the
[plan for the work outside supervision](../2026-12-22-refactor-outside-supervision/plan.md)
has merged. Refreshed 2026-12-22 against `46000860`.

**Goal.** The supervision package does exactly what it does today, with one addition that
Brian asked for (piece 5b), and:
- every module is under 1,000 lines;
- each rule is written once, or, where Python and SQL must both hold it, side by side;
- adding a request type means adding one row and one function;
- no module reaches into another module's private names;
- the daemon changes nothing on the service after building it;
- the package passes lint, types and complexity with no inline suppression, and a test
  enforces `PLR0913` (too many arguments) and `PLR2004` (unexplained numbers) on it, apart from
  the functions piece 1 names.

**Why now.** Agent mail will add requests, stored rows and wakes to this package. Today
that means editing a 7,246-line file, writing every rule twice and touching about ten
places for each request.

**Owns:** AC-08 and AC-09. **Design:** section 5 of the
[accepted design](../../design-plans/2026-12-11-supervision-lifecycle-restructure-and-peer-review.md).

## The code as it is

| File | Lines on 2026-12-11 | Lines now | What it holds |
|---|---|---|---|
| `service.py` | 4,377 | 7,246 | Two stores, then one class of 191 methods |
| `adapters/codex.py` | 2,820 | 3,713 | Connection, folder rules, watcher, approvals, launch |
| `review_pass.py` | 906 | 1,048 | Copying the review tree, checking quotes, running reviewers |
| `adapters/agy.py` | under 1,000 | 1,043 | Pending-approval records, then the adapter |

A scan finds 37 private reaches between classes or modules: 17 in `adapters/codex.py` (15 of
them into its own watcher), 8 in `service.py`, 7 in `delivery.py`, 4 in `daemon.py` and 1 in
`adapters/agy.py`.

Already done, so no longer work here: both version constants now come from the installed
package's metadata. One inline suppression remains, at `daemon.py:169`.

## Order

Nine pieces, one worker, in this order. After each one the tests pass and the branch could
merge by itself.

| # | Piece | Starts after | Mail waits for it? |
|---|---|---|---|
| 1 | Guard tests and baselines | Outcome 1 of the other plan | Yes, everything rests on it |
| 2 | The store | 1 | Yes |
| 3 | Event keys and wakes | 2 | Yes |
| 4 | Sessions and binding | 3 | Yes |
| 5 | Requests and caller identity | 4 | Yes |
| 5b | Workers in other windows, when Brian asks | 5 | Yes: it changes the creation script, which mail's own migration builds on |
| | **Hand over for merge: the refactoring mail needs is done** | | |
| 6 | The rest of the service, and construction | 5b | No |
| 7 | Adapters, review file and grant rule | 6 | No |
| 8 | One client for the hooks | 1 | No |
| | **Hand over for merge: outcome complete** | | |

- **Side by side.** Pieces 2 to 7 all edit `service.py`, so they cannot run together. Piece
  8 shares no file with 2 to 7, tests and the lists from piece 1 included, and could go to a
  second worker any time after piece 1. The whole outcome runs beside the rest of the other
  plan once that plan's outcome 1 has merged. The two share no file except the version files,
  which only the coordinating session edits.
- **Why two hand-overs and not nine.** The running daemon loads this package from the main
  checkout, so each merge needs the stop, merge and start in the index's deployment order,
  and a restart ends every live supervision link.
- **What mail waits for.** Piece 5 ends the refactoring that mail needs. Mail's tables
  arrive as their own migration, after the release. None of this settles mail's design. Two
  questions wait for Brian:
  - *Who a mailbox belongs to* waits for ticket P2: "Should a session keep its mail address
    after `/clear`, or get a new one?"
  - *Mail's tables and first scope* wait for ticket P3: "Should the first version of mail
    include mailboxes that several sessions read, or only one session writing to another?"
  - *With neither answer*, a worker could build only the parts that store and address nothing:
    checking a message's form and size, the text a session is shown, and a mail kind of wake
    for a session that is running now, tested without a store.
- **Mail and pieces 6 and 7.** Mail can be built beside them if it lives in modules of its
  own. Both would touch only the request table from piece 5; whichever lands second rebases
  that one file.

## Rules for every piece

- **Nothing outside may notice**, except what piece 5b adds. These stay exactly as they are:
  - every request name, argument and reply, and `tests/fixtures/supervision_wire_contract.json`;
  - the shape of stored data, including the text of every event key;
  - what the permission-queue repository imports: `client` (`SupervisionClient`,
    `call_fail_open`, `default_socket_path`), `daemon` (`main` with
    `claude_state_checker=`, `SupervisionDaemon` with `secret_store=` and `adapters=`,
    `EphemeralSecretStore`), `service` (`InMemoryStore`, `SupervisionService` with
    `adapters=`), `adapters.agy` (`AgyAdapter`, `AgyApprovalCoordinator`),
    `adapters.agy_input_guard`, `tmux` (`TmuxController`, `TmuxError`),
    `process_owner.SHUTDOWN_BUDGET_SECONDS` and `legacy_classifier`;
  - the console scripts.
- **Separate parts, not one class in slices.** Each new module holds an object that is given
  what it needs when it is built. Spreading `SupervisionService` over parent classes that
  share `self` would pass the size test and change nothing.
- **A move changes no behaviour.** Where a piece does change behaviour, this file says so,
  and that change is its own commit that starts with a failing test. The commit hook runs the
  whole offline suite, so record the failure in the worklog and commit the test with its change.
- **Tests change only where they import a moved private name.** Any other test change goes
  in the worklog with its reason.
- **`legacy_classifier.py` is not touched here.** It is the one owner of the screen classifier
  ([ADR 0040](../../architecture/decisions/0040-the-shared-supervision-library-is-an-installable-package-in-this-plugin-and-the-daemon-lives-in-the-private-repository.md), decision 4). Removing the copy in
  `scripts/codex_supervisor.py` waits for ticket L5e, under "Waiting on Brian" in the other plan.
- **If a check goes red, revert that move.** The commit is the rollback boundary.

**Checks for every piece**, with the results recorded in the worklog:

| Check | Command | Passes when |
|---|---|---|
| Behaviour | `uv run --frozen --all-packages pytest -q -rs tests/test_supervision_*.py` | pytest exits 0, with no fewer tests than the baseline and no test skipped that the baseline ran |
| Requests unchanged | `git diff main -- tests/fixtures/supervision_wire_contract.json` | Empty up to piece 5, and from piece 5b only its setting, with the wire-contract test passing |
| Outside user | permission-queue's unmodified suite against this worktree, as the index sets out | All pass, with the package path under this worktree |
| Lint | `scripts/lint.sh` naming every touched file | Exit 0, read as the index says |
| PostgreSQL (pieces 1 to 4, and 5b) | `DENUBIS_LIVE_TESTS=1 uv run --frozen --all-packages --all-extras pytest -rs tests/test_supervision_store_contract.py tests/test_supervision_schema.py` | Both stores pass, with no skip line |

Run the PostgreSQL check before and after the piece. The default suite skips it, so without
this step nothing tests the store that production uses. Approval of the plan already covers
the throwaway schemas it creates.

## Piece 1: guard tests and baselines

**Cost it removes.** Nothing today stops a module growing or a new private reach.
`service.py` grew by 2,869 lines in eleven days.

**Files.** Create `tests/test_supervision_public_surface.py`,
`tests/test_supervision_module_size.py`, `tests/test_supervision_private_imports.py`,
`tests/test_supervision_construction.py` and `tests/test_supervision_lint_rules.py`. No package
file changes.

**Work.**
1. *Public names.* Import every name listed under "Nothing outside may notice" from where it
   is now, and check the keyword arguments shown there.
2. *Size.* Fail on any module over 1,000 lines. The four files above are listed with their
   present sizes. A listed file may shrink but not grow, and the test fails if a listed file
   no longer needs its entry.
3. *Private reach.* Parse every module. Fail on an underscore name imported from another
   module, an underscore attribute on anything but `self` or `cls`, and an underscore name
   given as text to `getattr`, `setattr` or `hasattr`. Today's 37 are listed. An entry may
   move with its code to a new module, but the list may only get shorter.
4. *Construction.* Record every attribute set on the service from outside it after it is
   built, for each of the four ways the daemon is built: bare, with `adapters=`, with
   `permission_coordinator=`, and through `daemon.main`. Today that records `adapters`,
   `permission_coordinator` and the process owner, so the test starts as a strict expected
   failure.
5. *Lint rules.* A test runs ruff with only `PLR0913` and `PLR2004` on the package and
   compares the result with a list of today's 88 findings (65 and 23), by function. An entry
   may move with its function, and each piece removes the ones it clears. `pyproject.toml` does
   not change, so no piece shares it with the other plan. These entries stay, and approving
   the plan approves them:
   - *Functions that tests or permission-queue call by argument name*, such as `record_event`,
     `register_presence`, `create_dispatch`, `record_return` and `client.call_fail_open`. Up to
     41 of the 65 are called from tests, in hundreds of places. Grouping their arguments would
     mean rewriting those calls, against the rule above on changing tests. The accepted design
     (decision 6) expected every finding to be fixed, so this narrows it.
   - *`legacy_classifier.py`*, two numbers, because this outcome does not touch that file.
6. Record the baseline: test count, the PostgreSQL run and branch coverage per module.

**Shows it works.** Each guard is seen to fail once on a deliberate breach, and the breach
is then removed.

## Piece 2: the store

**Cost it removes.** The two stores restate the same rules in Python and in SQL, 1,790
lines inside a file about something else. The default test suite reaches only the in-memory
half.

**Files.** From `service.py:242-2033`, create `store.py` (the interface, and the row helpers
both stores use), `store_memory.py` and `store_postgres.py`. `service.py` keeps importing
`InMemoryStore`, `PostgresStore` and `SupervisionStore`, because other code imports them from
there. `daemon.py` and the tests follow the move.

**Work.**
1. Move the three classes without editing their bodies.
2. `PostgresStore` alone is 975 lines. Keep its file under the limit by putting shared row
   helpers in `store.py`, not by splitting the class.
3. Remove `pop_undelivered_event_for_supervisor`. It has one definition, on the interface
   (`service.py:370`), and both stores inherit it. Only tests call it: `_store_contract.py`,
   `_schema.py` and `_service.py`. Move them to the calls the daemon makes, `pending_wakes`
   and claiming an event, so the behaviour they check stays checked.
4. Give `schema._validate_identifier`, which the store uses (`service.py:1064`), a public
   name.

5. *One creation script.* Brian, 2026-12-23: "Do we need any historical data? If not, then we
   wipe as part of migration?" (`ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:9a3772c7-3307-4834-9ee4-063c1e1d0109`).
   Nothing needs it. A restart of the service already ends every link, and only finished
   worklogs cite old rows. So the release starts from an empty database:
   - One migration creates everything migrations 1 to 3 add up to, with its allowed values
     written in its own text. Any later change is a new migration.
   - Migrations 1 to 3 go, and so does what exists only to repair old rows: ending old
     presences, watching tmux while migrating, `PresenceEnd`, and their tests.
   - Number it 4. A database at 1 to 3 is then refused at start, as an unknown version is now,
     and the message names the rebuild steps in the README.
   - The README gives those steps, using PostgreSQL's own commands: stop the service, save the
     old database with `pg_dump`, drop it, create it again for the same owner, run
     `supervision-migrate`. The package gets no code that deletes data.

**Shows the database step works.**
- A database built by the new script has the same tables, columns, checks, keys, indexes and
  grants as one built by migrations 1 to 3. Compare the two in throwaway schemas before the old
  migrations are removed, and record the comparison in the worklog.
- A PostgreSQL test checks that a new database allows exactly the values in `schema.py`'s
  lists, so a new value without a migration fails.
- The README steps are rehearsed on a throwaway database, dump and restore included.

## Piece 3: event keys and wakes

**Cost it removes.** What an event means is worked out from the first few letters of its
key, in more than 20 places across `service.py`, `delivery.py` and one SQL statement.
Who receives a wake is written once in Python (`_wake_owner`, `service.py:226`) and again in
SQL (`_PENDING_WAKE_SQL`, `:1043`). A new kind of event, such as mail, must be added to all
of them, and a missed one loses a wake without an error.

**Files.** Create `event_keys.py` and `events.py`. Modify `service.py`, `delivery.py` and
both store modules.

**Work.**
1. First add tests that build one event of each kind and check, on both stores, who is woken
   and whether a retired link still delivers it.
2. `event_keys.py` builds every key and answers every question now asked with `startswith`.
   The Python rule and the SQL text for wake ownership sit together there and use the same
   list of key kinds. Key text does not change.
3. `events.py` holds recording an event, the condition variable and change counter, waiting
   for a change, and deciding whether a wake is still wanted (`service.py:2443-2623`,
   `:4021-4434`, `:4657-4770`).
4. `WakeDelivery` is given that object in place of the whole service, which removes the
   seven private reaches in `delivery.py` and the event ones in `daemon.py`.
5. Remove `_pop_pending_wake_pointer` (`:4363`). Only two test files call it. Point them at
   `WakeDelivery.collect`, which it wraps.

## Piece 4: sessions and binding

**Cost it removes.** Registering a session, checking it is alive, and linking a supervisor
to a worker are mixed with launching and reviewing, and share locks with them. Mail needs
"who is this session and is it reachable" without the rest.

**Files.** Create `sessions.py` (`service.py:2792-3051`, `:6475-6553`) and `binding.py`
(`:2720-2791`, `:3052-3216`, `:5036-5130`). Modify `service.py` and tests. Delete
`tmux.same_window_and_server` and `EphemeralSecretStore.clear_presence`, which production
never calls, with the test of the first.

**Work.**
1. Check branch coverage of these lines and add tests for uncovered branches first.
2. Move sessions, then binding. Each takes its own lock with it. The per-worker binding lock
   is also held while granting and answering, so binding offers it as a public method.

**Not here.** A session gets a new address when its session id changes, which is open
question P2 for mail. This piece keeps that behaviour.

## Piece 5: requests and caller identity

**Cost it removes.** One new request needs about ten edits: the handler table
(`service.py:6558`), three lists of names (`:93`, `:102`, `:117`), the MCP tool map, the MCP
wait list, the command-line wait list, and the tool and command definitions. Forgetting one
is how the MCP server came to give up on `compact` after 5 seconds. Working out who is calling
has six routes (`:3979`, `:4817`, `:4822`, `:7071`, `:7092`, `:7117`).

**Files.** Create `requests.py` and `callers.py`. Modify `service.py`, `mcp_server.py`,
`cli.py` and their tests.

**Work.**
1. Before moving anything, write a test that lists, for every request: how the caller is
   found, whether it only reads, which caller fields are passed on, and how long each client
   waits. It records today's answers. `review_pass` has a row for each mode, because its wait
   depends on whether the caller asks to wait for the result.
2. `requests.py` holds one row per request with those facts and its handler. The service,
   the MCP server and the command line read that table. The accepted design gives the
   request table one owner; this is that owner.
3. `callers.py` holds one function for finding the caller. The differences between the six
   routes, such as "never register a caller for this request", become named settings in the
   table. The recorded answers must not change.
4. *Behaviour change, in its own commit, failing test first.* Both clients wait the same
   time for the same request, using the longer of the two values where they differ today. No
   other row of the recorded list may change.

   | Request | Command line now | MCP now | Both, after |
   |---|---|---|---|
   | `tail_edge` | 25 s | 5 s | 25 s |
   | `inspect_edge`, `list_workers` | 5 s | 30 s | 30 s |
   | `record_approval` | 25 s | 30 s | 30 s |
   | `review_pass`, not waiting for the result | 60 s (`cli.py:471`) | 600 s (`mcp_server.py:488`) | 600 s |
   | `review_pass`, waiting for the result | Its timeout plus 60 s | The same | Unchanged |

**Shows it works.** Add a throwaway request in a test with one row and one function, and
call it through the service, MCP and the command line.

## Piece 5b: workers in other windows, when Brian asks

**What it adds.** A supervisor may bind a worker in another tmux window on the same server when
the request says so. Without that, binding is refused as now. This is the one new behaviour
Brian asked for in this outcome. It comes after piece 5 because it touches the store, binding
and requests, which are separate modules by then.

**Authority.** Brian, 2026-12-22, to an Antigravity session that had said supervision stops at
one window: "go amend it, I'm really tired and frustrated", then "this is a \"when I
really specifically ask for just this\" and then it's in the meta-supervisor mode I required
above."

```sh
sed -n '1p;44p;45p;85p' /home/brian/.gemini/antigravity-cli/brain/0054e428-dd7f-4cf8-bacb-fe3df774b728/.system_generated/logs/transcript.jsonl
```

On where the work belongs, 2026-12-23: "um, it should all be part of the same plan?"
(`ccchat:v1:claude:360d1dac-28fc-42b8-9d48-db649f5eaecf:uuid:98d05910-754a-40c1-8c88-411fc8901b59`).

**Starting point.** That session wrote the change, a decision record and tests, and never
committed them. They have had no independent review and no live test. The coordinating session
hands the implementer that draft as a guide; the change is written again on the new modules.

**Files.** The store, binding and request modules as pieces 2, 4 and 5 leave them,
`schema.py`, the worker listing in `service.py`, the MCP tool and command definitions,
`tests/fixtures/supervision_wire_contract.json`, the tests, the `supervising-codex` skill and
the README. New decision record `2026-12-22-bbs-explicit-cross-window-meta-supervisor.md`,
with a pointer to it in
[ADR 0014](../../architecture/decisions/0014-one-supervisor-many-supervisees-all-in-its-own-tmux-window.md)
and in clause 2 of
[ADR 0039](../../architecture/decisions/0039-supervision-is-per-instance-on-brians-command-over-named-panes-in-the-supervisors-window-and-nothing-re-arms.md).

**Work.** Each step is its own commit, and each change of behaviour starts with a failing test.
1. Bring over the decision record and the two pointers. Check every quotation and line number
   in it at its source.
2. *Database.* A link stores the worker's own window beside the supervisor's, and whether the
   exception was asked for. The database itself refuses a link across windows without it. This
   goes into piece 2's creation script, which has not been released yet.
3. *Binding.* `allow_cross_window`, off unless given, is accepted by `bind_edge`,
   `supervision_bind` and `supervision-ctl bind`. Another tmux server is always refused, and so
   is supervising yourself.
4. *Everything else that assumes one window.* Listing workers shows each worker's window, and
   finding panes that have lost their link looks in the worker's own window. Read every other
   use of `tmux_window` in the package and say in the worklog why it is right as it is.
   Launching a worker (`service.py:4943-4976`) and starting a reviewer (`:6087-6112`) stay in
   the supervisor's own window: the exception is for sessions that are already running.
5. The skill says when to use the exception: only when Brian specifically asks for it, for the
   windows Brian names, answering only what a supervisor may answer already.

**What must not change.** Every limit on answering permission requests: a different model
family ([ADR 0011](../../architecture/decisions/0011-same-family-sessions-use-native-infrastructure.md)), only what the task needs
([ADR 0013](../../architecture/decisions/0013-a-driving-supervisor-answers-only-what-its-task-narrowly-needs.md)), an expiry and a folder
([ADR 0022](../../architecture/decisions/0022-mandate-rails-are-expiry-and-directory-only-and-the-blind-approve-is-soft-retired.md)). A link still ends
with its supervisor or the daemon.

**Shows it works.**
- The PostgreSQL check runs before and after, and piece 2's rebuild steps are rehearsed again
  with and without the dedicated roles.
- The wire contract changes in the three places that name the new setting, and nowhere else.
- One live run: a Codex supervisor in one window binds a Claude worker in another, answers one
  harmless request, and is refused without the setting. The live tests start both sessions.

## Piece 6: the rest of the service, and construction

**Cost it removes.** What is left is about 3,100 lines in one class, so any change to
reviewing means reading past approvals and launching. The daemon also finishes building the
service after creating it, by setting its fields and calling its private methods.

**Files.** Create these, and leave `service.py` as the class that holds them together:

| Module | From `service.py` |
|---|---|
| `approvals.py`: finding, answering and recording permission requests, for supervisors and for people | 3217-3637, 4435-4595 |
| `permission_holds.py`: Claude's held requests and Antigravity's dialog polling | 5322-5780 |
| `dispatches.py`: work sent, returned and reviewed | 3638-3978 |
| `workers.py`: start, new session, steer, interrupt, compact, retire | 4771-5035, 5131-5321 |
| `review_runs.py`: running and finishing reviews | 5781-6474 |
| `listing.py`: list, inspect, tail and health checks | 2624-2719, 6630-7070 |
| `session_messages.py`: messages and replies used by the voice bridge | 4596-4656 |
| `build.py`: builds the event object, adapters, permission coordinator and service, in that order | `daemon.py:182-204`, `:230-244` |

**Work.**
1. Move one module at a time, adding tests first for any uncovered branch it contains.
2. *Construction, a deliberate change to how the daemon is built, as the design directs.*
   `daemon.main` builds through `build.py`. `SupervisionDaemon` still accepts the keywords
   it accepts now, but sets nothing on the service, and refuses a value that differs from
   the one the service already holds. permission-queue passes the same adapter to both, so
   its suite does not change.
   The process owner is set late today because it depends on the socket path, so `build.py`
   takes that path. permission-queue builds a service and a daemon itself, without
   `build.py`, and that must keep working.
3. Fourteen test files build a `SupervisionDaemon`. Those that rely on it completing a bare
   service use `build.py` instead.
4. The construction test from piece 1 now passes. Remove its expected failure in the same
   commit, because a strict one that passes fails the suite.

**Watch for.** `review_runs.py` and `test_closing_bound_reviewer_pane_stops_review_process_group`
(`tests/test_supervision_tmux.py:145`). That test fails now and then. Find the cause before
moving the code. Do not loosen the test.

## Piece 7: adapters, review file and grant rule

**Cost it removes.** The Codex adapter has 15 reaches into its own watcher's locks and
lists, so neither can change alone. The rule for whether a grant is valid is written five
times.

**Files.**

| Module | Takes |
|---|---|
| `adapters/codex_connection.py` | `CodexRpcWire`, `CodexRpcClient` and the errors (`codex.py:107-121`, `:330-606`) |
| `adapters/codex_watcher.py` | `CodexSocketWatcher` and what it knows about threads (`:1090-2010`) |
| `adapters/codex_approvals.py` | Folder and command rules, and the adapter's 14 approval methods, about 540 lines |
| `adapters/codex_launch.py` | Starting the app server and the worker, about 200 lines |
| `adapters/codex.py` | The adapter itself, about 930 lines; quota parsing stays (ticket L5d) |
| `adapters/agy_approvals.py` | The pending-approval records (`agy.py:66-340`); `adapters.agy` keeps importing them |
| `review_staging.py` | Copying the review tree (`review_pass.py:209-417`) |
| `grants.py` | The grant rule |

**Work.**
1. Give the watcher public methods for the questions the adapter asks of it, then split the
   file. Then replace the other private reaches with public names on their owners.
2. Delete three functions that only tests call. Their tests change in the same commit:

   | Function | Test | What the test checks instead |
   |---|---|---|
   | `should_halt_at_stop` | `tests/test_supervision_review_gate.py:20`, `:78`, `:139` | The two assertions become checks that the link holds the mandate it was bound with. The rest of each test already checks what matters: under `execute` a second dispatch is accepted; under the other three the return is marked `halted` and there is only one dispatch |
   | `build_roles_ddl`, with its template | `tests/test_supervision_schema.py:131-134` | Nothing more. Lines 106 and 107 check the app and reader roles in the grants, which production uses. `test_migration_command_uses_record_owner` checks the owner role |
   | `stage_review_tree` | `tests/test_supervision_review_pass.py` | The same results from `stage_review_tree_with_map`, which it wraps |

3. *One grant rule.* `grants.py` answers "is this grant valid, and does it cover this path?"
   for `_inactive_reason`, `_mandate_covers_path`, `_validate_approval_mandate_fields`
   (`service.py:2127`, `:2252`, `:2301`), and the checks in `adapters/claude.py:120-170` and
   `adapters/codex.py:609`. Each caller keeps its own wording and refusal code.

**The grant rule, case by case.** `tests/test_supervision_mandate_characterisation.py` records
what each place does now. **Approving this plan approves the last column.** Bold marks what
changes.

| Case | Approving a path (`_mandate_covers_path`) | Creating a grant (`_validate_…_fields`) | Recording an approval (`_inactive_reason`) | Claude and Antigravity | Codex | The one rule |
|---|---|---|---|---|---|---|
| Valid, expiry as text | Yes | Yes | Yes | Yes | Yes | Yes |
| Valid, expiry as a `datetime` | Yes | Yes | Yes | Yes | **No** | Yes |
| Expired | No | No | No | No | No | No |
| No expiry | No | No | No, as `invalid_request` | No | No | No |
| No task statement | No | No | **Yes** | No | No | No |
| No folder | No | No | **Yes** | **Yes**, if no path is given | No | No |
| Same model family | No | No | **Yes** | No | No | No |
| Revoked | No | Not asked: a new grant is never revoked | No | No | No | No |
| Path outside the folder and temporary directories | No | Not asked | Not asked | No | Checked separately | No, wherever a path is given |

- **What "no" looks like stays as it is in each place.** Approving a path sends the request to
  Brian. Creating a grant, recording an approval and the adapters answer `mandate_violation`,
  except that recording an approval with no expiry answers `invalid_request`. The three cases
  that recording will newly refuse answer `mandate_violation`.
- **Listings use the rule too.** `_grant_status` calls `_inactive_reason` for the grant state it
  shows. It keeps its four words: none, live, expired and revoked.
- **What the records settle.** They settle which grants are refused:

| Case | Decision record |
|---|---|
| Supervisor and worker from the same model family | [ADR 0011](../../architecture/decisions/0011-same-family-sessions-use-native-infrastructure.md) |
| No task statement | [ADR 0013](../../architecture/decisions/0013-a-driving-supervisor-answers-only-what-its-task-narrowly-needs.md): "A mandate without a task statement grants nothing." |
| No expiry, expired, or no folder | [ADR 0022](../../architecture/decisions/0022-mandate-rails-are-expiry-and-directory-only-and-the-blind-approve-is-soft-retired.md) |
| A file change outside the folder and the temporary directories | [ADR 0022](../../architecture/decisions/0022-mandate-rails-are-expiry-and-directory-only-and-the-blind-approve-is-soft-retired.md), [temporary files](../../architecture/decisions/2026-12-17-bbs-temporary-files-are-inside-every-grant.md) |

- **What no record settles.** Whether an expiry may be a `datetime` as well as text, and which
  code a refusal carries. This plan proposes both forms, and each place's present code. The
  plan once stopped here for a ruling; the index records why that stop was lifted, under
  "Conditional stops".

A Codex *command* that mentions an outside path still goes to the supervisor's judgement
([decision](../../architecture/decisions/2026-12-17-bbs-supervisors-judge-commands-that-mention-outside-paths.md)).

No real grant changes. Creating a grant already refuses the bad cases, the database refuses
to store them, and expiry always leaves the store as text. The disagreements appear only
when a test puts a bad grant straight into the in-memory store. The bold cells are the failing
tests for this commit.

## Piece 8: one client for the hooks

**Cost it removes.** Finding the socket, sending a line and reading the reply is written five
times: `client.py`, `hooks/supervision-claude.py`, `hooks/supervision-codex.py`,
`scripts/agy_hook.py` and `scripts/agy_approver_intake.py`. A protocol change must be made in
all of them.
[ADR 0040](../../architecture/decisions/0040-the-shared-supervision-library-is-an-installable-package-in-this-plugin-and-the-daemon-lives-in-the-private-repository.md)
item 5 says to write it once, in the package. Three of the four copies already load the
package from the plugin's own source folder, so ADR 0046's rule about Git-pinned libraries
does not apply.

**Files.** The four hook files named above, and `client.py`. New tests go in
`tests/test_supervision_hook_client.py`. No existing test file changes, because pieces 3, 5 and
6 may edit those at the same time.

**Work.**
1. Tests first, for each of the four: daemon absent, daemon silent, malformed reply. Each
   hook exits 0 and prints what it prints now.
2. Each calls `client.call_fail_open` with its own present waits. The constants
   `_IO_TIMEOUT` (both hooks) and `IO_TIMEOUT` (`agy_hook.py`) keep their names and values,
   because `tests/test_supervision_stop_budget.py` reads them and checks them against
   `STOP_HOOK_TIMEOUTS`.
3. `agy_approver_intake.py` does not load the package today. If the package cannot be
   loaded, it must still pass the approver's answer through unchanged. Test that first.

## Finishing

- The size and private-reach lists from piece 1 are empty, the lint-rule list holds only the
  entries piece 1 says will stay, and the suppression at
  `daemon.py:169` is gone. `rg -n 'type: ignore|noqa|ty: ignore'` over the package prints
  nothing; on `main` it prints that line.
- Outcome 2's live matrix runs once, with the harness versions recorded.
- Refactor pass over the whole diff under `denubis-plan-and-execute:exec-refactoring-rubric`,
  then the checker.

**What a person needs to judge:** nothing. Automated evidence settles it.

## Left out on purpose

- The two Codex approval routes stay two; they share their checks, and the second is the
  fallback when nothing is watching.
- `inspection.py` stays as it is.
- Review-pass routes are outcome 5's work.
- `adapters/claude.py:416` falls back to an address from the daemon's own environment. No
  wrong delivery has been seen. Mail should settle it before using that path.
- `agy_approver_intake.py:31` has a personal path as its default. Changing it changes how
  the hook is installed, so it is not a refactor.
