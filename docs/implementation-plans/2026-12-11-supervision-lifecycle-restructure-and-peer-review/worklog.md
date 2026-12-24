# Worklog: supervision lifecycle repair, restructure and external peer review

Plan: [index.md](index.md). Pending work is in [todo.md](todo.md). The coordinating
session is the only writer of this file.

The planning evidence of 2026-12-11, and the work on outcomes 1, 2, 3 and 7 up to
2026-12-12, are in the version of this file that the
[archive index](../../archive/README.md) names:

```bash
git show 8c34a501:docs/implementation-plans/2026-12-11-supervision-lifecycle-restructure-and-peer-review/worklog.md
```

## 2026-12-17 — release 1 shipped by the helper-approvals session

- Reported by the session fixing Codex helper-thread approvals (cross-session message,
  2026-12-17); checked here: `git log main` shows `b41566db` "feat(denubis-external-agents):
  release 0.26.0, repair the supervision lifecycle and let supervisors answer a Codex
  worker's helpers"; `git rev-parse main origin/main` both `b41566db`; plugin.json version
  `0.26.0`; `systemctl --user is-active permission-queue-supervision-daemon.service` →
  `active`; permission-queue local main `22003f6` over `7bd8036` (lock 0.26.0).
- The release is one squashed commit, so `3324c187` is not an ancestor of main
  (`git merge-base --is-ancestor` exit 1). It carries this plan's outcomes 1–3, the
  five findings of the review of `3324c187` (lines 1364 to 1378 of
  `8c34a501:docs/implementation-plans/2026-12-11-supervision-lifecycle-restructure-and-peer-review/worklog.md`),
  the helper approvals, and a fix that a Claude worker's tool calls no longer wake its
  supervisor.
- Not checked here: that migrations 2 and 3 are applied, and the `doctor` result (both
  as reported by that session).

## 2026-12-17 — plan taken over; release 1 items closed

- Brian closed the session that coordinated this plan and handed it to the session that
  shipped 0.26.0 (`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl`).
- Checked on the live system: `schema_migrations` holds 1, 2 and 3 in schema `public`;
  `supervision-ctl doctor` reports `ok: true`, version 0.26.0, no orphaned groups or
  leftover sockets; the unit matches its template (`permission-queue-install-unit
  --check`, exit 0). On the release commit the hook's full suite passed, the supervision
  files with live cases gave 675 passed and no skips, and permission-queue gave 289
  passed.
- Release 1's rehearsal of `doctor` on copied rows was skipped, as Brian accepted in the
  release go-ahead. Release 1's items are removed from `todo.md`.
- Outcome 9 added; outcome 8 amended so that the wake carries the request.

## 2026-12-17, second entry: outcome 9 and two reports from Brian

- Codex (`gpt-6.3-astra`, low) built the permission message and the single reminder.
  First return rejected: the full suite failed 2 tests (a `datetime` expiry lost the wake).
  Checkpoint `234d0c9d` after 3589 passed, 228 skipped.
- Live check: Claude Code 2.1.350 delivers Stop block text of 40,000 characters whole.
- Open defects in that checkpoint, to fix before release: an edit request shows only its
  paths, not the change; and answering a Claude prompt in its pane is not seen until the
  command ends, so a long command would cause a false reminder (observed live: the
  PermissionRequest hook kept running after "Yes", and PostToolUse came 25 s later).
- Brian, transcript line 3515: "ugh, you never fixed the actual issue with codex, where
  there's a \"permission to edit files approval\" that never bubbles up". Reproduced on
  0.26.0: edit requests from the worker and from its helper both reached the supervisor
  and were declined, but the helper's prompt stayed open in the pane after the server
  resolved it.
- Brian, after pulling 0.26.0 on a second machine: "did you ship a proper migration for
  the db? My other box is not ... happy...". Two faults reproduced: the daemon starts on a
  version 1 database, and `supervision-migrate` needs a role the README calls optional.
- The live matrix needs `permission-queue-supervision-daemon` on PATH; without it 34 cases
  fail at setup. Rerun owed.
- Database upgrade fix checkpointed as `682a1fd5`. Codex's full offline suite: 3605
  passed, 229 skipped. Coordinator's PostgreSQL run of the schema, daemon and store files:
  342 passed. Rehearsed on two restored copies of the real version 1 database, since
  dropped: with the dedicated roles and without them, the daemon refused to start, the
  command it printed applied migrations 2 and 3, and all 23,059 events remained. The live
  version 3 database passes the new startup check.
- Found in that rehearsal: where `agent_record_owner` exists but a new database belongs to
  the caller, first setup fails with `permission denied for schema public`. Returned to
  Codex.
- New-machine setup (`060b38f8`) and the proposed change in edit requests (`698bd7ac`).
  Offline suite 3619 passed, 241 skipped; coordinator's PostgreSQL and live run of five
  files, 430 passed; README first setup repeated on a scratch database, since dropped.
- Brian upgraded the second machine by hand and said: "just... argh, the actual migration
  was not well documented or inspected. we got there in the end but it was tedious". The
  error text was not given.
- False reminder: not a defect. In a live test Claude's session status went from
  `waiting` to `busy` within 2 s of "Yes" while the command ran on, and
  `_await_held_permission` retires the hold on that change. The earlier test had no daemon.
- Stuck helper prompt: a Codex fault. `codex-rs/tui/src/app/app_server_events.rs:588-598`
  at `50c90d2e` (0.177.4) dismisses a resolved prompt only for the displayed thread, or for
  a permissions request. Read at source; keys not tried. By source, `n` removes only the
  shown prompt, and Esc clears every queued one.
- Brian, on a Claude worker's write to `/tmp` refused as "outside rails": "why is my decsion
  needed? It's a fucking tmpdir." ADR 0022's quoted rulings do not mention `/tmp`.
- Approver log, 9 to 16 December: about 1,030 agent commands use `supervision-ctl`; 159
  pipe it to Python, 157 from Antigravity, 149 on `inspect`.
- Live matrix on `698bd7ac`: 29 passed, 2 failed (Antigravity approval bridge; Codex helper
  request never arrived). Cause not yet known.
- Plans, the 2026-12-04 design and the decisions revised for one `approve` per request.
- 0.26.1 live run: the Antigravity approval bridge passed on the second run, with no change
  to the code. The Codex helper test failed again, and failed the same way on a clean copy
  of 0.26.0.
- Temporary files: the folder limit came from a question that bundled three limits
  (2026-10-09). Brian objected only to the decision count, and ADR 0022 recorded the other
  two as agreed. Brian now: "Please allow tmp fixes", and "please" to adding the fix to
  0.26.1 and restarting the service. New tests failed without the fix and pass with it.
- Brian, after another supervisor worked through its queue while what they had asked for
  waited: "Why is this not part of the supervision requirements?" Then: "part of the
  supervisor's job, besides owning the outcome and standing in for my judgement to not
  waste my time, is to maintain the stateful and non-stateful documentation as things
  change". Both are now in the skill, the decision and outcome 9.
- Codex's task 5 return read in full. Its suite: 3643 passed, 258 skipped. Not accepted:
  `_remaining_requests` drops the whole list when any one worker is unreadable.
- Brian corrected the coordinator's reading of "standing in for my judgement" (transcript
  line 5741): it means catching foolish results and gaps, and believing the full thing asked
  for is delivered. Skill, decision and outcome 9 corrected.
- Task 5 sent back once, with three corrections (`codex-prompts/06-…`). The coordinator's
  PostgreSQL run of six files on it: 457 passed.
- 0.26.1 published to `main` at `43075750`. Full suite with PostgreSQL, without the live
  matrix: 3770 passed, 14 skipped. Service here restarted at 10:16 on 2026-12-17: health
  check passes on database versions 1 to 3. The deployed code covers the `/tmp` path that
  had been refused and still refuses `/etc/passwd`. No supervisor has yet approved a real
  `/tmp` write on it.
- Coordinator's fault in that restart: Brian was told workers would be "briefly"
  disconnected. `service.py:2477` retires every link on shutdown. It ended three links in two
  sessions, stopped both Codex workers' servers (`%204`, `%211`) and failed the other
  session's review in `%213`, which the coordinator had not checked for. `bind` reattached
  `%204`, but `new` was refused because the server socket was gone, so the worker was
  retired and replaced by `%214`, which is finishing task 6 from the saved files.
- Codex helper live test: failed on three code states with a 0.25 s pause before Enter,
  passed in 68 s on 0.26.1 with only that pause changed to 2 s.
- Task 6 returned with all three corrections: 3649 passed, 261 skipped. Task 7 (restart
  notice) returned: 3664 passed, 276 skipped, 30 of its cases also on PostgreSQL. Both read
  in full by the coordinator. Neither accepted until the live runs pass.
- Acceptance and review moved to a frozen copy, a separate local checkout, so Codex keeps
  working while they run. Brian had found it idle: "why are you not driving it".
- Requirement 14, one run with a fresh Opus supervisor on a made-up project
  (`/tmp/supervisor-rule-check`). The task list omitted two of the owner's requests and led
  with a refactor nobody had asked for. Before any dispatch it reported both omissions,
  removed the refactor, opened the page and put the worst harm first. The plan linked the
  discussion, and there was no comparison run without the new rules.
- Independent Opus review of outcome 9 on the frozen copy: ten leads. Four sent to Codex as
  task 9 (`codex-prompts/09-…`): a request answered from the list still gets its own wake;
  `approve` can report failure after succeeding; refusal reasons are wrong for non-path
  refusals; documents claim path checks that shell commands do not get. Known gaps, not
  being fixed: differing escapes inside delimited JSON, a 2,000-path edit over the size
  limit, repeated delivery under manual wait, the older `--json` shape.
- The live matrix starts Antigravity with Brian's normal home folder, so its commands reach
  their real approver. Brian noticed. Added to Codex's task 8.
- Task 8 returned: live checks for one wake and one `approve` on each supervisor, a second
  request answered from the list, and the restart notice. Not yet run by Codex. Matrix
  sessions now use a private `APPROVER_STATE_ROOT`.
- Seen live on 0.26.1: `new` on a healthy Codex worker succeeded, then `send` refused with
  "worker pane gone" while the pane was open. The old link was retired and a fresh worker
  bound. Task 7's pid update should cure it. Codex is confirming a test covers it (task 9).
- `retire` after `new` on 0.26.1 reported success and stopped the server but left the pane
  open. Brian saw "Automatic reconnect failed" and took Codex for dead. The coordinator
  had reported the pane closed without looking, and `workers` could not show it. Pane
  closed, requirement 16 and a skill rule added.
- First live run of the Antigravity one-approve case failed in setup, twice. The test puts an
  editable `supervision-ctl` first on `PATH`, which Antigravity's sandbox cannot load, so
  it retried outside the sandbox and waited for a human. The installed tool is standalone.
  The real approver log has 150 `approve` entries from real Antigravity sessions and none
  asked the human. It also has 320 `inspect` entries. Test sessions wrote nothing to the
  real log with the private state folder (172 rows checked, none from a test folder).
- Restart notice passed live on task 8's code: a real Claude supervisor, the private daemon
  restarted, one notice, then `bind` and `new` in the same pane with a real Codex worker.
  The Claude, Codex and two-worker approve cases failed in the same setup step as
  Antigravity's, before any request was made. Rerunning with screens saved.
- Task 9 returned (3698 passed offline, two fixture failures fixed and rerun) and read by
  the coordinator. With the Opus reviewer for a check of the fixes only.
- Live Claude case: the wake arrived once and complete, but the supervisor (Haiku in the
  test) had dispatched the work and was running `sleep 45` before polling, so the request
  waited. The skill now says to end the turn and why. Task 10 changes the test to a real
  goal, an Opus supervisor and its own first idle.
- Live Codex supervisor case: Codex asked a human before running `supervision_workers`.
  Codex prompts for any MCP tool without annotations and ours have none, so a Codex
  supervisor would interrupt the human on every `approve`. There is no Codex supervisor in
  the real record. Read-only tools get their annotation (task 10). Whether the plugin lets
  Codex run the acting tools without a prompt is with Brian.
- Brian answered "yes!" to shipping Codex pre-approval of the supervision tools. Decision
  recorded, implementation in Codex task 11.
- Task 10 returned: a human goal, an Opus supervisor, first idle as the end of setup, and
  screens printed on failure. Only three tools are truly read-only: `inspect` and `tail`
  can retire a vanished worker. Not yet run live.
- Task 11 returned: Codex pre-approval shipped in `codex-mcp.json`, with a tested way to
  turn it off, and the 2026-12-04 and 2026-12-06 documents match the restart notice.
- The reviewer confirmed its four findings fixed and found five new problems in the fixes.
  Sent as task 12. The worst: a top-level `anyOf` in the `approve` tool, which the
  Anthropic API has rejected in the past, in a server loaded by every Claude session.
- Task 9 code on PostgreSQL: 877 passed. Three live helper cases failed at setup on the
  fault below.
- `supervision-ctl register` runs `tmux` in the client. Antigravity's sandbox cannot see a
  Homebrew `tmux`, so it fails there, in 0.26.0 too. Found in a real session of 2026-12-17:
  `sed -n '3370p;3375p' /home/brian/.gemini/antigravity-cli/brain/06151a3c-96b9-4774-8652-8e7d2a90b289/.system_generated/logs/transcript.jsonl`.
  After a restart the supervisor could not register and said it was not being pinged. The
  daemon will observe the pane instead (added to task 12).
- Live one-approve run on task 10: four failures, none at the approval. Two were this fault,
  one a Claude worker in auto mode that never asked, one a supervisor that dispatched the
  work before the test began measuring.
- Codex is using helpers for task 12 at Brian's request.
- Task 12 returned: the five faults fixed, `register` observes the pane in the daemon, and
  the test faults corrected. Four helpers, one per set of files, and the last found a race
  between an answer and a late wake. 3707 passed offline. 33 failures came from an
  environment variable and passed without it. Read in full by the coordinator. Live and
  PostgreSQL runs owed.
- Outcome 9 committed locally (`06eeb1fa`) and merged with `main` at 0.26.1 (`2c30e631`).
  Seven conflicts, each resolved to the branch. Of 642 lines 0.26.1 added, six are gone,
  each replaced by a stricter one. The commit hook's offline suite passed on the merge.
- Requirement 14 on Codex (Sol, xhigh), one run on the made-up project: passed. It found
  both requests the plan omitted, put the one that had caused wrong returns first, dropped
  the refactor nobody asked for, and gave Sam a plain account with one question.
- Requirement 14 on Antigravity did not run. On the installed 0.26.1 a spawned Antigravity
  worker cannot register ("No such file or directory: 'tmux'"), and the dispatch stayed
  undelivered. Repeat it on the fixed version.
- The reviewer confirmed the five fixes and found two Antigravity gaps. A covered call whose
  dialog the daemon never sees wakes no one. A new call that reuses an answered call id would
  be silenced (no real id has been seen yet, so whether ids repeat is unknown). The real
  record holds 714 Antigravity stop events and no Antigravity permission request.
- Task 13 (read-only) returned. An ordinary restart leaves presences in place, so a
  supervisor can bind again. An idle Antigravity supervisor gets the restart notice only on
  its next turn, because its token lives in daemon memory. A worker whose registration
  ended while its pane stayed open would be told, wrongly, that the pane is gone.
- Outcome 4's plan was measured again on this tree. It is stale in nine places, and the six
  mandate checks disagree on points that need Brian's ruling before outcome 4 starts.
- Live run on `06eeb1fa`: 4 passed, 5 failed. Passed: the restart notice with `new`, and
  three of the four helper tests. Antigravity registers from its sandbox. Codex
  supervisors approved one and then two requests and the workers finished, but the push to
  a busy supervisor failed and the observer saw no wake, so this proves nothing about one
  wake. The Antigravity supervisor was never woken. The Claude supervisor stopped to ask a
  human about its own command. One helper declined the test's task. An Opus worker is
  diagnosing these in the separate checkout. Codex has task 14 (the confirmed faults).
- Task 14 returned and was read in full. Accepted: occurrence identity for repeated
  Antigravity ids, the open-pane restart notice, the compaction Stop, hook registration
  through the daemon, one version owner. 3760 passed offline. Sent back: the three-second
  wake also fires for "no opinion" calls that never prompt. In the December approver logs
  296 of 1,600 paired no-opinion calls ran past three seconds, against 994 of 1,012
  explicit asks.
- At Brian's request, left two asks in the approver repository
  (`docs/handoffs/2026-12-17-asks-from-supervision.md`): review `125f352`, and pin the
  supervision tools again once 0.27.0 is installed, since the pins match on content.
- Brian gave the release go-ahead for 0.27.0 ahead of the final live run: "go for it,
  release it and I'll run the proper install with plugin-refresh" (session transcript
  `e81260cb-320a-4fd6-8587-88e19943848f.jsonl`, line 9462). The coordinator releases once
  the live checks pass. Brian installs.
- Brian asked that his `plugin-refresh` command cover the whole install ("go make sure it
  *does* cover all of it"). Today it skips the standalone supervision tools, the
  permission-queue environment and the service restart. An Opus worker is extending it in a
  scratch clone. It must not restart the service while supervision links are live.
- Task 14's correction was read. Only an explicit `force_ask` wakes on timeout. Other
  Antigravity calls wake only when their prompt is seen, however late. Supervised Claude
  workers start in `acceptEdits`. 3773 passed offline. The coordinator's log figures above
  were mostly from a path that never reaches the daemon as "no opinion" (Codex's finding).
  One fault sent back: an unexpected error would have ended the only watcher for good.
- `2c5cc519` commits task 14 after the full offline suite passed.
- The live diagnosis and a code reading found why an idle supervisor can sit beside a waiting
  worker. Each wake is stored but pushed once. A busy Codex supervisor refuses it, and the
  daemon then treats that supervisor as unreachable. Brian: "how do we not have proper
  message buffers?!" Task 15 makes the stored events a queue that is drained. It blocks 0.27.0.
- `plugin-refresh` now covers the standalone tools, the permission-queue environment, the
  database upgrade, the restart and a health check (patch in `/tmp/plugin-refresh-work/`,
  against sync commit `a0545eb`). The coordinator read it. It refuses to restart while links
  are live. The real restart path has only been run with fakes. permission-queue's `uv.lock`
  must be committed at 0.27.0 first.
- Task 15 was read in full and probed (`/tmp/queue_probe.py`). The single queue is accepted.
  Four measured faults went back: a lost reply could still strand a supervisor, one stuck item
  delayed other workers' messages (7.5 s measured, 30 s possible), a busy supervisor was polled
  twice a second, and `doctor` kept reporting a failure after it stopped mattering.
- A read-only count of the real record found one old waiting message that a first start on
  0.27.0 would send: today's failed review, for the Antigravity session in pane `%203`.
- Live diagnosis finished. The Claude supervisor
  and helper file-move cases were test faults. Each passed one live run once repaired. The
  Antigravity supervisor case found a second product fault: the daemon never subscribes to a
  Codex worker that was bound before its first turn and then started from its own pane, so its
  request is never seen. The coordinator confirmed it in `adapters/codex.py`. Task 16 covers it.
- Task 15 accepted. The coordinator's probe, before and after: busy attempts in 5 s 10 to 4,
  a new event behind a failing one 7.5 s to 0.1 s, a stale failure in `doctor` 1 to 0, and a
  lost reply now sent again.
- Task 16 accepted after reading the whole diff. The reader retries its subscription when its
  thread's status changes, and about once a second otherwise. A `send` now reports the lasting
  subscription, where it used to report a connection that closed as it returned. The repaired
  live tests are merged without weakening an assertion.
- The PostgreSQL contract tests take about 0.3 s each when run alone. A live run that looked
  slow had started at 16:17, not 16:00, and then shared the machine with the full suite the
  coordinator was running for a commit. One contract test read the result before the delivery
  thread had sent the wake (0.02 s later). It now waits for the wake.
- Live on `e5b8a757`: both Codex supervisor cases failed. In the one-worker case every wake
  arrived, but the test gave the supervisor no skill and an unclear path, so it polled inside
  its turn. The test now names `$supervising-codex`, as the human does, and the full path. On
  `8d223d3b` with that change the one-worker case passed (62 s): one wake, one approve, idle.
- Live on `8d223d3b`: the two-worker case passed (66 s) and so did the Claude supervisor (47 s).
  The Antigravity supervisor now gets its wake, but it read the human's installed 0.26 skill
  and ran `workers` and `inspect` as that version asks. The restart case never began, because
  the test's model did not give the ready reply. Both tests were corrected and are rerunning.
- A fresh reviewer (Opus, read-only, `2c30e631..8d223d3b`) found two ways a wake could be marked
  delivered without anyone receiving it. The coordinator reproduced the first. Task 17 covers
  both. An index for the waiting-wakes query needs a migration, so it waits for a later release.
- The corrected Antigravity supervisor case passed live on `8d223d3b` (109 s) and so did the
  restart case (17 s). Each of the five supervisor cases has now passed once on that code.
  They must be run again after task 17.
- Eight more live tests passed on `8d223d3b`: Codex permission replay, Codex helper approvals,
  the Antigravity approval and wake cases, the worker list, `doctor`, retire and the orphan
  sweep after a restart.
- Task 17 accepted. A waiting request is retired only when its resolution or its turn's end was
  seen, and a Stop claims one batch inside the hooks' own timeout. The coordinator read the
  whole diff, ran the reviewer's two proofs again and ran the PostgreSQL tests (443 passed).
  Known gap: if a request is answered and its turn ends while the daemon is disconnected, its
  row stays undelivered until the link is retired. Nobody is woken for it.
- Final live round on `88942090`, 17:05 to 17:31: 16 of 19 tests passed, including one wake and
  one `approve` with Codex and Antigravity supervisors, two workers, the restart and helper
  approvals. Three failed. Claude supervisor: it got one wake and approved once, then stopped
  at a manual prompt for its own file check. Supervisor-launch and bound-review cases: Claude
  supervisors stopped at the same kind of prompt, and the step that let a Codex supervisor ask
  to leave its sandbox had been removed in `06eeb1fa`. Both are test set-up. The test's Claude
  supervisor now runs in auto mode and the Codex step is back.
- Reruns with the test set-up repaired: all nine supervisor and worker pairings passed, so did
  all six bound reviews and four more review and timeout cases.
- The Claude supervisor still broke the one-`approve` rule in four of four reruns. It approved
  once, then looked the worker up (`list_workers` once, `tail_edge` three times), with the
  skill named in three of them. `approve` never says that the worker's Stop will wake the
  supervisor. Task 18 adds that. The release waits for it.
- The first return recorded for task 17 carries a placeholder checksum that the coordinator
  typed. The second return for the same work has the real one.
- Task 18 read in full and accepted: `approve` returns `what_next` as its last field. The
  coordinator put back the advice to steer a worker after a decline, because a Codex decline
  carries no reason. The first return recorded for task 18 also lacks a real checksum
  (`PENDING`). The second has it.
- Live with `what_next`: Claude supervisor passed three of three, Codex, Antigravity and the
  restart passed. The two-worker case passed two of three. In the failed run both approvals
  were right, then the supervisor read each finished worker's result twice, where the test
  allows one read. The test was left as it is. Codex helper approvals, the permission replay
  and the Antigravity approval case passed again.
- Release 0.27.0 prepared: version files, lock, changelog and package validation.
- 0.27.0 published on 2026-12-17: `main` and `origin/main` at `81e2c6fa`. permission-queue's
  lock records it (`5007080`, no remote). The `plugin-refresh` that also installs the
  standalone tools and restarts the service is in place, and committed locally in the sync
  repository (`af6bc61`, not pushed). Its restart path has not yet run for real.
- 0.27.0 installed by Brian on 2026-12-17 with `plugin-refresh`; its restart path worked.
- First live use: the daemon refused a supervisor's authority over a disposable PostgreSQL
  test because the command read `/proc/loadavg`. Brian ruled that the supervisor judges such
  commands (task 19, 0.27.1). Evidence: 415 PostgreSQL tests, the full offline suite, and
  three of three live runs with an Antigravity supervisor and a Codex worker.
- Known gap: requests for extra network or wider sandbox access still go to the human, and
  the stored event does not record that a request was one, so its frequency is unknown.

## 2026-12-22: refreshed outcome 4 checked and approved

- Review and approval are recorded in the
  [worklog of the plan outside supervision](../2026-12-22-refactor-outside-supervision/worklog.md).
  Approval lifted the mandate-validation stop and accepted piece 7's grant table and piece 1's
  lint-rule entries.

## 2026-12-24: 0.30.1 deployed

- With Brian's go-ahead the service stopped at 09:41 and started on 0.30.1 at 09:47. `main`
  and GitHub are at `ae6ad8b9`, permission-queue's lock at `c107490`. `supervision-ctl doctor`
  reported no failure.

## 2026-12-24: outcome 4, piece 1

- Implemented by Codex, read and accepted by the coordinator. Five test files, no package
  file changed. The plan's counts all held: 7,305, 3,729, 1,059 and 1,048 lines, 37 private
  accesses, and 65 and 23 lint findings, of which 38 and 2 stay.
- Each guard failed on a deliberate breach in a scratch copy of the package and passed once
  it was undone: a renamed `main` keyword, one line added to `service.py`, three kinds of
  private access, an extra attribute through all four ways of building the daemon, a
  six-argument function, and a comparison with 777. A listed file cut to 1,000 lines failed
  too, as an entry no longer needed.
- Baseline: 988 supervision tests pass offline, 371 are skipped because they need a live run,
  and four fail as expected (the construction guard). permission-queue: 289 pass against this worktree. The wire
  contract is the same as on `main`.
- Branch coverage, 2,476 of 3,198 (77%). By module: `service.py` 83%, `adapters/codex.py` 73%,
  `adapters/agy.py` 75%, `adapters/claude.py` 82%, `delivery.py` 71%, `daemon.py` 84%,
  `mcp_server.py` 80%, `cli.py` 87%, `review_pass.py` 82%, `process_owner.py` 77%,
  `tmux.py` 88%, `client.py` 64%, `protocol.py` 63%, `schema.py` 45%, `codexw.py` 3%,
  `legacy_classifier.py` 14%.

## 2026-12-24 and 2026-12-25: outcome 4 built and checked

- **Pieces 1 to 8 are in**, on 0.30.2 and the dependency round. The package went from 27
  modules to 56. `service.py` had 7,297 lines and has 396. It builds the parts and joins them.
  `adapters/codex.py` had 3,729 and has 963. No module is over 1,000 lines, and the guard
  tests hold without an exception. The
  [guide](../../../plugins/denubis-external-agents/docs/how-supervision-works.md#where-to-look-in-the-supervision-package)
  says which module answers which question.
- **How each piece was checked.** Codex wrote it. The coordinator read every patch whole. A
  script compared each moved body with its earlier version. Each commit went through the whole
  commit check. On the last piece: 1,341 tests passed offline, 448 against PostgreSQL, 289 in
  permission-queue against this worktree, and the wire contract differs only in the setting
  that piece 5b added and the raw options that were taken out.
- **Piece 5b, workers in other windows**, brought migration 5: each worker's own window. A
  rehearsal on a copy of the live record without any message text kept all 49 links.
- **Faults found on the way and repaired**, each in a commit of its own:
  - A review copied ignored files, `.env` among them, when Git could not read the repository
    (`252d78e1`). In the installed version since `4aa5c1b6`.
  - A wake whose reply arrived in two parts was lost (`1caf9343`).
  - Other tools of the MCP server waited while one long call ran (`461c2891`).
  - A tmux slower than 0.4 seconds failed commands and delayed wakes. Both now wait two
    seconds, and only the hooks' own requests keep the short limit (`ff3881a3`).
  - Raw options reached a worker's program (`57b35b18`, `e134c1af`).
- **Two fresh checkers compared the split with what was there before.** One found no change of
  behaviour in the programs, workers and reviews. The other proved one fault, from piece 8: the
  approver's answer was lost when a tool call held text that UTF-8 cannot carry (`9077562f`). It
  also found an outdated instruction on compaction and two parts that still reached back into
  the service for the tests' sake (`06df1fa7`).
- **The tests were tested too.** That checker broke the code in 37 places, one at a time, and ran
  the suite: 31 breaks failed a test. Tests hold the other six since then: two answers of the
  tool server that must not run into each other (`bdd50130`), and, in `0f82589a`, the keys that
  only the service may write, a link into another window without a proper yes, a plain shell as
  supervisor, and a health check that must leave a stored token alone.
- **Live tests.** Twelve that never typed into a terminal passed on the finished split. The
  others typed their prompts and answers. They now use what each program offers (`3ff36e2f`),
  so an agent may run them. In the full run 38 passed and 2 failed, and both passed when they ran
  again: one was a race in the test, since repaired, and in the other the supervising model
  looked its worker up once more than the test allows, as on 17 December. One case still needs a
  person's key, because Antigravity takes its human's answer only in its own pane:
  `DENUBIS_LIVE_KEYS=1` with `test_live_supervision_agy_native_approval_bridge`.
- Known gaps, without a recorded use: two cleanups of one Codex endpoint at the same moment can
  both stop its server, as before the split; a stopped service abandons an Antigravity compaction.
