# Outcome 3: one command reports supervision health, and one unit is installed by command

Part of [the plan](index.md). Release 1. It uses the same two worktrees as outcome 2.

**Goal:** `supervision-ctl doctor` and the MCP tool `supervision_doctor` report the
daemon, its environment, its records and its launched processes, and exit non-zero on any
failure. `--repair` performs the daemon-start sweep. The daemon logs each failure of its
environment check once at start, and still starts. In permission-queue, one template
renders the one installed unit, and an install command installs it or checks it for drift.

**Depends on:** outcome 2, checked: it supplies the liveness checks, owner records and
shutdown budget that `doctor` reports and repairs.

**Owns:** AC-10.

## Files and consumers

**`doctor` itself:**
- Modify `plugins/denubis-external-agents/src/denubis_supervision/service.py`:
  - RPC verb `doctor` with a boolean `repair` parameter;
  - the environment check;
  - the active presences grouped by tmux server, each classified as live, dead-server,
    dead-pane or identity-mismatch; a row whose tmux observation failed without
    establishing identity or absence (a timeout, for example) carries none of the four
    labels: it is reported as not observed with the observation error, the report
    fails, and `repair` leaves the row, as the daemon-start sweep does;
  - the listing of owned process groups with no active presence, and of leftover sockets
    and owner records, including the records outcome 2's sweep refuses to act on;
  - `repair`, which calls the same sweep as `start_daemon_epoch`.
- **What it reports:**
  - the daemon epoch;
  - the version from the running daemon's distribution metadata, plus the path the
    package was loaded from, so a stale editable install is visible;
  - `sys.executable`;
  - `PATH`;
  - the DSN's effective role (`SELECT current_user`);
  - whether that `PATH` starts the login shell (`$SHELL -l -c true`) with exit 0 and empty
    standard error;
  - whether `tmux`, `codex`, `claude`, `agy` and `uv` resolve on it;
  - the presences, groups and records above.

**Its surfaces:**
- Modify `cli.py`: verb `doctor [--repair]`, exiting with the report's status. With the
  daemon not answering, it names the socket and exits non-zero. Outcome 6's skill relies
  on that.
- Modify `mcp_server.py`: tool `supervision_doctor`, mapped to `doctor`.
- Modify `daemon.py`: `main` runs the environment check before serving and logs one line
  per failure to standard error, which the unit's journal records.
- Modify `plugins/denubis-external-agents/README.md`, in the section outcome 2 created.
  It gives `supervision-ctl doctor` and `doctor --repair`, says what each reports and
  changes, and gives the recovery for a group that will not die and for a record the
  sweep refuses to act on: `doctor --repair`, or a daemon restart, and otherwise stopping
  the listed processes by hand.
- Modify `plugins/denubis-external-agents/skills/supervising-codex/SKILL.md`, in its
  control-surface section (`:47`). It names `doctor` as the health check a session runs
  when asked about supervision health.

**Tests:**
- Create `tests/test_supervision_doctor.py`.
- Modify `tests/test_supervision_mcp.py`. `ALL_14_TOOLS` (`:22-39`) gains the new tool;
  it already holds 16 names, and its name is left as is.
- Modify `tests/fixtures/supervision_wire_contract.json`, regenerated deliberately for
  the one new verb, CLI verb and MCP tool.
- Modify `tests/test_supervision_live_matrix.py`. It gains a `doctor` case: on the
  matrix's healthy daemon, `supervision-ctl --socket <matrix socket> doctor` and the MCP
  tool both report success. The case then starts a second tmux server on its own socket,
  registers a pane on it, and stops that server; the CLI then exits non-zero naming
  dead-server.

**The unit: decisions taken in planning, each on its merits.** Today the installed unit
and the template differ in name, start command, working directory and database DSN, and
are kept in step by hand. Two of the rows below, enabling at login and the retired-name
refusal, are additions to design section 6, listed as such in the index.

| Field | Decision | Reason |
|---|---|---|
| Source | One template in permission-queue, rendered and installed by the install command. A check flag reports drift between the installed file and the rendering. | Two hand-maintained copies have already drifted. One source, with a check, makes drift visible. |
| Database role | `AGENT_RECORD_DSN=dbname=agent_record options='-c role=agent_record_app'` | ADR 0026 (`:22-24`) gives the owner role to migrations and the app role to the processes that act on the record ("agents, hooks, and the actuator"); the daemon is such a process. The current template's `dbname=agent_record` names no role, so under peer authentication it connects as the login `brian`, a superuser. |
| Start command | The repository environment's console script, `<repository root>/.venv/bin/permission-queue-supervision-daemon`, run directly with `WorkingDirectory=<repository root>` | A service start should neither resolve nor sync an environment. `uv run --project`, which the template uses now, can do both at login. The install command's check verifies the binary exists. |
| Name | `permission-queue-supervision-daemon.service` | It matches the console script and the repository that owns deployment (ADR 0040 item 2). The other name, `denubis-supervision.service`, exists only as the template's filename. |
| Retired name | The install command refuses to proceed while `~/.config/systemd/user/denubis-supervision.service` exists, and says so. The recovery is in the index's conditional stops. | Two units for one daemon would fight over its socket lock. |
| Enabling | The install command enables the unit at login. | ADR 0040's "opt-in" is satisfied by Brian choosing to run the install command; nothing installs the unit automatically. |
| Output | The unit sets neither `StandardOutput` nor `StandardError`, so both go to the journal by systemd's default. | The start-up self-check's lines reach the journal only through standard error. |
| Stop timeout | `TimeoutStopSec` exceeds outcome 2's public shutdown budget constant, and a test asserts it. | The design sizes the timeout for the process-group shutdown in section 2. |

**permission-queue files:**
- Rename `systemd/denubis-supervision.service` to
  `systemd/permission-queue-supervision-daemon.service`, with placeholders for the
  repository root. Rewrite its header comment: no "Never auto-enabled on boot", no manual
  copy steps.
- Create `src/permission_queue/install_unit.py`, with console script
  `permission-queue-install-unit` in that repository's `pyproject.toml`.
  - It renders the template, filling the repository root from its own checkout's resolved
    path.
  - It refuses while the retired unit is present, and refuses when the console-script
    binary is missing. Each refusal names its cause and exits non-zero.
  - It writes `~/.config/systemd/user/permission-queue-supervision-daemon.service`.
  - It runs `systemctl --user daemon-reload` and
    `systemctl --user enable permission-queue-supervision-daemon.service` through an
    injectable runner, whose default calls `systemctl` by name through `PATH`.
  - With `--check`, it writes nothing and runs no `systemctl`. It exits 1 with a diff when
    the installed unit differs from the rendering, or when the binary is missing.
  - It accepts `--unit-dir` and `--repo-root` for tests.
- Create `tests/test_install_unit.py`.
  - It calls the command's own render function and parses the result as a unit file. It
    asserts each decided field:
    - the name;
    - `ExecStart` and `WorkingDirectory` under the given root;
    - the DSN role;
    - the `[Install]` target;
    - no `StandardOutput` or `StandardError` setting;
    - `TimeoutStopSec` above the package constant.
  - It also covers, each through `--unit-dir` and `--repo-root` under a temporary
    directory:
    - install, after which an injected recording runner holds exactly the two commands
      above, in that order, and `--check` passes with the runner recording nothing;
    - an edit, then `--check` reporting the mismatch;
    - a missing binary, reported by `--check`;
    - the retired unit present, refused by install before any file is written or any
      command is recorded.
  - No test may reach the user's systemd. The module sets `PATH` for every test to a
    temporary directory whose only `systemctl` records its arguments to a file and exits
    non-zero. A test that reached the default runner would therefore fail, and the file
    shows it. One test calls the command without an injected runner and asserts exactly
    that failure, as the control.
- Modify `tests/test_supervision_daemon_wrapper.py:44-59`. Its hand-copied template
  substrings, including "Never auto-enabled on boot" and "AGENT_RECORD_DSN=dbname=agent_record",
  are replaced by the rendering test above.
- Modify `README.md:17-23` and `:38-44`, and the `src/permission_queue/supervision_daemon.py:1-8`
  docstring. They state the current unit and dependency facts and how to run the install
  command and its check, with no "never auto-enabled" wording.
- Leave `.pre-commit-config.yaml:25-27`, which describes test path-loading rather than the
  unit, unchanged. Record it in the worklog as stale and out of scope.

**Lint state of the touched files.** The permission-queue Python files this outcome and
outcome 2 touch had no findings on 2026-12-11 (ruff 0.16.9 check and format, ty,
complexipy). Checked with `--no-cache` from a scratch directory.

**First real consumers:**
- Brian, as operator, through the CLI and the README;
- sessions asked to check health;
- outcome 6's daemon-down path;
- systemd, through the installed unit.

## Work

1. **Failing tests first.** The service's `doctor`, with an injected observer, owner
   records and `PATH`:
   - a healthy state returns ok;
   - presences on two tmux servers are reported in two groups, each presence classified;
   - a dead-server row, an orphaned group, and a `PATH` without `tmux` each fail, naming
     that condition;
   - `repair` clears the first two and leaves the third failing;
   - the CLI's exit status follows the report;
   - the MCP tool returns the same report with `isError` set on failure;
   - the daemon, started as a subprocess with `PATH` lacking `tmux`, writes exactly one
     standard-error line naming `tmux` and then serves `ping`.
2. Implement it. The classification and the sweep are the same code the daemon-start path
   runs.
3. Regenerate the wire snapshot, and check the diff shows only the additions.
4. Add the live matrix's `doctor` case, and write the README and skill text.
5. **permission-queue.** Failing tests first, then the template, install command and prose,
   in its worktree. Commit on `supervision-lifecycle-repair`.
6. **Release 1 integration (coordinating session),** in the order the index's release
   sequence gives:
   - bring both branches up to date with their `main`;
   - write the release metadata for `denubis-external-agents`, a minor version over
     0.25.2;
   - send the metadata diff to the checker;
   - run the combined checks in the index;
   - Brian's `doctor` judgment (index, Human judgment);
   - hand Brian the merge, in the index's deployment order.

## Verification

- **Offline suites.**
  - Run: `uv run --frozen --all-packages pytest -rxs -q tests/test_supervision_*.py`.
  - Positive signal: exit 0, including the doctor and wire-contract tests; the only skips
    are the `live`-marked and PostgreSQL-gated tests.
  - Failure signal: any failure.
- **Live `doctor`.** The live matrix's `doctor` case from step 4, run with the same
  command as outcome 2's live checks, with `codex`, `claude`, `agy` and `tmux` versions
  recorded.
  - Positive signal: the case passes with no skip line: on the healthy matrix the CLI
    exits 0 and the MCP tool reports ok; after the server is stopped the CLI exits
    non-zero naming dead-server.
  - Failure signal: a failure or skip line.
- **permission-queue in its worktree.**
  - Run: `uv run --frozen pytest -q`.
  - Positive signal: all pass, including `--check` reporting an edited unit and the
    control for an uninjected runner.
  - Failure signal: any failure.
- **Installed unit, at release 1's deployment** (index, steps 5–8, each on Brian's
  go-ahead).
  - Run, from the permission-queue main checkout:
    - `/home/brian/people/Brian/permission-queue/.venv/bin/permission-queue-install-unit`,
      then the same command with `--check`;
    - after the start,
      `systemctl --user show permission-queue-supervision-daemon.service -p ActiveState,UnitFileState,TimeoutStopUSec,StandardOutput,StandardError`;
    - `journalctl --user -u permission-queue-supervision-daemon.service -b --since <start time>`;
    - after `uv tool install --force`, `supervision-ctl doctor`.
  - Positive signal:
    - `--check` exits 0;
    - `ActiveState=active` and `UnitFileState=enabled`;
    - `TimeoutStopUSec` equals the rendered `TimeoutStopSec` and exceeds the package's
      shutdown budget constant;
    - `StandardOutput=journal`, and `StandardError` is `inherit` or `journal`;
    - the journal holds no environment-check failure line since the start, which agrees
      with `doctor`'s environment section;
    - `doctor` exits 0.
  - Failure signal: any non-zero exit, any other value of those properties, a timeout not
    above the budget, or an environment-check line in the journal while `doctor` reports
    the environment healthy.
- **The journal line.** Step 1's subprocess test shows the daemon writes the line to
  standard error. The installed unit's `StandardError` property shows standard error goes
  to the journal. Together they evidence AC-10's journal line without breaking the live
  environment.
- **Documentation.**
  - Run: the checker reads the README section and the skill text against the
    implemented CLI verb, MCP tool and report fields.
  - Positive signal: every command, field and recovery named exists in the
    implementation.
  - Failure signal: any mismatch.
- **Lint.**
  - Run: `scripts/lint.sh <touched files>`, plus permission-queue's tools on its touched
    files.
  - Positive and failure signals: as under "Join order and combined checks" in the index,
    and for permission-queue's tools, no finding.

## Finished-work implication

Release 1's `doctor` judgment, set out in the index, runs after the combined checks.
Brian runs the worktree's client against the worktree daemon reading the rehearsal
schema.

**Falsifier:** a question about supervision health that he would still need a session to
answer after reading the output.

**Known gap, recorded once:** rows on a second live tmux server read as dead-server. One
tmux server per login is the design's universe.

## Added work: one wake to the supervisor per worker turn

Brian added this to the repair; the index's Scope section cites his ruling. It is done
before the `doctor` work, by the same implementer, and checked with the rest of the
outcome.

**Observed today.** When a supervised Codex worker ends a turn, the daemon stores two
`stop` events for that turn and wakes the supervisor for each:

- Codex's own stop hook (`hooks/supervision-codex.py`) sends `record_event` with the
  producer key `codex:<session>:stop:<turn>`. Its payload carries the worker's last
  message.
- The adapter's socket watcher (`adapters/codex.py`, `turn/completed`) reaches
  `SupervisionService._on_adapter_event` (`service.py`) with the producer key
  `adapter:<presence>:stop:<turn>`.

`producer_key` is unique per row, so each is stored, and each schedules a wake. The
daemon's event list for edge `01a2673c-d8ab-76dd-ba7a-504ce7df7a30`, turn
`01a2673c-ef45-76e0-8bae-2ae1b8c40642`, shows both rows with `delivered_to_supervisor_at`
set 0.2 s apart. The second wake starts a supervisor turn that carries nothing new.

**Required.**

- For a `stop` with a non-empty vendor turn id, the supervisor is woken once per worker
  presence, edge and turn, whichever producer's event arrives first. The decision is
  atomic in both stores, so two events arriving together cannot both wake.
- Both events are still stored, and `tail` and `inspect` still return both, including
  the hook's last message.
- A `stop` with no vendor turn id wakes as it does today. Other event kinds are
  unchanged. A later turn on the same edge wakes again.
- The rule sits where the wake is decided, once, for every harness's adapter; it is not
  a Codex special case.

**Work.**

1. Tests first, on both stores through the store contract and the service's public
   surface: the two producers' `stop` events for one turn, in each arrival order and
   arriving together, give one wake and two stored events; a `stop` without a turn id
   and a second turn each still wake. Record the red state.
2. Implement the smallest change that satisfies them. If it needs a schema change, it is
   migration 3, applied by the same operator command as migration 2, and the index's
   deployment steps apply to it as they do to migration 2; say so in the return.
3. Add the case to the live matrix: one supervised Codex turn yields one wake delivered
   to the supervisor.

**Verification.** The outcome's offline, PostgreSQL and live commands. Positive signal:
the new cases pass, and the daemon's events for a live Codex turn show two `stop` rows
and one delivery. Failure signal: two deliveries for one turn, or a stored event lost.

**Known gap, recorded once.** A session can still write a line about a notice that
carries nothing new for other reasons; this work removes the duplicate `stop` wake only.

## Added work: a supervisor sees all its workers

Brian added this; the index's Scope section cites his ruling. It follows the one-wake
work, by the same implementer, and is checked with the rest of the outcome. The evidence
behind it is the stale-approvals report, summarised in lines 663 to 672 of
`8c34a501:docs/implementation-plans/2026-12-11-supervision-lifecycle-restructure-and-peer-review/worklog.md`.

**Observed today.**

- `spawn_worker` and `bind_edge` are separate, and `bind_edge` grants an approval mandate
  only when one is passed, so a worker can run under an edge whose supervisor cannot
  answer its requests. In the observed case a request waited 3 min 25 s under such an
  edge.
- The wake pointer names one edge. `status` lists edges and presences but no waiting
  request. `inspect_edge` returns `pending_approvals` for one edge. Nothing tells a
  supervisor woken for one worker that another is waiting.
- The `supervising-codex` skill's loop says to wait for a wake and record the return; it
  prescribes no check of the other workers.
- `TmuxController.split_window` always runs `split-window -h` on the target window, so
  each new worker halves the active pane.

**Required.**

1. **One call lists a supervisor's workers.** A read-only RPC, with its MCP tool and
   `supervision-ctl` verb, returns for the calling supervisor instance every active
   edge with: the worker's pane, harness and edge id; whether its thread is running,
   idle, waiting on approval, or could not be asked (with the error); each waiting
   request's id, command or tool summary, and age; and whether this supervisor can
   answer it now (a live approval mandate on that edge whose rails cover the request) or
   why not (no mandate, expired, revoked, outside the rails). It reuses the adapters'
   existing pending-request queries and the existing mandate checks; it does not
   re-derive them. A worker whose state cannot be read is listed as such, never omitted.
2. **A wake says when a sibling waits.** When the daemon wakes a supervisor about one
   edge and another active edge of the same instance has a waiting request, the pointer
   carries a fixed, prose-free marker of that fact (a count is enough). The wire contract
   and its snapshot record the new field or text.
3. **The skill prescribes the sweep.** `supervising-codex`'s loop gains: on every wake,
   and before going idle, call the listing; for each waiting request, answer it if the
   mandate covers it and the task needs it, and otherwise tell the human at once which
   pane needs which decision, in chat, and do not work around the request while leaving
   it open; give a worker bound without an approval mandate one, from the human's
   authority, before dispatching to it, or say that it has none. Steering a worker is
   not a disposition of its request. The skill's stale statements the report names
   (`references/verification-and-red-flags.md` on agy approvals,
   `references/codex-operational-notes.md` on `unsupported_capability`) are corrected to
   match the code. The skill text follows
   `denubis-extending-agents:writing-claude-directives`.
4. **A default layout.** After `spawn_worker` adds a pane, the window is laid out so the
   supervisor's pane keeps most of the window and the workers share the remainder in a
   stack, each still showing enough lines to tell a stalled or waiting worker from a
   working one. tmux's own layouts are used (for example `main-vertical` with the
   supervisor's pane as the main pane); no layout engine is written. It applies only to
   the window the supervisor's pane is in and only when the daemon spawns into it, and a
   failure to lay out does not fail the spawn. If
   `docs/architecture/decisions/` holds a statement that worker panes split side by side
   which the new default contradicts, name it in the return; its amendment wording goes
   to Brian with the release's other decision-record wording.

**Work.** Tests first for each of 1 to 4, through public surfaces with the fake tmux and
both stores: the listing with two workers in each waiting state and mandate state; the
sibling marker present and absent; the layout command issued with the supervisor's pane
as main, and a layout failure not failing the spawn. Record the red states. Then the
smallest implementation, the skill text, the wire snapshot regenerated by its generator
with each changed entry listed, and one live matrix case: a supervisor with two Codex
workers, one waiting on approval, sees it in the listing and in the sibling marker.

**Verification.** The outcome's offline, PostgreSQL and live commands. Positive signal:
the new cases pass and the live case shows the waiting worker in the listing. Failure
signal: a waiting worker absent from the listing, a marker absent while a sibling waits,
or a spawn that fails because layout failed.

**Finished-work implication.** With two or more workers open under one supervisor, Brian
judges whether he can see at a glance which are stalled, and whether a waiting request is
answered or brought to him without his asking. Falsifier: a prompt he finds waiting that
the supervisor has not mentioned.

**Known gap, recorded once.** A request the supervisor cannot answer still reaches the
permission queue only through that queue's own pane detection.


## Added work: an approval answers its own task, and the supervisor sees the approver's ask

**Authority.** ADR 0013 ("A driving supervisor answers only what its task narrowly
needs"; the mandate record "carries the supervisor's task statement, because that is
what \"my request\" resolves against"). Brian, 2026-12-12, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/19e62921-7dd3-47df-9510-833b0c04d1ad.jsonl`:
line 7293, "generally speaking supervising a worker means you're responsible for the
requests that are narrowly scoped to the task at hand."; line 7450, "please fix this
shit." (on the approver's ask not reaching the supervisor); line 7685, record
`f0b24f6a-015e-402e-98a8-edc76fc3e61d`, answering "May the supervision service read the
approver's own log files to show a supervisor why the approver asked?": "yes! and we
should provide them by default, so we don't have multiple round trips, wtf".

**Observed today** (both on fake endpoints and by reading source; no native run).
- With two active edges from one supervisor to one worker, an approval submitted with
  the older edge's grant answers a request attributed to the newer edge, on all three
  harnesses and both stores; both listing rows show the same pending request.
- The approver's reason for asking never reaches the supervisor. Antigravity's intake
  wrapper receives the approver's decision, reason and overwrite and forwards only a
  verdict and the overwrite. Claude's approver emits its reason and context at
  PreToolUse, in a separate process from the supervision PermissionRequest hook. Codex's
  approver emits nothing for an ask. All three append an audit row to the approver's
  daily log under its state root (session, tool, whole command, cwd, decision, reason,
  headline, and where present findings, policy trace and writes).

**Required.**
1. An approval is accepted only with a grant of the edge the request is attributed to.
   A request on an edge with no usable grant is not answerable by the supervisor and
   follows the existing route to Brian. The worker listing shows a pending request on
   that edge's row only. Both stores, all three harnesses.
2. Every pending request the supervisor can read (`inspect`, `tail`, the workers
   listing, and the `permission_request` event payload) carries the approver's ask by
   default, with no further call: the approver's decision, its reason and headline, and
   its findings, policy trace and writes where the approver recorded them.
   - Antigravity: the intake wrapper forwards what the approver printed.
   - Claude and Codex: the daemon reads the approver's log and attaches the entry that
     matches the held request's session, tool, whole command and working directory,
     taking the newest such entry not later than the request. The log location comes
     from the approver's own state-root rule; the fields are read as the approver
     writes them, not redeclared.
   - When no entry matches, the log is unreadable, or more than one distinct reason
     matches, the request says the approver's ask is not available and why. Nothing is
     guessed, and the request is still delivered.
3. The approver is never invoked a second time and never edited; no file under its
   directories is written.
4. `supervising-codex` tells the supervisor to judge a request against the approver's
   ask and its own task statement, and to send it to Brian when the ask is not
   available and the request is not plainly within the task.

**Not in this work.** The directory check keeps its own extraction: the approver's
output does not list every read and write target of a shell command, so it cannot bound
a command to a directory. That needs the approver to report its targets and is Brian's
to decide separately.

**Work.** Tests first, through public surfaces and the existing fake adapters, on both
stores, with the approver's log supplied as fixture files written in the approver's
real row shape (taken from its source, cited in the test). Then the implementation, the
wire snapshot if a surface changes, and the skill text.

**Verification.** The outcome's offline, PostgreSQL and live commands. Positive signal:
with two edges to one worker, the older edge's grant is refused for the newer edge's
request and the request reaches the human route; a held request shows the approver's
reason in `inspect` and in the listing without another call, for each harness; a
request with no matching log entry is delivered and says so.

**Known gaps, recorded once.** Supervision depends on the approver's log format. Two
identical commands in one session and directory share the newest entry. The log is
written before the approver's final output checks, so an entry can describe a verdict
the harness then changed.

## Added work: one offer per pending permission request

**Ruling.** Brian, asked what the supervisor should get when the service cannot
connect to a Codex worker that is asking for permission: "yes option 1. So long as
fiddly recovery is possible." (`sed -n '11510p' "$LOG"`, record
`f6ad522c-d3e3-42e0-a8fe-3fd8207f9ef1`). Option 1 was: no request wake in that case,
the supervisor is told at once that it has lost sight of the worker, never two wakes
for one request.

**Requirement.** For each harness, each identifiable pending permission request is
offered once to the edge that owns it. Delivery is at least once: a crash between
sending and recording may repeat a pointer.

- **Codex worker with an app-server endpoint.** The app-server request is the only
  source of a request wake. Its identity is the worker presence, the thread and the
  app-server request id; the item id is carried to detect a reused id. The hook event
  is stored as evidence, never wakes, and prompts the service to connect or retry.
- **One operation offers a request.** It runs when a request is received or replayed
  and when an edge is bound: if the request is still pending on the app-server and
  an active edge owns it, and that edge has not been offered it, store one
  wake-eligible event for that request and edge. A request already pending at bind,
  or still pending when a replacement edge binds after a supervisor or daemon
  restart, is offered to the new edge once. A resolved request is never offered.
- **Ownership.** One rule gives the owning edge for the listing, `inspect`, `tail`,
  decisions and the offer. The existing owner keeps a request when a second edge
  binds; when the owner retires, a surviving active edge or the next binding owns it.
- **Lost sight.** When a hook event shows a request and the service cannot subscribe
  to that worker, the supervisor is woken once per outage with a pointer of its own
  kind saying it cannot see that worker; the listing and `inspect` show the same
  state. That wake is not a request wake. The service keeps retrying in the
  background. Recovery: when the subscription succeeds, by retry or because the
  supervisor ran `inspect` or `tail`, every request still pending is offered once, and
  it can then be listed and decided as usual. The worker's own prompt in its pane is
  untouched throughout.
- **Codex worker with no app-server endpoint.** One wake per hook occurrence on a
  bound worker, as now.
- **Deleted.** The decision at hook time between hook and watcher, the bounded
  subscribe-then-decide wait, and suppression that depends on subscription state.
- **Unchanged.** Claude's held request, agy's reports, stop wakes, `wait` as a
  repeatable read, own-edge decisions, the sibling marker's meaning.

**Verification.** Every row of the sequence table in the advice on one wake, summarised in
lines 1317 to 1329 of
`8c34a501:docs/implementation-plans/2026-12-11-supervision-lifecycle-restructure-and-peer-review/worklog.md`,
on both stores with the
fake app-server and the real watcher, asserting the pointer's event and edge, the
push count, the pull after a failed push, a second empty pull, a discarded `wait`,
the listing, the sibling count and refusal of a wrong-edge answer. Mutants that must
each fail a case: no offer at bind; no uniqueness per request and edge; request ids
of different type treated as equal; owner not retained; resolved request offered;
retired reader restarts; hook wakes for an endpoint worker. Native, by the
coordinator: the hand-started-worker case extended with a request raised before
bind, a request spanning a supervisor rebind, and an unreachable app-server.

**Ruling on recovery.** Brian, on the recovery described above: "yeah, that's fine.
It's fine if multiple calls are needed for recovery rarely." (`sed -n '11589p' "$LOG"`,
record `0454d3fe-e938-46a0-9503-eb5cf3ab974d`). Recovery must be possible; it need not
complete in one call. A supervisor that has to run `inspect` or `tail` more than once
in a rare outage meets the requirement, and no mechanism is added to guarantee
recovery in a single call.
