# Supervision Lifecycle Repair, Restructure, and Any-to-Any External Peer Review

**Status:** Current design

## Purpose

The any-to-any supervision daemon (`denubis-supervision`, shipped in
`denubis-external-agents` 0.25.2) has three lifecycle fault classes: processes it
launches outlive their owner, it records tmux locations it did not observe, and its
session records never end. Its shared review transport enforces less of the peer review
contract than the Codex-only script it is meant to replace. Its two largest modules hold
every concern in one file each. A question queued for the person is not shown on a
phone.

This design repairs the fault classes at their owners across Claude, Codex and
Antigravity, puts behavioural tests under the package and then splits its two oversized
modules, gives the operator one short diagnostic command, completes the review transport
and generalises external peer review onto it, and makes queued questions reach the
surface the person is using.

## Authority Sources

All human rulings are in Claude session `10f60807-9896-4d84-b1e6-119edc6f4925`, file
`~/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/10f60807-9896-4d84-b1e6-119edc6f4925.jsonl`
(held in the shell variable `LOG` below). Each resolver prints one `user` record.

| Decision or instruction | Exact source | Resolver | Resolution condition |
|---|---|---|---|
| Make a design plan to fix the faults and improve the code, as any-to-any supervision, including the older Codex peer review work | line 566 (`2026-12-11T02:46:19Z`) | `sed -n '566p' "$LOG"` | "Um. Ok. Let us make a design plan to fix the faults and improve the code? This should be an any to any supervision. And include the older codex peer review work as part of that plan please" |
| Anything being muted is in scope of the fix | line 722 (`2026-12-11T03:18:05Z`) | `sed -n '722p' "$LOG"` | "Um, ok it's been a while? Is something getting muted? If so that is in scope of the fix." |
| Long inspection commands should be wrapped | line 786 (`2026-12-11T03:18:35Z`) | `sed -n '786p' "$LOG"` | "And the commands are very long. Should we not wrap this in something less shit?" |
| The person was on a phone and could not see the queued question | line 798 (`2026-12-11T03:27:41Z`) | `sed -n '798p' "$LOG"` | "Right.  It on mobile. What is it?" |
| Restructure the large file, do it right, tests before refactoring | line 816 (`2026-12-11T03:28:45Z`) | `sed -n '816p' "$LOG"` | "Oh. 4300 is awful. And I know there are so many ignored lint errors. Do it right. Make sure there are tests for anything before refactoring. You have skills for this" |
| Acceptance of this design as written, including Decisions 1 and 5 to 8, the coverage tool and the command-installed unit | line 1362 (`2026-12-11T04:00:44Z`) | `sed -n '1362p' "$LOG"` | One `user` record quoting the acceptance question and ending "yes" |
| A commit is blocked by every lint finding in a file it touches, so touching a file owes its cleanup, and planning examines the files it will touch | line 1615 (`2026-12-11T04:08:15Z`) | `sed -n '1615p' "$LOG"` | One `user` record ending "yes, if we touch the file we owe a cleanup, which does suggest we should, as part of design planning, look at the files we plan to touch to see if there are implications there." |
| Supervision core, review-pass as shared transport | [ADR 2026-12-06](../architecture/decisions/2026-12-06-bbs-any-to-any-supervision-core.md) | `sed -n '115,162p'` on that file | Accepted decision items 1–5 |
| Per-instance supervision, no re-arming monitor, one local service, live detection of pane exit | [ADR 0039](../architecture/decisions/0039-supervision-is-per-instance-on-brians-command-over-named-panes-in-the-supervisors-window-and-nothing-re-arms.md) | `sed -n '60,90p'` on that file | Decision items 1–4 and the final consequence |
| The private repository owns the daemon wrapper and the user unit; the dependency runs from it to this plugin | ADR 0040 in the same directory | `ls docs/architecture/decisions/ \| grep '^0040-'` | One accepted record |
| Automated dispatch uses restricted models only when the human names model and effort, except Codex's default, the latest Astra at `medium` | ADR 0006, ADR 0027 and [ADR 2026-12-22](../architecture/decisions/2026-12-22-bbs-codex-defaults-to-astra-medium.md) | `ls docs/architecture/decisions/ \| grep -E '^(0006\|0027)-\|codex-defaults-to-astra'` | Three accepted records |
| Default pytest is offline and host-independent; live PostgreSQL tests are explicitly gated | [accepted design 2026-12-04](2026-12-04-any-to-any-supervision-loop.md) | `sed -n '351,358p'` on that file | The automated-checks list |
| Critiques need demonstrated flaws; proposer never verifies | [critiques](../architecture/decisions/2026-11-08-bbs-critiques-need-demonstrated-flaws.md), [proposer](../architecture/decisions/2026-11-08-bbs-proposer-never-verifies.md) | `sed -n '1,40p'` on each | Accepted records |
| The phone section builds only the state-it-in-chat-once repair, with no pane | line 1611 (`2026-12-11T10:13:11Z`) of `~/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/19e62921-7dd3-47df-9510-833b0c04d1ad.jsonl` | `sed -n '1611p'` on that file | One `user` record quoting the amendment question and ending "yes" |
| Questions go in the question zone | [ADR 2026-11-08](../architecture/decisions/2026-11-08-bbs-questions-go-in-question-zone.md) | `sed -n '120,130p'` on that file | The silence rule at lines 125–127 |

G9's reading of line 722 as covering the phone is this design's interpretation: line 722
puts muting in scope, line 798 establishes that the muted thing was a queued question on
a phone.

## Universe of discourse

**Actors.** Brian, at a terminal or on a phone through Remote Control. Supervisor and
worker sessions in three harnesses: Claude Code, Codex CLI, Antigravity (`agy`).
Ephemeral reviewer sessions started by a review pass.

**Systems.** The daemon, run by a systemd user unit from the private `permission-queue`
repository. The `denubis_supervision` package under
`plugins/denubis-external-agents/src/denubis_supervision/`: `service.py` (4,377 lines),
the Codex adapter `codex.py` in its `adapters` subpackage (2,820), `review_pass.py`,
`cli.py`, `mcp_server.py`, `daemon.py`, `tmux.py`, `schema.py`, `codexw.py`. The three
hook programs. PostgreSQL database `agent_record`. One tmux server per login. The
`codex-peer-review` skill and its script. The `denubis-hook-question-zone` plugin.

**Consumers that must keep working.** `permission-queue` imports
`client.default_socket_path`, `daemon.main`, `SupervisionClient`, `call_fail_open`,
`adapters.agy_input_guard.is_agy_permission_dialog_visible`, `legacy_classifier`, and in
tests `service.InMemoryStore`, `service.SupervisionService`, `SupervisionDaemon` and the
`agy` adapter classes. Four console scripts (`cli:main`, `daemon:main`,
`mcp_server:main`, `codexw:main`). The wire contract: the RPC verbs, MCP tools and CLI
verb mapping. `denubis-academic:paper-review` and `supervising-codex`, which point
callers at `review-pass`.

**Exclusions.** The Future Mail Milestone. Any change to the approver. Any change to
`zz_go_snap_current.fish`. Vendor behaviour of Codex, Claude Code and `agy` beyond what
the adapters already use. Lint policy and the commit hook outside this package.
Dependency upgrades.

## Current state

Observed 2026-12-11 on `main` at `f29def6a`, plugin 0.25.2. "Observed" means seen in
running state or by executing a probe; "read" means established from source only. Row
counts are as at 03:50Z.

**Fault A, launched processes outlive their owner.**
- Observed: `codex` on PATH is a launcher whose real `app-server` is a descendant in the
  same process group. `_default_launch_app_server` (`codex.py:179`) starts it with
  `start_new_session=True`; `_terminate_owned_proc` (`:2545`) and
  `_terminate_pid_gracefully` (`:1455`) signal only the launcher PID, and the owner
  sidecar stores that PID. After a retire that returned ok, the server was still
  running with its socket already unlinked.
- Read: the same single-PID stop is used by failed-spawn cleanup, by restart recovery
  through the sidecar, by `codexw.py:161` (whose server is started at `:184` without
  its own group), and by the timeout of non-bound review subprocesses
  (`review_pass.py:597`). Daemon shutdown tears down no adapter.
- Read: the live test matrix sweeps every app-server at teardown, which hides this fault.

**Fault B, unobserved tmux identity.**
- Read: nine sites substitute a parent PID, `@0`, `%0` or the daemon's own PID when tmux
  cannot be queried: the three hooks, `codexw.py:88`, `cli.py:213`, and in `service.py`
  `_fill_missing_tmux_identity` (`:1778`), `_ensure_supervisor_presence` (`:2730`),
  `_register_spawned_worker` (`:2778`), `_resolve_caller_tmux` (`:4259`). The schema
  rejects zero and blank values and accepts any positive PID and any non-blank window
  or pane text, which every substituted value satisfies after the service's own fill.
- Observed: five active rows carry substituted identity; three of them come from two
  Claude sessions that were not in tmux at all, and two use the PID of
  `systemd --user`. Two `agy` sessions in windows `@12` and `@5` are both stored as
  window `@0`.
- Read: the same-window rule for binding compares stored values, so it would accept an
  edge between those two rows. Not exercised.
- Read: stored identity is compared against live tmux only at the start and cleanup of
  a bound review (`service.py:3692`, `:3534`). No test asserts the substitution.

**Fault C, presence never ends.**
- Read: only `end_review_presence` ends a row. Retire, reconcile, daemon start, daemon
  restart, supervisor restart and same-pane session replacement end none.
- Observed: 59 of 62 rows are active; 36 belong to a tmux server that no longer exists
  and seven to panes gone from the live server. Three vendor sessions have several
  active rows each.
- Read: `find_active_presence` (`service.py:793`, `:306`) matches a pane id or a vendor
  session id, ignores the tmux server, and takes the newest; the two stores order
  differently. Of the callers that act on a row from `get_presence`, only the bound
  review start (`:3696`) checks that it is active.
- Read: `reconcile_live_panes` (`service.py:4061`) exists only as a raw RPC verb. No
  CLI verb, MCP tool or daemon path calls it; the database holds no `pane_gone` retire.
  `start_daemon_epoch` (`service.py:1762`) retires every edge as `daemon_restart`.
- This leaves unmet the accepted design's failure row for a closed worker pane and the
  last consequence of ADR 0039.

**Structure and tests.**
- `service.py` holds a store protocol and two store implementations (about 1,220 lines,
  never reached into by the rest), and one class with every domain concern and the RPC
  table. Four locks are shared across concerns. `daemon.py` reassigns service attributes
  after construction and calls two of its private methods. `codex.py` holds wire
  framing, an RPC client, path scoping, a socket watcher and a 44-method adapter.
- 220 tests, 20 of them gated on live harnesses. Read: the PostgreSQL store has no
  offline test; `compact_edge`, `retire_held_permission`, `human_answer_agy_approval`
  and the Codex adapter's `wake` and `tail` have no test; `restart_supervisor`,
  `replay_dispatch`, `restart_daemon`, `reconcile_live_panes` and `settle_dispatch` have
  one each. Several tests patch names on the `service` module or hard-code module
  paths, so moving code would silently disarm them. No coverage tool is installed.
- Lint: the package passes ruff, ty and complexipy as configured, with one inline
  suppression (`daemon.py:166`). Five rules are ignored repository-wide
  (`pyproject.toml:107`); re-enabled for this package they report 46 `PLR0913`,
  24 `PLR2004`, 14 `S603` and 8 `S607`.
- `__init__.py:14` and `mcp_server.py:20` report version 0.24.5.

**Diagnostics and deployment.**
- `status` lists rows with no liveness check. No verb reports dead-server or
  substituted rows, leftover app-servers, or whether the daemon's PATH can start the
  login shell and find `tmux`, `codex`, `claude`, `agy` and `uv`.
- Observed by probe: a pane created by a tmux client starts the login shell from that
  client's PATH; with the daemon's earlier short PATH the login shell printed an error
  into the new pane.
- The installed unit and the `permission-queue` template differ in name, `ExecStart`,
  working directory and DSN, and are kept in step by hand. The test reads only the
  template.

**Review transport versus the peer review script.**
- Read: `review-pass` passes model and effort through with no default, does not apply
  the restricted-model gate, omits the Codex isolation flags the script passes, and does
  not store model or effort. A default review model rule exists only for Codex
  (`codex.py:241`). With the current user configuration an omitted model would inherit
  a restricted one. Inferred, not run.
- Read: mechanical quote verification and durable storage happen only on the bound
  path. The other two paths grade free prose as `no_findings`, ok, and keep results in
  memory only.
- Read: a finding is `{path, line, quote}` with no claim. No review method is supplied
  to the reviewer. The script supplies its bundled `review-method.md` (288 lines),
  which the script's comments describe as a copy of an agent file in
  `denubis-plan-and-execute` that is now 18 lines.
- Read: the script additionally filters binaries, treats a non-git target as that file
  alone, and shows the file list before sending. The transport additionally refuses
  same-harness review, enforces read-only reviewers, tears down, times out and wakes.
- Recorded rulings settle a Claude caller's default reviewer (Codex, the
  [latest Astra at `medium`](../architecture/decisions/2026-12-22-bbs-codex-defaults-to-astra-medium.md)) and
  a Claude reviewer's default (the
  [latest Opus at `xhigh`](../architecture/decisions/2026-12-22-bbs-opus-workers-default-to-high-effort.md)). Nothing
  records a default reviewer for Codex or `agy` callers, or a default model for an
  `agy` reviewer.

**Question queue on a phone.**
- Read from the host type file written by Claude Code 2.1.321 (2.1.341 is installed):
  the queue's `AbovePrompt` component is raised on terminal and desktop surfaces only;
  a pane is raised on every attached surface. The plugin's rule forbids mentioning a
  queued question in chat except when the person asks where things stand or returns
  after a long absence. The host exposes the attached surfaces and attach and detach
  events; the plugin uses neither.
- Observed: a question that passed its clarity check waited thirty minutes unseen by a
  person on a phone.

## Goals and non-goals

**Goals**

- **G1** A process the package starts is gone when its owner is retired, fails to
  start, times out, or the daemon stops.
- **G2** A presence row's tmux identity is observed from tmux or the row is not written.
- **G3** A presence row ends when its pane or its tmux server is gone or its session is
  replaced in that pane, and every lookup resolves only an active row on the caller's
  tmux server.
- **G4** Every behaviour the restructure moves is under a behavioural test that fails
  when the behaviour breaks, before it moves.
- **G5** `service.py` and `codex.py` are split along their existing concerns with the
  wire contract and external imports unchanged.
- **G6** One short command tells the operator whether the daemon, its environment, its
  records and its launched processes are healthy.
- **G7** A cross-harness review pass enforces disclosure, model and effort attribution,
  the restricted-model gate and quote verification on every path, and stores every
  result durably.
- **G8** One external peer review skill serves all three harnesses, and the Codex-only
  script is gone.
- **G9** A queued question reaches the person on whatever surface they are attached to.

**Non-goals**

- Restoring supervision bindings across a daemon restart (ADR 0039 item 1).
- A watcher per session or any monitor that re-arms (ADR 0039 items 3 and 4).
- Multi-critic fan-out inside the transport.
- New supervision capabilities, mail, or schema beyond what G2, G3 and G7 require.

**Known gap.** A session that exits while its pane survives as a shell keeps its row
until the pane closes, a new session registers in it, or something resolves it. No such
row has been observed.

## Design

### 1. Tests before movement

A characterisation layer is added first and is the gate for every later phase.

- **Store contract suite.** One suite states the `SupervisionStore` contract and runs
  against both implementations. The in-memory run is part of the default offline
  suite. The PostgreSQL run is gated the way the existing live schema test is, uses a
  throwaway schema on the existing local instance, and is a required, explicitly run
  check for phases 2, 4 and 5. This is where the two stores' differing lookup order is
  pinned to one answer.
- **Operation tests.** The untested and singly-tested operations named in Current state
  get tests through the RPC entry point, not by calling private methods.
- **Unpinning.** Tests that patch names on the `service` module or hard-code module
  paths are rewritten to inject through constructor seams, so that moving code cannot
  disarm them.
- **Measurement.** Branch coverage is measured for the package and recorded as the
  baseline. Coverage is evidence of what is untested, not a target; a moved unit with
  uncovered branches gets tests first. This adds a coverage tool to the development
  dependency group.

### 2. Launched processes have one owner

A single process-ownership component in the package starts, records and stops every
long-lived child: the daemon's Codex app-servers, the `codexw` app-server, and review
subprocesses. Its consumers are the Codex adapter, `codexw`, the review transport and
`doctor`.

- Each child is started as the leader of its own process group. The owner record holds
  the group id and the leader's start time, so a recycled PID is never signalled.
- Stopping signals the group, waits, escalates, and reports success only after
  observing that no member remains. A stop that cannot confirm this is a cleanup error
  returned to the caller, and the socket files are left in place for the next attempt.
- Daemon start reads surviving owner records and stops groups whose owning presence is
  no longer active. Daemon shutdown stops every group it owns.
- The live test matrix stops sweeping app-servers at teardown and instead asserts none
  remain.

### 3. Tmux identity is observed or absent

One function owns the answer to "where is this pane": it queries tmux and returns a
full identity or a typed failure. All nine substitution sites are removed in favour of
it.

- **RPC paths.** A request that must create or refresh a presence and cannot observe
  the identity is refused with a service-unavailable error naming tmux. A request that
  only reads proceeds.
- **Hooks and `codexw`.** They send what they observed. With no pane, or with tmux
  unreachable, they make no registration call and exit zero, each still printing the
  output its harness requires (the `agy` hook prints valid no-op JSON). A session
  outside tmux is not a supervision participant.
- **Process id.** The recorded `pid` is the pane's process, taken from tmux, not a
  hook launcher's.
- **Schema.** A migration, applied as the schema owner role, ends active rows whose
  stored identity tmux does not confirm, then adds a partial unique index so that at
  most one active row exists per `(tmux_server_pid, tmux_pane)`.

### 4. Presence has a lifecycle

- **Ending.** A presence ends when its edge is retired with its pane closed, when a new
  vendor session replaces it in the same pane, when a review pass finishes, and when a
  liveness check finds its pane or tmux server gone.
- **Liveness without a watcher.** The daemon adds no timer. It checks at daemon start,
  where every active row is compared against live tmux and rows on a dead server or
  pane are ended (edges are already retired as `daemon_restart` at that point); on
  use, where any operation that resolves a presence verifies its stored identity
  against tmux and, on mismatch, ends the row and retires its active edges as
  `pane_gone`, emitting the crash event the accepted design specifies; and on demand,
  through `doctor --repair`.
- **Lookup.** Resolution is by presence id, or by vendor session id, or by pane scoped
  to the caller's tmux server. An exact vendor session match outranks a pane match.
  Both stores implement the same order, enforced by the contract suite. Callers that
  act on a row from `get_presence` require it to be active.
- **Edges.** Binding verifies both panes' live identity, so the same-window rule is
  checked against tmux and not against stored text.

### 5. Restructure

Performed only after sections 1–4 are in place, one behaviour-preserving move at a
time under the project's refactoring rubric, each move leaving the supervision suite
green and the wire contract unchanged.

- **Store.** The protocol and the two implementations become their own modules. This
  is the first move: about 1,220 lines with no inward reach.
- **Service.** The remaining class is divided by the concerns it already has: presence
  and instances; edges, mandates and approvals; dispatch, return and review; events and
  wake; spawn, bind and retire; held permissions; review passes; inspection; and a thin
  request router owning the RPC table and caller resolution. Each concern owns its lock;
  the cross-concern condition variable becomes one event-notification component the
  others call.
- **Construction.** The daemon builds the service through its constructor. Post-hoc
  attribute assignment and calls to private methods end. Private cross-module imports
  (`_default_runner`, `_validate_approval_mandate`, the two `review_pass` privates, the
  `agy` secret store) become public interfaces of their owners. Mandate validation, now
  in four places, has one owner once the suite has shown whether the four agree.
- **Codex adapter.** Split into wire and RPC client, path scoping, socket watcher,
  process ownership (section 2), and the adapter proper.
- **Compatibility.** Names imported by `permission-queue` and by the console scripts
  remain importable from their current locations.
- **Lint.** For this package `PLR0913` and `PLR2004` are enabled and their findings
  fixed as part of each move: parameter groups become small typed records, numbers
  become named constants. `S603` and `S607` stay ignored; launching tmux and the three
  harness programs by name is this package's function. The single inline suppression
  is removed. The two stale version constants are derived from package metadata.
- **Size guard.** A test fails when any module in the package exceeds a stated line
  ceiling.

### 6. Diagnostics and deployment

- **`supervision-ctl doctor`**, also an MCP tool; consumers are the operator, any
  session asked to check supervision health, and the external peer review skill when
  the daemon does not answer. Read-only by default. It reports: daemon epoch and
  version; the daemon's own executable, PATH and DSN role as the running process has
  them; whether that PATH starts the login shell without error output and resolves
  `tmux`, `codex`, `claude`, `agy` and `uv`; active presences grouped by tmux server
  with each marked live, dead-server, dead-pane or identity-mismatch; owned process
  groups with no active presence; leftover sockets and owner records. Exit status is
  non-zero when any check fails. With `--repair` it ends dead presences and stops
  orphaned groups, the same actions as the daemon-start sweep.
- **Startup self-check.** The daemon runs the environment check at start and logs each
  failure once to the journal. It still starts, so `doctor` remains reachable.
- **Unit.** In `permission-queue`, which owns the unit under ADR 0040, the template
  becomes the installed unit: one name, one `ExecStart`, one DSN, and a stop timeout
  long enough for section 2's shutdown. An install command there renders and installs
  it, and with a check flag reports whether the installed unit matches the rendering.
  The plugin's `doctor` does not read the template.

### 7. Review transport completes its contract

- **One path.** The bound, durable, quote-verified path becomes the only review path.
  The in-memory asynchronous and synchronous paths are removed; `--wait` waits on the
  durable result.
- **Model and effort.** Each adapter declares its default review model and effort.
  Codex's is its existing catalogue rule, the
  [latest Astra at `medium`](../architecture/decisions/2026-12-22-bbs-codex-defaults-to-astra-medium.md); Claude's is
  the latest Opus at `xhigh`; `agy` declares none, so an `agy` reviewer requires the
  request to name both. A request that names Astra or Fable is refused unless it also names the
  effort, and an effort other than Codex's default is refused without a model. Codex reviewers run with the isolation flags the
  script uses, so user configuration cannot change the model. The harness, model and
  effort actually used are stored with the result and returned.
- **Findings.** A finding carries a claim alongside its path, line and quote. A
  finding whose quote does not verify is stored as unverified and is excluded from the
  findings returned for presentation; the count of excluded findings is returned. The
  reviewer's full text is stored and returned by `review-result`.
- **Review method.** The request carries the review method text. The caller's CLI or
  MCP client reads it from the skill that invoked it and sends it; the daemon stages it
  into the review tree and resolves no plugin path.
- **Disclosure.** Staging filters binaries, treats a non-git target as that file
  alone, and returns the manifest of what was staged. A dry-run flag returns the
  manifest without starting a reviewer; its consumer is the skill, which shows the
  manifest for confirmation whenever out-of-tree or ignored files are included.
- **Target and focus.** The request carries a target path and a one-line focus note
  as separate fields; a free-form prompt alone is refused.

### 8. External peer review skill

- One skill, `external-peer-review`, in `denubis-external-agents`, usable from all
  three harnesses. It takes a target and a focus note, calls the transport, and
  presents verified findings tagged with reviewer harness, model and effort, in the
  reviewer's voice and separate from the caller's own judgment.
- It owns one review method file, the reviewer-facing instructions now bundled with
  the script, kept in the skill's directory and no longer described as a copy of
  anything. `paper-review` passes its own method through the same request field.
- Default reviewer when none is named: a Claude caller uses Codex; a Codex caller uses
  Claude; an `agy` caller uses Codex. One reviewer per invocation.
- The `codex-peer-review` skill, its script, its smoke prompt and its test file are
  removed, along with `--default-model` in `codex_supervisor.py` if nothing else uses
  it, and the draft seed
  [2026-12-10 external peer review](2026-12-10-any-to-any-external-peer-review.md),
  whose decisions this design owns. No daemon-down fallback is kept; with the daemon
  down the skill reports that and points at `doctor`.
- `paper-review` and `supervising-codex` name the new skill for their cross-model pass.
  Living architecture and the plugin manifests' descriptions are updated when the code
  lands.
- No `.review/` file is written.

### 9. Questions reach the attached surface

- The question-zone plugin tracks attached surfaces through the host's surface list
  and attach and detach events.
- When a question enters the queue, or a surface attaches while questions wait, and a
  phone is attached, the plugin tells the session to state the first waiting question's
  decision in chat once. The plugin opens no pane.
- The injected silence rule gains one exception to match: when the plugin reports an
  attached surface that cannot show the queue, the session states the open decision in
  chat once.
- The question-zone ADR is amended with this boundary.

### 10. Touched files owe their lint cleanup

A commit is blocked by every lint, format, type and complexity finding in a file it
touches. Each phase therefore clears the existing findings in the files it edits, in
the same change. As at 2026-12-11 the whole-tree report shows, for files this design
touches:

- the supervision package and its tests: none;
- `codex_supervisor.py`: three functions over the complexity limit, owed by phase 6 if
  it removes `--default-model`, along with the findings in whichever of its test files
  that removal edits;
- the question-zone plugin's Codex hook modules: seven findings, five of them
  unresolved imports, owed by phase 7 only if it edits those modules;
- `permission-queue`: its own lint report, read when phase 3 is planned.

Implementation planning for each phase lists the files it will touch and reads their
findings from the report before fixing the phase's scope.

## Failure and recovery

| Failure | Observable result | Recovery |
|---|---|---|
| Process group will not die | Retire returns a cleanup error naming the group; sockets remain; `doctor` lists it | `doctor --repair`, or daemon restart, which stops surviving groups at start |
| tmux unreachable from the daemon | Registering requests refused with a tmux error; startup self-check logged; `doctor` fails the environment check | Fix the unit's PATH or tmux; no rows were written, so nothing to clean |
| tmux server restarted | Daemon-start sweep or first use ends rows on the old server | Sessions re-register on their next hook or call |
| Worker pane closed while its edge is active | First operation on that edge ends the presence, retires the edge as `pane_gone` and emits a crash event to the supervisor | Supervisor inspects the working tree and spawns a fresh worker if authorised |
| Session not in tmux | Hook exits zero without registering | None needed |
| Migration finds unconfirmed or duplicate active rows | Migration ends them before adding the index | None needed; ended rows remain for audit |
| PostgreSQL unreachable at daemon start | Unchanged: daemon refuses to start | Unit restart policy |
| Reviewer model unnamed and no default declared | Review refused before anything is staged | Name a model and effort |
| Reviewer returns unverifiable quotes | Result stored; those findings excluded; excluded count returned | Caller reports the count; no fabricated quote is presented |
| Daemon down when a review is requested | Skill reports the daemon is down | `doctor`; start the unit |
| A refactoring move changes behaviour | Supervision suite or wire-contract check fails | Revert that move; the tests are not weakened |
| Phone attached while a question waits | Session states the open decision in chat once | None needed |

## Decisions

1. **Liveness is checked at daemon start, on use and on demand, with no timer.**
   A periodic sweep was viable and simpler to reason about. ADR 0039 rules out a
   re-arming monitor and a watcher per session, and requires live detection of pane
   exit; checking at existing moments is this design's reading of both. Consequence: a
   dead row can persist until the daemon restarts, something resolves it, or `doctor`
   runs, but it can no longer be resolved as active. Invalidated if a daemon-internal
   timer is ruled not to be a monitor in ADR 0039's sense.
2. **Unobservable tmux identity refuses or skips; it is never substituted.** Recording
   a placeholder produces rows that defeat the same-window rule. Consequence: with tmux
   unreachable, supervision is unavailable rather than subtly wrong, and sessions
   outside tmux are not participants.
3. **Faults are fixed before the restructure, on the existing structure.** Restructuring
   first was viable. Fixing first means the fixes ship and are verified live without
   waiting on the larger change, and the restructure then moves corrected, tested
   behaviour. Consequence: the fix phase edits code that later moves.
4. **The transport keeps one review path.** Keeping the in-memory paths and adding
   verification to them was viable; it would preserve three ways to do one thing, two
   of which lose results on restart. Consequence: every review needs a registered
   caller and PostgreSQL.
5. **The Codex-only script is retired with no daemon-down fallback.** Keeping it as a
   fallback was viable. The project's rule against keeping superseded code and the
   unit's restart policy weigh against it. Consequence: no external review while the
   daemon is down.
6. **`PLR0913` and `PLR2004` are enforced for this package; `S603` and `S607` stay
   ignored.** Leaving all four ignored was viable and reduces section 5's lint item to
   removing the one inline suppression and the stale version constants.
7. **Default reviewer pairs are Claude→Codex, Codex→Claude, `agy`→Codex.** The first
   is recorded; the other two are chosen here so that no caller defaults to an `agy`
   reviewer, for which no default model is recorded.
8. **The external peer review skill owns its review method file.** Reading the rubric
   from `denubis-plan-and-execute` at run time was viable; it makes one plugin's skill
   fail when another plugin is absent or laid out differently in a harness cache.
   Consequence: the reviewer-facing method and that plugin's rubric are separate
   documents with separate owners.

## Acceptance criteria

- **AC-01 (G1)** After retiring a daemon-spawned Codex worker against the live Codex
  CLI, no process in its recorded group exists and the socket and owner record are
  gone. *Failure check:* with group termination disabled in a test double, retire
  returns a cleanup error and leaves the socket.
- **AC-02 (G1)** The same holds after a failed spawn, a review timeout, `codexw` exit,
  daemon stop within the unit's stop timeout, and a daemon restart with a surviving
  owner record. *Failure check:* an
  owner record whose leader start time does not match is not signalled.
- **AC-03 (G2)** With tmux made unreachable, a registering RPC returns a tmux error and
  writes no row, a read-only RPC succeeds, and each hook exits zero, sends no
  registration and prints its harness's required output. A registered row's `pid`
  equals the pane process tmux reports. *Failure check:* a search of the package and
  hooks for the placeholder values finds none.
- **AC-04 (G2)** After migration no active row has identity that tmux does not
  confirm. *Failure check:* inserting a second active row for one
  `(tmux_server_pid, tmux_pane)` is rejected by PostgreSQL.
- **AC-05 (G3)** Retiring an edge with its pane closed ends the worker's presence. A
  new vendor session registering in a pane ends the previous row for that pane.
  Killing a worker pane and then operating on its edge ends the presence, retires the
  edge as `pane_gone` and delivers a crash event. Starting the daemon with rows for a
  dead tmux server ends all of them. *Failure check:* a pane id that exists on two
  servers resolves only to the caller's, and an ended row is refused by every
  operation that acts on a presence.
- **AC-06 (G3)** Binding two panes in the same live window succeeds. *Failure check:*
  binding two panes in different live windows is refused even when their stored window
  values are equal.
- **AC-07 (G4)** The store contract suite passes against both stores, including that an
  exact vendor session match outranks a pane match. Each operation listed as untested
  or singly tested in Current state has a test through the RPC entry point. No test
  patches a name on the `service` module. *Failure check:* each new or rewritten test
  is shown failing against a deliberately broken implementation before it is accepted.
- **AC-08 (G5)** A generated listing of RPC verbs, MCP tools and CLI verbs with their
  parameters is identical immediately before and after the restructure. The
  `permission-queue` test suite passes unmodified. No module imports a private name
  from another module, and the daemon sets no service attribute after construction.
  *Failure check:* the size-guard test fails when a module is padded past the ceiling.
- **AC-09 (G5)** ruff with the agreed rules, ty and complexipy pass on the package with
  no inline suppression, and the reported version equals the plugin version.
  *Failure check:* a function given one argument over the limit fails the ruff gate.
- **AC-10 (G6)** On a healthy system `doctor` exits zero, from the CLI and as an MCP
  tool. *Failure check:* with a dead-server row, an orphaned group, or a PATH missing
  `tmux`, it exits non-zero and names that condition; `--repair` clears the first two;
  the daemon's journal carries one line for the PATH failure at start. The
  `permission-queue` install command's check flag reports a mismatch when the
  installed unit is edited.
- **AC-11 (G7)** A review requested with no model runs the reviewer harness's declared
  default model and effort, with isolation flags for Codex, and the stored result
  records harness, model and effort. *Failure check:* a request that names Astra or
  Fable without an effort, an effort other than `medium` for Codex without a model, an `agy` reviewer with no model named, and a request with
  a prompt but no target and focus are each refused before staging.
- **AC-12 (G7)** A reviewer output containing one real and one fabricated quote yields
  one presented finding carrying a claim and an excluded count of one, and the result
  with the reviewer's full text survives a daemon restart. *Failure check:* no
  invocation of a review returns a result that was not quote-verified.
- **AC-13 (G7)** The staged manifest includes the review method file and excludes
  binaries and ignored files, and the dry run returns it without starting a reviewer.
  *Failure check:* an out-of-tree include without confirmation is refused.
- **AC-14 (G8)** From each of the three harnesses, the new skill produces a review by
  a different harness. *Failure check:* with the daemon stopped the skill reports that
  and starts no reviewer; a search of skills, plugin manifests, the plugin's
  architecture context document and tests for the old skill name finds nothing; and
  `codex_supervisor.py` accepts `--default-model` only if a search finds another
  caller. Decision records and superseded plans keep the old name.
- **AC-15 (G9)** With only a phone attached, a queued question becomes visible on the
  phone without the person asking. *Failure check:* with a terminal attached and no
  phone, nothing is added to chat and no pane is opened.

## Implementation phases

1. **Test bedrock.** Section 1. Depends on nothing. Owns AC-07. Leaves the package
   unchanged in behaviour, with a contract suite, operation tests, unpinned tests and a
   coverage baseline.
2. **Lifecycle repair.** Sections 2–4 on the existing structure, released as a plugin
   version with the migration. Depends on phase 1. Owns AC-01 to AC-06. Leaves a daemon
   whose processes, identities and presences are correct. The on-demand liveness path
   arrives with phase 3.
3. **Diagnostics and deployment.** Section 6. Depends on phase 2 for the liveness and
   ownership queries it reports. Owns AC-10. Leaves `doctor`, the startup self-check
   and one installed unit.
4. **Restructure.** Section 5. Depends on phases 1 to 3. Owns AC-08 and AC-09. Leaves
   the same behaviour in modules under the ceiling.
5. **Review transport.** Section 7. Depends on phase 4 so the transport changes land
   in the review-pass module rather than the monolith. Owns AC-11 to AC-13.
6. **External peer review skill.** Section 8. Depends on phase 5. Owns AC-14. Leaves
   one skill and no script.
7. **Question surfaces.** Section 9. Independent of phases 1–6 and may run alongside
   them. Owns AC-15.

## Verification and human judgment

**Automated and deterministic.** The offline supervision suite; the store contract
suite against local PostgreSQL, run explicitly; the wire-contract listing compared
before and after; the lint, type and complexity gates; the module line ceiling; the
`permission-queue` suite.

**Live operational checks.** AC-01, AC-02, AC-05, AC-10, AC-11 and AC-14 against the
installed Codex CLI, Claude Code and `agy` versions, recorded with versions and
outputs. AC-15 against a real phone.

**Unverified assumptions this design rests on.** That the launcher keeps its server in
its own process group on every supported Codex install, not only this one. That the
host reports a Remote Control phone as an attached surface, taken from a type file
written by an earlier patch release than the installed host. That the four mandate validators agree. Each is tested
in the phase that depends on it, and the phase stops for a ruling if one fails.

**Reserved for Brian.**
- Whether a review presented by the new skill reads as a separate voice he can weigh.
- Whether `doctor`'s output answers what he would otherwise ask a session to dig for.
- Whether a question arriving on the phone is timely and not intrusive.
