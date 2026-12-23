# Outcome 2: launched processes, tmux identities and presences are correct

Part of [the plan](index.md). Release 1.

Worktrees: the plugins worktree on `supervision-lifecycle-repair`, and the
permission-queue worktree on its own `supervision-lifecycle-repair` branch.

**Goal:** On the existing module structure, these hold:
- every long-lived child the package starts is a process-group leader with an owner
  record, and stops as a group;
- every presence row's identity is observed from tmux, or the row is not written;
- presences end when their pane, server or session is gone;
- migration 2 enforces one active row per pane and is run by an operator command.

**Depends on:** outcome 1, checked.

**Owns:** AC-01 to AC-07. AC-07's evidence run happens at this outcome's exit, because
the ranking and scoping cases land here (the index explains the difference from the
design's phasing).

## Files and consumers

**Process ownership** (design section 2):
- Create `plugins/denubis-external-agents/src/denubis_supervision/process_owner.py`. It
  starts a child as the leader of its own group (`start_new_session=True`) and writes an
  owner record. The record holds:
  - the group id, which is the leader's pid;
  - the leader's start time, from field 22 of `/proc/<pid>/stat` where `/proc` exists.
    The standard library gives no start time on macOS, which ADR 0040 requires the
    plugin to support, so there the record holds none;
  - the socket paths;
  - the owning presence id;
  - the kind of child.

  It exports a public shutdown budget constant, which outcome 3's unit test reads.
- **The rule for signalling a recorded group** rests on POSIX process lifetimes. A pid
  is not reused while a process, or a process group, still has it as its id, and an
  unreaped leader keeps its pid.
  - **The starter** holds the child it started and has not reaped it, so the group id
    cannot have been reused. It stops the group without a start-time check: it signals
    the group, waits and escalates. An exited leader it has not reaped still counts as a
    member of its group, so the starter confirms in two steps. While it still holds the
    exited leader unreaped, it lists the group's members and confirms that none but the
    leader is left; it sends no signal to the group after reaping. It then reaps the
    leader and confirms that the group is gone (`os.killpg(pgid, 0)` raises
    `ProcessLookupError`). Members are listed from `/proc` where it exists and from `ps`
    elsewhere.
  - **A reader** is any other process that acts on a record: the daemon's start-up
    sweep, and outcome 3's `doctor --repair`. It decides from the record and live state:
    - leader alive with the recorded start time: it signals the group as the starter
      does;
    - leader alive with a different start time: the pid has been reused, so it refuses;
    - leader gone and the group empty: nothing is left to stop, so it removes the record
      and the sockets;
    - leader gone and the group not empty: it refuses, and reports a cleanup error
      naming the members. The group may be the recorded one, whose leader has exited,
      or a later group that reused the id after the recorded group emptied and whose own
      leader has exited. The two cannot be told apart. `doctor` lists it, and Brian
      resolves it by hand;
    - no start time recorded (macOS, or a legacy record below): it removes the record
      only when the leader and the group are both gone. Otherwise it refuses and reports.
  - A stop it cannot confirm is a cleanup error, and the record and sockets stay.
- **Legacy owner records.** Today's Codex adapter writes `<socket>.owner.json` holding
  only `pid` and `socket_path` (`adapters/codex.py:1420-1431`). It starts the app-server
  with `start_new_session=True` (`adapters/codex.py:169-185`), so that pid is also the
  group id. At the first daemon start after upgrade, the sweep reads such a file as a
  record with no start time and applies the rule above.
  - At release 1's deployment the unit is stopped first, and its control-group kill ends
    the old daemon's app-servers, so the sweep is expected to find the leaders and groups
    gone and remove the files.
  - A surviving one is reported rather than signalled, and `doctor` lists it.
- Its consumers are:
  - `adapters/codex.py`: `_default_launch_app_server` `:169`, owner sidecar `:1420`/`:1424`,
    `_terminate_pid_gracefully` `:1455`, `_terminate_owned_proc` `:2544`,
    `_cleanup_endpoint_runtime` `:2574` and `retire` `:2596`;
  - `codexw.py`: server `Popen` `:184`, which today has no group of its own, and
    `_terminate_server` `:161`;
  - `review_pass.py`: `_default_execute_review` `:573`, whose `subprocess.run(timeout=)`
    kills only the direct child, and the bound reviewer pane `spawn_bound_reviewer` `:686`;
  - `daemon.py`: `serve_forever` `:267-296`, which today stops no adapter at shutdown.

**Observed identity** (section 3):
- Modify `plugins/denubis-external-agents/src/denubis_supervision/tmux.py`. It gains one
  public function that returns a `PaneMembership` (`:34`) or a typed failure.
  - It queries `display-message -p -t <pane> '#{pid}\t#{session_id}\t#{window_id}\t#{pane_id}\t#{pane_pid}'`
    through the injected runner, the format `TmuxController.query_pane` uses today
    (`:139-151`).
  - `TmuxController.query_pane` delegates to it.
  - The module stays standard-library-only.
- Remove the nine substitution sites:
  - `hooks/supervision-claude.py:117-148` and `:161`;
  - `hooks/supervision-codex.py:106-130` and `:147`;
  - `scripts/agy_hook.py:103-134` and `:161`;
  - `codexw.py:65-88`;
  - `cli.py:190-213`;
  - `service.py`: `_fill_missing_tmux_identity` `:1778`, `_ensure_supervisor_presence`
    `:2730` (which substitutes server 0, the requested window and the daemon's own pid,
    `:2744-2756`), `_register_spawned_worker` `:2778` and `_resolve_caller_tmux` `:4259`.
- **How the hooks get the function.** The three hooks import the function by inserting
  `<plugin root>/src` into `sys.path`, as `scripts/supervision_ctl.py` already does. This
  is the simplest way to give the identity query one owner. The evidence:
  - The hook launcher contract in `docs/architecture/constraints.md` permits a hook to
    import plugin packages.
  - ADR 0040 item 5 says anything needed twice "is written once, in the package".
  - `denubis_supervision/__init__.py` imports only `protocol`.
  - The installed Claude, Codex and Antigravity copies all contain `src/denubis_supervision`.
  - `scripts/project_antigravity_plugin.py` copies `src/`.
  - The PEP 723 `dependencies = []` blocks and the `uv run --script --no-project`
    launchers stay as they are.
- Remove the environment overrides `DENUBIS_SUPERVISION_TMUX_SERVER_PID` and
  `DENUBIS_SUPERVISION_TMUX_WINDOW` from the Claude hook and the `agy` hook. Only tests set
  them. Rewrite `tests/test_supervision_claude_adapter.py:471-472` and
  `tests/test_supervision_agy_adapter.py:439-440`.

**Presence lifecycle** (section 4):
- Modify `service.py`. The changes:
  - `find_active_presence`, in both stores, resolves by presence id, then exact vendor
    session, then pane scoped to the caller's tmux server (`:306`, `:798`).
  - `end_review_presence` behaves the same in both stores (`:609`, `:1246`). The in-memory
    store adopts PostgreSQL's no-op, because PostgreSQL is the store the daemon runs.
  - Registering a vendor session in a pane ends that pane's previous active row.
  - Retiring with the pane closed ends the worker's presence.
  - `start_daemon_epoch` (`:1757`) compares every active row with live tmux.
  - Any operation that resolves a presence checks its identity first. On a mismatch it
    ends the row, retires the row's edges as `pane_gone` and emits the `crash` event that
    `reconcile_live_panes` already produces (`:4061-4093`). The event reaches the
    supervisor through the existing push wake (`_push_wake_for_event`, `:1689-1715`).
  - Callers that act on a row from `get_presence` require it to be active.
  - Binding checks both panes' live identity.
- **Refusal when tmux is unreachable.**
  - Registering RPCs refuse with `ErrorCode.SERVICE_UNAVAILABLE`, naming tmux.
  - Read-only RPCs skip the caller upsert in `_auto_upsert_caller_presence` (`:4279`).
  - The recorded `pid` is the observed `pane_pid`.

**Migration 2:**
- Modify `plugins/denubis-external-agents/src/denubis_supervision/schema.py`.
  - `Migration` (`:61-62`) carries its own apply step.
  - `MIGRATIONS` (`:354`) gains version 2.
  - `apply_migrations` (`:359`) applies each pending version in order, replacing the
    hard-coded `if migration.version == 1` at `:401`.
  - Migration 2 takes the tmux observer. In one transaction it:
    1. ends active `participant_presence` rows whose server, window, pane and pid tmux
       does not confirm;
    2. ends all but the newest active row for each `(tmux_server_pid, tmux_pane)`;
    3. creates the partial unique index `idx_participant_presence_active_pane` on
       `(tmux_server_pid, tmux_pane) WHERE ended_at IS NULL`.
- Create `plugins/denubis-external-agents/src/denubis_supervision/migrate.py`, with console
  script `supervision-migrate` in `plugins/denubis-external-agents/pyproject.toml`.
  - It takes `--dsn` and `--schema`, and connects with
    `options='-c role=agent_record_owner'`.
  - It refuses to run outside tmux, or with tmux unreachable.
  - It prints the rows it ended, with their reasons.
- **Which existing rows the migration ends.** The pid a row carries today depends on its
  writer:
  - rows written by the three hooks carry the pid of the process that ran the hook
    (`hooks/supervision-claude.py:161`, `hooks/supervision-codex.py:147`,
    `scripts/agy_hook.py:161`), not the pane's, so the migration ends them. Their
    sessions register again on their next hook;
  - rows written by `codexw` and by the bound reviewer carry the observed `pane_pid`
    (`codexw.py:109`, `service.py:3734-3742`). Where their pane is still live with the
    same identity, they survive.

  The daemon is stopped while the migration runs, and every edge is retired at daemon
  start anyway.
- Modify `plugins/denubis-external-agents/README.md`. A new section, "Supervision
  daemon: migrating the record", says that the migration runs with the daemon stopped,
  from inside tmux, as `agent_record_owner`, gives the command, and says what its output
  lists. Outcome 3 adds `doctor` and the cleanup-error recovery to the same section.

**Tests:**
- Create `tests/test_supervision_process_owner.py`.
- Create `tests/supervision_fake_tmux.py`, a shared fake tmux observer that reports the
  identities a test registers.
- Modify every existing test file that registers presences or binds edges, so each
  injects the shared fake observer. On `main`,
  `rg -c 'register_presence|bind_edge|"register"|"bind"' tests/ -g 'test_supervision_*.py'`
  finds matching lines in twelve files:
  - `tests/test_supervision_daemon.py` (26 lines);
  - `tests/test_supervision_step25_27.py` (21);
  - `tests/test_supervision_step23_24.py` (13);
  - `tests/test_supervision_service.py` (11), including `_setup_pair` (`:17-45`);
  - `tests/test_supervision_mcp.py` (4);
  - `tests/test_supervision_review_gate.py` (3);
  - `tests/test_supervision_schema.py` (3);
  - `tests/test_supervision_claude_adapter.py` (3);
  - `tests/test_supervision_review_pass.py` (3);
  - `tests/test_supervision_agy_adapter.py` (2);
  - `tests/test_supervision_codex_adapter.py` (1);
  - `tests/test_supervision_live_matrix.py` (4), which keeps observing its own real tmux
    server.

  Tests that reach registration another way, such as through a hook program or a fixture
  in another file, fail once observation is required and get the fake observer too.
- Modify `tests/test_supervision_store_contract.py`: the ranking and scoping cases, and
  the `xfail` cases flipped.
- Modify `tests/test_supervision_operations.py` and `tests/test_supervision_tmux.py`,
  `tests/test_supervision_codex_adapter.py` for the process-group stop, and
  `tests/test_supervision_schema.py`, where `[1]` becomes `[1, 2]`.
- Modify `tests/test_supervision_live_matrix.py`:
  - its `close_owned_codex_servers` sweep (`:201-218`, registered near `:509`) becomes an
    assertion that no app-server group remains;
  - `apply_migrations(...) == [1]` becomes `[1, 2]`;
  - it gains these live cases:
    - retiring a daemon-spawned Codex worker (AC-01);
    - a failed spawn, forced by an app-server start timeout shorter than the real start
      (AC-02);
    - a review subprocess timeout (AC-02);
    - exiting `codexw` run in a matrix pane (AC-02);
    - `SIGTERM` to the daemon (AC-02);
    - `SIGKILL` to the daemon, then a fresh start (AC-02);
    - killing a worker pane, then operating on its edge (AC-05).

**permission-queue:**
- Modify `/home/brian/people/Brian/permission-queue/tests/test_supervision_daemon_wrapper.py`
  (`:62-175`). It injects a fake tmux observer that reports the identities the test
  registers (server 100, `@1`, `%1`/`%88`, pid 200/201). Outcome 1 added the seam; this
  outcome makes it necessary.

**First real consumers:**
- the daemon run by the unit;
- the three hooks in live harness sessions;
- `codexw`;
- the live matrix;
- outcome 3's `doctor`;
- the operator, through the README section.

## Work

Each step follows the same order: the failing test first, recorded in the worklog, then
the smallest change, with its consumer and its failure path.

1. **Process ownership.**
   - Tests:
     - a group survives the stop of its leader alone;
     - the starter stops a group and reaps the leader only after the group is empty;
     - a reader refuses a record whose start time differs from the live leader's
       (AC-02's failure check), using a test-started `sleep` and a falsified start time;
     - a reader refuses a record whose leader is gone while its group still has a
       member, and reports the member;
     - a reader removes a record whose leader and group are gone, including a legacy
       `{"pid", "socket_path"}` file;
     - a group that will not die yields a cleanup error and leaves the socket (AC-01's
       failure check), using a test double that disables group termination.
   - Then convert the four consumers.
   - Daemon shutdown stops every owned group. Daemon start sweeps the surviving records
     by the reader rule.
2. **Identity.**
   - Tests with a fake `tmux` program placed first on `PATH`, plus one with no `tmux` at
     all, so the default suite stays host-independent.
   - The service, given an unreachable observer, refuses a registering RPC and writes no
     row, while `status` and `review_result` succeed.
   - Each hook, run as a subprocess, exits 0 and sends no registration call. It prints its
     harness's required output; for the `agy` hook that is valid no-op JSON.
   - A hook run with the old environment overrides set registers nothing built from them.
   - `spawn_worker`, when observation of the new pane fails, registers no row built from
     the caller's stored window or server. This covers `_register_spawned_worker`'s
     fallback at `:2778-2820`.
   - A request that creates the supervisor's presence through
     `_ensure_supervisor_presence`, when observation of the caller's pane fails, registers
     no row built from the requested window or the daemon's pid.
   - A registered row's `pid` equals the observed `pane_pid`.
   - Then remove the nine sites, and add the shared fake observer to the existing test
     files listed above.
3. **Lifecycle.**
   - Contract cases on both stores:
     - a vendor-session match outranks a pane match;
     - a pane id present on two servers resolves only to the caller's;
     - a new session in a pane ends the old row;
     - an ended row is refused by every operation that acts on a presence;
     - the remaining divergence cases are flipped.
   - Operation cases:
     - retire with the pane closed;
     - an operation on an edge whose worker pane is gone gives a `pane_gone` retire and
       one `crash` event, and an injected fake supervisor adapter's `wake` receives that
       event's pointer;
     - daemon start with rows on a dead server ends them all;
     - binding two panes whose stored windows are equal but whose live windows differ is
       refused, and binding two panes in one live window succeeds.
4. **Migration 2.**
   - Tests:
     - the per-version runner applies only pending versions;
     - migration 2 ends unconfirmed and duplicate active rows, and keeps a row whose
       identity the observer confirms;
     - a second active row for one `(tmux_server_pid, tmux_pane)` is then refused with a
       unique violation naming `idx_participant_presence_active_pane`;
     - `supervision-migrate` refuses outside tmux.
   - PostgreSQL cases are gated, as the schema test is.
   - Write the README section. Run its command as written in step 6.
5. **permission-queue.**
   - In its worktree, update the wrapper test to inject the fake observer.
   - Run that repository's suite by the mechanism in the index.
   - Commit there on `supervision-lifecycle-repair`.
6. **Rehearsal on a throwaway schema.** It is never run on the live schema in this outcome.
   1. As `agent_record_owner`, create a schema whose name starts with
      `supervision_rehearsal_` and apply migration 1.
   2. Copy the live rows that migration 2 reads into it, reading them as
      `agent_record_reader`.
   3. Insert one active row carrying the observed identity of a live pane on the current
      tmux server, read with the format above, as a row `codexw` writes today would. Name
      it in the worklog.
   4. Record per-state row counts.
   5. Run, inside tmux, the command the README section gives:
      `uv run --frozen --all-packages --all-extras supervision-migrate --dsn "dbname=agent_record" --schema <rehearsal schema>`.
   6. Keep the schema for release 1's `doctor` judgment. Drop it after that judgment, and
      record the drop.
7. **Live run on Brian's go-ahead, at release 1's deployment.** It uses the same command
   with the live schema, from the plugins main checkout inside tmux, after the merge and
   before the unit starts, in the order the index gives.

## Verification

- **Offline suites.**
  - Run: `uv run --frozen --all-packages pytest -rxs -q tests/test_supervision_*.py tests/test_hook_uv_script_contract.py tests/test_hook_launcher_cwd_independence.py tests/test_antigravity_projection.py`.
  - Positive signal: exit 0; the `xfail(strict=True)` divergence cases from outcome 1 now
    pass; the only skips are the `live`-marked and PostgreSQL-gated tests.
  - Failure signal: any failure, or any remaining `xfail` naming outcome 2.
- **AC-07 evidence run.** This is the criterion's one evidence run. Its parts:
  - the offline run above, which includes the operation tests;
  - `DENUBIS_LIVE_TESTS=1 uv run --frozen --all-packages --all-extras pytest -rxs tests/test_supervision_store_contract.py tests/test_supervision_schema.py`;
  - outcome 1's two no-patching searches, run on the branch;
  - the red-first records of outcomes 1 and 2, in
    `8c34a501:docs/implementation-plans/2026-12-11-supervision-lifecycle-restructure-and-peer-review/worklog.md`.

  Positive signal:
  - both store parameters pass every contract case, including the ranking and scoping
    cases, with no `xfail` and no skip line;
  - the first no-patching search prints nothing, and every module name the second shows
    is covered, against the positive control outcome 1 recorded on `main`;
  - every new or rewritten test from both outcomes has a red output recorded.

  Failure signal: a skip line, an `xfail`, a failure, a patching site, or a test with no
  red record.
- **AC-03 placeholder search.**
  - Run: `rg -n 'getppid|"@0"|"%0"|DENUBIS_SUPERVISION_TMUX_(SERVER_PID|WINDOW)' plugins/denubis-external-agents/src plugins/denubis-external-agents/hooks plugins/denubis-external-agents/scripts/agy_hook.py`.
  - Positive control: on `main` it lists 17 lines:
    - `scripts/agy_hook.py:105`, `:106`, `:134` and `:161`;
    - `hooks/supervision-claude.py:119`, `:120`, `:148` and `:161`;
    - `hooks/supervision-codex.py:130` and `:147`;
    - `codexw.py:88`;
    - `cli.py:213`;
    - `service.py:1784`, `:1790`, `:4265`, `:4274` and `:4275`.
  - Positive signal: no lines on the branch.
  - Failure signal: any line.
  - What it cannot see: substitutions that use no placeholder literal, such as
    `_ensure_supervisor_presence`'s use of the daemon's own pid and the requested window
    (`service.py:2744-2756`) and `_register_spawned_worker`'s use of the caller's stored
    values (`:2778-2820`). The behavioural tests in step 2 own those.
- **Where the live matrix's hooks come from.** The matrix writes the worktree's
  `hooks/claude-hooks.json` into its Claude sessions' scratch settings
  (`tests/test_supervision_live_matrix.py:140-149`), so its Claude sessions run the
  worktree's hook programs. Its `agy` sessions register through a bootstrap prompt that
  runs the worktree's `scripts/supervision_ctl.py` (`adapters/agy.py:267-291`). Its Codex
  sessions run with a scratch `CODEX_HOME` whose `config.toml` holds only trust settings,
  so no Codex hook runs (`:161-171`). Whether `agy` also loads the installed plugin's hook
  is not established by reading. Step 2's subprocess tests therefore remain the evidence
  for the Codex and `agy` hook programs; the matrix evidences the Claude hook and the
  daemon side.
- **Live checks** (AC-01, AC-02, AC-05).
  - Run:
    `PATH=/home/brian/people/Brian/permission-queue/.venv/bin:$PATH DENUBIS_LIVE_TESTS=1 uv run --frozen --all-packages --all-extras pytest -rs -m live tests/test_supervision_live_matrix.py`.
  - Record `codex --version`, `claude --version`, `agy --version` and `tmux -V` with the
    output.
  - Positive signal: every case passes and no skip line appears, including:
    - after each case, no process in the recorded group (`os.killpg(pgid, 0)` raises
      `ProcessLookupError`), and no socket or owner record left;
    - a daemon stopped with `SIGTERM` exits within the package's shutdown budget. The
      matrix starts it with `start_new_session=True` outside systemd, so systemd's
      control-group kill does not mask the result;
    - a daemon killed with `SIGKILL` leaves a group that the next daemon start stops.
  - Failure signal: any surviving group member, leftover socket or owner record, or skip
    line.
- **AC-04 rehearsal.**
  - Run, after step 6:
    - as `agent_record_reader`, list the active rows in the rehearsal schema with their
      server, window, pane and pid;
    - check each against
      `tmux display-message -p -t <pane> '#{pid}\t#{session_id}\t#{window_id}\t#{pane_id}\t#{pane_pid}'`
      on the live server;
    - as `agent_record_owner`, attempt an `INSERT` of a second active row with the
      `(tmux_server_pid, tmux_pane)` of the row inserted in step 6.3.
  - Positive signal: the row from step 6.3 is still active; every active row matches
    tmux on server, window, pane and pid; and the insert fails with SQLSTATE `23505`,
    whose constraint name is `idx_participant_presence_active_pane`.
  - Failure signal: the step 6.3 row ended, an unconfirmed active row, a successful
    insert, or a violation naming any other constraint.
- **README section.**
  - Run: the checker reads the section against `migrate.py`'s arguments and refusals.
    Step 6 ran its command as written.
  - Positive signal: every option, refusal and output the section names exists in the
    implementation, and the command ran.
  - Failure signal: any mismatch.
- **permission-queue suite in its worktree.**
  - Run: `uv run --frozen pytest -q`, after the index's control for the linked path.
  - Positive signal: all pass.
  - Failure signal: any failure.
- **Lint.**
  - Run: `scripts/lint.sh <every touched file in the plugins repository>`, plus
    permission-queue's tools on its touched file.
  - Positive and failure signals: as under "Join order and combined checks" in the index,
    and for permission-queue's tools, no finding.

## Finished-work implication

None for this outcome alone. Release 1's `doctor` judgment (in the index) runs against
this outcome's rehearsal schema. The live migration, the unit stop and start, the
permission-queue sync and `uv tool install --force` are Brian's go-ahead steps in the
index's deployment order.

**Known gaps, recorded once:**
- A session that exits while its pane survives keeps its row, as the design states.
- Rows on a second tmux server cannot be confirmed by a daemon that reaches one server.
  One tmux server per login is the design's universe.
- An explicit presence id, or a vendor session id, naming an active row on another tmux
  server resolves to that row. Only the pane step is scoped by server (index, "How goal
  G3's ... is read"). No such row is live with one tmux server per login.
- Between a reader's start-time check and its signal, the leader could exit and its pid be
  reused. The window is one system call wide.
- Where no start time is recorded (macOS, and legacy records), a surviving group is
  reported for Brian to resolve, never signalled by the sweep.
- Daemon start and `restart_daemon` retire edges with different reason strings
  (`daemon_restart` at `service.py:1757`, `daemon_restarted` at `:1765`); this outcome
  leaves them unchanged.
- `cli.py:276` and `service.py:2743` default a missing harness to `"agy"`; this outcome
  leaves them unchanged.
