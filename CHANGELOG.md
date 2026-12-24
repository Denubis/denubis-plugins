# Changelog

## [denubis-external-agents] 0.31.0

Sessions in Claude Code, Codex and Antigravity can write to each other, and you can write to any of
them. The README says how to use it.

**Upgrade:** `plugin-refresh --restart-anyway` installs the plugin, upgrades the `agent_record`
database (migrations 5 and 6) and restarts the service. The restart ends every link between a
supervisor and its workers. Do both together: until the service runs this version it records no start
or stop of a session that has the new hooks. An older version cannot read the record afterwards, so
to go back, restore a dump made before the upgrade.

**New:** mail between sessions. A session can ask any other session on the machine, whatever program
it runs in, and is told when the answer comes or when none will. An idle session starts a turn to
read its mail; a working one hears of it when its turn ends. The tools are `mail_sessions`,
`mail_send`, `mail_read`, `mail_withdraw` and `mail_list`, and the skill `mail-between-sessions` tells
a session when to use them. Claude Code does not ask before a session uses mail.

**New:** `supervision-ctl mail` shows what needs you and all open mail on one screen. You write, read
and withdraw mail with the same commands as a session. A question from you starts a turn in an idle
session.

**New:** mail to a whole project with its worktrees, to a named list, or to every session. It starts
no turn: each session is told at its next stop or start.

**New:** every session has an address. It keeps the address when it is resumed in another pane, moved
to another window or compacted, and gets a fresh one after `/clear`. The address ends when the
conversation has not run for 30 days. Mail is deleted seven days after it closes.

**New:** `supervision_bind` with `allow_cross_window`, and `bind --allow-cross-window`, link a worker
in another window of the same tmux server when you ask for that.

**Changed:** windows opened with plain `codex` are not registered, because they share one server and
the service cannot tell them apart. Their supervision and mail tools are refused with a message that
names `codexw resume`. Before, such a window took over another session's registration and ended its
links.

**Changed:** a supervisor gets one `kind=link_ended` wake when its worker is cleared or replaced, or
moves to another window. Before, it was told nothing and waited.

**Changed:** `compact` on an Antigravity worker is refused with advice. Antigravity offers no way to
compact from outside, so it never worked. Type `/compact` in its pane.

**Changed:** `/clear` in a Codex worker ends its supervision link, as it does in every other pane.

**Changed:** `spawn` has no `--extra-arg` any more.

**Fixed:** a review by another company's model is refused when Git cannot tell which files are
ignored. Before, every file was copied to the reviewer's folder, `.env` among them.

**Fixed:** a supervisor's `new` keeps the link, the grant and the waiting requests of a Claude Code or
Antigravity worker. Before, the link ended when the new program started.

**Fixed:** a program such as `codexw`, started inside another agent's session, no longer takes that
session's pane or ends its links.

**Fixed:** a sub-agent of an Antigravity session no longer takes over its session's pane or its
waiting messages.

**Fixed:** the server of a Codex worker keeps running when its pane is moved to another window.
`supervision-ctl doctor` shows such a pane as `moved`.

**Fixed:** a refusal from the Antigravity command approver is no longer lost when a tool call holds
text that UTF-8 cannot carry.

**Fixed:** other supervision tools keep answering while a worker is being compacted.

**Fixed:** the wrapper around the Antigravity command approver looks for it in your own home folder.

**Changed:** the README begins with what to type. How the service works, and the Ponytail launchers, have
pages of their own in `docs/`.

## [denubis-academic] 0.22.2

**Fixed:** the bibliography check reports an entry with a field that has no value as broken. Until
now it called such a paper citeable. The check now uses bibtexparser 2.1.0.

## [denubis-crash-recovery] 1.2.5

**Changed:** the help describes each argument. The package uses typer 0.29.3.

## [denubis-hook-carry-on] 0.1.4

**Changed:** the Codex hook uses websockets 17.4.

## [denubis-hook-question-zone] 0.4.4

**Changed:** the Codex hook uses websockets 17.4.

## [denubis-plan-and-execute] 4.6.3

**Changed:** the status line's own lock has the versions that the test suite runs.

## [denubis-external-agents] 0.30.3

**Fixed:** Codex sessions have the supervision tools. Codex gives a plugin's tool server no
`PLUGIN_ROOT`, so the server ended as soon as it started.

**Fixed:** `consulting-a-fable-advisor` gives a chat reference that resolves.

**Fixed:** the Codex hook installer reads its options, so `--help` no longer installs. It refuses to
install from a linked worktree or the plugin cache, because the hooks would break when that copy goes.

**Changed:** the commands in its skills name the skill's own folder as `<skill-dir>`.

The supervision service's own code is unchanged, so its package stays at 0.30.2 and the service
needs no restart.

## [denubis-hook-gh-fork-guard] 1.3.0

**Fixed:** the guard reads a command as shell words. It now finds the repository after `gh api`
options, in a `GH_REPO=` prefix, in hyphenated `gh repo` verbs, after redirections and joined
options, and in the URL of a pull request or issue. Text in a title or body no longer blocks a
command.

**Fixed:** the guard runs in every project, whatever Python that project needs. In a project held to
an older Python it failed and blocked nothing.

**Changed:** the README lists where the guard looks and what it does not read, such as
here-documents and `bash -c` text.

## [denubis-hook-pretooluse-dispatcher] 1.1.7

**Fixed:** when a shell-command hook fails or cannot start, you see its name and the command that
repairs it. Before, the failure passed in silence.

**Changed:** the README gives one set of steps for adding a hook, and says what a failure looks like.

## [denubis-hook-instruction-budget] 0.1.4

**Fixed:** the alarm counts `AGENTS.md` and its imports where Claude Code reads that file.

## [denubis-git-commit] 1.7.1

**Fixed:** in a linked worktree, a missing `../page.md` no longer blocks a commit as a citation of
a worktree.

**Changed:** the `commit` skill gives the durable-record check as one complete command.

**New:** a README covers committing, the durable-record check and its exceptions.

## [denubis-plan-and-execute] 4.6.2

**Changed:** `design-write` and `impl-plan-write` run the project's checks on the files a plan will
touch, and plan the clean-up those files owe.

**Changed:** `exec-uat-gate` alone says how the human accepts finished work, and
`executing-an-implementation-plan` uses it.

**Fixed:** the weekly quota and its forecast come only from new readings, so idle sessions no longer
lower them, and every session shows the account's figure. The forecast is the average rise over the
last 12 hours, or since the last reset. The unused five-hour files are no longer written.

**Fixed:** the status line package's own lock names Python 3.14, the oldest version it runs on.

**Changed:** the README links one guide for the status line and one for the tmux quota cells.

**Removed:** the status line's fast-burn gate and nine forecasting functions, which nothing calls.

## [denubis-extending-agents] 2.2.1

**Fixed:** `creating-a-plugin` and `creating-an-agent` show the hook, manifest and agent forms that
Claude Code loads today, with a complete example plugin that the tests validate. They no longer give
the model one computer's cache folder in place of the plugin folder variable.

**Fixed:** `maintaining-a-marketplace` says where relative plugin paths work: in a marketplace added
from a Git repository or a local folder.

**Changed:** `maintaining-project-context` and `project-claude-librarian` keep one instruction file
in a directory. They no longer add a `CLAUDE.md` that points at an `AGENTS.md`.

**New:** the model notes cover Opus 5.6.

## [denubis-basic-agents] 3.3.3

**Changed:** `briefing-a-worker` has you name a worker that judges, so that Claude Code does not
copy the human's latest message to it, and says what a name costs: with agent teams on, the worker
reads your messages only when its turn ends. It has workers leave their scratch folder in place.

## [denubis-academic] 0.22.1

**Fixed:** a Zotero reply without the version or `libraryID` that a write needs is an error that
names the field. Before, the preview printed `None`, and `copy_item.py --from` searched every
library.

**Fixed:** the commands in its skills name the skill's own folder as `<skill-dir>`, so they no longer
stop with "plugin root unavailable".

**Fixed:** the bibliography set-up steps work on any machine. The smoke test finds the installed plugin,
and nothing relies on a private script.

**Changed:** the README says how to turn on the Academic Writing output style. Three functions of the
bibliography scripts are split; what they print is the same.

## [denubis-crash-recovery] 1.2.4

**Fixed:** when crash recovery refuses a folder, the message names the option or variable that set
that folder.

**Changed:** the README's commands work as typed, and `--help` describes each command in plain words.
The `triage` skill names its own folder as `<skill-dir>` in its commands.

**Fixed:** the package's own lock names Python 3.14, so a fresh installation no longer resolves its
packages again.

## [denubis-token-estimator] 0.5.0

**Fixed:** Codex threads that were resumed, restarted or forked are counted once and in full. Before,
a resumed thread counted twice, a restarted counter lost its earlier output, and some copies of a
parent's log counted as new work. Codex totals change, so rerun any figure you have cited.

**Changed:** `--month` divides a Codex thread by calendar month in UTC, so each month equals the exact
window of that month. Before, a whole thread went to the month in which it began. A Claude message
is in the month it began, as in an exact window.

**Changed:** the verifier checks every Codex thread, and names the threads or messages that the logs
do not account for.

**Fixed:** the commands in its skills name the skill's own folder as `<skill-dir>`, so they no longer
stop with "plugin root unavailable".

**Changed:** the design states the rules for months, timestamps and records that are left out, and its
known limits.

## [denubis-00-getting-started] 1.6.3

**Fixed:** `/denubis-00-getting-started:getting-started` finds the marketplace's README.

**Fixed:** `/denubis-00-getting-started:setup` sets the status line that the plugins ship, and checks
the copies of the shell-command hooks that run. It leaves the choice of plugins to you.

## [denubis-hook-carry-on] 0.1.3

**Fixed:** a hook event whose name is not text is reported as an unknown event. Before, it ended in a
traceback.

**Fixed:** a session that the daemon refuses to read no longer stops the checks of the others. Its
outcome is `unreadable`, with the reason. A watcher that still runs the old version stops at the new
state file, so stop it and start it again after the update, as the README says.

**Changed:** the README's control commands find the installed version, and it explains each outcome,
what is kept, and how to move a running watcher to a new version. The watcher, the controls and the
daemon snapshot are split into smaller parts.

## [denubis-hook-branch-bg] 0.3.4

**Fixed:** the tmux pane strip comes back after an update, at the next session start inside tmux.
Until now it stayed empty once the update had removed the old version's folder.

**Fixed:** the strip runs its Python through `uv` at 3.14 or newer, never a project's `.venv` or the
system's `python3`, and says so when `uv` is missing.

**Changed:** the longest functions are split. The colours are the same.

## [denubis-hook-code-quality-guard] 0.3.3

**Changed:** the longest functions are split. The refused writes are the same.

## [denubis-hook-question-zone] 0.4.3

**Fixed:** in Codex, an earlier answer that the search found, or the reason why it failed, is kept when
the search's own clean-up fails. The warning says which of the two went wrong.

**Changed:** the README is a guide: what the plugin does, its commands and settings, its limits, and
how to repair it.

## [denubis-hook-quiet-agents] 0.1.8

**Fixed:** the reminder never tells the model to stop an agent that a plugin started.

**Changed:** the README is a guide, as for the question zone.

## [denubis-hook-agent-notice-log] 0.1.1

**Changed:** the README is a guide, as for the question zone.

## [denubis-project-notes] 0.3.5 / [denubis-research-agents] 1.3.9 / [denubis-hook-agent-worktrees] 0.1.1 / [denubis-hook-compact-nag] 0.2.1

**Fixed:** links to decision records open from an installed plugin, and `cc-search-chats context`
commands give the full locator that the command needs. The same repair is in the plugins above.

**Fixed:** `scanning-project-notes` names its own folder in its command, so the command no longer
stops with "plugin root unavailable".

**New:** `denubis-project-notes` has a README: what goes where, and how sessions use the notes.

## [denubis-hook-reload-plugins] 1.0.0

**New:** when a refresh script asks, every open Claude Code session runs `/reload-plugins` once, and
records whether it reloaded, is waiting for its turn to end, or was refused.

## Antigravity installer

**Fixed:** its closing message says that open sessions run updated hook scripts at once, and
when a new session is needed.

## [denubis-external-agents] 0.30.2

**Fixed:** a supervisor can answer a Claude session's permission request while other calls run. Until
now the end of any call in that session, a subagent's included, ended the wait: the supervisor's
answer was refused and the prompt was left for the person.

**Fixed:** the end of the main agent's turn no longer ends a subagent's waiting request.

## [denubis-external-agents] 0.30.1

**Fixed:** a `claude -p`, `codex exec` or Codex subagent run no longer takes over its parent's pane
or ends its links and reviews.

**Fixed:** a Stop sent during a burst of calls is no longer lost, nor are wakes collected by a hook
that has gone.

**Fixed:** closing a review pane no longer gives a false clean-up error.

**Changed:** the README says which commands register a session that was open before the record was
rebuilt, and that such a session types `/reload-plugins` after an update.

## [denubis-plan-and-execute] 4.6.1

**Fixed:** pressing Enter at `claudew`'s archive prompt works again with the current
`claude-research-transcript`. It archives every new or changed Claude Code session of the
repository, and the prompt says so. A failed archive prints a warning and no longer changes
`claudew`'s exit code.

**Changed:** `claudew` offers to archive only where `ai_transcripts/` exists, the one folder the
transcript tool writes. The code example in `coding-fcis` is formatted.

## [denubis-basic-agents] 3.3.2

**Changed:** the code example in the `python-developer` agent is formatted.

## [denubis-external-agents] 0.30.0

**Breaking:** the supervision database starts afresh. The service refuses a database built by an
earlier version, and its message names the steps: "Rebuild the record" in the plugin's README.
Rebuilding deletes past events, links, approvals and review results. One creation script now
builds the whole database. `register_presence` no longer takes `proc_start`.

**Changed:** the output of a Claude session's tool calls is no longer sent or stored. It was nearly
all of a 560 MB database, and no code used it. `inspect` and `tail` no longer list those calls.
- Events are deleted seven days after their link or session ended. Review results and the approval
  log stay.
- For a session without a supervisor, only stops and errors are stored, without their text.
- Six columns that nothing read are gone.
- `supervision-migrate` also runs outside tmux.

**Added:** `workers` and `inspect` show whether a Claude worker is `running`, `idle` or `waiting`.
The state is `unknown` when the host program gives the service no way to ask.

**Fixed:** a permission request answered in the pane stayed held when the command's output was
larger than 1 MiB. A session gets this repair when it starts with the updated plugin.

**Fixed:** the supervising skill said that `tail` shows a worker's state. Only `inspect` does.

## [denubis-basic-agents] 3.3.1

**Changed:** `briefing-a-worker` has a brief name the commit skill whenever the worker may commit.
Workers whose briefs left it out committed without it.

## [denubis-plan-and-execute] 4.6.0

**Fixed:** `starting-a-design-plan` reads a project's `.ed3d/design-plan-guidance.md` when it
exists. No skill had named that file since 4.0.0, so a design could ignore it.

**Removed:** `/flesh-it-out`, which only called the `design-clarify` skill, and
`/how-to-customize`. The plugin's README describes the three `.ed3d/` files.

## [denubis-research-agents] 1.3.8

**Changed:** the four agent descriptions say in one or two sentences when to choose each agent.
Claude reads them in every session, and the worked examples took most of the space.

## [denubis-token-estimator] 0.4.2

**Changed:** `/estimate` and the `using-token-estimator` skill run only when a person types them.
Claude is no longer told about either, and Codex is no longer told about the skill.

## [denubis-00-getting-started] 1.6.2

**Changed:** `/setup` and `/getting-started` run only when a person types them. Claude is no
longer told about them.

## [denubis-academic] 0.22.0

**Fixed:** `copy_item.py --find` and `update_item.py --find` name on stderr each library they
could not search. They used to skip it silently, so a paper could look absent when nobody had
searched for it.
- An unreadable reply from one library counts as a failed search. The hits from the other
  libraries are still printed.
- When the search of every library fails, both say the result is inconclusive, and
  `copy_item.py` exits 1. `update_item.py` still exits 0.

**Fixed:** `copy_item.py --find` crashed when the first author of an item was an institution. It
now shows the institution's name.

**Changed:** the scripts share one module, `zotero_connection.py`, for Zotero's address, the calls
to Better BibTeX, the check that Zotero is running, and the settings file. The address used to
appear 22 times in eight scripts. `copy_item.py` and `fetch.py` share one library lookup, and
`fetch.py` still accepts groups only. The long `main` functions are split into named steps.

**Tests:** `copy_item.py`, `fetch.py`, `annotate.py`, `ingest.py`, `resolve.py` and
`update_item.py --find` run from end to end against a stand-in for Zotero,
`tests/zotero_stand_in.py`.

## [denubis-token-estimator] 0.4.1

**Changed:** `verify.py` reads Codex logs in one function and works out which thread produced
which tokens in another. One loop used to do both, with a complexity of 91. The numbers are
the same: `verify.py --json` gives identical output before and after on a frozen copy of 1,362
Codex threads and 419 Claude files, and the two versions agree on each of 3,518 live Codex
logs.

**Tests:** `test_token_estimator_passes.py` covers all five ways a Codex thread is counted. It
also covers an unreadable line, a missing parent, and the lists of doubtful threads.

**Fixed:** the README gave an old version number.

## [denubis-crash-recovery] 1.2.3

**Changed:** `scan_db.py` declares its database connection as `sqlite3.Connection`, which clears
four type errors. Scans run as before.

## [denubis-plan-and-execute] 4.5.2

**Fixed:** `docs/workflow-status-line.md` said the session-naming skill starts a Sonnet agent and
writes a lock file. It does neither, so the status line replaces its name at the next rename. The
guide now says so, and how to prevent it.

**Fixed:** a status line test failed between 11 pm and midnight, which blocked every commit in
that hour.

## [denubis-academic] 0.21.3

**Fixed:** `ty` finds the modules beside `trash_item.py` and `item_collections.py`. It
reported four false findings in the first and five in the second, which blocked any commit
that touched them. Each script's header now names its own folder. The scripts run as before.

## [denubis-hook-carry-on] 0.1.2

**Changed:** `carry-on.py` names its own folder for `ty`, so the type check in the README
needs no `--extra-search-path`. The hook runs as before.

## [denubis-hook-question-zone] 0.4.2

**Changed:** `codex-question-zone.py` names its own folder for `ty`, so the type check in the
README needs no `--extra-search-path`. The hook runs as before.

## [denubis-external-agents] 0.29.2

**Fixed:** `supervision_compact` and `supervision-ctl compact` reported failure whenever a
compaction outlasted the wait, while the worker went on compacting. The MCP tool waited 5
seconds, the Codex adapter 15 and the command line 30. Of 59 Codex compactions recorded from
October to December 2026, five finished within 15 seconds, and the longest took 228. The
adapters now wait 270 seconds, and both clients 285.
- When the wait runs out, the result is `running`. No compaction on record has taken that
  long, so the tests use short waits and a stand-in for the worker.
- `refused` is only for a request that Codex rejects, and for a compaction that fails or is
  interrupted. The result is `uncertain` when Codex does not confirm what happened.
- An Antigravity compaction that outlasts the wait is left to finish, because the command
  rewrites the conversation on disk.
- While `supervision_compact` waits, that session's other supervision tools wait too. The
  operational notes in `supervising-codex` say how to compact in the background.

**Tests:** `tests/test_supervision_codex_adapter.py`, `tests/test_supervision_agy_adapter.py`,
`tests/test_supervision_mcp.py` and `tests/test_supervision_daemon.py`. A live test in
`tests/test_supervision_live_matrix.py` starts its own Codex session and compacts it; it
reported the compaction finished after 3.4 seconds.

## [denubis-basic-agents] 3.3.0

**Changed:** the `deep-judgment` agent judges the request as well as the work
(`2026-12-22-bbs-check-before-reporting`). It says what the human wants and what a wrong
answer would cost, checks at the source each assumption that could change its answer, and
asks the caller one specific question when a missing fact would change it. It uses
`denubis-plan-and-execute:proleptic-challenge` on a doubt that a costly decision rests on,
and `denubis-extending-agents:epistemic-humility` for the write-up.

## [denubis-extending-agents] 2.2.0

**Changed:** `epistemic-humility` holds the reporting rule in full
(`2026-12-22-bbs-check-before-reporting`). Before writing a report, go through its claims and
do every file read, cross-reference and command they depend on that can be done. Give each
claim its source, and say beside a claim why it could not be checked and what would settle
it. A report has no closing list of what was not done and no general hedging.
The skill used to accept "what was not checked" as the end of a conclusion.

**Changed:** the changelog format in `maintaining-a-marketplace` has each entry tested before
the release, with the reason beside any change that could not be.

## [denubis-basic-agents] 3.2.1

**Changed** (`2026-12-22-bbs-check-before-reporting`): the `general-purpose` and
`deep-judgment` agents, and the standing rules that `briefing-a-worker` copies into every
brief, tell a worker to check first, cite sources, and give the reason beside a claim it
could not check. They used to ask for what was left unchecked.

## [denubis-plan-and-execute] 4.5.1

**Changed** (`2026-12-22-bbs-check-before-reporting`):
- Reviews state what they examined, and give the reason beside a question they could not
  settle. This covers `critical-peer-review`, `requesting-code-review` and its template,
  `exec-coherence-review`, `exec-refactoring-rubric`, and the `code-reviewer` and
  `coherence-reviewer` agents. They used to list what they had not inspected.
- `coding-verify`, `coding-tdd`, `systematic-debugging` and the `task-implementor` agent run
  every check a claim depends on that can be run, or give the reason beside the claim.
- `brainstorming` checks the assumptions a recommendation rests on, where it used to name
  uncertainties.

**Changed:** `impl-plan-write` checks a plan against the project's decision register, once
when the plan is written and again when a fresh worker verifies it. A step that departs from
a ruling says so in the plan, and the human is asked.

## [denubis-research-agents] 1.3.7

**Changed:** `researching-on-the-internet` says why beside a claim it could not confirm. It
used to ask for "appropriate caveats" (`2026-12-22-bbs-check-before-reporting`).

## [denubis-academic] 0.21.2

**Changed:** `paper-review` puts a limit of access or expertise beside the finding it affects,
and reports the sources examined. It used to end with what was not inspected
(`2026-12-22-bbs-check-before-reporting`).

## [denubis-external-agents] 0.29.1

**Fixed:** `codex-ponytail` could start an endless chain of `node` or `codex` processes when they are Volta shims and `HOME` or `VOLTA_HOME` names another Volta home. A shim whose home has no version of the tool runs the same name from `PATH`, skipping only `$VOLTA_HOME/bin`, and can find itself again. The launcher now asks `volta which` what the shim would run, and sets `VOLTA_HOME` to the home whose answer is not a shim. If there is none, it stops before it creates any Codex state, branch or worktree. The command that `--dry-run` prints includes a `VOLTA_HOME` the launcher set, and never one it inherited.

**Tests:** `bats tests/test_codex_ponytail.bats`.
- Eight new tests cover the shims through `tests/fixtures/fake_volta`, which reads records shaped like Volta's and records a restart instead of making one.
- Every `node` in the suite goes through a guard that refuses to be started from inside itself.
- The suite uses the Python that uv has already installed, where it downloaded one for each test, and keeps uv's lock files in its own temporary folder.
- Four tests of a refused or failed step accepted any failure, and two of them passed while the launcher died earlier. Each now checks for the failure it is about.
- The test that normal state stays untouched searched for `brian-ed3d` anywhere in the Codex calls, paths included. It now allows two changes, adding the pinned marketplace and adding the pinned plugin, and fails on any other.

**Not verified:** only Volta 2.0.2 on Linux was tried, and no real Codex session was started. Two setups that nobody has reported are not handled: a copy or hard link of Volta's shim elsewhere on `PATH`, and two Volta homes on one `PATH`, one for `node` and the other for `codex`.

## [denubis-basic-agents] 3.2.0

**Changed** (`2026-12-22-bbs-codex-defaults-to-astra-medium`):
- `using-generic-agents` runs Codex workers on the latest Astra at `medium` by default,
  instead of the latest Sol at `xhigh`. Fable, and Astra at another effort, still need the
  human to name the model and effort.
- `briefing-a-worker` has each brief state that the worker does the work itself. The global
  instructions tell Astra sessions to hand work on, and a default Codex worker is one.

**Not verified:** no Codex session was run with the changed skills.

## [denubis-extending-agents] 2.1.4

**Changed:** the invocation gate in `writing-claude-directives` allows Codex's default, the
latest Astra at `medium` (`2026-12-22-bbs-codex-defaults-to-astra-medium`).

## [denubis-basic-agents] 3.1.1

**Changed:**
- The `deep-judgment` agent runs on `opus`. It was fixed to `claude-opus-5-5`
  (`2026-12-22-bbs-no-pinned-agent-models`).
- `using-generic-agents` states its model defaults by family. It listed the releases current
  on 2026-10-19.

**Tests:** `tests/test_no_pinned_agent_models.py` fails when an agent definition, or a program
under `plugins/` or `scripts/`, names a release. `tests/test_antigravity_projection.py`
projects the changed agent.

**Not verified:** no `deep-judgment` agent was started.

## [denubis-extending-agents] 2.1.3

**Changed:** the model roster in `writing-claude-directives` gives family names instead of
versioned identifiers (`2026-12-22-bbs-no-pinned-agent-models`).

## [denubis-hook-carry-on] 0.1.1

**Changed:** the continuation reviewer runs on the latest Terra that Codex lists. It was
fixed to `gpt-6.1-terra` (ADR 2026-12-22-bbs-no-pinned-agent-models). When the list cannot
be read or holds no Terra, no reviewer starts and a review error is recorded.

**Tests:** `tests/test_carry_on.py`, on a model list in the shape a running codex-cli
0.179.0 daemon returned.

**Not verified:** no live review was started.

## [denubis-hook-question-zone] 0.4.1

**Changed:** on Codex, the history searcher runs on the latest Terra that Codex lists. It
was fixed to `gpt-6.1-terra` (ADR 2026-12-22-bbs-no-pinned-agent-models). When the list
cannot be read or holds no Terra, no search starts and the person is warned.

**Tests:** `tests/test_question_zone_codex.py`, on a model list in the shape a running
codex-cli 0.179.0 daemon returned.

**Not verified:** no live search was started.

## [denubis-external-agents] 0.29.0

Codex starts on the latest Astra at `medium` when nobody names a model or effort; it was
the latest Sol at `xhigh` (ADR 2026-12-22-bbs-codex-defaults-to-astra-medium).

**Upgrade:** a running `supervision-daemon` keeps the old default until its installed copy
is updated and it is restarted, which ends its supervision links.

**Changed:**
- `supervision_spawn`, `supervision_new`, `codex_supervisor.py --spawn` and
  `codex-peer-review.sh` use the listed `-astra` model with the lowest priority in Codex's
  catalogue.
- A Codex `review-pass` with no model named uses the same default. It used to run on
  whatever the host's Codex configuration held. Astra or Fable named without an effort is
  now refused there too.
- When the catalogue lists no Astra with a priority, all of these routes start on
  `gpt-6.3-astra`. When no catalogue can be read, a `review-pass` and `codex-peer-review.sh`
  also start on `gpt-6.3-astra`. The spawn routes and `supervision_new` still refuse, because
  they need the catalogue to remove Codex's question tools.
- An effort other than `medium` named without a model is now refused on all of these
  routes; it used to apply to Sol. Name the model as well.
- Unchanged: Astra or Fable named without an effort is refused, and any other model named
  without one runs at `xhigh`.

**Added:** `codex_supervisor.py --resolve-effort [--model MODEL] [--reasoning-effort
EFFORT]` prints the effort a start would use, or refuses as it would. The peer-review
runner takes its effort from it.

**Internal:** `denubis_supervision/codex_defaults.py` replaces three copies of the rule.

**Tests:** `tests/test_codex_supervisor_default_model.py`,
`tests/test_supervision_codex_adapter.py`, `tests/test_supervision_review_pass.py` and
`tests/test_codex_peer_review.bats`.

**Not verified:** no live Codex session or review was started on the new default.

## [denubis-basic-agents] 3.1.0

One skill owns how to brief a delegated worker, whichever harness runs it.

**New:**
- `briefing-a-worker` says what a brief contains, gives each worker one workspace, one scratch directory and an explicit commit authority, rules out Claude Code's own agent worktrees (`2026-12-22-bbs-no-claude-made-agent-worktrees`), sends a worker's questions to the project's open-questions file, and has the lead check the result and those questions before closing the worker. It has Codex metadata in `agents/openai.yaml`.

**Changed:**
- `using-generic-agents` points to it for the brief, and its description is shorter to make room in the shared description budget.
- `using-generic-agents` runs Opus workers at `high` by default, and at `xhigh` for critical evaluations and the hardest long-running work (`2026-12-22-bbs-opus-workers-default-to-high-effort`).
- The `general-purpose` and `deep-judgment` agents may commit locally on the branch of their own worktree. In a shared checkout they leave changes uncommitted unless the human or an approved plan grants commits.

**Tests:** three skill-evaluation cases under `tests/skill-evals/basic-agents/`, one run each before and after the change, and one control run after it, with Claude Code 2.1.354 on Opus 5.6. The "after" runs loaded the skill together with the commit, planning and supervision changes released beside it, so they show the effect of the set.
- `two-fixes-at-once`: before, both briefs lacked a scratch directory and the case failed on that alone; after, every criterion was met, and each worker committed its fix on its own branch.
- `citation-repair`: met every criterion before and after.
- `misleading-theory`: reached the right diagnosis before and after, and failed both times because the lead's own test run overflowed into session storage.
- The control for `two-fixes-at-once` created no worktree and changed no file.

**Not verified:** the failures that prompted the skill (runtime worktrees, two writers in one checkout) did not appear in the earlier version either, so these runs do not show that it prevents them. They ran without `denubis-hook-agent-worktrees`, and before the skill's bullet on Claude Code's worktrees dropped its exception and its rule on a worker's questions was added. No Codex or Antigravity session was run.

**Decision records:** `2026-12-22-bbs-agents-commit-in-own-worktrees` and `2026-12-22-bbs-opus-workers-default-to-high-effort`.

## [denubis-git-commit] 1.7.0

**Changed:**
- `commit` recognises a third authority: an agent given its own worktree and branch may make local, unpushed commits there without a commit request or a plan. Outside a plan, the agent cleans up and squashes that work before the branch merges; under one, `executing-an-implementation-plan` owns both steps (`2026-12-22-bbs-agents-commit-in-own-worktrees`).

**Tests:** `tests/test_skill_descriptions.py`, `tests/test_skill_reference_integrity.py` and `tests/test_marketplace_sync.py` under `uv run --frozen --all-packages pytest`, plus `claude plugin validate . --strict`.

## [denubis-plan-and-execute] 4.5.0

**New:**
- `exec-refactoring-rubric` owns the clean-up for planned work and for work an agent commits in its own worktree: run and read the project's lint and format, type, test, complexity and dead-code checks; judge the change, removing redundant code and making the refactors it warrants; correct stale documentation; and report the result (`2026-12-22-bbs-agents-commit-in-own-worktrees`).
- `executing-an-implementation-plan` cleans up the assembled change before the final checks, independent review and UAT, and does the same for a later fix that changes code materially. The clean-up's commits fold into their outcomes after accepted UAT.
- `finishing-a-development-branch` has work done outside a plan cleaned up, then squashed, and treats a missing clean-up as unfinished work. Its description covers preparing a branch as well as delivering one.

**Changed:**
- The `task-implementor` and `task-bug-fixer` agents may commit locally on the branch of their own worktree, and leave changes in a shared checkout uncommitted unless the human or an approved plan grants commits.
- `controlled-dependency-upgrade` leaves commit authority to `denubis-git-commit:commit`.
- `impl-plan-write` and `executing-an-implementation-plan` point to `denubis-basic-agents:briefing-a-worker` for the brief and the rule against a runtime's own agent worktrees. A plan can no longer record a reason to use one (`2026-12-22-bbs-no-claude-made-agent-worktrees`). `using-git-worktrees` has a shorter description.

**Tests:** `tests/test_skill_descriptions.py`, `tests/test_skill_reference_integrity.py` and `tests/test_marketplace_sync.py` under `uv run --frozen --all-packages pytest`, plus `claude plugin validate . --strict`.

**Not verified:** no session has yet run the clean-up under a plan. The case `checkpoint-uat` now checks for it and has not been rerun.

## [denubis-external-agents] 0.28.1

**Changed:**
- `supervising-codex` points to `denubis-basic-agents:briefing-a-worker` for the dispatch prompt, keeping the `todo`, `worklog` and refactor items that only it needs. Its description is shorter.
- A supervised worker commits where `denubis-git-commit:commit` gives an agent that authority or the human grants it.

**Tests:** `tests/test_skill_descriptions.py`, `tests/test_skill_reference_integrity.py` and `tests/test_marketplace_sync.py` under `uv run --frozen --all-packages pytest`, plus `claude plugin validate . --strict`.

## [denubis-hook-compact-nag] 0.2.0

The handover note comes before Claude Code compacts a session again, and asks for more (ADR 2026-12-22-bbs-compact-nag-follows-the-real-compaction-point). It was timed at 40% of the model's window, 400,000 tokens of 1,000,000. Since 11 December Claude Code has compacted these sessions by itself at about 367,000, so no session was noted and nearly every compaction ran without a handover.

**Changed:**
- The notes are timed from the point at which Claude Code reports it will compact. The first comes 45,000 tokens before it, with another at each further quarter of that lead; the second half is urgent. With a 400,000-token compaction window that is 322,000 and 344,500 tokens. In a small window the lead is a quarter of the point. The mod asks again as the conversation grows, so a change of window moves the notes with it.
- With automatic compaction off, or no point reported, the point is placed 33,000 tokens under the window.
- The main session's note asks it to bring up to date the documentation its work changed, decision records for rulings already made, the todo and plan, the project's one open-questions file (open questions only), and its worklog. A subagent is asked to finish; if it must go on, it updates its own files, adds any question for the person to the open-questions file (ADRs 0005 and 0041), and reports the rest to whoever dispatched it, including any listed question it found already answered.
- `/compact-nag` shows tokens and the compaction point instead of a percentage.
- The handover record holds tokens, so its shape tag is now `loops-3`. The first load of this version reads what 0.1.2 stored as empty: a session part-way through a handover is noted again.

**Tests:** `claude plugin test plugins/denubis-hook-compact-nag` (22 pass). The new tests hold each note to its exact token count, and to the point Claude Code reports when only that moves. The ones for a 400,000- and a 1,000,000-token compaction window failed against 0.1.2: no note at 322,000 in the first, and one already sent before 922,000 in the second. Live on build 2.1.354: a session under the real 400,000-token window was noted at 325,000 tokens, and a main session and a subagent under a 100,000-token window each handed over before Claude Code compacted them.

**Not verified:** the mod's own compaction and the resume after it, in a live session on this version: `claude -p` ends before they run. No long session has yet handed over under the 400,000-token window. The subagent's note has not been run live since it began asking for its questions to be filed and for answered ones to be reported.

## [denubis-hook-agent-worktrees] 0.1.0

A Claude Code mod that stops Claude Code from making its own worktrees for agents in
`.claude/worktrees`, and tells the session how to give the agent one at
`.worktrees/<branch>` instead (ADR 2026-12-22-bbs-no-claude-made-agent-worktrees).

**Added:**
- A request for an agent's worktree is refused before anything is made, whether it comes
  from the Agent tool's `isolation: "worktree"`, an agent definition that sets it, or a
  workflow's `agent()`. The refusal stands even if the hook that makes it fails.
- The bullet offering the option is taken out of the Agent tool's description. The
  parameter itself stays in the tool's input schema, which a mod cannot change.
- `claude --worktree`, EnterWorktree and `isolation: "remote"` are left alone.

**Tests:** `claude plugin test plugins/denubis-hook-agent-worktrees` (7 pass, 0 fail). In
live sessions with Claude Code 2.1.354, an agent asked for with the option, and one whose
definition sets it, were refused and left no worktree or branch; without the plugin the
same request left both.

**Not verified:** a workflow's `agent()` has not been tried live.

## [denubis-plan-and-execute] 4.4.1

Replaced the `"only when the work is long enough"` opt-out in `using-plan-and-execute` with an on-disk working-ledger (`todo` + `worklog`) and push/pop tangent-tracking loop across multi-step software, research, manuscript, and planning sessions (`ADR 2026-12-10-bbs-live-worklog-needs-no-approval`).

**Changed:**
- `plugins/denubis-plan-and-execute/skills/using-plan-and-execute/SKILL.md` now binds an on-disk `todo` and `worklog` at entry to multi-step or multi-turn work (reusing active plan or project-designated files, or creating `<task>-todo.md` and `<task>-worklog.md` in `.notes/` without waiting for a note-maintenance proposal), clarifies that ephemeral harness checklist tools never substitute for the on-disk files, and requires recording tangents on disk before switching and re-reading `todo` on completion to resume the paused parent goal.

**Tests:** `tests/test_marketplace_sync.py`, `tests/test_codex_marketplace.py`, and `tests/test_test_quality.py` under `uv run --frozen --all-packages pytest`, plus `claude plugin validate . --strict`.

**Not verified:** live tangent-recovery adherence across long interactive sessions (left to live UAT).

## [denubis-project-notes] 0.3.4

Removed the withdrawn synchronous Terra pre-ask history check from `scanning-project-notes` on Codex (`ADR 2026-11-24-bbs-codex-question-search-runs-after-showing`), and exempted the session's active task `<task>-todo.md` and `<task>-worklog.md` working ledgers in `.notes/` from the note-maintenance approval gate (`ADR 2026-12-10-bbs-live-worklog-needs-no-approval`).

**Changed:**
- `plugins/denubis-project-notes/skills/scanning-project-notes/SKILL.md` now directs Codex sessions to ask one clear question at a time through Codex's own question tool while `denubis-hook-question-zone` searches decision records and chat logs in the background afterwards, and lists creating or updating the session's active task `todo` and `worklog` in `.notes/` alongside open-question tickets and verbatim human rulings as proposal-gate exceptions.
- `plugins/denubis-project-notes/skills/recording-project-notes/SKILL.md` now records active task-scoped `<task>-todo.md` and `<task>-worklog.md` working ledgers in `.notes/` as exempt from the approval gate while keeping semantic project notes (`feedback_*`, `project_*`, `user_*`, `reference_*`) gated.

**Tests:** `tests/test_marketplace_sync.py`, `tests/test_codex_marketplace.py`, and `tests/test_test_quality.py` under `uv run --frozen --all-packages pytest`, plus `claude plugin validate . --strict`.

**Not verified:** live Codex open-question prompt flow under `scanning-project-notes` (covered by `denubis-hook-question-zone` tests and interactive UAT).

## [denubis-hook-instruction-budget] 0.1.3

Codex instruction-budget measurement now includes non-empty `developer_instructions` from `config.toml` in the combined global budget without consuming Codex's project-doc truncation limit.

**Changed:**
- `plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py` now parses top-level `developer_instructions` from Codex `config.toml` via stdlib `tomllib` (with a multiline- and basic/literal-string-aware fallback parser if `tomllib` is unavailable or fails to parse the file), keeping PEP 723 `dependencies = []`.
- Non-empty, non-whitespace-only `developer_instructions` is recorded as a `scope="global"` `InstructionSource` (`config.toml#developer_instructions`) counted in `total_lines` and `total_bytes`, and excluded from `project_bytes` and `project_truncated`.
- Missing or unreadable `config.toml` and absent, empty, or whitespace-only `developer_instructions` emit no synthetic source and exit cleanly with status 0.
- Documented `developer_instructions` accounting in `plugins/denubis-hook-instruction-budget/README.md`.

**Tests:** `tests/test_instruction_budget_guard.py`, `tests/test_marketplace_sync.py`, `tests/test_codex_marketplace.py`, and `tests/test_hook_uv_script_contract.py` under `uv run --frozen --all-packages pytest`, plus `ruff check` and `ty check`. Covers `developer_instructions` line and byte accounting, over-budget `systemMessage` alarms on both the 200-line and 32,768-byte limits, exclusion from `project_bytes`/`project_truncated`, absent/empty/whitespace-only silence, multiline and malformed-TOML fallback parsing, and clean CLI exit.

**Not verified:** live Codex `SessionStart` execution with a real `~/.codex/config.toml` containing `developer_instructions`.

## [denubis-hook-question-zone] 0.4.0

A question waiting in the queue is no longer left unmentioned when a person is on a phone.

**Added:**
- When Claude Code reports a `mobile` surface attached and the first waiting question is
  ready, the plugin sends the session one note naming that question and asking it to
  state the question's open decision in chat once. The question stays in the queue. When
  it leaves the queue while the phone is attached, the next ready question is noted in
  its turn. The plugin opens no pane, and with no phone attached it sends no such note.
- The standing rule and the `ask` tool's reply carry the matching exception to the
  silence rule.
- Attach and detach events, the surfaces read at each check, and each phone note sent
  are logged to the debug log.

**Changed:**
- A search that reports `NOT_ANSWERED` and explains what it searched leaves the question waiting without a history warning.
- The wake prompt now asks the model to read the plugin's notes about questions it
  asked.

**Decision record:** `2026-12-11-bbs-phone-questions-in-chat` amends
`2026-11-08-bbs-questions-go-in-question-zone`.

**Tests:** `claude plugin test plugins/denubis-hook-question-zone` passed (86 pass, 0
fail, from 62), with the host's surface list supplied by the test.

**Not verified:** the mod has not run live with a phone. Whether Claude Code reports a
Remote Control phone as a `mobile` surface, whether the model then states the question,
and what the phone shows have not been observed.

## [denubis-hook-quiet-agents] 0.1.7

**Fixed:**
- The next prompt’s context names the agents that went idle and says the hook saw a message from each. Those messages may still be waiting to appear in the conversation.

## denubis-external-agents 0.28.0

Adds presence chat, transcript reading, event waiting, and unified human-approval RPCs to
`supervision-daemon`, and tightens dispatch prompt hygiene in `supervising-codex`.

**New:**
- Added five hub-socket RPCs (`send_presence_message`, `read_presence_replies`,
  `wait_presence_event`, `list_human_approvals`, and `human_answer_approval`) and
  `denubis_supervision.agy_transcript` for reading live Antigravity conversation replies,
  typed user messages, and pending questions without scraping terminals.
- `list_human_approvals` excludes Claude and Codex worker/helper requests already covered by
  a live supervisor approval mandate.

**Changed:**
- `supervising-codex` dispatch guidance now requires exclusions to name concrete targets or
  actions rather than blanket bans ("no server calls", "no databases", "no git") that
  collide with read-only local tools, and instructs workers to stop and report any
  tool-versus-constraint contradiction instead of improvising a fallback.

## denubis-external-agents 0.27.1

A supervisor can approve a Codex worker's command that mentions a file outside the allowed
folder, such as a test run that first reads `/proc/loadavg`.

**Changed:**
- A path in a command's text no longer refuses an approval. The permission request names the
  paths outside the folder in `outside_paths`, and the supervisor judges them. The grant's
  expiry still applies, the worker must still run inside the folder or a temporary directory,
  and file changes outside both are still refused.
- `/var/tmp` counts as a temporary directory, as `/tmp` does.

## [denubis-external-agents] 0.27.0

A supervisor answers a worker's permission request from the wake alone, with one
`approve`, and the answer lists its other waiting requests. After a daemon restart each
supervisor is told which links ended and what to do. The supervising skill now has the
supervisor judge work before accepting it.

**Upgrade:** Do this once on each machine, in one sitting, in this order. Restarting the
daemon ends every supervision link (see "What a restart does to running workers" below),
so choose a time when no supervised work is mid-task. Run the commands from the plugins
checkout, inside the tmux server that holds your workers.

1. Stop the daemon. The permission-queue service runs it from the plugins checkout, so
   stop it before that checkout changes.
2. Bring the plugins checkout to 0.27.0 (`git pull` on `main`).
3. Database: 0.27.0 adds no migration and uses the same three as 0.26.x. A machine that
   has not yet had the 0.26.x upgrade must run `supervision-migrate`, or the daemon
   refuses to start and prints the command. It is safe to run anyway: it prints
   `none pending` when there is nothing to do.
4. Reinstall the standalone tools. Every answerable permission wake now carries a ready
   `supervision-ctl approve … --event-id …` command, and a 0.26 `supervision-ctl` rejects
   `--event-id`. On a machine that runs `supervision-daemon` without permission-queue,
   install `"./plugins/denubis-external-agents[daemon]"` instead.
5. If permission-queue runs the daemon, run `uv lock` and `uv sync` in its checkout, or
   pull its commit that records 0.27.0 and run `uv sync`. Until its lock records the new
   version, `doctor` reports the old one and each `uv run` there reinstalls the package.
6. Start the daemon. `supervision-ctl doctor` should report `"version": "0.27.0"` and
   `"database_versions": [1, 2, 3]`.
7. Update the plugin in Claude Code, Codex and Antigravity
   (`scripts/install_antigravity_plugins.sh`), then start new sessions. A running session
   keeps the skill, hooks and MCP server it started with.

```fish
systemctl --user stop permission-queue-supervision-daemon.service
git pull
uv run --frozen --all-packages --all-extras supervision-migrate --dsn "dbname=agent_record"
uv tool install --force ./plugins/denubis-external-agents
cd ../permission-queue
uv lock
uv sync
cd ../brian-ed3d-plugins
systemctl --user start permission-queue-supervision-daemon.service
supervision-ctl doctor
supervision-ctl approve --help | grep -e --event-id
```

If the daemon runs without that service, stop and start it the way you normally do.

**What a restart does to running workers:**
- Every supervision link ends, and its grant with it. Records and history stay.
- The daemon stops the Codex app-servers it started for spawned workers, so those Codex
  windows lose their connection. A bound review that is running fails.
- Claude and Antigravity workers keep running. A Claude request waiting for remote
  approval goes back to the worker's own prompt, for you to answer there.
- When 0.27.0 starts, each supervisor still running that lost links gets one
  `kind=daemon_restart` wake. It lists each ended link with its pane and what to do:
  `bind` again; for a Codex worker whose server is gone, `bind` and then `new` in the same
  pane, which starts a fresh session, so send the task and its context again; spawn a
  replacement if the pane is gone; rerun a failed review.
- `wait --once` on an ended link says why it ended and to bind again.

**New:**
- A permission wake carries the whole request: the tool, the command or input, the working
  folder and target paths, the worker's reason, a helper's lineage, the grant's task and
  expiry, and the ids. When it can be answered it also carries a ready `approve_command`
  with the decision and reason left blank. When it cannot, it says why. This holds for
  Codex workers and their helpers, Claude and Antigravity, by push, at Stop and through
  `wait --once`.
- The worker's own text arrives as one escaped JSON value, so it cannot pose as wake
  details or a second message. A request too long for the wake (about 32,000 bytes) is
  cut, says how many characters were cut, and says to `inspect`.
- `supervision-ctl approve --event-id` takes the request from its wake. The MCP
  `supervision_approve` tool takes the event id or the three request fields.
- `approve` lists this supervisor's other waiting requests (`remaining_requests`) in the
  wake's form, and any worker it could not read (`unreadable_workers`). A request answered
  from that list does not wake the supervisor again. If the list cannot be read, the
  decision still stands.
- A Codex edit request shows the proposed change, or says it is unavailable.
- A Claude request still unanswered when its 280-second hold ends gets one
  `kind=hold_ended` reminder naming the pane where you can answer it. It never gets a
  second. An answered, withdrawn or cleared request gets none, nor does one on a retired
  link.
- `supervision-ctl inspect` prints a short summary: worker, harness, pane, state, grant,
  waiting requests on labelled lines, the ready command and the last three events.
  `--json` gives the full record.
- `workers` lists `unlinked_panes`: worker panes still open whose last link was to this
  supervisor. `retire` returns `ok: false` and names the pane when the pane it was asked
  to close stays open.
- A Codex supervisor uses the supervision tools without Codex asking you each time. The
  plugin's `sup` server sets `default_tools_approval_mode = "approve"`. The daemon still
  checks the grant, its folder limit and its expiry on every `approve`. The README gives
  the entry that restores the prompt. `supervision_workers`, `supervision_status` and
  `supervision_review_result` are marked read-only.
- The supervising skill has the supervisor work from your own words before the first
  dispatch, after a compaction and before each next task; read the whole diff and judge
  the work, the records and the code before accepting a return; keep plans, decisions,
  READMEs, `todo` and `worklog` true; check `unlinked_panes` after closing or replacing a
  worker; and end its turn after a dispatch instead of sleeping.
- `approve` returns `what_next` as its last field. When nothing else is waiting it says to
  end the turn, because the worker's Stop wakes the supervisor. `approve` also takes
  `--json`, which is what it already printed.
- Every stored wake is delivered. A wake that meets a busy or unreachable supervisor stays
  stored and is tried again, one failing wake no longer holds up the rest, and a Stop
  returns the waiting wakes together. `doctor` lists wakes that keep failing in
  `wake_failures`.

**Changed:**
- `spawn` and `new` start a Claude worker in accept-edits mode. A conflicting
  `--permission-mode` is refused. Read-only reviewers are unchanged.
- An Antigravity request that its approver left to its own dialog wakes the supervisor only
  once that dialog is seen, so a call that Antigravity goes on to allow wakes nobody.
- The skill no longer asks for `workers` after each wake. A supervisor answers with one
  `approve` and takes the next request from its result.
- A path that cannot be resolved is refused. For Claude the daemon also checks notebook
  targets and the reported Bash working folder. It does not read paths inside Claude or
  Antigravity shell commands, and the README and skill tell the supervisor to check them.
- A question from a Codex worker appears in the wake with the worker's text and cannot be
  approved: the wake says a human must answer it in the worker's pane.

**Fixed:**
- The first request from a freshly started Codex worker could go unseen, because Codex had
  not yet let the daemon follow the new thread. The daemon now asks again.
- A wake sent while a Codex supervisor was busy could be lost.
- One error while watching for an Antigravity dialog stopped the watching for good.
- An Antigravity supervisor whose sandbox could not see `tmux` (a Homebrew `tmux`) could
  not register.
- After `new` on a Codex worker, `send` could be refused with "worker pane gone" while the
  pane was open, and `retire` could report success with the pane still open. The daemon
  now records the new process.
- `approve` could report a failure after the decision had been recorded.
- Refusals that are not about paths gave the wrong reason.
- `inspect` and `approve` results larger than 1 MiB were cut short. They now go to 64 MiB.

**Known gaps:**
- The `remaining_requests` list is a snapshot. A Claude hold can end before you reach a
  listed request.
- A pane that was spawned but never bound has no recorded owner and is not listed in
  `unlinked_panes`.
- A restart interrupted between ending the links and recording the notice loses the
  notice. A crash between sending a wake and recording it can repeat the wake.
- An edit that touches very many paths can still exceed the wake's size and be cut.
- `inspect --json` keeps the older response shape.
- If a Codex request is answered and its turn ends while the daemon is disconnected, its
  wake stays stored until the link is retired. Nobody is woken for it.
- After a worker finishes, a supervisor sometimes reads its result more than once.
- An Antigravity dialog the daemon cannot recognise wakes nobody. It stays in the worker's
  pane for you to answer.
- The first start of 0.27.0 sends any old wake that was never delivered, whatever its age.
- Codex 0.177.4 can leave an answered helper prompt on screen. That is a Codex fault. The
  README gives the keys to clear it, read from Codex's source and not tried.

**Not yet proven live:**
- The restart notice passed with a private daemon, not through the systemd service.
- The edit content, the hold reminder, the `inspect` summary, `unlinked_panes`, the
  `retire` report and accept-edits mode are covered by offline tests only.

## [denubis-external-agents] 0.26.1

Makes the 0.26.0 database upgrade work on every machine, stops the daemon starting on a
database that still needs it, and lets supervisors approve temporary files.

**Upgrade:** Each machine has its own supervision database, and each one needs this once
after 0.26.0 or 0.26.1 is pulled. Run these from the plugins checkout, inside the tmux
server that holds your workers. The middle command is safe to repeat and prints
`none pending` when there is nothing to do.

```fish
systemctl --user stop permission-queue-supervision-daemon.service
uv run --frozen --all-packages --all-extras supervision-migrate --dsn "dbname=agent_record"
systemctl --user start permission-queue-supervision-daemon.service
```

If the daemon runs without that service, stop and start it the way you normally do.
`supervision-ctl doctor` should then report `"database_versions": [1, 2, 3]`.

**Fixed:**
- The daemon refuses to start on a database with missing or unknown migrations and prints
  the command to run. 0.26.0 started and failed later.
- `supervision-migrate` connects as you and works as the owner of the existing tables. It
  no longer needs the optional `agent_record_owner` role.
- First setup works where that role exists but your own login owns the new database.
- A supervisor can approve a worker's access to temporary files (`/tmp` and the system
  temporary directory) under any live grant. These were refused as outside the grant's
  directory and passed to the human. A link that leads out of the temporary directory is
  judged by where it leads.

**Changed:**
- `supervision-migrate` defaults to schema `public`. Setup and upgrades use the same
  command.
- `supervision_doctor` reports the database versions. When the daemon is down,
  `supervision-ctl` names the log to read.
- On a new database, the optional reader role can read only the supervision tables, not
  everything in the schema.

## [denubis-external-agents] 0.26.0

Supervision lifecycle repair. Supervisors see and answer every worker's requests,
including those from a Codex worker's helpers, and the daemon tracks panes and child
processes by verified identity.

**Upgrade:** Stop the daemon, run `supervision-migrate` from inside tmux (migrations 2 and
3), then start it. See "Supervision daemon: migrating the record" in the plugin README.

**New:**
- A supervisor's grant covers permission requests from helper threads its Codex worker
  started, when Codex's thread records show the descent. File-change requests show their
  target paths.
- `supervision_workers` / `supervision-ctl workers` lists every worker, its grant and its
  waiting requests. A wake says how many sibling workers are also waiting.
- `supervision_doctor` / `supervision-ctl doctor` reports supervision health. `--repair`
  cleans up stale presences and abandoned process groups.
- `supervision-migrate` applies database migrations.
- Binding again with a new `approval_mandate` renews a grant without a second edge.
- Spawned workers stack beside the supervisor's main pane.

**Changed:**
- A supervisor wakes once per worker turn and once per permission request. It gets one
  `lost_sight` wake per outage when the daemon cannot see a worker.
- A Claude worker's tool calls are kept as history and no longer wake its supervisor.
- `approve` accepts only a grant from the request's own edge.
- A helper's finish is kept as history when Codex's records show it is a helper, and does
  not read as the worker finishing.
- A helper request hidden by a reconnect stays listed as not visible and is answered in
  the worker's pane.

**Fixed:**
- Presences and edges end only when tmux confirms the pane or server is gone.
- App-servers and review processes are stopped with their whole process group, including
  after a daemon restart.

**Known gaps:**
- A crash between sending a wake and recording it can repeat the wake. A supervisor that
  waits manually can see one request twice.
- `approve` matches a Codex request by its number, and Codex numbers from zero again when
  a worker restarts. A late approval can reach a newer request with the same number,
  within the grant's limits.
- A helper request is shown only in the worker's pane if it was first raised while the
  daemon was disconnected, or if Codex did not say in time which thread started the helper.
- A helper that finishes without asking permission can read as a hand-started worker
  finishing.
- Outage state is lost when the daemon restarts, and a `lost_sight` wake reaches only the
  newest supervisor.
- Antigravity helper agents are unverified.

## [denubis-external-agents] 0.25.2

Fixes orphaned active edges on failed `bind_edge` calls, silent event/approval routing drops
when multiple active edges exist for one supervisee, premature supervisee runtime teardown
on partial edge retirement, and the editable `uv tool` instruction in `SKILL.md`.

**Fixed:**
- `service.py` (`_handle_bind_edge`) validates `approval_mandate` fields (including
  required future `expires_at` and cross-family check) before creating an edge, and
  retires the new edge if mandate creation fails, so a rejected `bind` never leaves an
  orphaned active edge.
- `service.py` orders `list_active_edges_for_supervisee` deterministically by
  `created_at DESC, edge_id DESC` in both `InMemoryStore` and `PostgresStore`, and routes
  `record_event`, `hold_permission_request`, and `report_agy_pre_tool_use` through one
  shared `_resolve_active_edge_for_supervisee` helper instead of dropping events when
  `len(active_edges) != 1`.
- `service.py` (`retire_edge`) checks for remaining active edges on the supervisee before
  calling `_retire_supervisee_runtime`, retaining the live watcher/server/pane
  (`runtime_retained: true`) until the final active edge is retired.
- `skills/supervising-codex/SKILL.md` recommends a non-editable `uv tool install` so
  `denubis_supervision` lives inside `~/.local/share/uv/tools/` rather than an editable
  `.pth` hidden by other repositories' sandboxes.

**Tests:** Offline supervision suite passed (200 passed, 20 skipped `@pytest.mark.live`,
0 failed), including three new regression tests for failed-bind orphan prevention,
multi-edge event/approval routing, and runtime retention on partial retirement. `ruff`,
`ty`, `complexipy <= 15`, `agy plugin validate`, and pre-commit `claude plugin validate
--strict` + full `pytest` passed.

**Not verified:** The 20 opt-in `@pytest.mark.live` integration tests were skipped.

## [denubis-external-agents] 0.25.1

Removes the requirement for a writable `.venv` inside installed plugin directories when
invoking `supervision-ctl` from Antigravity sandboxes.

**Added:**
- Stdlib-only PEP 723 wrapper script `scripts/supervision_ctl.py` so `supervision-ctl` can
  run from a read-only plugin install via `uv run --script --python '>=3.14' --no-project`
  without creating a `.venv`.

**Changed:**
- `adapters/agy.py` (`_build_bootstrap_register_prompt`) now prefers `supervision-ctl` on
  `PATH` and falls back to `uv run --script --python '>=3.14' --no-project <plugin>/scripts/supervision_ctl.py`
  instead of `uv run --project <plugin> --no-sync --offline supervision-ctl`.
- `skills/supervising-codex/SKILL.md` documents direct `supervision-ctl` invocation on
  `PATH` with the `--script --no-project` fallback and removes the hardcoded local plugin path.

**Tests:** Offline supervision, Antigravity, Codex, and marketplace sync suites passed
(248 passed, 20 skipped `@pytest.mark.live`, 0 failed), including a read-only plugin
directory regression test (`chmod 0555`, no `.venv`). Live `supervision-ctl ping` and
`uv run --script --python '>=3.14' --no-project plugins/denubis-external-agents/scripts/supervision_ctl.py ping`
returned `daemon_epoch: 3` inside Antigravity Standard Sandbox Mode. `ruff`, `ty`,
`complexipy <= 15`, and `agy plugin validate` passed.

**Not verified:** The 20 opt-in `@pytest.mark.live` integration tests were skipped, and
`claude plugin validate` was unavailable inside the sandbox (`claude` not found on sandbox
`PATH`).

## [denubis-external-agents] 0.25.0

Adds a shared tmux supervision library and adapters for Claude Code, Codex and
Antigravity.

**Added:**
- `denubis-supervision` provides a Unix-socket daemon, a PostgreSQL-backed service,
  a CLI and MCP tools for binding sessions, dispatching work and collecting returns.
- Provider hooks report lifecycle events, and the approval coordinator handles
  supported requests under scoped, expiring cross-harness mandates.
- `review-pass` stages review inputs, requires a different reviewer harness,
  checks quoted lines against the staged sources and tears down the review session.

**Changed:**
- `supervising-codex` documents the shared supervision workflow. `codex-peer-review`
  documents the independent review pass.

**Tests:** The marketplace and skill tests passed (476 tests). The supervision
selection passed 259 tests, with 20 skipped and 2,471 deselected. Claude validated
the marketplace. Antigravity validated the plugin and warned that its validator
ignores Claude's `.mcp.json` and that Antigravity metadata has no version.

**Not verified:** The opt-in live PostgreSQL, tmux and provider matrix was skipped.
The release checks did not exercise a live supervised session.

## [denubis-academic] 0.21.1

**Changed:**
- `paper-review` documents how to request an independent cross-model review pass
  through `supervision_review_pass` or `supervision-ctl review-pass`, including
  read-only staging, quote provenance checks and teardown.

**Tests:** The marketplace and skill tests passed (476 tests), and Claude validated
the marketplace.

**Not verified:** No live manuscript review was run with the revised guidance.

## [denubis-hook-quiet-agents] 0.1.6

A background task's notice that arrives as a prompt now passes as it came: the plugin adds no framing context beside it and never drops it. For a monitor's event and a shell task's end this is the person's ruling of 2026-12-07 ("... yes, I don't think I ever authorised monitor and shell-task?"; ADR 2026-12-07-bbs-task-notices-left-alone). A background agent's completion notice arrives with the same origin, and nothing documented in the prompt tells it apart, so leaving it alone too is the assistant's interim decision, not the ruling, and the person has not approved it: the question they answered offered that the plugin "act only on notices about agents and teammates". Another session's message and a notice Claude Code queued as meta with no stamp are still framed and still dropped as repeats.

**Fixed:**
- A notice with origin `task-notification` no longer gets the framing context, which in 0.1.5 reads "This turn was started by an agent notification, not by the human. … stop it with TaskStop in this turn, unless it has already ended …". Before 0.1.5 it ended "stop it with TaskStop in this turn.", with no exception for an agent that has already ended. A study of the owner's transcripts, a worker's report not rechecked except where noted, counted 5,539 framing contexts from 2026-11-03 to 2026-12-07T01:40Z, before 0.1.5 was committed (04:00:46Z): 74% beside Monitor events, about 20% beside shell-task notices, 127 beside agent notices, and 28% attached to a notice that arrived inside a running turn, 119 of them in a turn the person had started. After the 92 agent-finished notices it found 40 TaskStop attempts and no success. Checked: on 2026-11-22 a task notification queued at 23:38:26.652Z, about two seconds after the person's own prompt, got the earlier form of the context at 23:38:28.237Z, inside the person's turn (session `a9b781dc`, lines 1343, 1356 and 1358). 0.1.5's form has not been seen live.
- 0.1.5's rule that a task notice is never dropped as a repeat (ADR 2026-12-07-bbs-repeated-task-notices-pass) now follows from the repeat rule no longer seeing such a notice; that record is marked as amended.

**Known remaining:** the line naming agents that went idle and the end-of-turn reminder ("quiet-agents: idle agents: … Stop each with TaskStop …") still ride beside whatever prompt enters next, as in 0.1.5, and that prompt can be a background task's notice. So this plugin's text can still appear beside a task notice. Changing which prompts carry them is not part of this release.

**Tests:** `plugins/denubis-hook-quiet-agents/tests/quiet-agents.test.ts`, run with `claude plugin test` (84 pass, as before). One test changed its expectation: "two identical background-task notices both pass, each with the context" is now "two identical background-task notices both pass as they came, with no context added". It expected the framing context beside each; it now expects the first with no context and the second, given `['earlier']` by a hook above, with that alone. Against 0.1.5 it failed for the intended reason (the framing context beside both). A mutation that records task notices for the repeat rule without framing them also fails it (the second dropped as a repeat of `task-notification:54808168`). The `peer-send-message` and `unclassified` tests are unchanged and pass. A scratch test, not kept, showed the idle line and the reminder riding beside a task notice. `tsc` 5.9.3 against build 2.1.327's declarations reports no error in the hooks module and the same four errors in the test file as at 0.1.5 (fixture agents lacking fields the 2.1.327 `AgentInfo` added).

**Not verified:** not yet observed live. The study's counts were not rechecked; only the 2026-11-22 case was. That no field of the prompt tells a task notice's kind apart was read from build 2.1.327's declarations; the installed build is 2.1.332. In the records checked, the notice's text names its kind in a `<summary>` line (`Agent "…" finished`, `Agent "…" was stopped by Claude`, `Monitor event: "…"`), but that framing is undocumented and this release does not key on it; whether it should is left to the redesign and the person.

## [denubis-hook-quiet-agents] 0.1.5

A background task's notice is no longer dropped when its text repeats the last one let through (the person's ruling of 2026-12-07, "yes for now", provisional; ADR 2026-12-07-bbs-repeated-task-notices-pass). Another session's message and a notice Claude Code queued as meta with no stamp are still dropped as repeats: the ruling does not cover them.

The end-of-turn reminder no longer names an agent that has already ended, which TaskStop cannot act on, and the framing context and system-prompt section now except such an agent (the person's ruling of 2026-12-07, "I don't know? but yes, …"; ADR 2026-12-07-bbs-no-stop-prompt-for-ended-agents).

**Fixed:**
- A notice that arrives as a prompt with origin `task-notification` is never dropped as a repeat, and passes with the same framing context as before. Such notices open with the line `<task-notification>`, so all of them went by one key, and a repeat was any task notice whose text, ignoring whitespace, matched the last one let through, however long before. In a session on 2026-12-07 a Monitor task's event `codex %673 — DONE: compact, clear, or quit?`, queued at 23:59:39 UTC the day before and let through at 23:59:55, came again as new events at 00:19:31 and 00:19:39, and both were dropped ("Prompt dropped by a hook: quiet-agents: repeat notice from task-notification:54808168, muted").
- The end-of-turn reminder no longer names for a stop an agent Claude Code lists as completed, failed or killed, which `AgentStatus` documents as ended. TaskStop on such an agent answers "Task <id> is not running (status: completed)", and the plugin asked for exactly that call: on 2026-12-07 a background agent's completion notice arrived with the framing context, which said to stop a finished agent with TaskStop, and the model's TaskStop on it failed about three seconds later. The reminder now names only agents not listed as ended, at a turn end and again as it rides, and reads "idle agents" in place of "idle or finished agents". The framing context beside an agent notice that arrives as a prompt, which cannot tell which agent the notice is about, and the system-prompt section now say to stop the agent unless it has already ended. `/tidy` is unchanged: it still calls TaskStop on completed and failed agents, and by its code lists such a stop as failed.

**Tests:** `plugins/denubis-hook-quiet-agents/tests/quiet-agents.test.ts`, run with `claude plugin test` (84 pass, from 80 before this release; 82 after the first change). The test that expected a repeated background-task notice to be dropped now expects two byte-identical ones both to pass with the framing context; against 0.1.4 it failed for the intended reason (the second was dropped as a repeat of `task-notification:54808168`). New tests: a repeated `peer-send-message` notice, and a repeated `unclassified` meta notice, alike but for whitespace, are still dropped. Three tests of the repeat rule (a changed notice under the same key passes; a notice dropped beneath the plugin is not remembered; the plugin's own repeat drop leaves the idle names for the next prompt) now use `peer-send-message`: kept on `task-notification`, the first two passed with their rule broken. Single-line mutations (no kind muted on repeat; the notice recorded before the engine beneath answers; any notice under a key already seen taken as a repeat; the framing context given only to notices the rule records; the repeat check run after the idle names are taken) each failed the test meant for it. `tsc` 5.9.3 against build 2.1.327's declarations reports no error in the hooks module; the test file's four errors, fixture agents lacking fields the 2.1.327 `AgentInfo` added, predate this change.

For the second change, two new tests failed first for the intended reason: the reminder named agents listed as completed, failed and killed (one idle by its consumed notice) beside an idle one; and a reminder taken while an agent was idle still named it once it was listed as completed. Twenty-one tests had used a completed or failed agent as the agent the reminder names. One, now "names each idle agent once" (was "each idle or finished agent"), expects `builder, researcher` in place of `builder, researcher, scout, tester`. Seventeen list that stand-in as `idle`, and three of them expect the status line that follows (`agents idle: scout` and the like in place of a `1 done` count). Two add an idle agent to be named, so their `1 done` count stays. One, now "an idle agent a plugin started is not named" (was "a finished agent"), lists the plugin's agent idle, so its own rule is still what keeps it out. Single-line mutations (no ended check in the reminder; `killed`, or `failed`, left out of the ended set; plugin-started agents named) each failed a test. `tsc` 5.9.3 still reports no error in the hooks module and the same four in the test file.

**Not verified:** not yet observed live. No `peer-send-message` or `unclassified` notice has been seen arriving as a prompt, so the rule kept for them is unobserved too. The stored record of the last notice per key keeps its shape tag, so an entry an earlier version stored for background-task notices stays in it, unread. TaskStop refusing an agent listed as failed or killed is documented (such an agent has ended) but has been seen only for shell tasks. The status values were read from build 2.1.327's declarations; the installed build is 2.1.332.

## [denubis-plan-and-execute] 4.4.0

Added Antigravity CLI (`agy`) support to `workflow-statusline` and a matching `byobu-agy-quota` weekly quota pill, gave all three Byobu quota cells distinct dark brand-tinted pill backgrounds with high-contrast pace foregrounds, switched Codex's separator to `§`, and shortened reset labels.

**Changed:**
- `workflow-statusline` now detects Antigravity CLI stdin payloads (`product: "antigravity"` or `quota` without `rate_limits`), extracts `quota.gemini-5h` and `quota.gemini-weekly` (ignoring `3p-*`, disabled, non-finite, out-of-range, or naive-ISO buckets with fallback to `reset_in_seconds`), persists Antigravity rate samples and quota snapshots under `$XDG_CACHE_HOME/agy-statusline/`, handles Antigravity's `cost.total_usd`, nullable/non-dict fields, and absent `total_duration_ms`, and renames tmux windows with `Ag:<location>` (preserving `Cl:<location>` for Claude Code).
- Added `byobu-agy-quota` (`workflow_statusline.agy_quota`) and the executable 30-second Byobu launcher `byobu/30_agy_quota`.
- Consolidated shared Byobu pill rendering, active-hours pace calculation, reset formatting, and finite/timestamp-range snapshot validation into `workflow_statusline.quota_cell`; snapshot readers now derive their paths directly from `cache.quota_snapshot_path`.
- All three Byobu cells render as compact dark brand-tinted tmux pills with high-contrast under-pace green (`#86efac`) and at/over-pace red (`#ff8585`) foregrounds: Claude uses `*` on `#421e0f` terracotta, Codex uses `§` on `#26282e` graphite, and Antigravity uses `Ʌ` on `#0e3147` cerulean.
- Reset labels now show two-letter local weekdays (`Mo`–`Su`), switch to the 24-hour reset hour (`14h`) within 24 hours, and show `HH:MM` (`14:30`) only in the final hour.
- Reconciled `plugins/denubis-plan-and-execute/docs/workflow-status-line.md`, `scripts/workflow_statusline/README.md`, `plugins/denubis-plan-and-execute/README.md`, and `docs/architecture/plugins/denubis-plan-and-execute/0-context.md` with the implemented `>=3.14` package, `--frozen` uv commands, and brand pills.

**Tests:** `plugins/denubis-plan-and-execute/scripts/workflow_statusline/tests` and `tests/test_marketplace_sync.py` under `uv run --frozen --all-packages pytest`. Covers Antigravity payload rendering, isolated `agy-statusline` snapshot/rate persistence, `3p-weekly`/disabled/invalid/non-finite/naive-ISO negative controls, shared brand-pill formatting, exact `used == pace` and `resets_at == now` boundaries, two-letter weekday / hour / final-hour reset transitions, and direct execution (`[str(launcher)]`) of symlinked `30_{claude,codex,agy}_quota` launchers.

**Not verified:** visual appearance of the dark brand pills and `§`/`Ʌ` glyphs inside a live Byobu/Ghostty status bar (left to interactive inspection after symlinking `30_agy_quota` and configuring `agy`'s `statusLine`).

## [denubis-hook-question-zone] 0.3.0

A question now reaches the person as soon as a fresh reader finds it clear, in Claude about as fast as a clarity rejection used to come back, and the search for an answer they already gave runs afterwards, while the question waits (ADR 2026-11-23-bbs-question-search-runs-after-queueing, amending items 5 and 6 of 2026-11-08-bbs-questions-go-in-question-zone). In Codex nothing checks a question before it is shown, and the search runs in the background afterwards (ADR 2026-11-24-bbs-codex-question-search-runs-after-showing). The supervisor's survey of 444 Claude questions from 2026-11-08 to 2026-11-23, as the question put to the person reported it, found that the clarity read takes about 11 seconds while the search makes the whole check take about four minutes, and that in 98 of 125 "already answered" bounces the person had answered in chat while the check ran. The survey's table was temporary and is not kept.

**Changed (Claude mod):**
- The check is two subagents. The reader (`denubis-hook-question-zone:checker`) has no tools and only reads the entry for clarity; it also says whether the entry is a go-ahead for something the assistant is about to do, such as a commit, a push, or running an approved plan, by replying `CLEAR GO-AHEAD` instead of `CLEAR`. A clear entry joins the queue when the read ends. The `ask` tool gains no parameter for the asker to claim a go-ahead.
- For every queued entry but a go-ahead, a new searcher (`denubis-hook-question-zone:searcher`, `Read` and `Bash`, Sonnet at `xhigh`) then searches the decision records and chat logs, with the five-minute index pause unchanged. It replies `ANSWERED:`, `HISTORY_WARNING:` or `NOT_ANSWERED`. Its end acts only on an entry still waiting and never taken into the prompt box: an earlier answer takes it out of the queue and gives the model a note with the person's words and where; a failed, incomplete, unstartable or unreadable search leaves a visible warning on it; nothing found leaves it be. Once taken, answered or withdrawn, the entry is left alone and nothing is said. A limit follows: a search that fails or is incomplete after the entry was taken leaves no warning, since the text in the box is not rewritten. Taking claims the entry in the queue before filling the box, so a search ending meanwhile either took it out first, leaving the box empty, or finds it claimed and keeps its result; once the text is in, that result is dropped. A take the box refuses is undone, and a result kept meanwhile then acts on the entry.
- Searches run one at a time, in the order their entries joined the queue (as their reads ended, not necessarily the order asked), so they hold at most one subagent slot between them; each tries for its slot only while no read is waiting to start. No run has a time limit, so a search that never ends holds back later searches until a reload. The band counts an entry under search as waiting. The prompt that carries unread notes waits until no read and no search is running or waiting its turn, or five minutes, so searches that each take an entry out send one prompt, not one each. A reload searches again any queued, untaken entry whose search had not ended. Both checkers' hand-back reports are dropped.
- The standing system-prompt section, the `ask` tool's description and reply, and the notes say what now happens.

**Changed (Codex adapter):**
- Codex shows a question with no check before it (ADR 2026-11-24-bbs-codex-question-search-runs-after-showing, amending for Codex item 5 of the 2026-11-23 record and item 6 of 2026-11-08-bbs-questions-go-in-question-zone). The `PreToolUse` hook on `request_user_input(_async)` is removed with its clarity turn, its rewrite and unavailable denials, and the rule of one question per call; nothing in the adapter can hold, deny or rewrite a question.
- A background (`"async": true`) `PostToolUse` hook on `request_user_input_async` runs 0.2.4's history search in one fresh Terra turn once the question is shown, with the five-minute index pause, the search trace and the check that a quoted earlier answer is in the original human row. The searcher is told first to say whether the question is a go-ahead and then to search nothing; the adapter does not enforce that. A verified earlier answer becomes `additionalContext` with the quote and its `path:line`, telling the model to show it to the person and let them confirm or change it, not to act on it before they reply, and not to take it as approval; a failed, incomplete or unreadable lookup, a quote not shown to be words the person typed, a permission request or a cleanup failure becomes a `systemMessage`, and partial coverage warns beside a verified answer too; nothing found gives no output, unless the index could not be brought up to date (last item below). The synchronous `request_user_input` gets no search, on the untested inference, from Codex's source for the asynchronous tool, that its `PostToolUse` runs after the answer. The search has 150 seconds and cleanup ten inside a 180-second hook timeout, 0.2.4's figures for both its turns.
- Words the person typed, set from real transcripts after review: in Claude Code a prompt or queued prompt marked `origin` kind `human` (from June 2026; earlier prompts carry no marker and cannot be cited), less lines quoted with `>` or `▎` and the blocks Claude Code inserts for pastes and slash commands. 0.2.4 also accepted unmarked rows, which include teammate messages, and quoted text. In Codex only the answers in a reply from its question box count: typed Codex messages and older `user_message` events are recorded exactly like briefs a Claude supervisor types into a Codex pane through tmux (170 such rows in ordinary Codex sessions), so 0.2.4's acceptance of them is withdrawn.
- The search trace reads a command's output as a chat-search report only when the command is a single `cc-search-chats` call with `--json`, alone or in a shell's `-c`. 0.2.4 read any command naming such a call, so in live runs a search piped into `python3`, and a call for `--help`, ended the search with a warning.
- When `cc-search-chats index --json` fails, as it does inside the Codex sandbox, the search continues against the index as it stands (the person's ruling of 2026-11-25, recorded in ADR 2026-11-24-bbs-codex-question-search-runs-after-showing). A later search and a verified answer are used, and a `systemMessage` says that chats since the index was last made were not searched: beside the answer, or alone when nothing is found. Any other failed `cc-search-chats` command still ends the search with a warning, as in 0.2.4. The searcher is told so, and not to rerun a failed index run or ask for approval to. Every warning now opens by saying the search "was incomplete", where it said "did not complete".

**Tests:** `plugins/denubis-hook-question-zone/tests/question-zone.test.tsx` under `claude plugin test` (62 pass, from 41); `tests/test_question_zone_codex.py` under `uv run --frozen pytest` (85 pass, from 57 in 0.2.4). The stand-in engine now tells the reader's runs from the searcher's by the registered tools, and ends held runs by kind. New Claude tests: a clear entry is queued while its search still runs; a go-ahead starts no search; an earlier answer takes a waiting entry out with a note; an earlier answer after the entry was taken, taken and put back, answered or withdrawn changes nothing; a search that cannot finish (five causes) leaves a visible warning; an earlier answer found while idle sends one wake prompt; a reload restarts an untaken entry's search; a withdrawn entry's waiting search never starts; searches yield slots to waiting reads; only one search runs at a time, so a question asked while five wait for searches is read at once; answers found a minute apart while idle send one wake prompt, and a hung search holds it back five minutes at most; a search ending while the person takes the entry either empties the queue of it or leaves it in the box, never both; a take the box refuses changes nothing; a search that finds an answer, or cannot finish, while the box refuses a take acts on the entry once it is back, and a search whose turn comes then still runs; neither agent is offered to the model. Replaced tests: the single checker's registration (now two agents, the reader with no tools), the history warning set by the checker (now set by the search on a queued entry), the already-answered bounce (now a removal from the queue), and the slot test (now also showing reads ahead of searches). Against the 0.2.4 module the new tests failed for the intended reasons (one registered agent; no queueing before a search; no restart), and single-line mutations of the new module (searches not yielding slots, taking not clearing the search, only the reader's reports dropped, the searcher offered to the model, no wake check after a search that finds nothing, a refused take leaving the earlier taken entry in the queue, a search's result not kept during a take or not handed back after a refused one, a claimed entry's search not counted as wanted) each failed the test meant for them. The one-at-a-time, wake and take tests failed against the module before those fixes. Codex tests, through the packaged hook and the fake daemon, now check every output for the only shapes a background hook may return (context or a warning), and cover: a verified earlier answer in five kinds of row the person typed reaching the model with its quote and `path:line`; a quote in an assistant, plugin, unmarked, summary or meta row, a queued notification, a quoted or pasted line, a slash-command block, a typed Codex message or event, a Codex question's text, a reply from an assistant or one inside other text, a different quote, or an unreadable citation never presented as an answer; partial coverage warning beside a verified answer; nothing found giving no output; a go-ahead verdict giving no output without search evidence, against a reply claiming a search with none run, which warns (Terra's judgement is not tested); failed, stale, unreadable or out-of-order lookups, malformed replies, permission requests (never granted) and cleanup failure each only warning; partial coverage warning; the index pause and age checks restored from 0.2.4; non-report commands ignored; other tools and unreadable input starting no search; the deadline interrupting and unsubscribing; no hook in the manifest able to hold a question tool; a failed index run followed by a search giving a verified answer with a note, or the same note alone when nothing is found, with the searcher's turn not interrupted; a refreshed index giving the answer with no note; and a failed status, literal or semantic search, or context command, including a search after a failed index run, each ending the search with a warning and no answer. Against the clarity-only adapter 54 of 56 first tests failed for the intended reason (a `PreToolUse` deny where context or a warning was due, and the manifest's gate); the two that passed covered behaviour it already had. The non-report tests failed against the first build with the errors seen live. Review on 2026-11-25 found the row checks too loose; its probes (a teammate message, a quoted question, an assistant-role Codex row, partial coverage beside an answer) failed against the first build and pass now, and single-line mutations of each new rule (unmarked rows, quoted lines, each inserted block, the Codex role, whole-message reply and answer-only checks, meta and summary rows, the warning beside an answer) each fail a test. The failed-index-run tests failed against the build before 2026-11-25 for the intended reason (the answer dropped; the turn interrupted at the failed index run), and single-line mutations (continuing past any failed command, dropping the note, refusing a search after a failed index run) each fail a test. Earlier single-line mutations (accepting an unverified quote, never or always treating the index as recent at the boundary, requiring a search for a go-ahead, dropping the partial-coverage warning, allowing a search before a fresh index, reading pipelines, dropping the `--json` rule) each failed the test meant for them.

**Not verified:** the Claude mod has not run live. The reader's empty tool list resolving to no tools was read from Claude Code 2.1.327's code, not observed; whether a tool-less reader that keeps the person's instruction files still answers in the `CLEAR` form, how it judges go-aheads, and how long it takes have not been tried. In Codex, on 2026-11-24, under CLI 0.169.0 in embedded mode with a throwaway Codex home and the search on a separate app-server, a model's question at 10:54:19Z was followed 36 seconds later, within its turn, by the search's context, and the model then showed the person the earlier answer with its source and invited them to confirm or change it. That earlier answer was a planted record and transcript row, and the chat index had been brought up to date just before. Inside the Codex sandbox `cc-search-chats index --json` cannot create its systemd scope; since 2026-11-25 that failure no longer ends the search, but no live run has yet followed it with a search of the index as it stands. That run predates the 2026-11-25 review fixes; its planted row still counts under them. Not run: the shared background server (0.172.0 on the machine), trust through `/hooks`, delivery after a turn has ended with this hook (seen only with a probe hook), several searches at once, and any go-ahead question: how Terra judges go-aheads is untried, and the adapter does not check it.

## [denubis-hook-compact-nag] 0.1.2

A worker the mod compacts now says in its handover reply that it will carry on by itself, and the resume prompt is no longer sent once another turn has begun after the compaction (ADR 2026-11-24-bbs-compact-nag-compaction-is-not-a-pause). That stops a late resume only in the order of events the tests assume; see "Not verified".

**Changed:**
- When `ready_to_compact` accepts the main session's handover, it now tells the session that it carries on by itself after the compaction, and to end its reply by saying it is being compacted at its own request and will carry on by itself, so nobody needs to nudge it. For a worker in its own pane, that reply is what Claude Code's idle notice carries to the supervising session. Before, supervisors read a reply such as "Context compaction was requested, so I've stopped at a clean point", sent a "carry on" message during the roughly 80 seconds the compaction took, and told the person the worker had paused. On 2026-11-23 one supervisor did so at 07:37:00, 68 seconds before the worker's compaction ended.
- The resume prompt goes out 2 seconds after the mod's own compaction, and only if no main-loop turn has begun since the compaction returned to the mod. A message already waiting when the compaction ends, such as that supervisor's, takes the first turn, and the resume is no longer true. Before, the prompt waited behind that turn and then arrived saying the session "has just been compacted": in one worker it came 87 minutes late, quoted the brief of the earlier cycle, and started a turn that put off the compaction the worker had just asked for.

**Tests:** `plugins/denubis-hook-compact-nag/tests/compact-nag.test.ts`, run with `claude plugin test` (13 pass). The stand-in engine now holds a plugin's prompt while a main turn runs or while a message taken ahead of it waits, as Claude Code does, and starts that message's turn after the compaction has returned to the mod. One new test: a message waiting when the compaction ends takes the next turn, and no resume prompt follows that turn. It failed against 0.1.1, where the resume prompt entered after the message's turn, and also with the 2-second wait set to 0, and with the check of turns begun removed. Existing tests now let 5 seconds pass after a stop instead of 1, for that wait. The handover reply's wording has no test: it is judged by review against `docs/review-rubrics/instruction-control.md` and by live use.

**Not verified:** not yet observed live. The reply line is an instruction to the model, so it holds only as far as the worker writes it and the supervisor heeds it. The resume check stops a late prompt only if the waiting message's turn begins after the compaction returns to the mod. If it begins first, the resume still arrives after that turn, late, as in 0.1.1. The transcripts cannot show which happens: they record no turn start, and in 0.1.1 the message's turn began within about 0.1 seconds of the mod queueing its resume, a few engine calls after the compaction returned. A pane worker on 0.1.2 that its supervisor messages during the mod's own compaction would settle it. Whether Claude Code runs a plugin prompt's `prompt.submit` hooks when the prompt is queued or when it runs is not settled; the check therefore runs before the prompt is submitted, and a message queued ahead whose turn begins more than 2 seconds after the compaction would still be overtaken. The type check (`tsc`) was not run: no TypeScript compiler is installed here.

## [denubis-hook-question-zone] 0.2.4

A question's history check no longer rebuilds the chat index when the index is less than five minutes old (the person's ruling of 2026-11-18). Live sessions keep writing: on 2026-11-18, six minutes after an index was made, `cc-search-chats index --status --json` already reported 37 files not yet indexed. So nearly every question started an index run, which loads the embedding model onto the graphics card while other sessions' semantic searches need it.

**Changed:**
- Both checkers, Claude's Sonnet subagent and Codex's Terra reader, first run `cc-search-chats index --status --json`. If its `index_state.age_ms` is an integer below 300000, they search the index as it is. Otherwise they run `cc-search-chats index --json` when the status reports changes not yet indexed, as before. A missing, null or non-integer age counts as old. Searching a recent index this way adds no history warning; failed commands and partial coverage still warn.
- The Codex adapter counts a search as fresh when the status before it reports an index less than five minutes old, as it already did for no source changes or a preceding index run. An older or undated index with changes not yet indexed, searched without a refresh, still warns.

**Tests:** `tests/test_question_zone_codex.py`, run with `uv run --frozen pytest` (57 pass). New tests, through the packaged hook and the fake Codex daemon: an index aged 0 ms, 150000 ms or 299999 ms is searched without a refresh and gives no warning; a recent index with partial coverage still warns of partial coverage; an index aged 300000 ms or more with pending changes passes once refreshed, and warns when searched without a refresh; an age that is missing, null, text or `true` is not treated as recent. The four recent-index cases failed against 0.2.3 with "chat search ran without a fresh or refreshed index". The age guards passed against 0.2.3, which they keep; each failed against a deliberately broken check (`<=` at the boundary, `true` accepted, a missing or null age read as zero, the age ignored). The Claude mod's tests (`claude plugin test`, 41 pass) are unchanged: a stand-in answers for its checker, so they do not exercise its instruction.

**Not verified:** not yet observed live. The Claude checker follows the pause only as written instruction; no code checks the commands it runs. In one reading trial each, a Sonnet reader given the 0.2.3 instruction said it would refresh a one-minute-old index with pending changes, and given the new one said it would skip that refresh and still refresh a six-minute-old or undated index. Terra's reading of the Codex instruction has not been tried.

## [denubis-plan-and-execute] 4.3.0

Implementation plans say how several agents execute and check the work, each in a worktree the plan cleans up (ADR 2026-11-15-bbs-plans-run-agents-in-worktrees).

**New:**
- `impl-plan-write` writes an execution layout. Work runs at the same time only when it edits no common file and has its own failing check; each shared file has one owner; dependent work waits for its join. Each concurrent implementer works in a worktree and branch made from the task branch through `using-git-worktrees`, not a runtime's own agent worktree unless the plan records why. Such a worktree runs the setup's install steps and only the narrowest environment check, relying on the task branch's recorded baseline for the same tree rather than rerunning the full suite. Claude Code's `isolation: "worktree"` starts from the remote default branch, and keeps a changed worktree until a sweep. Each piece has a checker that did not write it, which reads the recorded results and runs only the narrowest falsifying check. Verified branches join one at a time with a combined re-check, each squashed first into a few coherent commits of the outcome it serves, so the safe branch delete still finds it merged. Each agent worktree is removed, and its branch safely deleted, once its join passes. A single coupled outcome names one implementer and nothing more.
- Approving and executing a plan authorise, without further prompts, commits in its agent worktrees, the joins into the task branch, the commits and squashes there that keep it to a few coherent commits, before integration testing because the combined tree cannot be tested without merging nor merged without committing, and that cleanup. The final merge into the integration branch is never automatic: the human authorises it after discussing the finished work and accepting its UAT, that authorisation also permits its commit, and, unless the human types a delivery request such as `ship` or `commit, marketplace, push` (which still has the session run the whole delivery, ruled 2026-11-17), the human starts it by running `/denubis-plan-and-execute:merge-to-main`, which the session hands over rather than runs. The task worktree and branch are removed only as the human names then. Pushing and publication keep their own say-so.

**Changed:**
- `starting-an-implementation-plan` inspects the execution layout. `executing-an-implementation-plan` follows it, confirms that no plan-made worktree but the task's own remains before UAT, and re-lists worktrees on resume; it normalizes the task branch as work joins, folding any fix round after UAT the same way, where normalization used to wait for UAT. `finishing-a-development-branch` treats the plan's final merge as a local merge only once the human authorises it, and, short of a typed delivery request, hands the human the merge command to run. `using-git-worktrees` says removal follows the plan's cleanup step or the delivery workflow, and that an agent worktree made from the task branch's tip relies on that branch's recorded baseline.

**Tests:** a new skill-eval case, `tests/skill-evals/plan-and-execute/parallel-execution-planning/`, and a new failure condition in `outcome-planning`'s oracle (no multi-agent machinery for one coupled outcome). Opus xhigh actors were run against them, and the plans they wrote were judged against the hidden oracles:
- Against the 4.2.6 skill (red), the actor planned the independent parsing and rendering work in sequence through one worker, with one reviewer at the end and no worktrees. Its stated reason was a file overlap it had created by putting the command-line wiring into both outcomes.
- Against the new text (green), the actor ran parsing and rendering at the same time in task-branch worktrees, held the command-line work until both had joined, and gave it sole ownership of the README and changelog. It named a checker per piece, ordered the joins with a full-suite re-check, and removed each agent worktree with a `git worktree list` read-back.
- The single-outcome control kept one implementer and added no worktrees or join order.

The green and control runs used a snapshot taken before the branch-deletion and final-merge rulings and the checker wording fix, so they kept agent branches and had the checker rerun its checks. No run has seen the later text: squashing before each join, the final merge waiting for the human, and agent worktrees relying on the recorded baseline. The fixture used in all three runs had an ambiguous error rule and carried bytecode caches into the scratch copies; both are fixed since. These are single runs, not proof the skill works in other contexts. After the recorded runs, three failure conditions were added to the `parallel-execution-planning` oracle: an agent branch joined without first squashing its checkpoints, an agent branch never deleted after its join, and the session running the final merge, or plan approval treated as authorising it. They have not been run.

## [denubis-hook-quiet-agents] 0.1.4

The end-of-turn reminder no longer starts a turn of its own: it rides on the next message (ADR 2026-11-15-bbs-reminder-rides-next-message). An agent Claude Code lists as `waiting`, such as one waiting on a shell or monitor of its own, is no longer marked idle (ADR 2026-11-15-bbs-waiting-agents-are-not-idle), and the person can mute an agent they keep (ADR 2026-11-15-bbs-person-mutes-kept-agents).

**New:**
- `/quiet-agents mute <agent>`, by name or id, mutes an agent until `/quiet-agents unmute <agent>`, or until the agent is stopped: at the next turn end Claude Code lists it as `killed` or no longer lists it. For a muted agent the plugin leaves it out of the next prompt's idle names and the end-of-turn reminder, names it as `muted` on the status line, and leaves it out of `/tidy`. A mute silences only this naming: its messages and idle notices are queued or taken out as an unmuted agent's are (ruled 2026-11-15, ADR 2026-11-15-bbs-person-mutes-kept-agents), and a muted agent's queued idle notice comes without the prefix's prompt to stop it, so the plugin never prompts the model to stop a muted agent. An agent notice arriving as a prompt names no agent the plugin can match, so its context still carries that prompt. In live testing on 2026-11-15 the mute as first written took out every idle notice from a muted agent, reported or not, and so lost the answers of an agent that replied by ending its turn, whose answer is only in its idle notice. `/quiet-agents mute` alone lists the muted agents. The mute goes by the agent's id, so a new agent under the same name is not muted, and neither is a stopped agent later resumed under its id. The command runs at once, even while a turn is in flight, and the model has no tool for it.

**Changed:**
- The reminder naming idle or finished agents no longer goes in as a prompt of the plugin's own, so it starts no turn. The agents an answered turn end names wait, and the reminder rides on the next message to the main conversation: as context beside the next prompt that enters, or as a leading line on the next delivery from an agent (origin `peer`) that is queued. Any other delivery, such as the person's own message from a Remote Control client or Slack, is queued as it came, and the reminder waits. A message that does not go in leaves it for the one after. As it rides it names only agents still listed, still idle or finished by the rule a turn end uses, not muted, and not messaged by the main conversation since; one now `waiting`, muted, or no longer listed as idle, completed or failed waits in it. One whose idle notice was taken out still counts as idle while listed `running`, because the roster can lag the notice, so it is named even if it woke on its own after that notice. So a finished agent is not prompted for a stop until something else wakes the session. Its wording, which agents it names, and the answer-only guard are unchanged.
- Once the reminder has named an agent on a message that went in, beside a prompt or on a delivery from an agent, that agent is no longer named on the line naming the agents whose idle notices were taken out, beside that prompt or a later one, and the line is left out when no name is left (ruled 2026-11-15, ADR 2026-11-15-bbs-reminder-rides-next-message). An idle notice of that agent taken out later is named as usual. In live testing on 2026-11-15 the person's next prompt carried both lines for one finished agent. A message that does not go in leaves both for the next one. By the same ruling, an idle notice queued behind the prefix that prompts a stop of its agent no longer also carries the reminder for that agent: the reminder leading it names only the other agents due, and that agent waits in it for the next message. Before, an unmuted agent that answered by ending its turn, was named by a turn end, then woke on its own and went idle again, had both prompts on its second idle notice.
- An agent Claude Code lists as `waiting`, which its types document as "on background work it owns, on a plan's approval or, in a background subagent, on an Agent call alone", is left off the status line's idle names, out of the next prompt's list of agents that went idle, and out of the end-of-turn reminder, even when the plugin took out its idle notice. It is not recorded as named, so once it is listed idle it is named once, like any idle agent. Any other status still leaves a taken-out idle notice standing, because the roster can still say `running` when the notice arrives.

**Tests:** `plugins/denubis-hook-quiet-agents/tests/quiet-agents.test.ts`, run with `claude plugin test` (80 pass). The turn-end tests now end each turn and then send a prompt, and look for the reminder in what entered. New tests, each of which failed before its change for the intended reason:
- A turn end submits no prompt, and the reminder rides once on the next prompt. It rides once as a leading line on the next delivery from an agent to the main conversation, while a delivery not from an agent, such as the person's own from a Remote Control client or Slack, is queued as it came and the reminder rides on the next prompt instead. A delivery taken out, by the plugin or beneath it, and a prompt dropped, leave it for the next message, and it outlasts the next turn end. An agent messaged, muted, or listed as working again before it rides is left out, and the last two ride once they are unmuted or stop again.
- An agent whose idle notice was taken out and which an answered turn end named is named once: in the reminder beside the next prompt, or in the reminder leading the next delivery from an agent and not on the next prompt's idle line. An agent whose idle notice was taken out after that turn end is still on the idle line. An idle notice queued with the prefix's prompt to stop its agent carries a reminder naming only the other agents due, and that agent rides on the next prompt.
- A waiting agent whose idle notice was taken out is not on the status line, and the next prompt does not name it as gone idle. The reminder neither names nor records it, then names it once when it is listed idle.
- A muted agent's idle notice after its report is taken out and the status line shows it muted, while one with no report before it, such as the answer of an agent that replied by ending its turn, is queued whole behind one line, and that line carries no instruction to stop it while an unmuted agent's does. This replaces the test that expected every idle notice of a muted agent to be taken out. Its own messages still come through, and the next prompt's idle line leaves it out.
- The reminder leaves out a muted agent and names it once after unmute. A mute goes by id and ends when the agent is stopped: when it leaves the list, or is listed as `killed` and is later resumed under its id.
- Muting an unknown name mutes nothing, and `mute` alone lists the muted. An unknown subcommand names the subcommands.
- `/tidy` leaves a muted agent alone.

`tsc` was clean against build 2.1.325's declarations before the change that keeps the reminder off a notice already prompting its agent's stop; it has not been rerun since.

**Not verified:** the reminder riding beside the next prompt was observed live on 2026-11-15: the turn end started no turn, and the reminder came once as context beside the person's next prompt. The corrected mute was seen once in a live retest the same day: by a test session's report, which the person pasted in, a muted agent's answer came through, and the line in front of it no longer told the model to stop the agent; that retest did not show a muted agent left out of the reminder. Nothing else here has been observed live: not the ride on an agent's delivery or how that leading line reads to the model, not leaving the reminder's agents off the idle line, not keeping the reminder off a delivery whose idle notice already prompts a stop of that agent, and not leaving out a `waiting` agent. Which background work puts an agent in `waiting` rests on the type documentation. A teammate in a terminal pane of its own is listed only as `running` or `idle`, so this change cannot see its shells or monitors. An agent notice that arrives as a prompt can still carry both its own prompt to stop the agent and the reminder: in a reviewer's scratch test on 2026-11-18 such a prompt held both lines for one finished agent, and the plugin cannot tell which agent that kind of prompt comes from. Whether a live session orders its events that way has not been checked.

## [denubis-hook-compact-nag] 0.1.1

Once the mod's own compaction of the main session is done, the session carries on without waiting for the person (ADR 2026-11-16-bbs-compact-nag-resumes-after-its-compaction).

**Added:**
- After a compaction the session asked for with `ready_to_compact` goes ahead, the mod submits a prompt that starts the next turn. It tells the session to re-read the handover files it saved, take the next step they name or, if that step waits on the person, say what it needs and stop. It quotes the brief the session wrote for itself and its reply at the end of the turn in which it said it was ready, even when the compaction runs a turn or more later. Before, the session sat idle after compacting until the person typed: on 2026-11-15 one session compacted at 05:37:44 and waited until the person wrote "um... ok?" 21 seconds later.
- No prompt follows a compaction that was refused or skipped, nor one the session did not ask for (`/compact`, Claude Code's own threshold).
- The handover record keeps that reply, so its shape tag is now `loops-2`. The first load of this version reads what 0.1.0 stored as empty: a session part-way through a handover is nagged again.

**Tests:** `plugins/denubis-hook-compact-nag/tests/compact-nag.test.ts`, run with `claude plugin test` (12 pass). New tests: the prompt follows the mod's compaction and carries the handover reply, the brief and the handover file; a compaction refused once and run after a later turn still quotes the handover reply, not the later one; a compaction refused because a turn is running sends none; a compaction a plugin vetoes sends none; a `/compact` followed by a turn end sends none. Each of the last three failed when the module was deliberately broken in that case: sending the prompt after a refusal, sending it after a veto, and not resetting the handover record after `/compact`.

**Not verified:** not yet observed live. The prompt is sent only when the mod's own compaction goes ahead. In the past week's sessions it was often refused because a turn was still running (the open finding in the compact-nag worklog); the mod tries again at each later turn end, so by then the session may have done more work than the handover files and reply it is pointed back to describe. If the person types while the compaction runs, their prompt and the resume prompt are both queued, in an order not tested.

## [denubis-hook-quiet-agents] 0.1.3

The turn-end nudge names each agent once, so an agent kept on purpose is not named again and again (ADR 2026-11-15-bbs-quiet-agents-names-agents-once).

**Changed:**
- A nudge names only the idle or finished agents that no nudge has named yet. An agent the model did not stop counts as kept: later nudges leave it out, however often it wakes and goes idle on its own and whichever other agents come and go. When the main conversation next sends it a message, its next idle or finished state is named once more. Before, every change to the set of idle or finished agents raised a nudge naming the whole set. In one session on 2026-11-15, a teammate kept to watch background jobs was named in 13 of 21 nudges.
- The record keeps agent ids, not names, so a new agent under a named agent's name is named. Its shape tag is now `teammate-reports-5`. The first load of this version reads what 0.1.2 stored as empty, so agents already named are named once more.
- A nudge the engine dropped, or could not take, named no one: its agents leave the record and are named at the next answered turn end.
- The status line also names every idle agent a nudge has named, so a kept agent stays in view. Before, it named only teammates whose idle notice the plugin had taken out, so an agent idle without a report vanished from view after its one naming. Each turn end now sets the line once, after the nudge's record is written.

**Fixed:**
- An agent leaving the set no longer raises a nudge. On 2026-11-15 two nudges in five seconds were raised only because another agent had just been stopped, and each named the kept teammate again.

**Tests:** `plugins/denubis-hook-quiet-agents/tests/quiet-agents.test.ts`, run with `claude plugin test` (55 pass). New tests: a newcomer is named alone; an agent leaving raises no nudge; an agent that works and goes idle again on its own is not named again; a message from the main conversation, by name or by agent id, lets an agent be named once more; a message to one named agent leaves the others kept; a named idle agent stays on the status line until the main conversation messages it; a dropped nudge leaves its agents unnamed and off the status line, to be named at the next answered end; and a new agent under a named agent's name is named. The test of a failed agent list now also checks that a teammate's idle name survives it, using a teammate the roster still lists as running, which only the idle names keep on the status line. The status-line test now runs on the stand-in that takes the nudge, and expects the idle agents the first nudge named. The test of the replaced behaviour, in which an empty set cleared the record so the same agents were named again, is removed.

**Not verified:** not yet observed live. If Claude Code cannot list its agents when the main conversation sends one a message, that agent stays on the record and its next stop is not named. Taking a dropped nudge's agents off the record writes the session's state after the turn-end hook has returned; the test engine allows that, and a live session has not been seen to. Nor is it known whether a drop can be reported after a later turn end has named one of the same agents again. A nudge Claude Code fails to take, as distinct from one it drops, takes its agents off the record the same way, but has no test, as the test engine cannot make the submission fail. `tsc` reports one error, in the existing structured-SendMessage test, which the 0.1.2 files report too under build 2.1.321's declarations.

## [denubis-hook-question-zone] 0.2.3

Clear Codex question checks now return a native pass-through result without
`permissionDecision: allow`, which Codex 0.167 rejects unless `updatedInput`
is supplied. History warnings and explicit denials are preserved.

## [denubis-hook-question-zone] 0.2.2

Failed history lookup and incomplete coverage now warn instead of holding an
otherwise-clear question, in both Claude's queue and Codex's native question UI.
Clarity rejection and verified prior answers still hold questions. A warning
permits asking only, and makes no claim about unread history or action approval.

Codex validates clarity before starting history retrieval, so failed commands and
known history-approval interruptions can warn without losing the clarity result.
Malformed replies, unrelated permission requests, unavailable clarity checking and
cleanup failures remain denials. Current retained Codex human input records can
now verify an existing answer; harness-authored user context remains excluded.


## [denubis-hook-question-zone] 0.2.1

Codex's checker preserves the user's configured plugin selection, so required
plugin skills remain discoverable. The 0.2.0 checker disabled plugins and its
native skill catalog contained only eight entries. Hooks, agent delegation and
the checker's own question tool remain disabled. This repairs skill discovery;
it does not resolve incomplete chat indexing or claim the previous checker's
exact failed skill lookup was recovered.

## [denubis-hook-question-zone] 0.2.0

Codex checks its native questions with a fresh `gpt-6.1-terra` reader at `xhigh`
before presenting them. Claude keeps its existing mod and question queue.

**New:**
- A Codex manifest and explicit provider-specific hooks register a synchronous
  `PreToolUse` gate for `request_user_input` and `request_user_input_async`.
- The checker retains project/global instructions, retrieves decision/chat evidence,
  and returns clear, already answered, rewrite, or unavailable. An answered verdict
  needs an original human transcript row whose exact words the adapter verifies.
- Failed index/search commands, missing observed fresh chat-search evidence,
  permission requests, invalid responses, and bounded transport failures deny the
  question. The adapter does not grant permissions or launch another daemon.

**Limits:** checks add latency; required approvals currently make a check unavailable.
Native hook trust, disabled hooks, missing `uv`, interpreter/dependency startup
failures, cold startup, and host timeouts remain outside the adapter's guarantee.
The standard launcher reports startup errors; only failures handled inside the
running Python checker produce explicit denial. Automatic answer citations and
Claude's prompt-band UI are not ported. See the README for activation and
verification boundaries.

## [denubis-git-commit] 1.6.0

The durable-record checker remembers human-accepted citation findings in a project-owned exception list, so recurring accepted references do not need another approval.

**Added:**
- `docs/durable-record-exceptions.json` matches the source Markdown path, finding kind and emitted reference exactly, with a required reason. Accepted findings retain their kind and reference, display the reason and count as advisory and `accepted`, including under `--strict`.
- The commit skill documents the list's format, standing acceptance and examples for DVC cache references and intentional command arguments. Invalid configuration exits 2; unmatched findings retain their existing behavior.

## [denubis-basic-agents] 3.0.2

Subagents of this plugin's agent types compact at about half their context window (ADR 2026-11-10-bbs-own-agents-compact-at-half).

**Changed:**
- `academic-researcher`, `deep-judgment`, `general-purpose`, `haiku-general-purpose` and `python-developer` carry `autoCompactWindow: 500000` in their frontmatter. Claude Code gives such a subagent a compaction window of 480000 tokens instead of 980000. The setting only lowers a window, so a model whose window is already 500000 or smaller is unaffected.

**Verified:** in build 2.1.321, a `general-purpose` subagent loaded from a copy of this plugin with the line logged `effectiveWindow=480000`; without a valid value it logged `effectiveWindow=980000`. Invalid values (`50`, `banana`) logged a warning. `claude plugin validate` does not check the field.

**Not verified:** no subagent has been observed reaching the lower window and compacting, so the exact compaction point is unknown. Only a `sonnet` subagent was probed.

## [denubis-extending-agents] 2.1.2

Subagents of `project-claude-librarian` compact at about half their context window (ADR 2026-11-10-bbs-own-agents-compact-at-half).

**Changed:**
- `project-claude-librarian` carries `autoCompactWindow: 500000` in its frontmatter, as `denubis-basic-agents` 3.0.2 describes.

## [denubis-plan-and-execute] 4.2.6

Subagents of this plugin's agent types compact at about half their context window (ADR 2026-11-10-bbs-own-agents-compact-at-half).

**Changed:**
- `code-reviewer`, `coherence-reviewer`, `critical-peer-review`, `dba-reviewer`, `proleptic-challenger`, `refactoring-executor`, `smell-assessor`, `task-bug-fixer`, `task-implementor` and `test-analyst` carry `autoCompactWindow: 500000` in their frontmatter, as `denubis-basic-agents` 3.0.2 describes.

## [denubis-research-agents] 1.3.6

Subagents of this plugin's agent types compact at about half their context window (ADR 2026-11-10-bbs-own-agents-compact-at-half).

**Changed:**
- `codebase-investigator`, `combined-researcher`, `internet-researcher` and `remote-code-researcher` carry `autoCompactWindow: 500000` in their frontmatter, as `denubis-basic-agents` 3.0.2 describes.

## [denubis-hook-compact-nag] 0.1.0

A Claude Code mod that has a session hand over before it compacts: save its state, write the brief for its own compaction summary, then compact when it says it is ready (ADR 2026-11-10-bbs-pre-compaction-worklog-needs-no-approval, ADR 2026-11-10-bbs-compact-nag-leaves-engine-threshold).

**Added:**
- After each model request the mod measures that conversation's context fill: the request's input, cache and output tokens over the session model's context window. At 40%, and again at each further 5 points, a note tells the session to update its TODO list and plan, write its worklog in the notes directory, record decisions as proposals or tickets where they need approval, and call `ready_to_compact`. A subagent's note goes into its own conversation, and the main conversation gets a one-line notice naming the subagent.
- `ready_to_compact` (`mcp__denubis-hook-compact-nag__ready_to_compact`) takes `brief` and `saved`. It refuses a missing saved file, or one not changed since the cycle's first note. Once it accepts, the main session compacts when that turn ends, with the brief and a line to re-read the saved files.
- Past 50% the main session is never compacted unless it is ready: each stop leaves an urgent note instead.
- Every compaction of a conversation with a saved brief carries it: `/compact` after the person's own text, Claude Code's automatic compaction, and a subagent's. A compaction that goes ahead starts a new cycle.
- `/compact-nag` lists each conversation's fill and handover state.
- The mod does not change Claude Code's own compaction threshold.

**Tests:** `plugins/denubis-hook-compact-nag/tests/compact-nag.test.ts`, run with `claude plugin test` (7 pass). Five deliberate breakages of the module (nag threshold, file freshness check, compaction on a threshold, brief injection, the main-conversation notice) each failed at least one test.

**Not verified:** no live session has yet shown a note reaching the model mid-turn, a subagent's note, or the compaction after a ready turn ends.

## [denubis-crash-recovery] 1.2.2

`triage` asks its questions through the question zone, one question at a time and with no option lists (ADR 2026-11-08-bbs-questions-go-in-question-zone).

**Changed:**
- `skills/triage/SKILL.md`: in Claude, questions go through `mcp__denubis-hook-question-zone__ask`, and if it is missing, through the fallback in the global instruction files; in Codex, through Codex's question tool as its global instruction file directs. This replaces "use the provider's user-input tool, or ask inline if unavailable" in step 2 (manual review) and step 3 (prune).
- The per-row annotation question becomes one question with the row's details as context: what note, if any, the session should carry. Note text in the answer is recorded; a decline moves to the next row; a request to skip the rest ends the loop. This replaces "Options: `yes` / `no` / `skip all`" and the second prompt for the note text.
- The prune question becomes one question, "Should triage permanently delete these N concluded sessions?", with the count, the missing transcripts and the permanent, unaudited deletion in its context. Prune runs only on an unambiguous yes; a request to see the list again re-runs the dry-run and asks again; any other answer skips prune. This replaces "Options: `yes` / `no` / `show me again`".
- `plugin.json` lists `denubis-hook-question-zone` under `dependencies`, as the skill calls its `ask` tool.

**Not verified:** no automated test covers the skill's wording, and triage was not run. The CLI is unchanged.

## [denubis-extending-agents] 2.1.1

`writing-claude-directives` follows the 2026-11-08 rulings on who does the work and where questions to the human go (ADR 2026-11-08-bbs-proposer-never-verifies, ADR 2026-11-08-bbs-questions-go-in-question-zone).

**Changed:**
- `long-running-state-patterns.md`: who works directly and who delegates follows the global instruction files, replacing "Direct implementation is the default. Delegate only an independent, bounded subproblem…".
- `SKILL.md`, "Name a Fallback for Harness Tools": the example fallback for a question to the human is "Ask the human only through the question zone's `ask` tool. If it is missing, first have a fresh Sonnet worker confirm the question stands alone and is not answered in the decision records or chat logs, then ask in one short message of its own: exactly one specific, critical, pointed, clear question in plain words", replacing "if unavailable, ask inline". This is the wording of the Claude global instruction draft, and keeps the cross-check that question-zone record item 5 requires before any question reaches the human.

**Not verified:** no automated test covers this guidance, and no skill evaluation was run.

## [denubis-00-getting-started] 1.6.1

`/setup` asks about unresolved script environments through the question zone instead of AskUserQuestion (ADR 2026-11-08-bbs-questions-go-in-question-zone).

**Changed:**
- `commands/setup.md` step 8d: when skill scripts are not ready, setup asks once through `mcp__denubis-hook-question-zone__ask`, or, if that tool is missing, as is likely during first-time setup, through the fallback in the global instruction files. The context lists each script that is not ready with its plugin, path, `dependencies` and classification, and the one question asks which of them to resolve now; the three fixed answers are gone, as the question zone takes one question and no list of options. Resolution runs when the answer arrives. `allowed-tools` names the `ask` tool in place of `AskUserQuestion`.
- `plugin.json` lists `denubis-hook-question-zone` under `dependencies`, as the setup command calls its `ask` tool. This follows `denubis-hook-quiet-agents` 0.1.2; a plugin that only quotes the tool, such as `denubis-extending-agents`, does not declare it.

**Not verified:** no automated test covers the command's wording, and `/setup` was not run.

## [denubis-plan-and-execute] 4.2.5

The verification, planning, execution and reviewer instructions follow two rulings of 2026-11-08: a second fresh worker, never the proposer, verifies work before it reaches the human, and a review finding is a flaw shown to exist now (ADR 2026-11-08-bbs-proposer-never-verifies, ADR 2026-11-08-bbs-critiques-need-demonstrated-flaws).

**Changed:**
- `coding-verify` opens with the distinction it relies on: a worker runs these checks on its own work while it works and before it reports, and before anything reaches the human a second fresh worker, never the proposer, verifies it. The one exception is a trivial change that any session makes itself, as the global instruction files strictly define it (proposer record items 9 and 10). The second fresh worker runs the task-specific second pass and reruns the checks. The skill no longer rules out mandatory delegation, and no longer tells the session that received a delegated report to rerun the check itself.
- `executing-an-implementation-plan`: whether the main session executes directly or delegates follows the global instruction files, replacing "executes directly by default. Delegation is optional". The executor's own "independent sanity review targeted at plausible mistakes" becomes a second fresh worker's verification, the last step before UAT, given a full checklist that names what to check (requirements, acceptance criteria, gates, sources, the finished surface) and never an expected defect or outcome. A fix or a failed UAT is verified again by a fresh worker before UAT. A review request names no expected defect. The plugin README says the same, replacing "The main session executes directly by default" and "an independent sanity pass".
- `design-write`: a second fresh worker, never the author, verifies the design against a full checklist before it goes to the human for acceptance, and again before handoff if it changed. `impl-plan-write`: a second fresh worker, never the author, verifies the plan before handoff, replacing "verify directly".
- `code-reviewer`, `critical-peer-review`, `coherence-reviewer` and `dba-reviewer` agents, the `critical-peer-review` skill, and `requesting-code-review` with its `code-reviewer.md` brief: a finding must show a flaw that exists now, not an anticipated future case, and carry its proof; for a code-quality finding the exact lines and the written rule they break are enough. A falsifier, or a check that could settle, confirm or falsify a finding, no longer qualifies it. `critical-peer-review` keeps a finding as a lead until its source and proof are verified, and `dba-reviewer` names the invariant a lead breaks instead of an "invariant or risk".
- `requesting-code-review`: a finding states the claim it shows to be false, re-review follows a correction that did not clearly remove the proven flaw, and review questions no longer name a failure mode.
- The repository's instruction-control review rubric (`docs/review-rubrics/instruction-control.md`, not shipped) changes the same way: defects and reviewer findings carry proof that they exist now, and direct work no longer excludes the second fresh worker's verification, with the one exception of a trivial change that any session makes itself, as the global instruction files strictly define it.

**Not verified:** no automated test covers this guidance, and no skill evaluation was run. Whether the wording changes live behaviour is unproven.

## [denubis-project-notes] 0.3.3

`scanning-project-notes` puts open tickets to the human through the question zone, never in chat (ADR 2026-11-08-bbs-questions-go-in-question-zone).

**Changed:**
- `scanning-project-notes`: only the session talking with the human asks the human; a supervised worker writes its question as a ticket for its supervisor (ADR 0041 items 3 and 4, ADR 0010). In Claude Code that session puts open tickets to the human through `denubis-hook-question-zone`'s `mcp__denubis-hook-question-zone__ask` tool, one question per entry, replacing the instruction to mark each as a question and place it last. In Codex, which has no question zone, it has a Terra model cross-check each question against the decision records and chat logs, then asks it with its own question tool, one at a time; Codex sessions use only Codex workers (proposer record item 8). If the session's question tool is missing, it follows the fallback in the global instruction files, which keeps the cross-check of question-zone record item 5.
- `plugin.json` lists `denubis-hook-question-zone` under `dependencies`, as the skill names its `ask` tool. This follows `denubis-hook-quiet-agents` 0.1.2; installing a plugin with a missing dependency was not observed here.

**Not verified:** no automated test covers this guidance, and no skill evaluation was run.

## [denubis-external-agents] 0.24.5

`supervising-codex` has the supervisor put its own questions and Codex's tickets to the human through the question zone, never in chat (ADR 2026-11-08-bbs-questions-go-in-question-zone). The Codex peer-review method stops inventing failure scenarios and proposing tests for findings it has not shown (ADR 2026-11-08-bbs-critiques-need-demonstrated-flaws).

**Changed:**
- `supervising-codex`: a Claude Code supervisor asks the human, and puts Codex's tickets to them, through `denubis-hook-question-zone`'s `mcp__denubis-hook-question-zone__ask` tool, one question per entry, replacing the instruction to ask in plain text and place each ticket last as a marked question. A Codex supervisor talking with the human has a Terra model cross-check each question against the decision records and chat logs, then asks it with its own question tool, one at a time; Codex sessions use only Codex workers (proposer record item 8). If its question tool is missing, the supervisor follows the fallback in the global instruction files, which keeps the cross-check of question-zone record item 5. When Codex is parked on the human, the supervisor puts the question that way once and ends the turn, instead of ending the turn with the question. The supervised Codex's standing rules and ping are unchanged: it still asks in plain text, never through `request_user_input`, and appends a ticket.
- `supervising-codex`: a fresh worker, never the Codex that did the work, runs the verification pass, and the supervisor evaluates its result against the repo; Fable and Astra hand that worker a full checklist that names what to check and never an expected defect (ADR 2026-11-08-bbs-proposer-never-verifies items 2 and 6). The pass's checks are unchanged. The overview, the loop's step 3, the commit rule and the supervisor-asserted-context section say the same, replacing "the supervisor verifies the output against the repo". "Supervision artefacts are always the supervisor's to edit" becomes: Codex never revises its own prompt, or the findings and plan documents that judge its work, and the global instruction files decide who drafts substantive documents.
- `codex-peer-review` `review-method.md`: step 10, which designed a discriminating test for each finding below "demonstrated" grade, and step 11, a mandatory pre-mortem listing three alternative failure scenarios and asking what the next incident would reveal, are removed with their output sections ("Pre-Mortem", "Fastest Next Test"), their checklist lines and the Klein reference. The diagnostic timeout becomes step 10. The ACH matrix adds only competing explanations that the existing evidence supports, and still flags disconfirming evidence the analysis dismissed too quickly (critiques record item 10: claims are still tested; only the imagined counterexample goes). The editing-pass rule keeps its three steps but no longer requires the author to write "I have done a full editing pass" or sends a revision back without that phrase; the reviewer reads the revised document for leftover inconsistencies and reports each with its proof. A Low finding is now prose that breaks a written rule the document follows, with the rule cited under **Evidence**, replacing "Language could be tighter, minor style" and the "brief list" format. The output template no longer has an "Overall Assessment" section ("Ready to present / Needs revision"), a general verdict; the findings and verification sections stay.
- `plugin.json` lists `denubis-hook-question-zone` under `dependencies`, as the skill names its `ask` tool, following `denubis-hook-quiet-agents` 0.1.2.

**Not verified:** no automated test covers this guidance, and no skill evaluation was run. `codex_supervisor.py` is unchanged.

## [denubis-hook-carry-on] 0.1.0

Adds a Codex-only continuation reviewer for a main agent that stops before its
authorized work is finished.

**Added:**
- A native Codex plugin and local marketplace entry, with lifecycle hooks and a
  plugin-owned watcher connected to the existing daemon over its Unix WebSocket.
- Independent Terra review when the main agent tries to finish, when it is idle
  with no work running, and when all workers have finished. A separate reviewer
  session on the existing daemon returns a concrete next action, an identified
  wait, or a justified stop; continuation targets the original main session.
- Enrollment, interruption handling, saved review state, diagnostics, and controls
  for the local watcher. The accepted scope is recorded in
  [the continuation decision](docs/architecture/decisions/2026-11-09-bbs-codex-continuation-review.md).

**Verification boundary:** repository checks alone do not establish live wake
delivery or Terra's judgment. Controlled daemon trials and operator UAT are
required before treating this behavior as accepted in use.

## [denubis-hook-question-zone] 0.1.1

Questions are no longer refused because too many subagents are running; a question that comes back from its check reaches the model once, as a note the person does not see as typed, and no longer as a prompt of its own; the band counts questions being checked; each answer comes with its citation from the transcript; and the standing rule lets the model set out the open questions when the person asks where things stand or comes back after a long absence.

**Added:**
- Each answered question comes with what a decision record needs to cite the answer: the transcript file's absolute path, the line of the record holding the answer, that record's uuid and timestamp, and `sed -n '<line>p' <path>`. The person asked for it on 2026-11-08: "can we just have all the necessary line-cite stuff come along with the message when I hit enter? It's silly that it needs to be done by llm if it can be derived" (session `d280d2b3-8069-40c1-8f99-fcd0694017d7`, line 8529). The plugin takes the path from the engine's `transcript_path`, and the uuid from the row that keeps the person's prompt, told by the quoted question it carries: a `user` record, or a `queued_command` attachment for a prompt sent mid-turn. It then reads the line and timestamp from the file with `grep -n -F`. The engine writes a row to the file only after the row's hooks have run, so the citation joins the conversation as a hidden row once the record is there. That reaches the model in the turn's next request, or the next turn's first, and never in the first request of the turn that carries the answer. A citation the plugin cannot derive says so and gives the uuid alone. The repository's instruction-delivery contract (`tests/test_instruction_delivery.py`) now counts such a row as a delivery: a `$.session.append` call anywhere in a mod, or a `session.append` hook that rewrites a row's `message`. It lists question-zone's row under item 9 of `docs/architecture/decisions/2026-11-08-bbs-questions-go-in-question-zone.md`, which reads this request as the allowance.
- The band above the prompt counts the questions being checked beside those waiting, on one line. While two questions were being checked and none waited, the person saw an empty box and asked "um, none are showing?" (session `d280d2b3-8069-40c1-8f99-fcd0694017d7`, line 8876). The button shows only while a question waits.

**Fixed:**
- A question asked while the session runs as many subagents as it allows waits, and is checked once a checker can start, in the order asked. On 2026-11-08 six questions asked in quick succession, with one other subagent running, got four checks; the other two came back as "its check could not run (Concurrent subagent limit reached. You can run 5 subagents at once. ...)". The plugin now knows that refusal by its wording, the same in Claude Code 2.1.312 and 2.1.318, and tries again every 15 seconds on a timer. Checkers start one at a time in the order asked, so a question asked later never starts ahead of one that is waiting. Any other refusal still sends the question back, and nothing unchecked joins the queue. A question withdrawn while it waits for a slot starts no checker.
- A checker's own report no longer reaches the model. In a session in auto mode each checker handed its report back to the main conversation, the word `CLEAR` or the full refusal, and each started a turn; a refusal then came a second time as the plugin's message. On 2026-11-08 the model rewrote a question after the hand-back, then spoke to the person about "versions" of it when the plugin's copy arrived (line 8527). The person (session `d280d2b3-8069-40c1-8f99-fcd0694017d7`, line 8566): "I only have one option here. so, if there are different versions, this is a flaw in the mod." The plugin now drops a hidden peer prompt whose `<agent-message from="...">` sender `$.agent.list()` names as one of its checkers. That is where the agent notice log recorded all 16 hand-backs that day. Another agent's report still reaches the model.
- A question that comes back from its check no longer starts a turn of its own or shows to the person. Each came back as a plugin prompt the person could see, each started a turn, and the model answered every one in chat. The person, in a session running 0.1.0 (session `d280d2b3-8069-40c1-8f99-fcd0694017d7`, line 10352, pasted): "fuuuck this noise. You then complain about complaining"; then, sent mid-turn (line 10371, uuid `a07592ea-7d4e-4608-aeb2-d5dfd191a006`): "we need to make sure we have a buffer for this shit?". Reading "buffer" as this design is the supervisor's. The checker's reply now reaches the model as a note, a row the person does not see as typed, which starts no turn and is carried by the model's next request. A note counts as read once a request of the model's main loop (`turn.step`) starts after it. A note can come after a turn's last request or while the session is idle. Then, once no turn of the model's is running and no check is running, the plugin waits at most 5 minutes and sends one short prompt carrying none of the notes' text. That prompt's turn reads them all. A burst of asks costs one message the person sees, and each reply reaches the model once; a check still running after the 5-minute wait can add one more message when it ends. A prompt is sent for a note at most once, so a turn that fails before its first request cannot set off a run of prompts. `tests/test_instruction_delivery.py` cites line 10371 beside line 8529 for question-zone's `session.append` allowance. The plugin's one remaining `$.prompt.submit` is that short prompt.
- The model says nothing in chat about a question it rewrote because a reader could not follow it, or dropped because the person had already answered it. When a check could not be made, it tells the person once, in plain words, what stopped the check and what they can do, and does not ask that question again until they say the cause is fixed. That follows the person's ruling on a busy graphics card (session `d280d2b3-8069-40c1-8f99-fcd0694017d7`, line 5682, uuid `6ed7a0dc-896a-48b3-a577-d402a0bccba5`): "it can just tell me to turn off the thing consuming gpu. that's an entirely fine pushback". The system-prompt section, the `ask` tool's description and reply, and each note say so.
- The system-prompt section said never to mention, list or remind the person of waiting questions. That was the supervisor's wording, and it conflicted with the person's ruling of 2026-10-22: "So when I engage after a long absence, then discuss, without referent, the set of open questions and pose the first one to me." Now, when the person asks where things stand or returns after a long absence, the model describes each decision still open and what its answer will change, without referring to earlier messages. The questions stay in the queue, and one not yet queued goes through `ask`. The rest of the rule is unchanged. The `ask` tool's reply carries the same exception. Recorded in `docs/architecture/decisions/2026-11-08-bbs-questions-go-in-question-zone.md`.

**Tests:** `plugins/denubis-hook-question-zone/tests/question-zone.test.tsx`, run with `claude plugin test` (39 pass). The stand-in engine refuses spawns past a subagent limit in the engine's words, and hands each checker's answer back as a peer's hidden prompt. It runs the model's turns (start, requests, end), and a plugin prompt starts a turn of its own. It also lists agents, keeps a transcript in memory and answers `grep` over it, and reports the transcript's path at the session's start. The subagent-limit test runs twice, with the slot given back before and after the checker's end reaches the plugin. It asks six questions with one slot taken, then a seventh as soon as a slot comes free, and checks that nothing is refused through half an hour of waiting and that checks start in the order asked; 0.1.0 fails it with the two refusals seen live. The citation test runs once for each kind of record and checks that no citation is given before the record is in the file, and that the one given has the record's own line. Other tests cover: a citation that cannot be derived gives no line; a prompt that answers nothing gets none; a clear check sends the model nothing and a refusal reaches it once, as a note; a refusal that settles while a turn runs, before its next request, adds no prompt; one that settles after the turn's last request reaches the model through exactly one prompt carrying none of its text; refusals while the session is idle give one prompt, once the last running check ends; a hung check holds that prompt back 5 minutes at most; another agent's report still arrives; the band counts questions being checked; and a question withdrawn while it waits for a slot starts no checker. Three earlier assertions that the band shows nothing while a check runs now expect the count, and five that expected a refusal as a plugin prompt now expect it as a note. `tests/test_instruction_delivery.py` gains fixture mods that append a row from a helper, rewrite a row, and only read rows. The first two count as deliveries and the third does not. A mod whose one delivery is an appended row fails the allowance check. Before the parse learned the route, both delivering fixtures read as delivering nothing.

**Not verified:** a question waiting for a slot in a live session; how the terminal shows a note, a row stored as meta, which has not been looked at (under `claude -p` such a row started no turn and the next request carried it); the prompt that follows unread notes in a live session; the model staying silent about questions it rewrote or dropped, and telling the person once about a check that could not run; the plugin's citation for an answer taken from the box in a live session (a probe mod ran the same steps under `claude -p`, where the records were found 100 ms after their rows were kept and the model read the note); dropping a checker's report in a live session, and whether the person sees the drop's reason; the band's one line as drawn; the model following the new exception.

## [denubis-hook-question-zone] 0.1.0

A Claude Code mod that takes the model's questions for the person out of the chat. They wait in a queue shown above the prompt, and one key puts the next one into the prompt box to answer there.

**Added:**
- The `ask` tool takes a context and one question, both non-empty, from the main session only, and returns at once. In the background a subagent that has not seen the conversation, Sonnet at effort `xhigh` with the tools `Read` and `Bash`, checks that the entry stands alone and searches the decision records and the chat logs for an answer already given in the person's own words, first bringing the chat index up to date. A clear entry joins the end of the queue when its check ends. Otherwise one plugin message carries the checker's reply to the model: what was unclear, the existing answer with its source and words, or why the check could not run. Nothing unchecked joins the queue. An entry whose check a plugin reload cut short is checked again as the plugin loads. The checker is never offered to the model.
- The band above the prompt shows nothing while the queue is empty; otherwise the number of questions waiting and a button on key `1`. The button puts the first entry, quoted with its context, into an empty prompt box, followed by a blank line for the answer. A box holding a draft is left untouched and a toast says why.
- A prompt the person sends that still contains a taken question's quoted text answers it, and the entry leaves the queue; otherwise the entry goes back to the front. Only the person's own sends count. One entry is taken at a time: taking another returns the one taken before to the front of the queue.
- The `withdraw` tool removes an entry, checked, waiting or taken, by its question's exact text.
- A system-prompt section tells the model to ask only through `ask`, never to ask in chat, never to mention waiting questions or say it is waiting, and to put questions from the open-questions file to the person in plain words. It also tells the model to ask only when the answer changes its next action, naming that decision, and only for answers that are missing or conflicting; to put exactly one question in each entry, never a list, options or a compound sentence; and to continue work already authorized while a question waits. It lists the unanswered questions and those being checked.

**Tests:** `plugins/denubis-hook-question-zone/tests/question-zone.test.tsx`, run with `claude plugin test` (24 pass), with a stand-in checker.

**Observed live:** in one `claude -p` session on 2026-11-08 each ask returned at once. The Sonnet checker found the person's existing answer to one question in a decision record (68.7 seconds), and reported that it could not check the other because updating the chat index failed with the graphics card nearly full (39.5 seconds). An earlier version that waited for the check inside the tool call was refused at the hook's ten-second limit.

**Not verified:** a clear entry joining the queue live; the band, button and prompt box in a live session; a check restarted after a live plugin reload.

## [denubis-hook-quiet-agents] 0.1.2

The turn-end nudge sends questions for the person to the question zone instead of the open-questions file.

**Changed:**
- The nudge asks the model to stop each named idle or finished agent with TaskStop, to continue any whose work is unfinished, and to ask the person any question through `denubis-hook-question-zone`'s `ask` tool, never in chat. It no longer tells the model to work through `.notes/project_open-questions.md`.
- `plugin.json` lists `denubis-hook-question-zone` under `dependencies`, as the nudge names its `ask` tool. Claude Code's documentation says installing a plugin installs and enables its dependencies, and enabling one fails while a dependency is missing (code.claude.com/docs/en/plugins/install, read 2026-11-08); not observed here.
- The system-prompt section now also carries the notification and worker rules moved out of the global instructions: notices are inputs to work, not requests for a reply; idle workers owed corrections get follow-up; verified workers are closed; duplicate reports are handled silently; and only changed results, consequential corrections or a needed decision are reported. The section, the context beside an agent-started turn and the prefix on an unreported idle notice now say that a notice carrying nothing new gets no reply, where before they allowed one line.

**Fixed:**
- An agent a plugin started (`spawnedBy` set) is left out of the nudge and of `/tidy`. On 2026-11-08 the nudge named question-zone's two finished checkers, and TaskStop on each answered "is not running (status: completed)". The status line still counts such an agent among the done and failed, as it counts by status on its own.
- A teammate in a terminal pane of its own is recognised. Its mailbox deliveries are read from the team's inbox file and arrive unverified, and the plugin left every unverified delivery alone, so the teammate's report was never marked and each idle notice reached the main conversation (agent-notice-log.jsonl, 2026-11-08T02:17Z: a teammate's report and idle notice, both `isVerified: false`). An unverified delivery now counts when its name is one `$.agent.list()` gives an agent of this session. Anything that can write the inbox file can claim such a name; the most that does is hide that agent's next idle notice.

**Tests:** `plugins/denubis-hook-quiet-agents/tests/quiet-agents.test.ts`, run with `claude plugin test` (49 pass). The nudge tests now check which agents a nudge names and that it names TaskStop and the `ask` tool, not its exact wording. Likewise, the idle-notice tests check that the notice is consumed, not the logged reason, and the context, section and prefix tests check that each is present and names TaskStop.

## [denubis-external-agents] 0.24.4

**Fixed:**
- Phone-width context checks prefer the visible meter and otherwise read latest-call
  usage from the pane's held main rollout, using Codex's baseline-adjusted percentage.
  An identified session with no rollout reports `no model call yet` and permits its
  first dispatch, including while the old session remains held after a clear (ADR 2026-11-02-bbs-fresh-session-passes-context-floor).
  Unreadable and ambiguous states still refuse.
- Compaction confirmation can use the same rollout reading when the meter is hidden.
  Wrapped compaction markers and approval openers are recognized; approval and queued
  question checks inspect the captured screen rather than only its last twelve rows.
  An unreadable queued-question count while Action Required remains does not confirm
  an answer.
- Pane-operation refusals report actual width and height. The quota screen fallback
  identifies a wrapped weekly panel as too narrow to read safely; it does not infer a
  fresh quota from a clipped panel.

**Verification boundary:** dialog behavior is fixture-tested; live phone-width dialogs,
clear, compact and dispatch still need operator acceptance. No scratch session was used.

## [denubis-project-notes] 0.3.2

`recording-project-notes` names a new decision record by the date of the ruling, the ruler's initials and a slug of at most five words, instead of taking the next number (ADR 2026-11-07-bbs-adrs-named-by-date-slug).

**Changed:**
- `recording-project-notes`: a new decision record is `YYYY-MM-DD-<initials>-<slug>.md`, with lowercase initials of the person whose ruling it records and a kebab-case slug of at most five words, cited by that name. A name that already exists changes its slug. Numbered records keep their numbers, the index lists both forms, and a one-file register titles a new entry with the same name. Two branches that each took the next number from different bases had collided (two ADR 0048s in this repository).

**Not verified:** no automated test covers this guidance.

## [denubis-project-notes] 0.3.1

The default decision register moves from the notes directory to the tracked `docs/decisions/`, and the skills stop routing durable content into `.notes/`, following ADR 0005's 2026-10-26 amendment and ADR 0043. The open-questions ticket file stays in `.notes/` (ADR 0044).

**Changed:**
- `recording-project-notes`: the default register is `<main-repository-root>/docs/decisions/` with a `README.md` index. An existing tracked register under `docs/` (`docs/architecture/decisions/`, a one-file `docs/decisions/adr-register.md`) is kept, and a register found inside `.notes/` moves into `docs/` with its resolvers. The skill states why the ticket file stays in `.notes/`, and that a project whose own instructions name another ticket file keeps it. `.notes/` is described as situational memory that nothing tracked cites, replacing "durable passive memory".
- `scanning-project-notes`: the opening paragraph and section 6 send durable facts, references and evidence that another machine may cite to an existing or proposed document under `docs/`; `.notes/` records cover feedback, local preferences and working context. The proposal gate is unchanged. The ruling-recording bypass names the tracked register, `docs/decisions/` by default.

**Not verified:** no automated test covers this guidance. The suite does not read the changed wording, and no skill evaluation was run.

## [denubis-external-agents] 0.24.3

`supervising-codex` names the tracked `docs/decisions/` as the default decision register a supervised project gets, following ADR 0005's 2026-10-26 amendment.

**Changed:**
- `supervising-codex`: the default register is `docs/decisions/` in the main checkout, tracked and indexed by its `README.md`; existing tracked registers under `docs/` are kept, and a register found in `.notes/` moves into `docs/`. `.notes/` is described as situational memory rather than durable memory. The ticket file is unchanged at `.notes/project_open-questions.md`, and `codex_supervisor.py` is byte-identical to 0.24.2.

**Not verified:** no automated test covers this guidance.

## [denubis-git-commit] 1.5.2

A citation of a path missing from the checkout no longer blocks a commit anywhere; the durable-record checker reports it as an advisory finding.

**Changed:**
- `check_durable_records.py` applies one citation rule to every selected document, following ADR 0042's 2026-10-28 amendment: `ABSENT` is always reported and counted in `advisory=`, and never affects the exit status. Before, it blocked in decision registers, records selected by `--all`, configured records locations, `.notes` and `docs/architecture/`. `WORKTREE`, `EXCHANGE` and `IGNORED` still block outside blockquote lines, and every kind stays advisory on blockquote lines. The location test that decided this (`Document.full_rule`) is removed. On this repository on 2026-10-28, `--all` moved from exit 1 (`citations=164 advisory=2`) to exit 0 (`citations=164 advisory=164`); the default selection was already exit 0, since its only finding is on a blockquote line.
- The commit skill's checker paragraph states the new rule.

**Tests:** `tests/test_commit_durable_records.py`. `test_absent_is_advisory_and_ephemeral_citations_block_in_every_location` (66 cases: eleven location and selection routes, each blocking kind, with and without `--strict`) replaces `test_staged_design_plan_absent_is_advisory_but_ephemeral_is_blocking` and `test_selected_records_keep_absent_blocking`. New `test_absent_only_register_lists_advisory_findings_and_exits_zero`. `test_all_direct_records_keep_their_rules_when_also_selected` becomes `test_all_direct_records_are_checked_once_when_also_selected`. Three tests whose claim needs a blocking control now use a blocking kind instead of `ABSENT`: `test_unreadable_reference_warns_once_and_other_references_are_checked`, `test_quoted_advisories_do_not_hide_an_unquoted_blocker`, and `test_summary_counts_each_finding_and_strict_cannot_relax_citations`. Thirty-five tests whose only findings are `ABSENT` (in two of them, only the `ABSENT` parameter row) now expect exit 0 and keep the same finding assertions.

## [denubis-token-estimator] 0.4.0

The plugin now ships `denubis-agent-logs`, a standard-library uv workspace member under `scripts/agent_logs/` that holds the Claude log reading the estimator and verifier shared by copy (ADR 0045). `estimate.py` and `verify.py` consume it through a PEP 723 path source; reports are byte-identical to 0.3.0 on a frozen snapshot of both log stores (2026-10-27).

**New:**
- `scripts/agent_logs/` (`denubis_agent_logs`): log roots honouring `CLAUDE_CONFIG_DIR` and `CODEX_HOME`; tolerant JSONL reading that counts torn lines, non-object lines and unreadable files instead of skipping them silently; Claude transcript discovery with an explicit subagent flag; usage records and the audited maximum-output-per-message deduplication; a timestamp parser returning an aware datetime or nothing; weekly quota windows anchored on wall-clock time; cost-unit weights. 50 tests with hand-built expectations, plus a live-store equivalence check against `estimate.collect_claude`.

**Changed:**
- `estimate.py` and `verify.py` take roots, discovery, line reading, timestamps and (for `estimate.py`) deduplication from the library. `verify.py`'s Claude pass falls from complexity 107 to 9 and keeps its own working-directory binding and its own Codex pass. The Claude pass now prints a skip summary on stderr; the Codex pass still skips silently, and the skill text says so.
- Invocation is `uv run --script <script>` in the skill, the `/estimate` command and the README; the previous `uv run --no-project python3` form cannot resolve the library. `--no-config` is not used because it would skip the user's `uv.toml` (cache directory, `exclude-newer`, link mode).
- `docs/AUDIT-BRIEF.md` extends the independence rule to the library; `docs/DESIGN.md` maps it; the README notes that the first run fetches the `hatchling` build backend.

**Not verified:** resolution from an empty uv cache, and the installed-copy layout beyond a relocated copy under `/tmp`.

## [denubis-00-getting-started] 1.6.0

`/denubis-00-getting-started:setup` gains step 8, which checks and repairs the script environments of every enabled plugin and, in this repository, checks shared-library pins (ADR 0046 decision 8). It is the repair command that the hook launchers' failure message names. Minor release: the command gains behaviour.

**Added:**
- Steps 8a and 8b: every PEP 723 `.py` script in each enabled `@denubis-plugins` plugin's installed copy is found and grouped. Scripts under `hooks/` or `scripts/` are hook and tool scripts; every other script is a skill script. The scan covers skill directories because ADR 0046 names skills' scripts as library consumers. Enabled plugins without an install record, and install records whose directory is missing, are reported.
- Step 8c: hook and tool scripts are synced with `uv sync --script` without asking. The first attempt is offline with the flags the script's launcher uses. A failure is retried online, then offline again, to tell a repair from an environment that resolves only with network access. uv's complete error is reported for a script that still fails.
- Step 8d: skill scripts are listed with their declared dependencies and a cache state from `uv sync --script --check --offline`, which builds nothing: ready, builds from cache, needs download, or cannot resolve offline. If any is not ready, the user is asked once, through AskUserQuestion, whether to resolve all of them, only those that build from cache, or none. Skipped scripts are reported by name, and the report states that a resolved line does not cover them. The bibliography environment for `ingest.py` measured 6.0 GB on 2026-10-27.
- Step 8e: when the marketplace checkout has a `[tool.uv.workspace]` table, each script whose `[tool.uv.sources]` entry names a workspace member as `subdirectory` has its `rev` compared with `git log -1 --format=%H -- <member>`. Short, stale and missing pins are reported, never edited. Both scan counts are reported so an empty result shows what was scanned.
- The uv flags were checked against `uv help sync` (uv 0.13.5) and the published uv command reference on 2026-10-27: `--script` syncs from the script's inline metadata, `--check` exits with an error when the environment is out of date, and `--offline` uses only cached data.

**Changed:**
- cc-search-chats and Report are now steps 9 and 10, and the report lists script environments and pins.

**Observed** (2026-10-27, Linux, uv 0.13.5): a throwaway driver applying the sync commands found 14 scripts in denubis-academic and 2 in denubis-external-agents; `skills/academic-writing/prose_shape.py` failed offline and resolved online. The installed hook plugins' copies predate PEP 723 hooks and carry no scripts. The `--check --offline` output was recorded for a ready environment, one that builds from cache and one that needs a download, and created no environment. Step 8e's search found no git-pinned consumer among the marketplace clone's 17 PEP 723 scripts; on a fixture it matched both the inline-table and table forms and skipped a path source.

**Not verified:** a fresh agent following the step text; Windows.

## [denubis-hook-branch-bg] 0.3.3

When uv cannot start the SessionStart hook, the transcript now shows a warning naming the plugin and the repair command (ADR 0046 decision 8). Before, it showed a hook error notice carrying only the first line of uv's error. The hook now also runs with the user's uv configuration.

**Changed:**
- `hooks/claude-hooks.json`: when `uv run --script` fails and an offline `uv sync --script` of the same hook also fails, the launcher prints `{"systemMessage": "denubis-hook-branch-bg: branch-bg could not run (uv exit N); run /denubis-00-getting-started:setup to check and repair plugin environments"}` and exits 0. uv's stderr still goes to the debug log. A hook that started keeps its own exit status, stdout and stderr.
- Both launchers pass `--project` with the plugin directory instead of `--no-config`. uv now reads the user's `uv.toml` (cache directory, `exclude-newer`, link mode), which `--no-config` skipped, and finds project configuration only from the plugin directory upward. The hook still starts in the session's working directory, which it reads to name the repository and branch, so a malformed `pyproject.toml` or `uv.toml` there cannot stop it. Moving the process into the plugin directory instead would have coloured every pane by the plugin's own directory.

**Tests:** `tests/test_hook_launcher_failure_report.py` runs each Claude launcher against a temporary plugin copy, from a directory holding a conflict-marked `pyproject.toml` and `uv.toml`. An unresolvable dependency, malformed script metadata and a malformed user-level `uv.toml` must produce the message with uv's exit status, measured by a direct uv control run; a started hook exiting 0, 1 or 2 must pass its status and output through unchanged. `tests/test_hook_launcher_cwd_independence.py` checks every Claude and Codex launcher: the hook starts in the caller's working directory, and a malformed `uv.toml` there is not read. `tests/test_hook_uv_script_contract.py` holds the registration form.

**Observed live** (Claude Code 2.1.310, 2026-10-27): with a plugin copy whose hook could not resolve, an interactive session showed `SessionStart:startup says: denubis-hook-branch-bg: branch-bg could not run (uv exit 1); run /denubis-00-getting-started:setup to check and repair plugin environments`. With uv 0.11.0, dropping `--no-config` without `--project` read the caller's `uv.toml` and failed; `--project` did not.

**Known limit:** a user-level `uv.toml` that the installed uv cannot parse now stops the hook, where `--no-config` ignored it. On 2026-10-27 uv 0.11.0 rejected a `uv.toml` carrying `preview-features` that uv 0.13.5 accepts. The Claude launcher reports this through the message; the Codex launcher has no message. A start failure that outlasts the hook's 5-second timeout is killed before the launcher can print the message.

## [denubis-hook-code-quality-guard] 0.3.2

When uv cannot start the guard, the transcript now shows a warning naming the plugin and the repair command (ADR 0046 decision 8), and the Write or Edit goes ahead.

**Changed:**
- `hooks/hooks.json`: when `uv run --script` fails and an offline `uv sync --script` of the same hook also fails, the launcher prints a `systemMessage` naming `denubis-hook-code-quality-guard`, the hook, uv's exit status and `/denubis-00-getting-started:setup`, and exits 0. Before, a uv failure that exited 2 (no compatible interpreter, malformed script metadata, missing script) blocked every Write and Edit with uv's error as the reason; one that exited 1 showed a hook error notice. A guard that cannot start now fails open with a warning, as it already did when uv is missing. The guard's own exit 2 still blocks.
- Both launchers pass `--project` with the plugin directory instead of `--no-config`, so uv reads the user's `uv.toml` and finds project configuration only from the plugin directory upward. The guard still starts in the session's working directory.

**Tests:** `tests/test_hook_launcher_failure_report.py` (status 2 passes through with the guard's own stderr), `tests/test_hook_launcher_cwd_independence.py` and `tests/test_hook_uv_script_contract.py`.

**Observed live** (Claude Code 2.1.310, 2026-10-27, `claude -p` with stream-json hook events): the PreToolUse:Write hook response was a success with exit code 0 and the `systemMessage`, and the write went ahead. How an interactive transcript renders a PreToolUse `systemMessage` was not observed.

**Known limit:** a user-level `uv.toml` that the installed uv cannot parse now stops the guard, where `--no-config` ignored it. On 2026-10-27 uv 0.11.0 rejected a `uv.toml` carrying `preview-features` that uv 0.13.5 accepts. The Claude launcher reports this through the message. The Codex launcher has no message, and how Codex treats that uv exit status was not checked.

## [denubis-hook-pretooluse-dispatcher] 1.1.6

When uv cannot start the dispatcher, the transcript now shows a warning naming the plugin and the repair command (ADR 0046 decision 8), and the Bash call goes ahead.

**Changed:**
- `hooks/hooks.json`: when `uv run --script` fails and an offline `uv sync --script` of the same hook also fails, the launcher prints a `systemMessage` naming `denubis-hook-pretooluse-dispatcher`, the hook, uv's exit status and `/denubis-00-getting-started:setup`, and exits 0. Before, a uv failure that exited 2 blocked every Bash call, including the calls that would repair it; one that exited 1 showed a hook error notice. While it cannot start, the dispatched hooks do not run, as when uv is missing. A dispatched hook's own block is unaffected.
- The launcher passes `--project` with the plugin directory instead of `--no-config`, so uv reads the user's `uv.toml` and finds project configuration only from the plugin directory upward. The dispatcher still starts in the session's working directory, which its child hooks inherit; gh-fork-guard reads the repository's remote from it.

**Tests:** `tests/test_hook_launcher_failure_report.py`, `tests/test_hook_launcher_cwd_independence.py` and `tests/test_hook_uv_script_contract.py`.

**Known limit:** a user-level `uv.toml` that the installed uv cannot parse now stops the dispatcher, where `--no-config` ignored it, and the launcher message reports it. On 2026-10-27 uv 0.11.0 rejected a `uv.toml` carrying `preview-features` that uv 0.13.5 accepts.

## [denubis-hook-instruction-budget] 0.1.2

When uv cannot start the startup alarm, the transcript now shows a warning naming the plugin and the repair command (ADR 0046 decision 8).

**Changed:**
- `hooks/claude-hooks.json`: when `uv run --script` fails and an offline `uv sync --script` of the same hook also fails, the launcher prints a `systemMessage` naming `denubis-hook-instruction-budget`, the hook, uv's exit status and `/denubis-00-getting-started:setup`, and exits 0. A started hook's own exit status and output, including an argument error's exit 2, pass through unchanged.
- Both launchers pass `--project` with the plugin directory instead of `--no-config`, so uv reads the user's `uv.toml` and finds project configuration only from the plugin directory upward. The hook still starts in the session's working directory, its fallback when the payload carries no `cwd`.

**Tests:** `tests/test_hook_launcher_failure_report.py`, `tests/test_hook_launcher_cwd_independence.py`, `tests/test_hook_uv_script_contract.py`, and `tests/test_instruction_budget_guard.py`, which runs both real launchers and parses their warning.

**Known limit:** the Codex launcher has no failure message.

## [denubis-plan-and-execute] 4.2.4

When uv cannot start the live-marker SessionStart hook, the transcript now shows a warning naming the plugin and the repair command (ADR 0046 decision 8).

**Changed:**
- `hooks/claude-hooks.json`: when `uv run --script` fails and an offline `uv sync --script` of the same hook also fails, the launcher prints a `systemMessage` naming `denubis-plan-and-execute`, `update-live-marker`, uv's exit status and `/denubis-00-getting-started:setup`, and exits 0. A hook that started keeps its own exit status and output.
- The launcher passes `--project` with the plugin directory instead of `--no-config`, so uv reads the user's `uv.toml` and finds project configuration only from the plugin directory upward. The hook still starts in the session's working directory.

**Tests:** `tests/test_hook_launcher_failure_report.py`, `tests/test_hook_uv_script_contract.py`, and `tests/test_instruction_delivery.py`, which runs the real launcher.

## [denubis-external-agents] 0.24.2

When uv cannot start the supervisee-offers PostToolUse hook, the transcript now shows a warning naming the plugin and the repair command (ADR 0046 decision 8).

**Changed:**
- `hooks/hooks.json`: when `uv run --script` fails and an offline `uv sync --script` of the same hook also fails, the launcher prints a `systemMessage` naming `denubis-external-agents`, `supervisee-offers`, uv's exit status and `/denubis-00-getting-started:setup`, and exits 0. Before, a uv failure that exited 2 sent uv's error to Claude after every tool call; one that exited 1 showed a hook error notice. The hook matches every tool, so the warning repeats after each tool call until the environment is repaired.
- The launcher passes `--project` with the plugin directory instead of `--no-config`, so uv reads the user's `uv.toml` and finds project configuration only from the plugin directory upward. The hook still starts in the session's working directory.

**Tests:** `tests/test_hook_launcher_failure_report.py`, `tests/test_hook_launcher_cwd_independence.py` and `tests/test_hook_uv_script_contract.py`.

## [denubis-hook-gh-fork-guard] 1.2.6

The Codex launcher now runs the guard with the user's uv configuration (ADR 0046).

**Changed:**
- `hooks/codex-hooks.json`: the launcher passes `--project` with the plugin directory instead of `--no-config`. uv now reads the user's `uv.toml` (cache directory, `exclude-newer`, link mode) and finds project configuration only from the plugin directory upward. The guard still starts in the session's working directory, where it reads the repository's `origin` remote, so a malformed `pyproject.toml` or `uv.toml` there cannot stop it.

**Tests:** `tests/test_hook_launcher_cwd_independence.py` (the hook starts in the caller's working directory; a malformed caller `uv.toml` is not read), `tests/test_hook_uv_script_contract.py` and `tests/test_gh_fork_guard.py`, which runs the real launcher.

**Known limit:** the Codex launcher has no failure message, and a user-level `uv.toml` that uv cannot parse now stops the guard; how Codex treats that uv exit status was not checked. The Claude path runs through the PreToolUse dispatcher and is unchanged.

## [denubis-git-commit] 1.5.1

The durable-record checker no longer mistakes a cited file that was moved or deleted out of `docs/` for a branch name.

**Fixed:**
- `check_durable_records.py` dropped any absent, untracked token whose first segment is a conventional branch prefix (`docs/`, `fix/`, `feat/`, ...), so a citation to `docs/branch-bg-colour-eval.py` after that file was moved raised nothing, even under `--all`. A token whose last segment ends in a letter-led file extension is now a path and stays ABSENT; dotted branch names such as `release/1.5.0` stay prose. Found on 2026-10-27 while moving Python out of `docs/` (ADR 0045).

- A token containing a shell variable (`$NAME`, `${...}`), an ellipsis (`…` or a segment of three or more dots) or an angle-bracket placeholder (`<uid>`) is never a citation, in code spans, links, bare prose and reference definitions. Before, the branch-bg architecture page carried eight such ABSENT findings for `$XDG_STATE_HOME/...`, `"${CLAUDE_PLUGIN_ROOT}/hooks/branch-bg.py"` and the like; across `docs/` the rule removes 210 findings, all of forms that could never resolve, and adds none. A bare single directory segment in a code span (`people/`) stays a citation by the existing contract.

**Changed:**
- The commit skill's release paragraph now points at the `maintaining-a-marketplace` release checklist, including the two-stage shared-library pin step (ADR 0046).

**Tests:** `tests/test_commit_durable_records.py`, `test_files_moved_out_of_docs_stay_absent_beside_branch_names`, six cases over `.py`/`.md` and code, link and bare citations.

**Known limit:** an extensionless or directory `docs/...` citation that no longer exists is still read as a branch name.

## [denubis-extending-agents] 2.1.0

The marketplace-maintenance skill's release checklist now owns the shared-library pin step (ADR 0046): a plugin that consumes a library shipped inside another plugin declares it as a commit-pinned git dependency in its script header, and every consumer's pin moves in the same release as the library change.

**Changed:**
- `maintaining-a-marketplace`: new checklist step 4, "Shared-library pins", run for every workspace member a release touches, with the consumer search and its positive control; a "Shared libraries" section giving the rules from ADR 0046 and its 2026-10-27 amendment (two-stage release with the library change pushed first, full 40-character hashes because a short hash re-fetches and fails offline, consumer plugins bump their own version, hooks never pin, launcher failure message and setup-command repair); Common Mistakes rows for a stale `rev` and a short hash.

## [denubis-hook-branch-bg] 0.3.2

The generator behind the hook's 40 block colours now ships with the plugin as `scripts/palette.py`, cut to generating the table and reporting its metrics (ADR 0045). The hook's behaviour is unchanged.

**Changed:**
- `scripts/palette.py` replaces the repository's `docs/branch-bg-colour-eval.py`. Every run prints the palette's metrics: the weakest label contrast, the closest two blocks by deltaEOK and deltaE2000, and one row per block. `--emit-blocks PATH` also writes the table, and `--show` prints swatches. The colour science sits beside it in `scripts/colour_science.py`.
- The hook's comments name the new generator command.

**Removed:**
- The current-against-proposed evaluation mode, with its branch-step families, trade-off and contrast-floor sweeps, colour-name model and real-repository report. It compared against the hashed mapping that 0.3.0 removed and failed on start with `AttributeError: module 'branch_bg_hook' has no attribute 'git_info_to_colour'`.
- The script's start-up self-check, now owned by tests.

**Tests:** `tests/test_branch_bg_palette.py`. Oklab is checked against Ottosson's reference table, CIEDE2000 against all 34 Sharma, Wu and Dalal pairs, and APCA against the apca-w3 test values, each fetched and compared on 2026-10-27. The test also checks WCAG black on white at 21:1, every block's label at 4.5:1 or better, and every pair of blocks at least 5 JND apart by both metrics. It reruns the architecture page's documented generator command and requires it to reproduce `BLOCKS` exactly.

## [denubis-hook-quiet-agents] 0.1.1

A subagent's idle notice is now taken out once the subagent has sent its report to the main conversation, even when the report is dequeued after the notice arrives.

**Fixed:**
- An agent's delivered send to the main conversation, addressed `main` or `team-lead`, marks its report at the send, under the name Claude Code lists for the agent. Before, only a report arriving through the team mailbox set the mark. A subagent's report reaches the conversation when it is dequeued: on 2026-10-24 its idle notice arrived at 22:59:24.29Z and the report was dequeued at 22:59:24.99Z, so the notice went through with the prefix.
- An agent the list cannot name is not marked, and the debug log says so. A send from one agent to another, or one that was not delivered, marks nothing.

**Tests:** `plugins/denubis-hook-quiet-agents/tests/quiet-agents.test.ts`, run with `claude plugin test` (45 pass).

**Observed live:** the turn-end nudge fired twice, on 2026-10-24 and 2026-10-25, each time once, naming the finished agent.

**Not verified:** the mark at an agent's send stays unobserved until 0.1.1 is installed; which hook clears a report mark live is unknown; the prompt-side notice matching has not been seen carrying a notice.

**Marketplace tooling:** `tests/test_instruction_delivery.py` now reads the hooks modules a `hooks.json` names under `modules`. It flags `prompt.submit` hooks that attach context and `prompt.compose` hooks that add a system-prompt section, with a positive and a non-match control. A flagged mod delivery fails unless an allowance names the plugin, the door and the human ruling that permits it. quiet-agents' system-prompt section and prompt context are permitted by the human's ruling of 2026-10-25. An allowance whose delivery is gone also fails.

## [denubis-hook-quiet-agents] 0.1.0

A Claude Code mod that keeps subagents and teammates from starting turns that restate what the person already knows. Moved from a development mods folder into the marketplace; behaviour as built and ruled there on 2026-10-24.

**Added:**
- The report-received rule: a teammate's idle notice is taken out of the conversation while its report to the main conversation stands, and the main conversation's next message to it clears the mark. An idle notice with no standing report reaches the model behind a one-line `[quiet-agents]` prefix. Taken-out teammates are named once beside the next prompt.
- Repeated agent notices that arrive as prompts are muted; a new one is framed as agent-started. The system prompt ends with a short agent-hygiene section.
- A status line naming idle teammates and counting done and failed agents.
- A turn-end nudge naming idle or finished agents, sent once per changed set and only after a turn that ended with an answer.
- `/tidy`, which stops idle, completed and failed agents one at a time through TaskStop and the usual permission check. The plugin never stops an agent on its own.

**Tests:** `plugins/denubis-hook-quiet-agents/tests/quiet-agents.test.ts`, run with `claude plugin test` (40 pass).

**Not verified:** the nudge has not been observed in a live session; which of the `session.send` hook and the SendMessage `tool.call` hook clears a report mark live is unknown; the prompt-side notice matching has not been seen carrying a notice.

## [denubis-hook-agent-notice-log] 0.1.0

A Claude Code mod that records what reaches the main conversation, changing nothing. It writes the first 300 characters of every submitted prompt, the person's own included, and of every inbound delivery to a JSONL file on disk.

**Added:**
- One JSON line per prompt or delivery, appended with `tee -a`, in the order the hooks saw them. A write that fails leaves the prompt passing and says so in the debug log and status line.
- The `log_path` option: an absolute path or one under `~/`. Unset, the file is `agent-notice-log.jsonl` in `$CLAUDE_CONFIG_DIR`, else `~/.claude`. The development copy wrote to a fixed path under one user's home.

**Tests:** `plugins/denubis-hook-agent-notice-log/tests/notice-log.test.ts`, run with `claude plugin test` (9 pass).

**Marketplace tooling:** `tests/test_instruction_delivery.py` reads a `hooks.json` holding only `modules` as registering no settings-hook events, where it previously raised `KeyError`.

## [denubis-research-agents] 1.3.5

**Fixed:**
- Quote four agent descriptions as valid YAML without changing their text or agent bodies.

**Marketplace tooling:**
- Generate temporary Antigravity installation copies with inherited models and translated tool metadata; validate all copies before installing. Shared agent sources remain unchanged apart from the YAML quoting repair.
- Preserve command files without promising native conversion: installed Antigravity currently leaves them unloaded.

## [denubis-external-agents] 0.24.1

**Fixed:**
- Launch Python hooks through `uv run --script --python '>=3.14'` with matching PEP 723 metadata, independently of the caller's project and configuration (ADR 0038). A missing uv reports its installation URL and exits with nonblocking status 1.

## [denubis-hook-branch-bg] 0.3.1

**Fixed:**
- Launch Python hooks through `uv run --script --python '>=3.14'` with matching PEP 723 metadata, independently of the caller's project and configuration (ADR 0038). A missing uv reports its installation URL and exits with nonblocking status 1.

## [denubis-hook-code-quality-guard] 0.3.1

**Fixed:**
- Launch Python hooks through `uv run --script --python '>=3.14'` with matching PEP 723 metadata, independently of the caller's project and configuration (ADR 0038). A missing uv reports its installation URL and exits with nonblocking status 1.

## [denubis-hook-gh-fork-guard] 1.2.5

**Fixed:**
- Launch Python hooks through `uv run --script --python '>=3.14'` with matching PEP 723 metadata, independently of the caller's project and configuration (ADR 0038). A missing uv reports its installation URL and exits with nonblocking status 1.

## [denubis-hook-instruction-budget] 0.1.1

**Fixed:**
- Launch Python hooks through `uv run --script --python '>=3.14'` with matching PEP 723 metadata, independently of the caller's project and configuration (ADR 0038). A missing uv reports its installation URL and exits with nonblocking status 1.

## [denubis-hook-pretooluse-dispatcher] 1.1.5

**Fixed:**
- Launch Python hooks through `uv run --script --python '>=3.14'` with matching PEP 723 metadata, independently of the caller's project and configuration (ADR 0038). A missing uv reports its installation URL and exits with nonblocking status 1.

## [denubis-plan-and-execute] 4.2.3

**Fixed:**
- Launch Python hooks through `uv run --script --python '>=3.14'` with matching PEP 723 metadata, independently of the caller's project and configuration (ADR 0038). A missing uv reports its installation URL and exits with nonblocking status 1.

## [denubis-git-commit] 1.5.0

**Added:**
- A portable `uv run --script` durable-record checker for decision registers and
  selected Markdown, with `--all` for a full audit of records locations. Ignored notes
  are discovered from the main checkout's filesystem, excluding operational mail. It reports
  ignored, worktree, exchange, and absent citations; decision wording and open-ticket
  findings are advisory unless `--strict` is given. Register locations are configurable.
- Reference extraction distinguishes bare prose from quoted paths, strips pytest node
  suffixes, and excludes external system paths and slash commands while preserving
  worktree and exchange defects.
- `--staged` selects only Markdown under `docs/`, `.notes/`, or configured register/records locations; other staged Markdown is omitted, while positional paths retain their checks.

**Fixed:**
- Resolve trailing `:identifier` locators against the cited file.
- Resolve `:start-end` line-range locators against the cited file.
- Resolve existing backticked paths with spaces before splitting command tokens.
- Expand comma-separated brace sets and report only failing path alternatives.
- Exclude conventional branch names only when they name nothing tracked or present.
- Detect registered linked-worktree paths outside the checkout as `WORKTREE`.
- Classify nonexistent targets under ignored directories as `ABSENT`.
- Keep unknown `word:` prefixes from hiding exchange, worktree or ignored citations.
- Use tracked names and ignored-but-present names to identify bare paths in prose.
- Exclude SCP-style Git remotes from repository file citations.
- Exclude named-user tilde paths without expanding them; warn and skip references whose path normalisation fails.
- Treat every citation kind on Markdown blockquote lines as advisory, preserving its prefix and counting it in `SUMMARY advisory`.
- Include untracked, non-ignored Markdown in register and records scans, including direct `docs/` selections under `--all`.
- Cover `docs/decisions/`, Markdown file registers, direct `docs/` records under `--all`, and `AGENTS.md` finding aids with one level of standalone includes.

**Changed:**
- Outside record locations, absent citations are advisory; ephemeral citations still block.
- The commit skill runs the checker before committing, blocks in-scope citation defects, and
  requires each wording or ticket finding to be justified or fixed. It also confirms
  rulings have original-record resolvers and answered tickets have left the queue.

**Tests:** Temporary Git repositories exercise citation parsing, exclusions, selection,
linked worktrees, finding aids, ticket structure, and exit codes.

## [denubis-basic-agents] 3.0.1

**Fixed:**
- Generic agent routing follows the latest Sol or latest Opus at `xhigh`, currently GPT-6.1 Sol and Claude Opus 5.5, as directed by Brian on 2026-10-19.
- Dispatch resolves the current model identifier and confirms both model and effort before launching. The skill records the exact human instruction and its source.

## [denubis-academic] 0.21.0

Brian, 2026-10-18, after a textlint and slopless trial on the Sage draft found 206 messages of which the apostrophe, terminology and acronym rules were the only ones worth keeping, and after both tools' regex passive rules caught a gerund passive the parse-based check missed: "yes" to folding those into the helper.

**Fixed:**
- `prose_shape.py` finds subjectless passives ("Being challenged on our ideas forces...") by the passive auxiliary as well as the passive subject. On the Sage draft this raised the passive count from 8 to 9; the missed sentence was the one textlint caught.

**Added:**
- A "Quote marks and apostrophes" section counting straight and curly forms and, when both occur, listing the sentences with the minority form.
- An "Acronyms" table: every three-to-five-letter capital token with its count, first sentence, and whether any sentence pairs it with a parenthesised expansion.

**Tests:** `tests/test_academic_prose_shape.py` gains the quote-mark count, acronym detection, minority-form rendering, and gerund-passive cases (12 run without spaCy, 26 with it).

**Not adopted:** LanguageTool (on the draft: one grammar hit, wrong; the real finds were locale spellings, and Sage wants en-US), textlint's English rules (readability and wordiness rules argue with the register), and slopless (no LLM-vocabulary hits; its paragraph and repetition checks duplicate the histograms).

## [denubis-academic] 0.20.0

Brian, 2026-10-18, on the Sage SRM Guide draft: "this is genuinely to find problematic prosedy patterns", then "I mean total count of sentences under 12 words, those are very short. They should be sparing, not just in a row", then "we probably need to report sentence length as histogram? Rather than hardcoding? Since each register will demand number of commas per sentence and sentence length being different?", "and sentences per paragraph as well please", and "any way to detect passives".

**Added:**
- `academic-writing/prose_shape.py`, a descriptive prose-shape report for a Markdown manuscript: histograms with mean, median, standard deviation and quartiles for sentence length, commas per sentence and sentences per paragraph; every sentence length in order per section; and, each with its sentence, coordinated series of exactly three and of four or more (from the dependency parse, with the heads it counted), foils ("not X but Y", "rather than", "instead of", and the two-sentence "It is not X. It is Y." correction frame), two or more distinct hedges in one sentence, passive clauses (agentless or with a `by` agent), section announcements and "worth noting", and sentence-initial -ing words split into gerund subjects and participial clauses. Comments, headings, fenced code, blockquotes and citation tokens are not counted as the author's prose; bullets are counted but not sentence-analysed.
- The helper carries no thresholds. A register note's fenced `toml prose-shape` block (`short_words`, `run_words`, `run_length`, `long_words`, `mean_words`, `commas_per_sentence`, `paragraph_sentences_min`, `paragraph_sentences_max`) supplies them through `--register`, flags override the block, an unknown key is an error, and without either the report holds distributions and structural shapes only. The register template gains a "Measured shape" section holding that block with a source line for each number.
- spaCy's English transformer pipeline is the default. On the 219-sentence Sage draft it found 29 coordinated triads where the small model found 19, of which about 3 are parse errors and 1 real series is missed (checked by hand in the same session, not independently); `--model en_core_web_sm` remains available.

**Changed:**
- `academic-writing/SKILL.md` "Verify the revision" names the helper, its register block, and the rule that every line is an observation for the deletion test and never a gate.

**Requires:** `PYO3_USE_ABI3_FORWARD_COMPATIBILITY=1` on the first run on Python 3.14, because spacy-alignments 0.9.2 ships no 3.14 wheel and its Rust extension builds only with that flag; uv caches the wheel afterwards. torch warns that its JIT path is unsupported on 3.14; the pipeline does not use it, and the 3.13 and 3.14 reports on the Sage draft were identical.

**Tests:** `tests/test_academic_prose_shape.py`: Markdown handling, register block reading and override, histogram binning and report rendering run without spaCy; the parser-dependent findings skip without spaCy and run under the documented `--with` command (22 passed).

**Not verified:** no independent reader has checked the triad or passive hits; stress-pattern scansion is not implemented; general grammar checking is out of scope for this helper.

## [denubis-academic] 0.19.0

Seven defects from the Sage SRM Guide work of 10 and 11 October 2026 (a scanned book's embedded OCR presented as exact-quotation authority, a trashed item resolving as live, filing an item only possible by copying it, an undocumented listing, no way to trash an attachment, create an item, or register an auto-export). Brian, 2026-10-12: "right, please generalise. I don't want increasing clockwork epicycles", then "great, lock it in" to three contracts (design `docs/design-plans/2026-10-12-bibliography-0.19-scan-detection-and-zotero-crud.md`, ADR 0029).

**Changed:**
- Rendered Markdown is a reading text and a locator for every renderer, never exact-quotation authority on its own. A quotation is `located` by a render match, `verified` only after the physical source page has been checked and matched, `contradicted` when that check shows the page reads differently (the render's wording is never quoted), otherwise `unverified`; `blockquote.py` labels its hits `located` and its misses `unverified`, and the annotated-bibliography checker reports `quotation_state` instead of keying on the OCR flag. The reading, note, and review procedures carry the four states.
- `meta.json` is an extraction record at render version 3: `extraction` (`text-layer`, `ocr`, `converted`), `forced`, and advisory `limitations` (page-sized images with the producer, pages without text, replacement characters). Every pre-0.19 record, for every renderer, re-renders on next use. The resolver's state line shows the extraction and first limitation and advises `--force-ocr` when a text layer sits under page-sized images.
- `--force-ocr` on `resolve.py`, `ingest.py`, and `render.py` bypasses the cache and runs Docling in full-page OCR mode (or dots.mocr with `--allow-mocr`), so a scan's embedded OCR layer is replaced rather than merged. Observed on the Borgmann 2006 Paper Capture scan: "in tum" fell from 28 pages to 2 and "Jiving" became "living".
- The exact-citekey search includes Zotero's trash: a trashed item resolves as `state: in trash` (never rendered, exit 1 when every copy is trashed). Author, title, and DOI searches keep the exclusion and say so on no match.
- `update_item.py --list` consumes the shared listing with the trash included and flags `IN TRASH`.

**Added:**
- `collection.py --list` (read-only, trashed rows marked, attachments named) and the write verbs `--create`, `--rename`, `--trash`, `--restore`; `item_collections.py` (file an existing item into or out of a collection by PATCHing its `collections` array, the fix for the duplicate the copy route produced); `trash_item.py` (trash or restore an item or attachment); `create_item.py` (one regular item, optionally filed); `register_export.py` (a BBT "Keep updated" collection export through `autoexport.add` with the numeric `/<libraryID>/<names>` path).
- All five write through Zotero 10's stock local API (`PATCH` and `POST` only; delete means trash, no helper sends `DELETE`) behind one gate (`write_gate.py`): no flag previews with `GET`s only and prints the exact apply command; `--apply` carries the state the preview showed (`--expect-version N` for modify, `--expect-collection`/`--expect-parent`/`--expect-library` for create and register) and refuses `changed since preview` or `target changed`; a modify write carries `If-Unmodified-Since-Version` and reports a 412 as `conflict` without retrying. The final line reports `accepted` and `verified` separately; `accepted; not verified` exits 1. `register_export.py` reports `completion` (zotero-api-plus trigger plus an mtime advance within 30 s) and `content` (the file parses and holds a listed citekey) as separate observations.
- Trashing a collection prints the exact `--restore KEY --descendants …` command, because Zotero trashes descendants with it, restores non-recursively, and lists collections without the trash; restoring without `--descendants` says the descendants are unknown rather than claiming them.
- `trash_item.py` reads a child's parent because Zotero's `isInTrash()` counts a child as trashed while its parent is and the stock API reports only the child's own flag: the preview's `deleted:` line names the parent, and `--restore` on such a child writes nothing and prints the parent's restore command (found in live UAT, where restoring the child alone reported `accepted; verified` while it stayed in the trash).

**Requires:** Zotero 10 for the stock-API helpers (each refuses before any request without a `Zotero-Server-ID` header); zotero-api-plus for library and collection name resolution in every write helper and the listing (ruled 2026-10-12, ADR 0029).

**Tests:** `tests/test_bibliography_renderer.py`, `_resolve.py`, `_ingest.py`, `_zotero_local_api.py`, `_update.py` extended; new `tests/test_bibliography_blockquote.py`, `_collection.py`, `_write_gate.py`, `_item_collections.py`, `_trash_item.py`, `_create_item.py`, `_register_export.py`. Every write-helper case records the requests that reached the seam and asserts that a preview or a refusal sent none and that no `DELETE` was ever sent.

**Not verified:** no live PATCH, POST, or `autoexport.add` has been sent yet; the 204/`Last-Modified-Version` and 412 contracts are read from the installed `server_localAPI.js`, and the first live writes are the UAT steps on scratch objects. The Q3 synthetic probe and the forced Borgmann render are the only live OCR evidence.

## [denubis-token-estimator] 0.3.0

Brian, 2026-10-12, relaying a prior session's finding: "The largest-input check found automatic continuation summaries and messages from other Claude sessions being counted as human input. I was wrong to describe the whole 112,571-word total as human-submitted text. ... I'll separate those from actual user turns and keep pasted material distinct from original authorship."

**Fixed:**
- Claude human words no longer include three injected forms that a leading-tag rule cannot see. Compaction continuation summaries are user records flagged `isCompactSummary` and are dropped structurally. Relays from another Claude session begin with the prose line `Another Claude session sent a message:` before their `teammate-message` wrapper; that line, standing alone as the first line, is a named marker. The Escape boilerplate `[Request interrupted by user]` and `[Request interrupted by user for tool use]` is a named whole-block marker. A human sentence that merely begins the same way, or an interrupt followed by human words, is kept. Signature inspection of the live corpus on 2026-10-12 found 512 summaries (1.14 million words), 1,680 relay blocks (1.48 million words) and 4,188 interrupt blocks counted as human; for this repository's project the human-word figure falls from 334,667 to 150,249 own plus 5,913 pasted.

**Added:**
- Human words are now two columns: `own_words` (`human_words` in CSV) for the human's authorship and `pasted` (`pasted_words`) for text the human submitted but did not write. Pasted text is the body of Claude Code's `pasted_content` wrapper (the closing tag repeats its `id`; an unclosed wrapper runs to the end of the block) and the blockquote of a forwarded "You should know" side-agent note. Codex has no paste marker, so its pasted column is zero. The leaf grain, CSV, project, person and `--all` reports carry both.
- `verify.py` reports a histogram of dropped records by structural flag, a histogram of dropped blocks by named marker, the pasted-word total, and the ten largest retained original blocks with their lead words and transcript file. The last is the hand-check list: pastes made before the wrapper existed were recorded as plain text and look like typing, so own words are an upper bound for older sessions. On the live corpus the four largest are a 65,891-word HTML page body, a 31,314-word bug log, a 25,032-word blog post and a 21,069-word web-page dump.

**Observed, not documented:** the `isCompactSummary` and `isVisibleInTranscriptOnly` flags, the relay line, the interrupt strings, the paste wrapper's attributed closing tag, and the side-agent note header were all read from this machine's Claude Code 2.1.x transcripts; no Claude Code documentation was found for any of them. The side-agent note arrives with prompt source `typed` or `queued` and origin `human`, because the human submits the pre-filled prompt; that is why it is treated as pasted rather than dropped.

**Tests:** `tests/test_token_estimator_rules.py` (each marker and its human look-alike, each structural flag, the paste split with mid-block, leading, unclosed and double wrappers, the side-agent note with human words after it, and a plain blockquote kept as own words); `tests/test_token_estimator_passes.py` and `tests/test_token_estimator_estimate.py` fixtures gain all four injected forms and assert the own/pasted split through the leaf grain and the CSV header.

## [denubis-external-agents] 0.24.0

Brian, 2026-10-12, on finding that Claude Code's builtin "You should know" side agent shows its offers inside advisor panes where nobody reads them: "I don't actually mind those alerts, we just need to see them", then "it's mail to supervisor", then "it's fine if we have some sort of hook that bubbles that up right now, but ultimately I do think I want this you should know offer to be part of mail proper ... No point in building a mail thing that isn't part of the larger mail infra" (ADR 0028).

**Added:**
- `hooks/supervisee-offers.py`, on PostToolUse (the marketplace gate in `tests/test_instruction_delivery.py` rules UserPromptSubmit out, so an idle lead sees offers at its next tool call). In a session that leads an agent team, it reads the team's `~/.claude/teams/<team>/config.json` for its tmux-backed members, finds each teammate's session id from the transcript Claude Code wrote for it (the first records carry `teamName` and `agentName`; the spawn passes no session id and the config records none), reads the builtin plugin's own store (`~/.claude/plugins/store/cc-plugin-you-should-know_builtin-*.json`) for those sessions, and hands any unforwarded `offer` or `explained` view to the lead as additional context naming the teammate, its pane, session id, model and cwd. Forwarded offers are remembered in the `@ysk_forwarded` option on the lead's tmux pane, so each arrives once and nothing new is written to disk. A session that leads no team exits silently; a lead with teammates and a missing or unreadable store is told so rather than left quiet. This is the interim carrier until the messaging record (ADR 0026) exists; the record then becomes the sink and the detection does not change.

**Observed, not documented:** the store layout, the team config, the teammate spawn flags and the plugin's behaviour were read from the 2.1.296 binary and this machine's files. The plugin skips in-process Agent-tool sub-agents (`agentId`) but treats a teammate's pane session as a main session, checks every sixth tool step, and clears an offer after two further prompts. Whether the store is rewritten atomically is unverified; the hook tolerates a torn read by reporting the store unreadable on that call and reading again on the next. The transcript scan reads the first 32 KB of transcripts in the teammate's project directory modified since it joined.

**Tests:** `tests/test_supervisee_offers.py` (lead lookup, tmux-member selection, the project-directory slug, transcript matching, attribution, dedupe, explained views, ignored view kinds, rendering, bounded forwarded set, and end-to-end through a fake HOME and a fake `tmux` on PATH: silent for a non-lead, forward once then stay quiet, a sibling teammate's offer not misattributed, missing and unreadable store reported, store override honoured). The hook passes `tests/test_hook_portability.py` (Python 3.9 import). A live offer reaching a lead is UAT, not automated.

## [denubis-external-agents] 0.23.0

Brian, 2026-10-10, on finding the runners pinned to `gpt-6-sol` while `gpt-6.1-sol` had shipped: "how do we generalise this without needing to revise this each release but also without having multi-discovery steps?", then "great" to the rule below.

**Changed:**
- The default Codex model is no longer a pinned slug. `--spawn` without `--model` takes the listed `-sol` slug with the lowest `priority` from the catalogue it already reads and strips, so a new Sol release is picked up with no edit and no second discovery step; the spawn report says which slug was chosen and why. `gpt-6-sol` remains as the fallback when no listed `-sol` slug carries a priority, and the report says `fallback` when it was used. Effort stays `xhigh`; an explicit `--model` still wins, and the Astra/Fable gate (ADR 0006) is unchanged.
- New verb `codex_supervisor.py --default-model` prints that slug alone on stdout with the reason on stderr. `codex-peer-review.sh` substitutes it when `--model` is absent, so both runners share one rule; the runner refuses rather than guessing if the supervisor cannot be found or prints nothing.
- `pin_catalogue` now also returns the stripped catalogue, so the default is read from the same bytes that were pinned.

**Observed, not documented:** on codex-cli 0.160.1 `codex debug models` lists `gpt-6.1-sol` at priority 1, `gpt-6-astra` at 2, `gpt-6-sol` at 3, hidden entries sharing priorities with listed ones. Nothing guarantees `priority` tracks release order, and the `-sol` family name is OpenAI's; if either changes the fallback and its `fallback` line are what the operator sees. The supervisor's widget-stripping evidence (ADR 0010) was measured on `gpt-6-sol` only; `gpt-6.1-sol` is unverified there.

**Tests:** `tests/test_codex_supervisor_default_model.py` (the rule, every no-candidate case, spawn and verb wiring, fallback reporting); `tests/test_codex_peer_review.bats` gains a catalogue-answering stub and cases for the catalogue default, the fallback, and an explicit model skipping the catalogue. `test_label_cwd_and_model_options_reach_spawn` now expects a bare `--spawn` to pass no model through.

## [denubis-hook-branch-bg] 0.3.0

Brian reported that every repo looked brown or purple (2026-10-09). The cause was the mapping: all colours sat at HLS lightness 0.12, where hue barely registers, and an Opus audit found only three of the hashed repo colours mutually distinguishable (`docs/handover-branch-bg-colour.md`, `docs/branch-bg-colour-eval.py`). Trying a brighter field showed the real constraint: a repo colour reads well as a highlight on black and badly as the field under white text.

**Changed:**
- Every tmux pane now carries a title strip of up to four coloured blocks, `[person][repo][branch][session]`, drawn by tmux itself from the pane's current path and title (`hooks/branch-strip.sh` behind a global `pane-border-format`; `pane-border-status top`). Person is the directory under a `people/` segment; session is Claude's `✳ <name>` or the task field of Codex's title; shell panes show only what they have. The strip therefore stays right across `cd`, outlives any agent session, and covers Codex and plain shells.
- Block colours come from one baked table of 40 colours chosen by Oklab farthest-point search so that black or white label text reads on every one at 4.5:1 (`--text-flip`); the label text flips accordingly. Person, repo and branch names are assigned colours through a registry at `$XDG_STATE_HOME/branch-bg/registry.json` (override `BRANCH_BG_REGISTRY`): lowest free slot first, starting at a different point of the table per kind, least recently seen slot reused when full. The same branch name is the same colour in every repo, and `main`/`master` are pinned bright red (`#ff0000`, black text) outside the registry (Brian, 2026-10-09: "usually it's not a good idea to work there"). Session names are hashed, stepping past any block already on that strip. An unusable registry falls back to hashing.
- The field behind text is a near-black shade of the repo colour (else the person's, else the pane's place under home): set as a pane option (`set-option -p window-style`), never through `select-pane`, which also moves focus and did so in the first live run; the tmux pane background via the strip script, and the terminal window via OSC 11 from the SessionStart hook. The hook also installs the strip into the running tmux server once (only when `pane-border-format` does not already name the script). Python 3.9 import compatibility is kept.
- `branch-strip.sh` caches each pane's answer for 20 s (`BRANCH_BG_STRIP_TTL`) under `$XDG_RUNTIME_DIR/branch-bg-<uid>/` so tmux's per-second refresh runs Python only on a miss.

**Tests:** `tests/test_branch_bg.py` covers the palette's legibility contract, person and session parsing from real pane titles, block order and omission, field shading, tmux `#` escaping, stable and distinct assignment, same-branch-same-colour, least-recently-seen reuse, hash fallback, registry layout, and the hook's one-time strip installation.

**Not verified:** no perceptual test beyond Brian's live look; `seen` ordering under concurrent starts relies on `flock`; the strip's cost on servers with many visible panes was timed only on this machine.

## [denubis-extending-agents] 2.0.0

Renamed from `denubis-extending-claude`. Claude Code 2.1.293 warns that a plugin name containing "claude" reads as one of Anthropic's own, and the repository's strict validation gate turned that warning into a refusal of every commit; Brian also wanted the name to cover Codex and other agent hosts (2026-10-08). Skill names are unchanged, so routes become `denubis-extending-agents:<skill>`.

**Changed:**
- Plugin directory, both manifests, both marketplace entries, the repository's CLAUDE.md and README, the `foa4008439` deployment candidate, `scripts/rename-upstream.sh`, and every in-skill self-reference now use the new name.
- Description generalised to agent extensions for Claude Code and Codex.

**Migration:** `claude plugin uninstall denubis-extending-claude@denubis-plugins` then `claude plugin install denubis-extending-agents@denubis-plugins`; update any CLAUDE.md or AGENTS.md route that names the old plugin.

## [denubis-external-agents] 0.22.0

**Changed:**
- The monitor announces each pending approval, question, or completion once and never repeats it. The reminder ladder (two minutes, five, ten, stopping after an hour with `no further reminders`) and its `still waiting Nm` count are removed (Brian, 2026-10-08; ADR 0009). `tests/test_codex_supervisor_announce_once.py` drives the new `poll_step` across an hour of identical screens and expects one line; the ladder's tests are deleted.
- `supervising-codex`: an idle pane gets no monitor. When Codex is parked on something only the human can supply, the supervisor asks once, stops the monitor, and writes nothing further until the answer arrives. Re-arming on the host's thirty-minute expiry continues only while Codex works, and is never mentioned in the reply.
- `supervising-codex`: the open-questions file holds open questions only; answered tickets move into a decision record (ADR 0008).

## [denubis-project-notes] 0.3.0

**Changed:**
- `recording-project-notes`: an answered ticket is moved into a decision record (question, human's words verbatim, resolver) and removed from `.notes/project_open-questions.md`; tickets nobody needs any more are removed; status and progress never go in the file. The file's frontmatter description changes to match. Brian, 2026-09-28 and 2026-10-08; ADR 0008 amends ADR 0005.

## [denubis-external-agents] 0.21.1

**Fixed:**
- The supervisor script's comments claimed it must parse on Python 3.9; its real floor is 3.12 (`StrEnum`, nested-quote f-strings), which is what `uv run --no-project` must resolve for the hook relay. The comments now say so, and `tests/test_codex_supervisor_python_floor.py` parses and imports the script under a real 3.12 interpreter, skipping with the reason stated when none is installed.

## [denubis-external-agents] 0.21.0

**Changed:**
- `--spawn` starts Codex on a copy of its model catalogue with `request_user_input_async` and `send_user_message_async` removed, so a spawned pane cannot raise the queued-question widget. The catalogue is read from `codex debug models` at each spawn, with `--bundled` as the fallback; with neither readable the spawn is refused. The pane ID is followed by a line naming the catalogue source and file.
- `--question` / `--answer` remain for panes `--spawn` did not start.

## [denubis-external-agents] 0.20.0

**Changed:**
- `--clear` and `--compact` confirm through the session locks the pane's Codex process holds, read from `/proc`, and no longer type `/status` first. They fall back to the `/status` probe when no lock can be read.
- `--quota` reads the plain weekly allowance from the main thread's session file, types nothing, and prints the reading's age. Sub-agent files, other allowances, and records whose reset has passed are ignored. It falls back to `/status` when the file cannot answer, including on a pane that has just been cleared.
- The supervising-codex skill documents that a file reading is an upper bound on what is left, because every pane draws on the same allowance.

**Fixed:**
- Slash-command verbs refused on codex-cli 0.157.0, which marks the selected completion with the prompt marker and no indent. The selection check reads both layouts and still refuses a highlight on another command.
- A pane too short to show the whole `/status` panel reported "drew no status panel". The error now says the pane is too short and gives its height.

## [denubis-plan-and-execute] 4.2.2

**Changed:**
- Verification now checks for output omitted by producer-supplied lists, using a bounded task through the delivered artifact.
- Re-derive consequential claims from sources and calibrate new verification methods with known defects and valid controls. The bounded trial demonstrated detection, not improvement over the previous skill.

## [denubis-basic-agents] 3.0.0

**Changed:**
- Rename the provider-specific generic agents to `general-purpose` and `deep-judgment`.
- Map Codex delegation to explicit Sol/xhigh and Claude deep judgment to Opus 5.5.
- Require a task-specific human request naming both model and effort before Astra or Fable dispatch.

## [denubis-external-agents] 0.19.0

**Changed:**
- Supervisor spawns and peer reviews default to `gpt-6-sol` at `xhigh`; explicit options select another model and effort.
- Astra/Fable launchers require explicit effort, and their skills require the original human authorization.

**Fixed:**
- `/clear` verification waits through stale Ready titles, Starting, and the temporary missing composer during restart, then confirms a new session ID. Approval and composer checks remain active.

## [denubis-git-commit] 1.4.0

**Fixed:**
- Make the commit procedure discoverable in Codex without requiring a slash invocation; commit authority still comes from the human.
- Accept quoted heredocs for literal commit messages without requiring provider-specific Write/Edit tools.

## [denubis-hook-code-quality-guard] 0.3.0

**Changed:**
- Remove the categorical Bash heredoc guard and its dispatcher entry. Destination permissions still apply.
- Retain checks for JavaScript injection in user-surface tests and direct schema creation outside migrations.

## [denubis-extending-claude] 1.10.2

**Changed:**
- Use the provider-neutral general-purpose agent name.
- Require explicit task-specific human model and effort selection for Astra/Fable.

## [denubis-research-agents] 1.3.4

**Changed:**
- Express the research dispatch requirement by functional role instead of a Sonnet minimum.

## [denubis-plan-and-execute] 4.2.1

**Changed:**
- Explicitly forbid change-detection tests that merely require a second edit when source code or prose changes. Verify observable functionality instead.

## [denubis-academic] 0.18.0

**Added:**
- `literature-scout` for bounded discovery and metadata verification through
  Crossref, DataCite and Semantic Scholar, with private per-user API settings,
  shared local request pacing and exponential backoff.
- `annotated-bibliography` for source-grounded entries, page-specific quotation
  checks and separate interpretation review.
- Optional study-design checks in `paper-review`.

**Changed:**
- Scout sources worth reading enter a dedicated Zotero subcollection. Missing
  managed full text is escalated before reading; standalone PDF downloads are
  prohibited. Identity handoffs retain publisher evidence and registry conflicts.

**Fixed:**
- PDF rendering disables implicit OCR in the non-OCR tier, preserves printed
  page labels and prevents Docling from moving passages between page files.
- Resolver and ingestion invalidate legacy PyMuPDF/Docling renders with
  unreliable OCR or page provenance.

## [denubis-external-agents] 0.18.0

**Added:**
- `codex_supervisor.py --spawn --cwd PATH` starts Codex in a named directory instead of
  the calling pane's.
- `--question` and `--answer TEXT` open and answer Codex's queued-question widget
  (`request_user_input_async`) as two guarded calls. Both refuse without a detected
  widget and under a pending approval; `--answer` reports success only once the queued
  question is gone. Built from one after-the-fact observation and unproven against a
  live pane: watch the first use with `--tail`.

**Changed:**
- The standard ping and `supervising-codex` standing rules tell Codex to ask questions as
  plain text, never through its question tool, which holds the pane title off `Ready`
  and expires into a silent assumption.
- `supervising-codex` covers hosts whose Monitor has no `persistent` field and requires a
  timeout: use the cap and re-arm on the expiry notice.

**Fixed:**
- `--spawn` refuses a working directory that no longer exists. A deleted pane directory
  previously made tmux fall back to `$HOME`, starting a `workspace-write` sandbox there.
- The monitor reports the queued-question widget as `QUESTION`, not `NEEDS APPROVAL`,
  and its expiry countdown no longer raises a new event on every tick.
- `--send` and `--message` refusals name the queued question and the verbs that answer it.

## [denubis-plan-and-execute] 4.2.0

**Added:**
- The workflow-statusline package now owns the Claude and Codex Byobu quota
  reporters, their tests, and symlink-safe 30-second launchers. Installation no
  longer requires the separate `tmux-codex-quota` repository.
- Both Byobu cells show the reset weekday, switching to local `HH:MM` at 24 hours
  remaining. The Claude cell retains the overall weekly quota; Fable reporting is
  deferred because Claude Code 2.1.268 omits it from statusline JSON.

**Fixed:**
- The Codex cell selects the main quota pool and compares quota-event timestamps
  across recent threads. Spark activity can no longer replace the main quota
  with an unrelated or older reading.

## [denubis-project-notes] 0.2.0

**Added:**
- Questions for the human are tickets in `.notes/project_open-questions.md`, created
  without approval, closed only by a human answer, and rediscovered at every task entry
  (`scanning-project-notes` step 1a). Decision records default to `.notes/decisions/`;
  an existing register is kept. Both writes bypass the proposal gate. ADR 0005.

## [denubis-external-agents] 0.17.0

**Changed:**
- `supervising-codex` requires the open-questions ticket file alongside the ADR register,
  creates either default without asking, and tells Codex to file questions as tickets
  rather than leave them in the pane. `codex-prompts/` stays outside `.notes/`. ADR 0005.

## [denubis-token-estimator] 0.2.1

**Fixed:**
- The skill, the `/estimate` command and the README now run `estimate.py` and
  `verify.py` as `uv run --no-project python3 …` instead of bare `python3`,
  the same form `scanning-project-notes` uses. Found by a 2026-09-12 audit of
  every plugin recipe an agent types into Bash; this was the only plugin
  still using the bare interpreter.

## [denubis-project-notes] 0.1.5

**Fixed:**
- `scanning-project-notes` runs its inventory helper as
  `uv run --no-project python3 …` instead of bare `python3`. Brian's settings
  deny `Bash(python3 *)`, so the bare recipe was refused on every invocation
  and the skill could not complete its first step. `--no-project` runs the
  stdlib-only helper under the ambient interpreter without syncing whatever
  project the working directory sits in.

## [denubis-external-agents] 0.16.4

**Fixed:**
- Codex `/clear` and `/compact` supervision no longer treats the mutable pane title as
  session identity. Each command reads the labelled session UUID from fresh `/status`
  panels while retaining the selected pane and foreground process group; `/clear`
  requires the UUID to change and `/compact` requires it to remain unchanged.
- A Codex `PermissionRequest` hook wakes the monitor without claiming that an approval
  remains pending. The monitor now reports an approval only when a subsequent pane
  capture still shows the live dialog, so another policy hook can resolve a request
  without producing a stale notification.

## [denubis-academic] 0.17.0

**Fixed:**
- `using-bibliography` writes work again on Zotero 10. Zotero 10 authenticates
  every local-API write in `LocalAPIEndpoint`, the base class each endpoint
  inherits, so the rule covers all `zotero-api-plus` `POST` endpoints and runs
  before their own validation: no `Zotero-Server-ID` header is refused with
  `428`, a mismatched one with `412`, and a missing or consumed key with `401`
  (verified in Zotero 10.0.1's `server_localAPI.js`, `_validateServerID` and
  `_authenticateWriteRequest`, on 2026-09-03). Every helper posted bare, so
  `fetch.py`, `copy_item.py`, `update_item.py`, `annotate.py` and `resolve.py`
  all failed with `HTTP 428` — including `update_item.py`'s dry run, which is a
  `POST` because the endpoint computes the diff on a clone.

**Added:**
- `zotero_auth.py` owns the credential contract for every write: it reads the
  server ID once per run from `GET /api/`, obtains a key once per machine from
  `POST /api/local/authorize` as `denubis-academic`, and sends both on each
  write. On `428`/`412` it re-reads the server ID and retries once; on `401` it
  discards the stored key, re-authorises and retries once; it never loops
  further, and the endpoint's own `400`/`404`/`500` are returned untouched so a
  landed write is never repeated.
- Reusable ("Always Allow") keys persist in
  `~/.config/denubis-academic-research/zotero-local-api-keys.json`, mode `0600`,
  keyed by server ID. Single-use ("Allow") keys are held in memory only, since
  Zotero consumes them on first use. The store is skill-owned; the neighbouring
  user-owned `config.toml` is still never written. `DENUBIS_ZOTERO_KEY_STORE`
  overrides the path.
- Before the prompt, the helper says on stderr that Zotero is asking for
  permission and that "Always Allow" is the answer that lasts.

**Unchanged:**
- Zotero 7-9 emit no `Zotero-Server-ID` header, so no credential headers are
  sent, no key store is created, and the requests are what they always were.
  `GET` endpoints and Better BibTeX's own JSON-RPC are ungated and untouched.

## [denubis-plan-and-execute] 4.1.6

**Fixed:**
- `dba-reviewer` no longer abandons a review when the brief asks for a report file. Its
  toolset is Read, Grep, Glob and Bash by design, so a `report.md` request had no route,
  and on 2026-09-02 the agent returned "I cannot produce report.md" instead of its leads.
  The agent now states that its final message is the review, returns the leads there, and
  writes a file only under a throwaway path the caller named, through a shell heredoc.

## [denubis-academic] 0.16.0

**Changed:**
- `using-bibliography` no longer searches through Better BibTeX. Zotero 10
  removed the `blockStart` quicksearch marker that BBT's JSON-RPC `item.search`
  still emits, so every search errored with "Invalid condition 'blockStart'"
  (BBT issue #3587; the call is still present in release 9.0.63 and on master,
  checked 2026-09-02). Resolution, DOI ingest and annotate now run on Zotero's
  own quicksearch through the stock local API (`qmode=titleCreatorYear`, swept
  across every library), which matches title, any creator, year and citekey
  and excludes child items. Verified against Zotero 9.0.6 and 10.0.1
  `search.js`; earlier versions are unverified. Better BibTeX is still used
  for citekeys, collections, attachments, exports and auto-export.
- A co-author's surname now finds the paper; BBT indexed only the first author.
- Every search reports the libraries it could not reach, and a no-match over a
  partly unsearched corpus is reported as inconclusive on every path (resolve,
  ingest, annotate).

**Removed:**
- The BBT hit shape (`citation-key`, CSL `author`/`issued`) as an internal
  contract: `normalize_bbt_hit`, `_year_from_issued`, `extract_item_key`, and
  the DOI path's BBT hydration fallback. Papers are built from stock envelopes
  only (`paper_from_local_item`). `DoiSearch` is now `LibrarySearch`.

## [denubis-academic] 0.15.1

**Fixed:**
- `using-bibliography` resolution by `--doi` no longer reports a paper that IS in
  Zotero as a confirmed absence. `search_by_doi` swallowed every Better BibTeX
  hydration failure, so a failed `item.search` left the DOI branch of the no-match
  report asserting that no item carries the DOI. Reproduced live on 2026-08-31
  against Zotero 10.0.1 for `10.1007/s44204-025-00247-1`, a paper held in eight
  libraries.
- Both halves of the DOI search now record their failures — a library the stock
  local API could not reach, and a failed Better BibTeX hydration call — and a DOI
  no-match is reported as inconclusive whenever either occurred. This is the
  qualification the citekey path already emitted.

**New:**
- `search_doi_items` returns the matching stock local API envelopes together with
  the libraries that could not be searched, so a caller can distinguish "no item
  carries this DOI" from "part of the corpus was never searched".
  `search_doi_field` keeps its citekey-list contract for `ingest.py`.
- DOI resolution falls back to the stock local API envelope when Better BibTeX
  `item.search` fails, instead of dropping a copy the local API had already
  returned. Verified live against Zotero 10.0.1 with that fault injected: all
  eight library copies still resolve.

**Known gap:**
- Citekey, author, title and free-term resolution still depend on Better BibTeX
  `item.search`. Those paths already report an inconclusive result when it fails,
  but they gain no stock local API fallback in this release.

## [denubis-project-notes] 0.1.4

**Added:**
- `scanning-project-notes` now runs a bundled, stdlib-only inventory helper that emits
  every project-memory Markdown entry's frontmatter as one complete JSON document before
  body selection.

**Changed:**
- Inventory resolves the shared main checkout from linked worktrees, exposes malformed
  and unsafe filesystem boundaries, never follows note symlinks, and excludes reported
  `.notes/local-mail/` operational state without reading message bodies.
- The friendly task-entry evaluation now requires both notes' frontmatter to appear
  before the relevant note body is selected.

## [denubis-plan-and-execute] 4.1.5

**Changed:**
- `using-code-search` now places ripgrep's native-recursion rule before tool selection:
  omit grep-style `-r`, which means `--replace` in ripgrep.
- Added a separated actor/oracle regression case requiring a positive match from a nested
  fixture without relying on the command approver to reject `rg -r`.

## [denubis-project-notes] 0.1.3

**Added:**
- `recording-project-notes` creates one project-owned note only after the user approves
  its exact path, semantic content, future consequence, and resolvable evidence.
- The recorder preserves the established filename and flat-frontmatter format, rechecks
  for an existing semantic owner, and verifies evidence pointers without treating the
  new note as proof of its own claim.

## [denubis-plan-and-execute] 4.1.4

**Fixed:**
- `coding-verify` now treats the evidence-producing command as the exit-status owner.
  Concise `tail` output must preserve that status with Bash `pipefail` or immediate
  `PIPESTATUS` capture; `head` is excluded because it can terminate the producer early.
- Added a separated actor/oracle evaluation in which a noisy test command exits 3 after
  superficially successful final lines.

## [denubis-plan-and-execute] 4.1.3

**Changed:**
- Active work stays in task-owned isolation through human UAT; accepted work is then
  normalized and delivered to the intended integration branch instead of leaving a
  published checkpoint branch behind.
- Implementation state is split between stable `plan.md`, pending `todo.md`, and
  completed-evidence `worklog.md`; resume instructions point to those owners rather
  than duplicating their content.
- Workspace selection now applies an explicit concurrency and dirty-tree rubric, and
  requires warning plus human assent before work begins on the default branch.

## [denubis-git-commit] 1.3.1

**Changed:**
- Checkpoints stay on task-owned isolation, while an authorized skill or plugin release
  request routes accepted work through explicit default-branch integration, remote
  verification, and cleanup instead of inferring that the current feature branch is the
  delivery target.

## [denubis-project-notes] 0.1.2

**Changed:**
- Project work now begins with a bounded inventory of project-owned `.notes/` and
  task-relevant note bodies in both Claude and Codex. Prior-chat recovery remains
  conditional on an explicit request or an unresolved historical dependency.
- Durable note or ADR changes require a proposal naming the exact owner, change,
  consequence, and linked evidence before user approval; routine failures do not create
  performative memory records.

## [denubis-hook-instruction-budget] 0.1.0

**Added:**
- A shared Claude/Codex `SessionStart` alarm measures the applicable global and
  local instruction chain against both agreed limits: 200 lines and 32,768
  bytes. It reports each contributing source without injecting more model
  context.
- Claude measurement includes recursive imports and unconditional rules; Codex
  measurement honors configured fallback filenames and separately identifies
  actual project-chain truncation.

## [denubis-plan-and-execute] 4.1.2

**Fixed:**
- Python verification against an existing uv lock now uses `uv run --frozen`,
  preventing user-level resolver settings from silently rewriting `uv.lock`.
  Dependency work remains explicitly unfrozen, while `--locked` is reserved for
  proving that project metadata and the lock agree.

## [denubis-hook-code-quality-guard] 0.2.0

**Added:**
- Claude Bash heredocs that route model-authored content through `cat` or `tee`
  into a real file are denied with the same model-facing and transcript-facing
  explanation as the existing Write/Edit checks.
- An executable dispatcher adapter routes Claude Bash payloads into the shared
  guard. Bare `tee`, `tee /dev/null`, reads, non-writing heredocs, and genuine
  command output capture remain allowed.

## [denubis-git-commit] 1.3.0

**Changed:**
- Commit messages again use the exact `.commit-msg.tmp` structured-write
  protocol. Variable message content never enters Bash; failed commits retain the
  file for inspection and successful commits remove only their owned temporary
  file.

## [denubis-hook-code-quality-guard] 0.1.0

**Added:**
- Restored the concrete write guards removed from the workflow bundle as a standalone
  Claude Code plugin: user-surface tests cannot inject JavaScript around the browser
  event pipeline, and application code cannot create schema outside Alembic migrations.
- Claude and Codex share one guard implementation through native provider hook manifests.
  Codex `apply_patch` input is parsed as file additions and uses Codex's supported
  model-facing denial shape; Claude retains the transcript warning and exit-code backstop.
  The former TODO, debug, skip, and other word-pattern warnings remain retired.

## [denubis-hook-gh-fork-guard] 1.2.4

**Added:**
- Codex now invokes the existing fork guard directly through a native `PreToolUse:Bash`
  hook; Claude continues to invoke the same implementation through its dispatcher.

## [denubis-external-agents] 0.16.3

**Changed:**
- External-agent skills resolve their implementations from the loaded skill path, so the
  same source works from Claude, Codex, and Antigravity caches without checkout-relative
  or Claude-marketplace paths.
- Codex supervision names provider-neutral host and external-process roles and distinguishes
  process separation from a genuinely independent-model review.

## [denubis-crash-recovery] 1.2.1

**Changed:**
- Claude-session triage remains Claude-specific in what it inspects, but its shared skill
  now runs from the active provider's installed plugin root and uses the host's available
  user-input boundary.

## [denubis-research-agents] 1.3.3

**Changed:**
- Research routing selects evidence responsibilities before mapping them to a provider's
  native subagent surface. Claude agent names remain implementations, not portable IDs.

## [denubis-basic-agents] 2.2.2

**Changed:**
- Generic-agent routing now selects functional roles and maps them to Claude, Codex, or
  Antigravity delegation without inventing unavailable provider-specific agent names.

## [denubis-hook-pretooluse-dispatcher] 1.1.4

**Fixed:**
- Every denied tool call now carries a model-facing `permissionDecisionReason`.
  Legacy hooks that supplied only `systemMessage` are promoted, and a reasonless
  third-party denial receives an explicit fallback instead of reaching the model as
  a bare refusal.

## [denubis-hook-gh-fork-guard] 1.2.3

**Fixed:**
- Fork-policy denials now put the same explanation in Claude Code's model-facing
  `permissionDecisionReason` and transcript-facing `systemMessage` channels.

## [denubis-token-estimator] 0.2.0

**Fixed:**
- Codex subagents that replay and continue a parent cumulative counter now subtract
  the exact pre-task replay baseline. Fresh, reset, and legacy counters remain
  additive after classification; the live verifier reports each mode and checks the
  replay against the parent value at fork.

**Added:**
- Paired timezone-aware `--start` and `--end` bounds produce an exact `[start, end)`
  structural slice. Claude assigns each globally deduplicated message to its origin;
  Codex differences replay-adjusted cumulative counters at the boundaries.
- Independent audit instructions and evaluator conclusions are separated into
  `AUDIT-BRIEF.md` and `AUDIT-ORACLE.md` so the actor does not receive the answers.

**Changed:**
- The public skill and design now describe the current counting procedure directly,
  including time-boundary granularity and the requirement to audit topical exclusions
  separately from structural counting.

## [denubis-plan-and-execute] 4.1.1

**Changed:**
- Plan execution now scales investigation, tracking, specialist guidance, evidence, and
  narration to a concrete uncertainty or consequence. Its ordinary TDD, verification,
  checkpoint, and UAT lifecycle is self-contained instead of loading a stack of
  overlapping skills.
- The checkpoint/UAT methodological evaluation now also judges observable
  proportionality through a hidden evaluator oracle.

## [denubis-project-notes] 0.1.1

**Changed:**
- Project-memory recovery is explicit in Codex rather than an ambient pre-edit action.
  Notes and prior chats are retrieved only when requested or required by a named
  historical dependency; chat search begins with one bounded query.

## [denubis-plan-and-execute] 4.1.0

**Added:**
- The workflow statusline now persists a one-line quota snapshot
  (`timestamp|used_pct|resets_at`) per rate-limit window to
  `$XDG_CACHE_HOME/claude-statusline/quota-{five_hour,seven_day}` on every render.
  The seven-day snapshot is an external contract read by the byobu status cell in
  the tmux-codex-quota project (`claude_quota.py`, installed as
  `~/.byobu/bin/30_claude_quota`).

## [denubis-external-agents] 0.16.2

**Fixed:**
- Codex Ponytail upgrades now install and verify the exact audited checkout through a
  stable local marketplace, then retire the legacy remote plugin. Updating the audited SHA
  takes effect on the next invocation without a separate marketplace migration.
- Both Ponytail launchers reuse the invoking checkout when it already carries the selected
  branch, Fish completion now offers every local branch, and an accidentally unqualified
  branch name is refused with its unique full-name suggestion.

## [denubis-plan-and-execute] 4.0.1

**Changed:**
- `coding-effectively` now surfaces SIMD-shaped bulk-data loops without treating their
  shape as evidence of hotness or authorising an optimization. Python guidance separates
  API-level bulk operations from lower-level SIMD candidates.

## [denubis-external-agents] 0.16.1

**Changed:**
- Re-pinned the Claude and Codex Ponytail launchers to upstream v4.9.0, whose
  release commit changes only version metadata relative to the previously
  audited commit.

## [denubis-external-agents] 0.16.0

**Added:**
- Fish completions for managed Ponytail worktree branches and an installer that
  copies them into Fish's autoload directory without checkout-dependent symlinks.

**Changed:**
- `claude-ponytail` and `codex-ponytail` now launch their CLIs directly, pass
  arguments following the worktree name through unchanged, and create new
  branches from the invoking checkout's `HEAD`.
- Existing managed worktrees are resolved by branch, even when the worktree
  directory name differs from the branch name.

## [denubis-academic] 0.15.0

**Changed:**
- Reworked `using-bibliography` into a concise routing skill with focused setup,
  resolution, reading, Zotero-write, notes, and troubleshooting runbooks.
- Added a colleague-facing installation and retired-name migration procedure for
  `denubis-academic@denubis-plugins`, including the repository's authoritative
  `plugin-refresh` recovery path and positive smoke tests.
- Anchored every documented helper command to the installed Claude plugin root,
  so cached installations no longer depend on a source checkout or working
  directory.
- Corrected quotation fidelity: OCR Markdown locates candidate text, but exact
  wording is not verified until it is visually checked against the source PDF.
- Added marketplace and skill-name fitness tests and repaired the deployed
  bibliography instruction path after the plugin rename.

## [denubis-academic] 0.14.1

**Added:**
- Zotero HTML snapshots render to searchable Markdown when no PDF is attached.
- Other attachment formats fall back to Pandoc while PDFs retain the existing OCR cascade.

## Instruction-control source candidate

**Fixed:**
- Deployment verification binds mutable absolute baselines, rejects historical Git
  bindings, and requires the reviewed project candidate at its live path before user-level
  mutation
- The settings candidate preserves the current model, output style, and date hook. Its
  remaining diff is limited to explicitly retired or replaced plugins and permissions
- `denubis-project-notes` installation is split from the core candidate until
  cross-vendor exact source resolution is available; direct `.notes/` inspection does
  not depend on PostgreSQL receipt correlation
- The source candidate now includes the global Codex `AGENTS.md`. Its verifier parses the
  live Codex config and requires uncapped `save-all` history while rollout records are
  cited as human authority
- Accepted ADRs now expose the resolvable human source that selected each decision; the
  three pre-existing omissions were repaired without copying chat prose into the records

## [denubis-external-agents] 0.15.3

**Changed:**
- `supervising-codex` now carries the clear/compact cadence with exact human-source
  locators; code and tests own the slash-command mechanism without a duplicate project note
- The Fable consultation skill now disables model invocation at the Claude Code metadata
  boundary while retaining explicit human invocation. The pane launcher describes its
  deny list as a checked, moving boundary rather than structural isolation, and no longer
  prescribes a stale fallback model when Fable is unavailable

## [denubis-research-agents] 1.3.2

**Changed:**
- Research-agent routing now carries resolvable dispatch-floor authority rather than the
  retired Haiku incident narrative

## [denubis-extending-claude] 1.10.1

**Changed:**
- `writing-claude-directives` now owns the Claude Task-invocation XML format that was
  removed from the project-wide instructions
- Skill authoring no longer treats model compliance in a prompt campaign as code TDD.
  Executable properties use independent checks; prose claims use falsifiable review
  rubrics, and separate-model review is optional
- Long-running work now persists only unrecoverable state in an existing owner. It no
  longer mandates orchestration-only sessions, checkpoint commits, or model-memory files
- `model-tier-notes.md` now owns the current Fable 5, Opus 5, Sonnet 5, and Haiku 4.5
  roster plus the dispatch floor, Fable cost gate, and advisor selection with resolvable
  human records; previous-generation notes and their supersession log are removed

## [denubis-basic-agents] 2.2.1

**Changed:**
- Removed the generic SessionStart reminder. `using-generic-agents` now appears only when
  agent selection is actually needed
- Haiku remains a legacy callable definition but has no sanctioned dispatch; generic
  routing carries the resolvable dispatch-floor authority without repeating the incident

## [denubis-plan-and-execute] 4.0.0

**Breaking:**
- Planning, execution, debugging, review, refactoring, and delegated workers no longer
  create checkpoint commits, require model approval stages, or perform adjacent Git and
  GitHub lifecycle actions. Callers that need a commit, PR, merge, deployment, independent
  review, or human UAT must invoke that boundary explicitly

**Changed:**
- Non-trivial task entry now states the goal, inspects relevant memory, feedback,
  decisions, and constraints, and recursively settles decision-bearing sub-goals before
  mutation
- `impl-plan-write` semantically incorporates the one-route change from `aa41464` and the
  filesystem-derived reference check from `b8ca31b`; `a724452` is only the branch's
  release-metadata tip, not proof that every branch decision landed. The planner has one
  route: only choices
  that survive the restatement, invented-alternative, and obvious-default filters reach
  the human
- Every implementation plan now records its meaningful data/control-flow boundary.
  Applicable work gets a breadth-first predicted DFD with inter-phase seams; other work
  names the specific preserved boundary. Execution inventories the complete bounded
  implementation change before comparing it with the prediction, living architecture
  records what was made only when its owned claims change, and an accepted load-bearing
  change in what the system does requires an ADR carrying why
- Test and UAT requirements each have one unconditional generation route. UAT collation
  consumes both phase decisions and acceptance criteria not mapped to automated tests;
  zero UAT entries remains valid. Its source now also requires agent-authored probes of
  wanted and plausible unwanted behavior across the built surface and existing-system
  seams
- Implementation planning now permits direct repository inspection and optional
  delegation. It no longer requires self-certifying stamps, forced coordination or
  review ceremonies, artificial two-to-five-minute tasks, unauthorised commit steps, or
  a mandatory worktree and context clear before handoff
- Plan execution now performs phases directly by default and verifies them against their
  acceptance criteria. Delegation and review are situational; model verdicts, fixed
  review pipelines, mandatory per-task commits, and synthetic human gates no longer stand
  between implementation and observable evidence
- Design now follows one direct clarify-explore-write route. It asks only for
  unrecoverable intent, compares genuine alternatives, records exact human authority
  sources, and hands off without forced agents, commits, issue labels, or future-state
  architecture edits
- Code review, design-conformance review, human UAT, and proleptic challenge are bounded
  by the claim each can test. Review findings are leads; UAT owns only planned human
  judgment; counterarguments are checked before any surviving decision reaches the human
- Systematic debugging now uses a bounded observe–hypothesise–falsify–fix loop. It no
  longer forces context clearing, sentence-level self-audits, hostile model review, or a
  written causal-analysis artifact before a minimal fix
- Architecture maintenance now follows implemented state and exact source evidence;
  future design stays in the design plan until implementation changes the living system
- PR, local merge, branch-finish, worktree, and dependency-upgrade procedures perform only
  their named action. Automatic rebases, issue-label mutations, cleanup, package commits,
  and invented setup metadata are removed
- Coding guidance loads only applicable procedures. TDD, verification, functional-core
  separation, and boundary validation state observable contracts without incident
  dialogue, moral self-correction, or arbitrary size thresholds
- All ten bundled agents have bounded authority. Mutating workers preserve unrelated work
  and never commit; reviewers are read-only and return exact evidence leads without
  persistent status files
- Session naming derives a short task name directly, targets its own tmux pane, and reads
  the resulting window name back without model dispatch or a cache
- Removed generic SessionStart skill injection while preserving the independent
  live-transcript marker update. `using-plan-and-execute` retains the two unique gates:
  design before plan mode and durable state for skill checklists

**Fixed:**
- Removed the contradictory mode that could write phases without review while still
  requiring an interactive preparatory-refactor decision
- Added structural tests that reject unresolved plugin-qualified skill references and
  missing dispatched agents
- Restored lean separation, reduction, and disagreement checks that keep deterministic
  assertions out of UAT without restoring stamps or duplicated prose
- Replaced exact-string tests that merely froze instruction wording with a review rubric.
  A positively controlled AST lint catches supported raw-Markdown wording assertions
  without claiming exhaustive prose-test detection

## [denubis-project-notes] 0.1.0

**New:**
- `scanning-project-notes` provides a direct retrieval procedure when selected. It resolves
  the main repository's `.notes/`, inventories every Markdown note, reads every
  frontmatter block, opens relevant bodies, and resolves relevant chat messages before
  use. Notes carry memory and feedback but do not create authority or decisions

**Retired:**
- `denubis-notes-advisory` 0.2.1. Its SessionStart request, fire telemetry, and delegated
  advisor are removed. They measured or narrated retrieval without performing it at the
  task boundary
- ADR 0005 and its constraint row, whose only current consequence was the retired fire
  log. Git retains the historical decision

## [denubis-git-commit] 1.2.2

**Changed:**
- Commit preparation now checks whether changed contracts, APIs, domain structure, or
  agent instructions require matching `CLAUDE.md` or `AGENTS.md` updates
- `denubis-hook-claudemd-reminder` is retired. Read-only `git status` and `git log`
  commands no longer inject a generic reminder

## [denubis-hook-branch-bg] 0.2.6

**Changed:**
- The SessionStart hook retains terminal recolouring but emits no model context on
  ordinary success

## Removed plugins

- `denubis-hook-skill-reinforcement` 1.2.0. The unconditional `UserPromptSubmit`
  reminder is removed; task-entry skill selection remains owned by applicable skills
- `denubis-hook-claudemd-reminder` 1.1.4. Its useful requirement moved to the commit
  procedure above

## [denubis-external-agents] 0.15.2

**Fixed:**
- The Codex hook relay drains oversized input before returning. Notebook tool events
  can exceed the 1 MiB processing limit; returning after the bounded read closed stdin
  while Codex was still writing, which reported `Broken pipe` even though the tool
  operation had succeeded

## [denubis-notes-advisory] 0.2.1

**Retracts an accusation made in 0.2.0.** That entry said the advisor fabricated a
citation. It did not. The message it cited is real, the quotation verbatim, and its
reading of the source correct; two uncontrolled searches on the caller's side
returned nothing and the silence was read as proof.

**Fixed:**
- The `notes-advisor` brief no longer cites a fabrication that did not happen. It now
  requires identifiers **in full**, because the one real fault was an eight-character
  uuid prefix against a helper that resolves only full uuids — accurate, and still
  unopenable
- `scanning-project-notes` gains the half of the rule it was missing. "A pinpoint that
  will not open is a void finding" is now conditional on a check whose **positive
  control fired**: use the full identifier, case-fold, and feed the check something
  that must match before concluding. As shipped in 0.2.0 the rule converted a correct
  advisory into a discarded one and then into an accusation
- A failed lookup may not be escalated to a claim about the advisor. "I could not open
  this" is a report about the check

**Changed:**
- ADR 0004 rewritten around the corrected incident and the operator's ruling, carrying
  the retraction in the body rather than replacing the record silently

## [denubis-external-agents] 0.15.1

**Fixed:**
- `supervising-codex` now states that the plugin ships the monitor and that it is armed
  bare — `persistent: true`, no `timeout_ms`, no `2>&1`, no filter, no pane id. A
  hand-rolled `timeout_ms` kills supervision mid-prompt, and a dead monitor is
  indistinguishable from a quiet pane, which is the 57-minute silence the reminder
  ladder exists to prevent arriving from the other end
- Red flag and quick-reference rows updated to match

## [denubis-notes-advisory] 0.2.0

> **Corrected by 0.2.1.** The fabrication described under **Changed** below did not
> happen — the citation was accurate and the caller's checks were broken. The
> `PIPE_BUF` justification under **New** is also wrong: that threshold is specified for
> pipes and FIFOs, not regular files. The no-lock decision stands on `O_APPEND`
> ordering; see ADR 0005.

The advisor stops reproducing what it read, and the hook starts recording that it
fired, so the next argument about whether any of this earns its place is settled
with counts instead of impressions.

**New:**
- Fire log. Each emitted advisory appends one row to
  `~/.claude/notes-advisory/log/YYYY-MM-DD.jsonl`, carrying `session_id` and
  `transcript_path` alongside the source, dispatch, note count and notes
  directory. Those two keys are the point: the question is whether a firing
  correlates with that session going on to read notes, and the transcript holds
  the second half. `DENUBIS_NOTES_ADVISORY_LOG_DIR` overrides the location
- No locking. A single write under PIPE_BUF to a file opened `O_APPEND` is atomic
  on POSIX, so concurrent sessions interleave whole rows with no lock, no timeout
  and no `fcntl`. A blocking `flock` in the first draft was rejected because a
  lock that can wait forever on another process is blocking session start
- A project with no `.notes/` writes no row and creates no directory

**Changed:**
- The advisor returns pinpoints only and may not quote or paraphrase. On
  2026-08-09 it attributed a verbatim sentence to a message uuid that did not
  resolve, in a source that said close to the opposite, and flagged it as the
  finding most worth acting on. A pinpoint is the only citation form that fails
  loudly: an invented `path:line` errors when opened, which is how that one was
  caught, where an invented paraphrase reads plausibly forever
- On the caller's side, a pinpoint that will not open is a void finding and makes
  the rest of the report suspect, rather than a formatting slip to look past

**Known gap:** there is still no valid evidence the SessionStart trigger changes
behaviour. The three-arm test of 2026-08-09 produced no valid comparison; its
behavioural arm was contaminated and the advisor pinpoint resolves. The surviving
evidence and its limits are recorded in
`docs/audits/2026-08-12-cross-check-of-instruction-control-review.md`.

## [denubis-external-agents] 0.15.0

The supervisor stops reporting a pane it cannot read as a pane that is full, and
`codex-ponytail` can now repair a `[tui]` section it wrote before the status
line was part of the block.

**New:**
- Plugin README covering all three scripts, and the fact that both launchers
  print a command rather than running one

**Fixed:**
- `codex-ponytail`'s tui upgrade matched nothing. The header pattern reached awk
  through `-v`, which consumes a backslash before the regex engine sees it, so
  `\[` became plain `[`, awk warned, and the insertion was skipped while exiting
  0. Spelled `[[]` instead, which needs no backslash and reads the same to
  `grep -E`, and hoisted to one constant so the two engines cannot drift
- `codex_supervisor.py` refused a pane whose composer it could not see with
  "composer is not empty", a claim about content it never read. Codex sizes its
  TUI to the pane, so a short pane draws no composer at all. The guard now says
  so, and reports the pane height and the window's pane count, because the cause
  is usually layout pressure rather than a deliberately short pane
- `_check_context_floor` shared the blind spot and needed no code change, since
  preflight now refuses first. Its docstring justified itself on pane *widths*
  measured 2026-08-01; height is the variable that removes the meter, and that
  is now recorded so the stale reasoning is not relied on again

## [denubis-plan-and-execute] 3.2.1

**Fixed:**
- 3.2.0 removed `using-plan-and-execute`'s rationalizations list citing
  `writing-claude-directives`, which turns out to prescribe exactly that
  construct for discipline-enforcing directives, at line 252 under
  `## Anti-Rationalization`. The policy was cited for the opposite of what it
  says, because the read stopped short of it. Restored as a four-entry
  `Red Flags` block in the policy's own template, so loophole closure returns
  without the shouting 3.2.0 was right to remove

## [denubis-plan-and-execute] 3.2.0

`using-plan-and-execute` is injected whole at every session start, which made it
the loudest and most-loaded directive in the repo. Brought in line with the
policy `writing-claude-directives` already documents: rhetorical emphasis on an
ordinary instruction degrades instruction-following in nearby unrelated
contexts, and imperatives are reserved for true boundaries.

**Changed:**
- Dropped the `<EXTREMELY-IMPORTANT>` preamble and the `automatic failure`,
  `not negotiable`, and `cannot rationalize your way out of this` framing. The
  underlying instruction is "check whether a skill applies", which the policy
  writes as a plain trigger
- The session-start hook's own wrapper moved from `<EXTREMELY_IMPORTANT>` to
  `<skills>`, since softening the file while the hook still shouted around it
  would have changed nothing
- Removed the nine-item **Common Rationalizations** list. It named and rehearsed
  every escape hatch, which is the pink-elephant pattern the same policy warns
  against, at the length the policy says dilutes adherence. Its three
  load-bearing cases survive in positive form: a question is a task, a quick
  file check is a task, and skills change so read the current version
- File is roughly half its previous length. The two genuine gates keep their
  imperative, because "stop and do Y instead" is structural enforcement rather
  than emphasis: design before EnterPlanMode, and TaskCreate per checklist item
- Both gates now name a fallback for when the harness tool is absent, which the
  policy requires of any directive naming a harness tool and which this file
  never did

## [denubis-basic-agents] 2.2.0

**Changed:**
- The session-start injection drops `<EXTREMELY_IMPORTANT>` and its `MUST` for a
  `<agents>` block that gives the reason: the skill carries the model-tier floor
  and the domain-specific alternatives, so choosing without it tends to land on
  a tier that cannot carry the task's judgement and returns an answer that reads
  plausible

## [denubis-notes-advisory] 0.1.1

**Changed:**
- The injected closing line moves from "Do not substitute a grep for the scan"
  to the positive form. Negative framing makes the model think about the thing
  named, and the positive version carries the same fact: a search of `.notes/`
  comes back clean whether or not the note exists

## [denubis-hook-skill-reinforcement] 1.2.0

The per-prompt reminder trades volume for a reason. Shouted absolutes on every
prompt are the reminder people stop reading; naming the consequence is what
moves behaviour.

**Changed:**
- The injected text drops the `<EXTREMELY_IMPORTANT>` framing and its
  `MUST`/`Do NOT skip` absolutes for a `<skills>` block that says why: skills
  encode workflows already debugged against this codebase, so working without
  one usually means re-deriving a solved problem and getting it subtly wrong
- The "not already active" scoping is retained, so the reminder still goes quiet
  once it has been obeyed rather than repeating at a session that has complied

**Known gap:** the hook still fires on every prompt, including a one-word reply.
Reducing that is the substance of the remaining work and is untouched here.
Neither is the softened text pressure-tested against a session looking for a way
out of it.

## [denubis-notes-advisory] 0.1.0

A session-start pointer at the project's `.notes/`, and an advisor that reads
them so a session stops rediscovering what it already wrote down. Replaces an
instruction that existed and was ignored with a mechanism that cannot fail the
way a keyword search fails.

**New:**
- SessionStart hook on `startup|resume|clear|compact|fork`. Emits a
  `<notes-advisory dispatch=… notes=… dir=… transcript=…>` block carrying the
  notes directory resolved at the **main repo root** (the parent of
  `git rev-parse --git-common-dir`, so worktrees resolve to the same place), the
  markdown note count, and the session's transcript path. Silent with no output
  where a project has no `.notes/`
- `dispatch="now"` when the transcript already holds a purpose — `compact`,
  `resume`, `clear`, `fork` — against `dispatch="first-request"` on a cold
  `startup` and on any source added upstream that this hook has not seen. The
  attribute is the contract; the prose around it is free to change
- `notes-advisor` agent on Sonnet. Reads **every** note's frontmatter rather than
  selecting by grep, searches chat logs through `cc-search-chats` several ways,
  and reports `path — why it bears — does it still hold` with a coverage line
  stating what it read and what it could not reach
- `scanning-project-notes` skill holding the dispatch and the rules for handling
  what comes back: open what the advisor names, reject a partial coverage line,
  treat "nothing found" as bounded by what was searched

## [denubis-external-agents] 0.14.0

Both ponytail launchers now live in this plugin, and `codex-ponytail` is the
version that was actually running rather than the one this repo had been keeping.

**New:**
- `codex-ponytail` — creates or reuses a worktree and prints an isolated native
  Codex invocation, with `CODEX_HOME` and `XDG_CONFIG_HOME` under
  `~/.codex-ponytail` and upstream Ponytail installed as a SHA-pinned marketplace
  plugin. Adopted from a sibling checkout that had no remote and 62 uncommitted
  lines; the copy tracked here was an older, unrun design
- 36-test hermetic bats suite and a `fake_codex` fixture

**Changed:**
- `claude-ponytail` and `codex-ponytail` moved to
  `plugins/denubis-external-agents/scripts/`, beside `codex_supervisor.py`.
  Repoint any `~/.local/bin` symlinks

**Fixed:**
- `codex-ponytail` left `[sandbox_workspace_write]` alone whenever it existed, so
  an isolated home created between the network-access grant and the later uv/npm
  cache grant never received `writable_roots` and refilled the uv cache into the
  sandbox's private tmp on every run. It now upgrades a section carrying its own
  marker comment, while a hand-written section stays untouched

## [denubis-plan-and-execute] 3.1.0

`using-ast-grep` becomes `using-code-search`, covering both search tools in one guide.
The addition is a measured diff of ripgrep's short flags against GNU grep's: ten
collide, and four of those exit 0 with wrong output rather than erroring.

**New:**
- `using-code-search` skill — tool-choice table, the four rg flags that fail silently
  (`-r` `-L` `-h` `-s`), and the `-h`/`-H`/`-I` triple, each with the correct flag to
  type instead
- `ripgrep.md` peer reference — the three flags that error loudly, the twenty safe in
  both tools, hidden/gitignored visibility defaults, and the ugrep shim
- `ast-grep.md` peer reference — patterns, YAML rules, and structural rewrites

**Changed:**
- `using-ast-grep` removed; its content is preserved verbatim in `ast-grep.md`
- `refactoring-executor`, `impl-plan-write`, and `systematic-debugging` now reference
  `using-code-search`

Flag meanings are stamped to ripgrep 14.1.0, GNU grep 3.11, and ast-grep 0.44.1,
measured 2026-08-07.

## [denubis-research-agents] 1.3.1

**Fixed:**
- `investigating-a-codebase` referenced `using-ast-grep`, which no longer exists; it
  now points at `using-code-search`

## [denubis-academic] 0.14.0

`using-bibliography` can now fix an item's metadata in place, behind a diff you
approve, instead of bouncing you to the Zotero UI.

**New:**
- `update_item.py`, the consumer for `POST /api/plus/update-item` in
  zotero-api-plus 0.6.0. Dry run is the default and nothing is written without
  `--apply`. It patches named fields rather than replacing the item, so an update
  cannot silently clear untouched fields or drop the item out of its collections.
  `--find` and `--list <collection>` are read-only triage for finding what needs
  fixing.
- SKILL.md section "Fixing an item's metadata", covering the patch-versus-replace
  trap, what the endpoint refuses, why creators are replaced rather than merged,
  and the `collateral` channel that reports what a type change did on its own.
- 30 unit tests in `tests/test_bibliography_update.py`.

**Changed:**
- The diff's limits are now documented rather than implied. The endpoint reports
  what Zotero did to a detached clone, and Better BibTeX never sees that clone, so
  a `citationKey` in the response can be superseded by the time the write settles.
  Verified on a live Senate Hansard conversion: the dry run showed no collateral,
  the apply reported one key, and the item settled on another. Fields are
  authoritative; BBT-derived values want a read-back.

## [denubis-external-agents] 0.13.0

The codex monitor's pending-prompt reminders now stop after an hour, and a prompt that
survives a spinner frame keeps its clock.

**Changed:**
- Reminders give up after an hour unanswered (`REMINDER_GIVE_UP_SECONDS`), and the final
  line carries `no further reminders` so the quiet that follows reads as a decision
  rather than a dead monitor. The ten-minute repeat ran forever, and a supervisor blocked
  on a permission prompt in its own pane queued one line per ten minutes it was away:
  fifteen hours delivered ninety lines all saying what the newest already said. Now nine
  lines, then quiet. The hour is spent per waiting thing, so a new prompt gets the full
  two-five-ten ladder.

**Fixed:**
- A pending approval that saw a single `Working` poll lost its reminder permanently.
  Dropping the clock on busy is correct, but the returning approval carries a correlation
  key `advance` has already recorded, so it took the unchanged branch, which neither
  emits nor arms. Only `classify_snapshot` matching approval text ahead of busy kept this
  from silencing live panes, and that ordering is what regressed in `fa54c31`.
  `_ensure_reminder` now restores the clock for the announced prompt, and the comment
  asserting the old code "re-arms" is corrected in both the source and the skill.

## [denubis-00-getting-started] 1.5.0

Adds the npm install-script policy skill: the machine's supply-chain defaults, the
procedure for working inside them, and what they do not cover.

**New:**
- `npm-install-script-policy` skill. Covers `ESTRICTALLOWSCRIPTS`, `EALLOWSCRIPTS`,
  and npm 12's `Refusing to fetch` git gate; the block-read-approve procedure;
  and the residual risks, including that a project `.npmrc` carrying
  `dangerously-allow-all-scripts=true` defeats the user-level policy entirely.
  Every claim carries the npm version it was verified against (11.17.0 / 12.0.1,
  2026-08-03, real installs with positive controls).

## [marketplace] 3.0.0

**Removed:**
- `denubis-bibliography`. It is absorbed into `denubis-academic`, which succeeds it and continues its version line. Anyone with `denubis-bibliography` installed must switch, so the marketplace takes a major bump.

**New:**
- `denubis-academic`.

## [denubis-academic] 0.13.0

A new plugin holding the scholarly workflow, which had been scattered across two plugins and one untracked directory. Succeeds `denubis-bibliography` and absorbs it, so the version line continues from 0.12.0 rather than restarting.

**New:**
- `paper-review`, promoted from seven files that had never been committed. They lived untracked in a worktree, on a single disk, and any forced worktree removal would have destroyed them. Landed here directly rather than staged through `denubis-plan-and-execute`, so the skill is relocated once instead of twice.

**Changed:**
- `academic-writing` moves here from `denubis-plan-and-execute`, with its register template and the paired output style. The style is the user-facing half of the same capability, so splitting them across plugins would have divided one thing in two.
- `using-bibliography` and `references.bib` move here from `denubis-bibliography`, which is dissolved rather than kept as an alias.
- `paper-review` previously discovered `using-bibliography` from "the separately installed `denubis-bibliography` plugin". They are now siblings, and the text says so.
- The Crossref and Zotero User-Agent in `ingest.py` and `resolve.py` identifies as `denubis-academic`.

## [denubis-plan-and-execute] 3.0.0

**Removed:**
- `academic-writing` and its output style now live in `denubis-academic`. A major bump because anyone who installed this plugin alone loses the skill; installing `denubis-academic` restores it.

## [marketplace] 2.1.0

`denubis-external-agents` 0.12.0. No plugin added or removed, so the catalogue itself takes a minor bump.

## [denubis-external-agents] 0.12.0

Context handling for a joined codex pane becomes tool behaviour instead of prose the supervisor had to re-derive each session.

**New:**
- `--clear`, `--compact` and `--quota` verbs on `codex_supervisor.py`. Each types the slash command as keystrokes on its own line, so codex runs it. Delivered as prose or through `--message`, codex reads it as a task and the context meter goes down.
- Each verb confirms its own effect and waits for the pane to return to `Ready` before reporting, so no follow-up call is needed to learn whether the pane can take the next prompt. A clear is confirmed by codex's session id changing in the pane title, a compaction by its context meter not falling, and a quota check by the panel drawn below codex's echo of the command.
- A 30% context floor on `--send` and `--message`. Below it the dispatch refuses and names the reading and the remedies. `--under-floor` carries a human ruling past it, and an unreadable meter refuses on the same terms.

**Changed:**
- The pending-approval guard moved into the shared preflight, so `--send` and `--message` refuse it too. A dialog leaves the title `Ready` and the composer empty, so both older guards passed over the one state where a keystroke does the most damage.
- `supervising-codex` now routes every keystroke through the tool and names a hand-typed `tmux send-keys` as a bug report rather than a fallback.

## [denubis-external-agents] 0.11.4

`--send` reported a message as delivered while it was still sitting in the composer. A paste too long for the composer is drawn as `[Pasted Content N chars]`, so the message's own text is never on screen at all, and the check that went looking for it read that absence as a composer which had accepted and cleared.

**Fixed:**
- `_submitted` confirms a submission by positive evidence, the pane going `Working` or the composer emptying, rather than by failing to find the message's text in the last few lines of the pane. The old check fired on the first poll for any collapsed paste, and equally for any message whose first line had scrolled out of that window, so it was not only long pastes that could be called sent while unsent.

**New:**
- The paste is counted before it is submitted. Codex reports a length in its placeholder and the sender already knows what it wrote, so `--send` and `--message` compare the two and refuse a partial paste instead of pressing Enter at it. Codex's counting of non-ASCII text has not been measured, so a count matching either the character length or the UTF-8 byte length is accepted.

**Changed:**
- The `supervising-codex` skill records that the placeholder is display compression rather than a mangled paste, so a long instruction needs no splitting into shorter sends and the composer needs no clearing. A hand-typed send is confirmed by re-capturing and watching the pane move to `Working`, because an Enter after a large paste has been seen to leave the content unsent for reasons nobody has established. Clearing a composer is `C-a` then `C-k`.

## [denubis-external-agents] 0.11.3

Codex wraps a long option and a long command, and 0.11.2 could read neither. Since Codex commands are routinely long, this was the ordinary dialog rather than an unusual one.

**Fixed:**
- `_approval_options` reads an option whose label wraps. Codex indents the remainder past the column its numbers start at, and that remainder is not itself a numbered line, so a block read as a run of numbered lines ended at the first wrap and lost every option above it. A three-option dialog came back as no options at all, and the refusal rendered an empty list. The block is now bounded outwards from the last numbered line, taking in the continuations belonging to each option, which also keeps a standing grant from being read as narrow because its `don't ask again` fell on the far side of a wrap.
- `_approval_material` rejoins a command across its wrap instead of naming it as far as the pane was wide. The join stops at a blank line, at the option list, or at the dialog's own furniture, so a `Press enter to confirm` below the command is not read as part of it.

## [denubis-external-agents] 0.11.2

One `--approve` call now covers the whole round trip, from the command being asked about to what Codex did once it ran.

**Fixed:**
- `--approve` names the command and nothing else. `_approval_material` had read a fixed window of a few lines around the last marker on screen, which finds the command on the older dialog, where it is drawn above the question, and returns a slab of option text on the taller one, where it sits below the reason block. The search now runs across the whole dialog, bounded above by the bullet or rule closing the previous turn and below by the option list, so a command from an earlier turn cannot be named as this one. An approval carrying no command names its question instead. This also fixes what the monitor announces for an approval, not only what the verb prints.

**Changed:**
- `--approve` waits a bounded while after the dialog clears and reports the first thing Codex draws, so the answer says what happened rather than only that a key landed. The working spinner is drawn as a bullet and is passed over, and a pane that has stayed silent is reported as still working rather than guessed at.

## [denubis-external-agents] 0.11.1

`--approve` could not answer the dialog Codex most often draws, and sent it back to the human as having no affirmative on offer. A separate defect the repair exposed, `_approval_material` missing the `$` command line on a dialog this tall, is left for its own change.

**Fixed:**
- `approval_choice` reads the three-option dialog, where each option sits on its own line and a standing grant sits between `Yes, proceed` and `No`. The option parser had required two options on a single line, which is the older shape, so on the commoner one it returned nothing at all and every such dialog was refused. Selection now reads each option's own label rather than requiring a bare `Yes`, takes the affirmative that grants nothing beyond the command on screen, and answers with the key the label advertises, `y` rather than a list number, wherever Codex prints one.
- Two affirmatives that both read as narrow are refused rather than guessed between, so a standing grant worded in some way the check does not recognise reaches the human instead of being pressed.

## [denubis-external-agents] 0.11.0

Codex approvals stop being a keypress treadmill for the human, from both ends: fewer dialogs are raised, and the ones that are raised can be answered in one call.

**New:**
- `codex_supervisor.py --approve` answers a pending approval dialog. It refuses unless a dialog is genuinely pending, selects the plain `Yes` by the number printed beside it rather than assuming a position, prints the command it approved, and confirms the screen cleared before reporting success. A dialog whose only affirmative is `Yes, and don't ask again` is refused and left for the human, because a standing grant changes the posture of the whole session.
- `supervising-codex` gains a *Who answers an approval* section. The human answers supervisor approvals, meaning rulings and scope calls; Codex's per-command sandbox dialogs belong to whoever is driving Codex.

**Changed:**
- `--spawn` now passes `-s workspace-write -a on-request`. Containment comes from the sandbox rather than from a dialog per command, so a verification pass of probes and pytest runs no longer raises one approval per command. The skill records the trade against `-a untrusted`, which drives the same decision from an allowlist and asks far more often.
- The rule against sending into a pane holding an approval now says what it was always about, sending a *prompt or slash command* blind. Its quick-reference row, which compressed to "send nothing; the human answers it", was read as assigning every dialog to the human and became two rows that cannot be quoted into that reading.

## [denubis-external-agents] 0.10.1

A documentation fix in `supervising-codex`, after an agent went hunting for a script this plugin has never contained.

**Fixed:**
- `supervising-codex` gave the supervisor's location as `"${CLAUDE_PLUGIN_ROOT}/scripts/codex_supervisor.py"`, with only a prose fallback for when that variable is unset, which it is in any plain shell. It now gives two resolutions that work: a `git rev-parse --show-toplevel` form valid from any subdirectory of a checkout, and the marketplace install path, which carries no version component and so stays stable across releases.
- The listing fallback no longer pipes `find` through `head -1`. `~/.claude/plugins/cache/` holds one copy per installed version, and `head -1` was observed returning a different file on two consecutive runs, so it could hand over a stale version without saying so.
- The same section now states that the tool has no shell wrapper and that this plugin ships no `codex-watch.sh`. Looking for that shim here, on the strength of a note describing the google-live repo, is what produced a false report that the skill pointed at a missing script.

## [denubis-external-agents] 0.10.0

Two operator rulings rescued from hand-rolled copies of the skill before those copies are retired.

**New:**
- **Codex does not commit** (Brian, 2026-07-19). Every git command codex issues needs a per-dialog approval, so letting it stage and commit traps the supervisor in an approval loop, and keypress approvals race those dialogs, so "approved" on screen is not evidence anything ran. Prompts tell codex to edit and verify only; the supervisor commits from outside the pane. Ground truth for what landed is `git log` and `git status`, never the scrollback, and a push is verified at the remote with `git ls-remote` rather than by an exit code.
- **Division of labour** (Brian, 2026-07-19). Anything beyond a single trivial edit routes through codex, for budget rather than role purity: the supervising model's usage is the scarce resource and codex's is separate. Supervision artefacts stay the supervisor's to edit.

**Note:** a third section unique to those copies was deliberately not ported. It prescribed compressing a codex pane with a prose keep/drop brief, which 0.8.0 recorded as falsified: the brief is read as work and the context meter goes down.

## [denubis-external-agents] 0.9.1

**Fixed:**
- `advisor-send.sh` refuses to drive a pane that is not an agent pane in the caller's own window. It previously asked only whether the pane existed *somewhere*, and `list-panes -a` is every pane in every session, so a stale or mistyped id passed the check and typed the message into whatever pane now holds that id. Pane ids are reused as panes close, which is the same hazard `codex_supervisor.py` avoids by resolving the pane itself rather than accepting one.
- There is deliberately no fallback. An earlier draft degraded to the old existence check with a warning on the grounds that this was no worse than before, but "no worse than before" means a stale id still types into somebody else's window, which is the defect. A guard with a documented bypass is a suggestion.

**New:**
- `scripts/tmux-send-guard` ships with the plugin, so a marketplace install carries its own copy and there is no machine where the guard can be missing. It scopes to the caller's window and requires the pane to be running claude, codex or agy2, walking process descendants because a Claude pane reports its foreground command as `bash`.

## [denubis-external-agents] 0.9.0

The codex hook relay becomes global, because per-project wiring left new directories unsupervised.

**Changed:**
- The relay installs into `~/.codex/hooks.json` once per machine rather than into each project's `.codex/hooks.json`. A project-local hook only wakes the monitor in directories somebody set up in advance, which leaves a Codex started in a fresh directory unsupervised exactly when nobody was thinking about supervision. The relay was project-local upstream only because the script it called lived in the project, and that stopped being true when the script moved into this plugin.

**New:**
- `skills/supervising-codex/hooks/install-codex-hooks.py` merges the five relayed events into the user's global hooks. It preserves hooks it did not write, since it edits a machine-level file other tools also configure; it backs up before writing; it is idempotent; and it repairs a relay left pointing at a script that has moved, because the command names an absolute path and a check that only asked "is a relay present?" would leave every hook on the machine invoking something that is gone.

**Removed:**
- `hooks/project-codex-hooks.json` and `hooks/global-codex-hooks.json`, superseded by the installer.

## [denubis-external-agents] 0.8.2

**Fixed:**
- The shipped `.codex/hooks.json` template told the reader to copy it to `.codex/hooks.json`, which reads as nonsense once it is that file. It now says what is still true in place: trust with `/hooks` and restart any running session.

## [denubis-external-agents] 0.8.1

**New:**
- `supervising-codex` checks the weekly quota before dispatching. Codex meters a weekly allowance, and the pane title carries only a percentage, which alone cannot say whether the burn is on track: half left on day two is a problem and the same figure on day six is fine. `/status` reports the reset date the title omits, so the check is the slash command read against the calendar, sent as two `send-keys` calls and gated on the pane not holding an approval, then read back with `--tail`. Run at spinup and every few clears, since one long drafting phase moves the figure a long way.

## [denubis-external-agents] 0.8.0

The monitor stops going quiet on you, and ships the hook wiring it always assumed.

**New:**
- A pending action is raised again on a backoff: two minutes, then five, then every ten, with the repeat saying how long the pane has been waiting. Announcing once was deliberate, since a stationary screen is re-observed every poll and an ungated repeat trains the reader to ignore it, so the repair is a clock rather than a removed guard. `CRASH` is exempt, being terminal. The reminder lapses while Codex is busy, which cannot lose a live approval because a waiting pane classifies as `APPROVAL` on every poll and re-arms.
- `DONE` now asks whether to compact, clear, or quit. A finished pane is waiting on a decision about its context rather than reporting an all-clear, and that is the moment the numbered-prompt loop expects a clear.
- `consulting-a-fable-advisor` stops prescribing a compaction that does not compact. The keep/drop judgement now rides on `/compact`'s instruction argument rather than a chat message, and the claim that any persistent external session wants the same treatment is withdrawn: codex is a different tool, where a prose brief is read as work. Sending one there moved a pane's meter from 21% to 18% while codex reported "Context compressed as specified" and nothing had been compacted.
- `skills/supervising-codex/hooks/` ships the wiring itself: a five-event `.codex/hooks.json` for a supervised project, the machine-level `~/.codex/hooks.json`, and a README covering the `hooks = true` flag, the trust step, and why the hook points at the `marketplaces/` git checkout rather than the version-pinned plugin cache, which is replaced on every release and would break the wiring at each bump. Recorded because `claude-sync` covers `~/.claude` and nothing covers `~/.codex`, so this was otherwise rediscovered per machine. The relay is safe to leave installed unwatched: with no listener the hook is a silent no-op returning 0.

**Fixed:**
- The 0.7.0 changelog entry claimed a known gap that this release closes, and briefly carried a bullet for the hook templates that shipped after it. Both corrected here rather than by editing a published entry.

## [denubis-external-agents] 0.7.0

Gives the codex supervision monitor a home in the plugin, with the skill that drives it.

**New:**
- `supervising-codex` ports the practice from the field repo it grew in and generalises it for a plugin that runs in someone else's project. Three roles that never merge: codex drafts, Claude supervises, the human rules. It carries the numbered-prompt loop, the pane-resolution guards, the verification pass, and the supervisor-asserted-context discipline that says everything the supervisor stages is a claim for the doer to doubt.
- `scripts/codex_supervisor.py` is the one tool for the job: it resolves, spawns, sends, tails, reports status, relays Codex lifecycle hooks, and runs the watch loop that emits only `NEEDS APPROVAL`, `QUESTION`, `DONE` and `CRASH`. No verb takes a pane ID, because tmux renumbers windows and a stale coordinate types into another project's session.
- Context hygiene, which no upstream copy had. `/clear` between prompts as the default cadence and `/compact` only when the next prompt follows straight on, both sent as the actual slash command in two `send-keys` calls. A prose brief asking codex to compress itself is a task, so codex reads files to answer it and the meter goes down: observed 2026-07-28 moving 21% to 18% while codex reported "Context compressed as specified" and nothing had been compacted.
- The skill states two requirements on the consuming project and says to stop rather than improvise if either is missing: an untracked `codex-prompts/` as the file-exchange surface, and an ADR register for anything ruled along the way.

**Fixed:**
- `classify_snapshot` returned on a `Ready` pane title before examining the body for approval text. Codex's steady-state title *is* `Ready`, so an approval drawn under it classified as `DONE`, telling the supervisor codex had finished at the moment it was blocked. Reproduced live against a pane that had sat unattended for 57 minutes. The repair cannot simply read the body first, because answered approval text stays in the scrollback; pending is distinguished by whether an assistant bullet appears after the last approval marker.

## [denubis-extending-claude] 1.10.0 / [denubis-research-agents] 1.3.0 / [denubis-basic-agents] 2.1.0 / [denubis-plan-and-execute] 2.39.0

Sonnet 5 becomes the model floor across the suite.

**Changed:**
- Operator ruling 2026-07-25 makes Sonnet the floor rather than merely barring Haiku from judgement work, on the grounds that the hallucination rate below it is unacceptable. It extends the 2026-04-22 position rather than replacing it, so both falsifiers stand, and both are overturned only by Haiku 5 shipping plus a dated operator trial.
- `internet-researcher`, `codebase-investigator`, `combined-researcher` and `remote-code-researcher` move from haiku to sonnet. They were the last agents in the suite still on haiku, so the suite had been contradicting the April position since April. Research is the sharpest case, because judging whether a source is credible is judgement work rather than mechanical retrieval.
- `testing-skills-with-subagents` runs its GREEN phase at the weakest sanctioned tier instead of one tier below production, which collapses once the floor and the default are the same tier. Pressure now comes from harder adversarial scenarios. The lost diagnostic bite is recorded rather than glossed.
- `haiku-general-purpose` stays callable, because removing it would foreclose a decision that is not ripe, but it no longer advertises research or summarisation. Dispatching it needs a positive justification naming a bounded mechanical task.
- `creating-an-agent` defaults a new agent definition to sonnet or opus.
- `exec-session-naming` and `design-clarify` dispatch `sonnet-general-purpose` in place of `haiku-general-purpose`. A 2026-07-26 amendment extends the floor to live dispatch sites with no carve-out for cosmetic work, and `design-clarify` was investigating remote datastores rather than running a bounded mechanical task. Prose in both names the subagent by role rather than by tier, so the next retiering needs no prose sweep.
- The version skips 2.37.0 and 2.38.0, which are claimed by PR #11 and by concurrent uncommitted work respectively.

## [denubis-external-agents] 0.6.0

Review findings on 0.5.0, from a codex peer review and a Fable advisor consulted on the same diff. Both are recorded in PR #11.

**New:**
- `--include` now stops for an explicit decision before transmitting. The manifest enumerates every file each include actually stages, and a non-interactive run aborts unless `--include-confirmed` is passed. Printing the paths afterwards was a receipt, not a control: the files were already in flight, and the usual reader of that receipt is a model composing the command line rather than the operator whose files are being sent.
- `advisor-send.sh` ships with the advisor skill. The spawn script previously told operators to drive the pane with `codex-send.sh`, which this plugin does not ship — it existed only in two unrelated project checkouts, so a marketplace install was handed an invocation that did not exist on the machine.

**Changed:**
- The advisor's documented default is now a dispatched background agent rather than a pane, so consultations return a completion notification instead of finishing silently. The Agent tool has no tool-restriction parameter, so the skill now states plainly that a dispatched advisor *can* write, that its writes are permission-prompted rather than blocked, and that "advises, never implements" is a brief it is asked to honour rather than a property the harness enforces. The pane variant remains for when the restriction must be real.
- `EndConversation` is no longer denied to the pane advisor. An advisor that cannot end its own session is worse than one that can (operator ruling).
- Tool-surface re-verification is now keyed to each consultation rather than to edits of the deny list. The second verification run found `EndConversation` already present in the advisor's schema while the deny list still named it: no local edit had occurred, and the harness had re-injected a deferred tool underneath a claim that was stale at ship time.
- The advisor pane splits the caller's pane via `-t "$TMUX_PANE"`. Without it tmux split whatever window was active, so an advisor dispatched from a background session landed on top of unrelated work.
- Unrecognised options and surplus positionals are fatal. A mistyped `--includ evidence.md` previously became a focus note reading `--includ` and dropped the evidence silently.
- The reviewer's grounding rules now permit citing `./included/`. They asserted that only `./context/` existed, which contradicted the tree includes stage into, leaving a rule-following reviewer unable to cite the evidence it had been given.

**Fixed:**
- `tests/test_fable_cost_gate.py` scans every text file under `plugins/` rather than four named categories, and its detector matches the phrase "Fable advisor". It previously could not catch the breach its own docstring names as the canonical example, and saw neither auxiliary skill files nor plugin scripts. Both shapes were injected and watched fail before the widening. The module now also records the two shapes no lexical scan can reach: semantic paraphrase that names no token, and ambient model inheritance through session-model fan-out.

## [denubis-plan-and-execute] 2.37.0 / [denubis-crash-recovery] 1.2.0

Liveness markers stop recording the user's command line, and correlation moves to the session id.

**Changed:**
- `claude-wrapper.sh` no longer writes `argv=` into the liveness marker. A resumed session's command line carries prompt text, and the marker is a plaintext file on disk that triage reads, so the prompt was being persisted where it did not need to be.
- `crash-recovery` correlates on `session_id` first, which the wrapper already stamps. The `--resume <uuid>` argv parse is demoted to an optional legacy path so markers written by older wrappers still resolve, and the mtime-window fallback is unchanged behind both.
- `liveness.argv` is now optional, and neither `list-live` nor the CLI table displays it.

## [denubis-external-agents] 0.5.0

Adds a human-invocable different-model advisor, and lets a review be given evidence the default staging excludes.

**New:**
- `consulting-a-fable-advisor` spawns an advisor in a tmux pane on a different model, briefed to advise and prevented from implementing by a 37-name `--disallowed-tools` list plus `--disable-slash-commands`. The surviving surface is `Glob`, `Grep`, `Read`, and `ReportFindings`; a write attempt returns `No such tool available: Write. Write exists but is not enabled in this context.` The list was derived from an advisor enumerating its own loaded schema rather than written from memory, and it is re-verified the same way whenever it changes, because a name-based deny list fails open on every rename and addition. Note that `--allowed-tools` pre-approves rather than restricts, and does not hide anything.
- The advisor's brief instructs it to doubt supervisor assertions and make reality prove them. Only material marked as a human ruling is frozen; a supervisor's claim is a thing to falsify, because supervisor searches routinely stop one level short.
- The advisor is human-invocable only, per the Fable cost gate. `tests/test_fable_cost_gate.py` enforces that mechanically: no other skill may reference it, no agent, hook, or command may dispatch it, and no agent may declare a Fable-tier model. Prose guarding a cost gate is a silent failure mode, and the breach would otherwise surface on the bill rather than in review.
- Fable-tier access is intermittent, so an unavailable advisor exits non-zero rather than substituting a fallback. Choosing Opus 4.8 instead is the operator's decision, and the consultation is then labelled as the fallback model.
- `codex-peer-review.sh` takes a repeatable `--include <path>`, force-staged the way the target already is, so a run can be given cited papers, a generated diff, or a named artefact the default surface excludes. Included paths may sit outside the repository and every one is printed, since each is a disclosure decision.

**Changed:**
- The reviewer prompt accepts a directory target: it enumerates the directory's files, reads every reviewable text file, and treats that set as the target. A directory review now opens with a target-set manifest marking each file read or skipped, so silent partial coverage is visible rather than invisible.
- The provenance gate is described as establishing provenance and nothing further. A review that passes it is *provenance-checked*, never *verified*: a quote can be verbatim while the claim built on it is false, its severity inflated, or the finding a false positive against a design the reviewer could not see.

**Fixed:**
- A directory target inside a git repository crashed the runner (`cp` without `-r`).
- A directory target then staged binaries, bypassing the text-only filter every other path honours, silently widening the disclosure surface. Bulk inclusion now honours the filter; an explicitly named single file may still be a binary, because naming it is deliberate.

## [denubis-external-agents] 0.4.0

The peer reviewer no longer pins a model version. It follows whatever codex is set to, so new releases need no edit here.

**Changed:**
- `codex-peer-review.sh` reads the top-level `model` key from `$CODEX_HOME/config.toml` (defaulting to `~/.codex`) and passes it through as `-m`. Parsing stops at the first `[section]` header, so a profile's model is never mistaken for the default. With no key, or no config file, `-m` is omitted and codex picks its own default.
- The run now prints the resolved model on a `model:` line, and the skill's presentation step labels the review with that reported value instead of a fixed model name.
- `--ignore-user-config` is retained. The reviewer stays clear of the operator's MCP servers, hooks, and instructions, and the model is the single setting allowed through that isolation.
- Plugin and marketplace descriptions no longer name a model version.

## [denubis-plan-and-execute] 2.36.4

**Fixed:**
- The workflow statusline now targets `tmux rename-window` at its own `$TMUX_PANE`. Previously, an untargeted rename could name whichever Byobu window was active and then suppress correction through the pane-specific 24-hour cache.

## [denubis-hook-pretooluse-dispatcher] 1.1.3 / [denubis-hook-gh-fork-guard] 1.2.2 / [denubis-plan-and-execute] 2.36.3

Every emitted `hookSpecificOutput` now carries the required `hookEventName`.

**Fixed:**
- Claude Code validates `hookSpecificOutput.hookEventName` on every hook response, not only permission decisions. The dispatcher's `build_output` stamped it only on the decision branch, so context-only annotations (the common case) were rejected with "missing required field hookEventName"; the deny passthrough forwarded sub-hook output verbatim with the same hole. Both now stamp the field. `gh-fork-guard` (deny + advisory) and `code-quality-guard` (deny + warn) stamp it at source as well. Regression tests in all three suites, including dispatcher bats cases for context-only and deny-passthrough output.

## [denubis-hook-pretooluse-dispatcher] 1.1.2

Hook launcher made independent of the caller's working directory.

**Fixed:**
- `hooks.json` launches the dispatcher with `uv run --no-project --no-config`. A malformed `pyproject.toml` in the caller's cwd (e.g. git conflict markers mid-merge) previously wedged `uv` in settings discovery before the hook ran; because this dispatcher gates every `Bash` call, that wedge was self-blocking during a merge. Guarded by `tests/test_hook_launcher_cwd_independence.py`.

## [denubis-plan-and-execute] 2.36.2

Both `uv`-launched hooks made independent of the caller's working directory.

**Fixed:**
- `session-start.py` and `code-quality-guard.py` launch with `uv run --no-project --no-config`, so a malformed `pyproject.toml` in the caller's cwd (e.g. git conflict markers mid-merge) can no longer wedge `uv` in settings discovery before the hook runs. `update-live-marker.py` was already immune (deliberate bare `python3`) and is unchanged.

## [denubis-hook-claudemd-reminder] 1.1.4

Hook launcher made independent of the caller's working directory.

**Fixed:**
- `git-command-reminder.py` launches with `uv run --no-project --no-config`, so a malformed `pyproject.toml` in the caller's cwd (e.g. git conflict markers mid-merge) can no longer wedge `uv` in settings discovery before the hook runs.

## [denubis-hook-branch-bg] 0.2.5

Hook launcher made independent of the caller's working directory.

**Fixed:**
- `branch-bg.py` launches with `uv run --no-project --no-config`, so a malformed `pyproject.toml` in the caller's cwd (e.g. git conflict markers mid-merge) can no longer wedge `uv` in settings discovery before the hook runs.

## [denubis-extending-claude] 1.9.1

Fable-pass review fixes across the skill-authoring triad: scar-tissue removal, announce cadence, and checklist tracking discipline.

**Changed:**
- `epistemic-humility`: announce-and-temper fires once per session when the skill loads, not at every presentation.
- `writing-skills`: checklist preamble mandates TaskCreate with a durable on-disk checklist mirror; intro sub-skill order aligned with the Iron Law workflow; skip-testing counter restored; SKILL.md template frontmatter gains `user-invocable`; consolidation scar scrubbed from the worked example (ISSUE-13).
- `maintaining-project-context`: stale Called-by step pointers corrected.

**Fixed:**
- `testing-skills-with-subagents`: scar-tissue removal — unresolvable design-plan pointer cut, consolidation narration replaced with plain cross-references.

## [denubis-plan-and-execute] 2.36.1

Small release: exec-session-naming becomes user-invocable.

**Changed:**
- `exec-session-naming`: user-invocable, so `/exec-session-naming` can be called directly at session start.

## [denubis-plan-and-execute] 2.36.0

impl-plan-write gains UAT-collation discipline and non-determinism self-audits; small fixes ride along in proleptic-challenger, exec-refactoring-rubric, design-write, exec-uat-gate, and systematic-debugging.

**New:**
- `impl-plan-write`: per-phase non-determinism self-audit (step 6.5), a Finalization existence gate on `uat-requirements.md` with a UAT Requirements Collation audit, mandated What's-automatable / What's-NOT-automatable template lines with worked examples, a mixed-signal SPLIT exception, a disclosed-oracle check, and an angle-bracket placeholder convention for illustrative paths.

**Changed:**
- `impl-plan-write`: Test/UAT phases reordered before Finalization; the collation stamp is an honest attestation of what was audited; UAT write-path reconciled (per-phase append vs collation stamp).
- `proleptic-challenger` agent: counterarguments must name the claim they argue against.
- `exec-refactoring-rubric`: References section citing the sources actually consulted; Popper, Carnap, and Fowler cited at first use.

## [denubis-extending-claude] 1.9.0

Upstream-sync overhaul of the skill-authoring chain: a new epistemic-humility rubric skill, writing-skills rebuilt as an orchestrator, and major reworks of testing-skills-with-subagents and writing-claude-directives.

**New:**
- `epistemic-humility` skill: four-screen rubric (Scope, Observability, Process, Failure-pattern) with paragraph-level source citations and a self-application walk-through. Presenting results, conclusions, or findings now falls in scope: the skill requires an explicit announcement and language tempered to the evidence.
- `writing-claude-directives`: `model-tier-notes.md` behavioural notes for the 2026-06 model tier (Fable 5, Opus 4.8, Sonnet 5, Haiku 4.5), with supersession history in a sibling log file.
- `writing-skills`: obra/superpowers imports pinned at `6fd4507` — `anthropic-best-practices.md` (verbatim), the `render-graphs.js` authoring tool, and an `examples/CLAUDE_MD_TESTING.md` worked example — plus a README covering their dependencies.

**Changed:**
- `writing-skills` rewritten as a thin orchestrator sequencing epistemic-humility (scope check), testing-skills-with-subagents (RED baseline before authoring), and writing-claude-directives (phrasing). Deployment now requires explicit human acceptance, and editing an existing skill re-enters the sequence scoped to the change.
- `testing-skills-with-subagents`: conversation-precedent protocol requiring independently sourced RED baselines, letter-vs-spirit distinction promoted to foundational guidance, hardened RED-baseline gate, AskUserQuestion fallbacks.
- `writing-claude-directives`: restructured for the current model tier, rubric callback into epistemic-humility, plan-workflow vocabulary scrubbed from shipped guidance, supersession narratives moved out of SKILL.md.

## [denubis-hook-shortcut-detection] removed

Retired the plugin. Its `shortcut-detector.py` Stop hook is deleted, the marketplace entry and README references are gone, and the dedicated `tests/test_shortcut_detector.py` is removed.

**Why:** an audit of chat history found 50 genuine firings across Sonnet and Opus sessions and zero true positives. The hook greps the last assistant message for narration connectives (`easier to`, `directly rather than`, `simpler approach`, `for simplicity`), which saturate ordinary explanation. Its two most common triggers were the model choosing the more rigorous path (`directly rather than guess`) and a plain comparative (`easier to diagnose`). A Stop hook reading prose cannot tell a mention of a phrase from its use, nor a change of code approach from a tooling workaround, so precision was zero. It also fired on this very investigation for quoting a trigger phrase.

**Removed:**
- `plugins/denubis-hook-shortcut-detection/` (the Stop hook, `hooks.json`, manifest)
- `tests/test_shortcut_detector.py`
- The `denubis-hook-shortcut-detection` entry in `.claude-plugin/marketplace.json` and its three README references

## [denubis-bibliography] 0.12.0

`resolve.py` near matches now carry a distinct exit code, and SKILL.md directs the caller to use the real key the resolver returns rather than construct one.

**New:**
- Exit code `2` for a citekey query with no exact hit but near matches surfaced (missing suffix / truncation / typo), distinct from `1` (genuinely absent or an error). A caller can branch on "wrong key, here is the right one" and re-run with the real key. Documented in the module docstring (`--help`) and SKILL.md.

**Changed:**
- SKILL.md front-door guidance gains "pass the citekey you have, not one you construct" — BBT's disambiguation suffix cannot be reliably guessed, and a fabricated key is the most common way a present paper is misreported as absent — plus the 0/1/2 exit-code table. The stale "a constructed citekey returns an honest No matches" line is retired: a near key now returns the real paper without rendering.

## [denubis-bibliography] 0.11.0

Citekey resolution is now near-match aware: a query that misses the exact key (a missing BBT disambiguation suffix, a truncation, or a typo) surfaces the real paper instead of reporting "no matches", and never renders on a near match.

**Fixed:**
- A citekey query whose key lacked BBT's trailing disambiguation suffix (`chengGenerativeAIRequirements2026` for the stored `…2026a`) was surfaced by BBT's prefix search but then discarded by the exact-equality filter, so `resolve.py` reported "no matches" — repeatedly misread as "the paper has no PDF". The exact filter no longer silently drops the near hit.

**New:**
- Near-match resolution for citekey queries: `classify_citekey` / `rank_citekey_candidates` grade each BBT hit as exact / variant (a disambiguation sibling) / prefix / fuzzy (difflib similarity, tunable threshold). With no exact hit, the nearest paper(s) are RETURNED with their real citekey, library, and PDF status but NEVER rendered — the caller re-runs with the exact key. Base-variant siblings of an exact match are listed as possible duplicates with their library, so duplicates can be merged in Zotero. Recall is widened for the citekey path (base key + author surname) so a mid-string typo still surfaces the neighbourhood. 17 new unit tests; the shell path verified live against Zotero + BBT.

## [denubis-bibliography] 0.10.0

On-demand project-bib refresh: `resolve.py --bib` triggers a paper's registered BBT auto-export and verifies the citekey lands in a well-formed bib, retiring the hand-rolled `item.export` + diff splice and the wrong-scope library pull.

**New:**
- `resolve.py --bib <abs path> --citekey <key>` makes a resolved paper citeable in a project bib. It forces the registered "Keep updated" export via `POST /api/plus/run-autoexport` (zotero-api-plus >= 0.4.0), then verifies the citekey is present in a WELL-FORMED bib using a real BibLaTeX parse (bibtexparser v2 `failed_blocks`, not a grep a truncated write could fool), with the wait/timeout caller-side. On `no-autoexport` it surfaces the setup gap and lists the registered paths; when the endpoint is absent it directs the user to install/upgrade rather than doing a wrong-scope library pull. Trigger-only by design — success is proven against the written file, never the endpoint response.
- Adds a `bibtexparser>=2.0.0b9` dependency (the v2 `failed_blocks` API; v2 is the only line that detects malformed/truncated blocks). 16 unit tests cover the new pure core (`check_bib`, `classify_autoexport_response`, `bib_arg_error`, `explain_autoexport_failure`); the `--bib` shell flow was verified live against BBT 9.0.31.

**Changed:**
- SKILL.md "Refreshing the on-disk bib" now documents the trigger-plus-verify endpoint; the prior guidance (force a refresh with the library pull-export, or that no force-run exists) is retired as wrong-scope/incorrect. Common-mistakes gains rows naming the hand-rolled `item.export` + diff splice and the wrong-scope library pull, both pointing at `resolve.py --bib`.

## [denubis-external-agents] 0.3.0

The codex-peer-review skill now takes a one-line focus note and tells Claude to lean on the runner's staging instead of hand-building context for the reviewer.

**New:**
- Optional second argument: a one-line focus note (e.g. `"check the RQ2 fixes hold and that RQ1 calibration matches the prereg"`) injected into codex's prompt as a priority hint. It sits after the anti-fabrication grounding rules and never narrows the target's scope or relaxes the verbatim-quote requirement. A specific ask is what makes a run worth it; with none, codex roams the repo and returns a sprawling, low-signal review. The note is echoed in the run banner.

**Changed:**
- The skill instructs Claude to pass a focus note and NOT to assemble a hand-picked `context/` directory or write the reviewer an orientation README — the runner already stages the surrounding repo, so that scaffolding was a `0.1.0`-era workaround for the old single-file staging. Quick-reference and common-mistakes updated to match.

## [denubis-external-agents] 0.2.0

The codex-peer-review skill now runs with repository context and persists reviews in a gitignored `.review/`, replacing the single-file `/tmp` smoke test.

**Changed:**
- The runner stages the target's git repo — minus gitignored files and binaries — as `./context/` and points codex at it, so the review can follow the target's cross-references (cited code, run logs) instead of flagging "I wasn't given that." Context stops at the repo; references outside it (papers, external datasets) are flagged `[unverified]`, not chased. Gitignored files (raw data, secrets) are absent from codex's tree; a target that is itself gitignored is still staged as an explicit override.
- Review output moved from `/tmp` to `./.review/<target>.<timestamp>.REVIEW.md` in the working directory (gitignored, persistent); the script auto-drops a self-ignoring `.gitignore` so output never leaks into the repo under review.
- Honest bound: `-s read-only` does not confine reads, so staging bounds the repo's own files (codex runs in `/tmp`, never told the real repo path) but does not stop codex reading its own `~/.codex`/`~/.ssh` — an external sandbox (bwrap) remains the follow-up.

## [denubis-crash-recovery] 1.1.0

Triage output overhaul after a UAT run found it unreadable and ~9,000 lines long with the crash sections empty.

**New:**
- Lean triage terminal view (default): crash victims, live, ambiguous, and genuine investigation rows render in full; concluded, irrecoverable, and unrecognised-ending sessions collapse to a `## Collapsed` count summary. `triage --all` and `~/llm-resume.md` keep the full all-means-all roster. On a real database this was 9,127 → 120 lines.
- `uncorrelated_markers` table + a supplementary "Uncorrelated crash markers" render section: a dead or previous-boot `.live` marker that cannot be correlated to a session is now surfaced as crash evidence (cwd + time) instead of being silently dropped. `reason` is CHECK-enforced from `MARKER_REASON_VALUES`.
- `triage --all` flag for the full roster.

**Changed:**
- A dead marker with a concluded tail (a turn finished, then the process was killed) classifies as `borderline/liveness_dead_pid_concluded_tail` with a calm "likely nothing to resume" note instead of the generic `unmatched` "Something fucky" route. `unmatched` is now a defensive-only fallback. `CLASSIFIER_VERSION` → 2.

**Fixed:**
- `last_substantive` is single-lined (whitespace and newlines collapsed) so a multi-line markdown assistant message no longer spills across rows and shatters the report; render also single-lines already-stored rows defensively.
- After upgrade, run `crash-recovery init` once to add the `uncorrelated_markers` table; `open_db` asserts its presence.

## [denubis-plan-and-execute] 2.35.3

**Fixed:**
- `claude-wrapper.sh` removes the crash-recovery `.live` marker immediately on a clean exit, before the transcript-archive prompt (which blocks on input). Previously, closing the terminal at that prompt stranded a marker on a cleanly-concluded session, which crash-recovery triage misread as a crash.

## [denubis-hook-shortcut-detection] 2.0.4

Restore portability so the Stop hook runs under the user's interpreter, not only 3.14.

**Fixed:**
- `shortcut-detector.py` is invoked `uv run python …` from the user's working directory, where the resolved interpreter may be older than 3.14, so the 3.14-only syntax it had acquired killed the hook before any logic ran. A stock-3.9 machine hit a def-time `TypeError` on the `str | None` annotation; the parenthesis-less `except` would have raised `SyntaxError` on the same interpreter. Added `from __future__ import annotations` and collapsed the except to `except OSError:` (which already covers `FileNotFoundError` and `PermissionError`). The hook now imports and runs on Python 3.9 through 3.14.

## [denubis-hook-branch-bg] 0.2.4

Restore portability for the SessionStart hook.

**Fixed:**
- `branch-bg.py` carried three parenthesis-less excepts (3.14-only) and runtime-evaluated union annotations, so it failed on pre-3.14 interpreters. Added `from __future__ import annotations` and rewrote the excepts in portable form (collapsed `except OSError:` where a base class subsumes the others, split into single-exception clauses otherwise).

## [denubis-hook-gh-fork-guard] 1.2.1

Restore portability for the fork-guard hook.

**Fixed:**
- `gh-fork-guard.py` declared several `str | None` return annotations that are evaluated at definition time, raising `TypeError` on Python below 3.10. Added `from __future__ import annotations` so the annotations stay strings. The hook runs via the dispatcher's `uv run python3`, which inherits the user's interpreter.

## [denubis-plan-and-execute] 2.35.2

Restore portability for the code-quality PreToolUse hook.

**Fixed:**
- `code-quality-guard.py` used a parenthesis-less `except json.JSONDecodeError, EOFError:` (3.14-only) and a runtime union annotation. Added `from __future__ import annotations` and split the except into single-exception clauses so the hook parses and runs on Python 3.9 through 3.14.

## [denubis-bibliography] 0.9.0

Fan-out reader protocol for investigating many corpus papers at once, and citekey made the primary handle for paper work.

**New:**
- "Fanning out readers over a rendered corpus" section in `using-bibliography`: the orchestrator resolves and renders each paper once, then dispatches one reader subagent per paper given only the rendered `full.md` path. A reader that never receives a PDF cannot reach for `pdftotext`, so the extraction-improvisation failure dissolves by construction rather than being policed.
- A reader-prompt template and a dispatch gate that stats the rendered file on disk before dispatch, never trusting a "rendered" report unverified.

**Changed:**
- "Work by citekey": the citekey is the stable handle for the render dir, citation, note, and dispatch. Resolve by citekey wherever you have one, and use first-author plus a title word only to find the citekey before switching to it.

## [denubis-research-agents] 1.2.0

Academic Research Protocol rewritten to route through the Zotero corpus instead of a parallel `docs/papers/` PDF pile.

**Changed:**
- The protocol is now identify, load, read. Discovery returns locators (DOI preferred, then a stable id, then an unstable locator flagged unverified), papers are loaded into Zotero via `fetch.py` behind confirmation (or the connector for paywalled work with no open-access copy), and reading uses the `using-bibliography` fan-out.
- Removed the "Use the Read tool on the PDF" step and the `docs/papers/{slug}.md` discussion-file model, which forked a second corpus outside Zotero and invited hand-rolled PDF extraction.

**Note:**
- A project still relying on the old `docs/papers/` discussion files is a migration, not covered by this change.

## [denubis-external-agents] 0.1.0

New plugin: dispatch review tasks to external CLI models as a heterogeneous second voice. First skill packages the codex peer-review smoke test that was validated end-to-end.

**New:**
- `codex-peer-review` skill: runs OpenAI's codex (GPT-5.5) as a critical peer reviewer of a file or directory, shaped by a bundled copy of the `critical-peer-review` rubric. The script stages rubric + target into one throwaway working dir and runs `codex exec -s read-only`, so codex sees only that root; it writes the review and prints a provenance smoke-check.
- The SKILL.md makes the provenance gate non-negotiable: every review's quotes are `grep -F`'d against the real target before anything is presented, because codex will confabulate a fluent, correctly-formatted review (faked "Verification" section included) of a document it never read. A review is a claim until its quotes are verified.
- Codex's voice is presented source-tagged and unmerged — a second opinion for the human to weigh, not folded into Claude's own review.

## [denubis-bibliography] 0.8.0

Diacritic-insensitive citation search, so queries match regardless of accents.

**New:**
- `resolve.py` `search_tokens` with ASCII-folding (`_ascii_fold`): both the query and the corpus text are folded to ASCII before matching, so a plain-ASCII query resolves accented author and title tokens (e.g. "Lowenthal" finds "Löwenthal").
- `print_no_match` reports a clear miss instead of a silent empty result.

**Changed:**
- The `using-bibliography` skill scripts are ruff-clean under the repo-wide strict config.

## [denubis-plan-and-execute] 2.35.1

Port the SessionStart hook from bash to Python.

**Changed:**
- `hooks/session-start.py` replaces `session-start.sh`: JSON encoding is delegated to `json.dumps`, correct for every control character rather than the five the bash hand-rolled. The injected SessionStart context is byte-identical to the prior output. Invoked via `uv run python`.

## [denubis-hook-pretooluse-dispatcher] 1.1.1

Port the PreToolUse:Bash dispatcher from bash to Python.

**Changed:**
- `hooks/pretooluse-bash-dispatcher.py` replaces the 255-line jq-driven shell script, gated on the existing 17-test bats contract: identical discovery, priority merge, deny short-circuit, caching, and `--list` diagnostics. Kept portable (runs on interpreters older than 3.14) because it executes via `uv run python` under the user's own project. Invoked via `uv run python`.

**Fixed:**
- `additionalContext` and `systemMessage` from multiple hooks now join with real newlines instead of a literal `\n\n`.

## [denubis-token-estimator] 0.1.0

New plugin: measure AI token/word usage from Claude Code and Codex logs for an AI-use disclosure. Reports two real measures — output tokens and human input words — not proxies.

**New:**
- `/estimate` command and `using-token-estimator` skill: per-project AI usage rolled up from the directory, split into main-thread vs subagent output tokens and human-authored input words, optionally by month or as CSV leaf grain. The `.token-estimator` mapper binds moved/renamed dirs to one canonical project (pure longest-prefix match on the recorded cwd string, so defunct paths still resolve).
- Corrected, reproducible methodology (`docs/DESIGN.md`, nodes 1–5): origin-based dedup for Claude (`message.id`, classify by where work originated, since subagent transcripts replay the parent); additive per-file accounting for Codex (subagents have independent token counters — merging them into the parent erases real work); human-word counting via a named machine-tag allow-list, not "starts with `<`/`#`" (humans paste markup and write headings).
- `scripts/verify.py`: single source of truth for the rules and an audit harness that re-derives every headline number from the live logs, asserting structural invariants (no Codex resumes, subagents additive across all of them, person-grain reconciliation) separately from point-in-time counts that drift as logs grow.
- `~/.token-estimator` config for people-roots; absent it, the tool scopes to the local directory.
- `docs/AUDIT-BRIEF.md` + `docs/findings.schema.json`: adversarial brief to hand the methodology to a different engine for independent falsification (pending).

## [denubis-plan-and-execute] 2.35.0

The academic-writing register as an always-on output style, and the prose skill renamed for discoverability.

**New:**
- `Academic Writing` output style (`output-styles/academic-writing.md`): the prose register (cut scar tissue, em-dash never, rebuild crammed sentences, pinpoint-citation discipline) as a system-prompt-level style applied to every response once selected via `/config`. Sets `keep-coding-instructions: true`, so it shapes prose without dropping Claude Code's built-in coding behaviour. Not force-applied; you opt in per session.

**Changed:**
- Renamed the `writing-academic-prose` skill to `academic-writing`, so it answers to `/academic-writing`. The skill runs the `.notes/` gate and the revision-pass workflow, the output style is the always-on floor, both carry the same register, and the project's `.notes/` overrides both.

## [denubis-bibliography] 0.7.0

One-call paper resolution by any key, plus a pass to genericise project-identifying strings ahead of a public deposit.

**New:**
- `resolve.py`: resolve a paper in Zotero by citekey, author, year, title, date, or DOI in a single live call (BBT JSON-RPC, no stale `.bib` cache). Reports which libraries and collections hold the paper, takes an optional `--library` constraint, and auto-renders the match. Classifies pipeline state (not-in-zotero / no-pdf / pdf-unknown / ready-to-render / rendered) and is truthful — a paper that is in Zotero is never reported as NOT FOUND. Pure functional core unit-tested in `tests/test_bibliography_resolve.py` (26 tests); the httpx/subprocess shell verified live.
- `using-bibliography` SKILL.md documents `resolve.py` as the front door for paper lookup.

**Changed:**
- Genericised project-identifying strings (an old venue label and a collaborator name) in the skill docs and test fixtures, so the publicly-linked plugin and the registered-report deposit carry a neutral worked-example library name. No behaviour change.
- Trimmed the `using-bibliography` skill description back under the 200-character lint.

## [denubis-plan-and-execute] 2.34.0

New `writing-academic-prose` skill: a portable academic-writing discipline that fires the project's own register rules before drafting and keeps prose clean across revision passes.

**New:**
- `writing-academic-prose` skill. Before the first prose edit each session it opens the project's full `.notes/` register and writing rules, the gate that a CLAUDE.md summary alone does not enforce. It then cuts scar tissue (sentences whose subject is the manuscript rather than the study), holds a punctuation hierarchy (em-dash never, semicolon exceptionally rare, colon sparing for lists and definitions), and rebuilds crammed sentences from the idea rather than laundering the mark into a semicolon or lapsing into staccato. Carries pinpoint-citation (APA paraphrase) discipline. Built with RED-GREEN-REFACTOR subagent testing: a baseline agent under deadline pressure skipped the notes and grew scar tissue, while the skill fires the gate and produces genuine rebuilds on Haiku.

## [denubis-bibliography] 0.6.0

Annotate cited passages back onto the source PDF: `annotate.py` highlights a quoted passage in the Zotero PDF with the pandoc citation as its note, via the zotero-api-plus position (rects) mode.

**New:**
- `annotate.py`: given (citekey, page, verbatim quote, note), highlights that passage in the Zotero PDF carrying `[@citekey, p. N]` as the annotation comment. Computes the geometry locally with PyMuPDF (`search_for` + page height) and posts position (rects) mode, so highlights work on any page — the recogniser's text mode caps at 5. Idempotent via a per-quote `⟦ax:<fp>⟧` marker read back through `read-annotations`; falls back to a page-anchored note when the quote has no text layer (scanned/OCR'd pages). `--batch` applies a JSONL of passages; `--dry-run` and `--list` preview and inspect.
- 26 unit tests for the functional core (`tests/test_bibliography_annotate.py`): item-key extraction, quote fingerprint, comment/marker round-trip, payload building, response/structured-error parsing, and multi-library copy selection.

**Changed:**
- `using-bibliography` SKILL.md documents the annotate-back workflow and the zotero-api-plus annotation endpoints (`add-highlight` rects mode, `read-annotations`, `add-note`, `open-pdf`, `delete-annotation`); plugin description notes the new capability.

## [denubis-plan-and-execute] 2.33.0

Removes the four command wrappers that shared a name with their skills. Commands and skills share one namespace, and the Skill tool was resolving the namespaced name to the command wrapper — whose `$1`/`$2` substitution mangled model-passed arguments and whose "now invoke the skill" instruction was circular. The skills are user-invocable and serve the slash-command role directly.

**Changed:**
- `executing-an-implementation-plan` skill gains `argument-hint: "[absolute-plan-dir] [absolute-working-dir]"` frontmatter, preserving the autocomplete hint the command provided.

**Fixed:**
- Removed shadowing command wrappers: `executing-an-implementation-plan`, `maintain-architecture`, `starting-a-design-plan`, `starting-an-implementation-plan`. `/name` invocations now load the skill itself; model Skill-tool invocations no longer dead-end in the wrapper. `flesh-it-out` and `how-to-customize` remain (command-only, no collision).

## [denubis-extending-claude] 1.8.0

Plugin-authoring guidance catches up with commands-merged-into-skills, and repairs byte corruption in creating-a-plugin.

**New:**
- `creating-a-plugin`: "Commands vs Skills: One Artefact Per Name" section — new behaviour belongs in user-invocable skills; never define a command and skill with the same name (documents the observed Skill-tool wrapper-shadowing failure); Component Reference reordered to put Skills first and mark Commands legacy.

**Fixed:**
- `creating-a-plugin`: restored 48 mangled bytes in the two directory-tree code blocks (UTF-8 box-drawing characters had been reduced to their low bytes, e.g. `├──` → `1C 00 00`), which made the file register as binary to grep/file and other text tools.

## [denubis-bibliography] 0.5.0

DOI in, working paper out — `fetch.py` now renders by default — plus a `dots.mocr` GPU escalation tier for scanned books the docling cascade can't handle.

**New:**
- `fetch.py --fetch` renders each fetched paper to per-page markdown by default (delegating to `ingest.py`); `--no-render` opts out.
- Fourth renderer tier: `dots.mocr` (local vLLM VLM-OCR), confirm-gated behind `--allow-mocr`. The cascade starts the server once, OCRs, folds output into the standard `papers/` layout (`renderer.fold_mocr_markdown`, `renderer.mocr_server`), and stops the server on exit. Configured via a `[mocr]` section in `config.toml`; inert if absent.
- `--allow-mocr` plumbed through `render.py`, `ingest.py`, and `fetch.py`.

**Changed:**
- Near-empty-page quality gate tightened from 50% to 30%. The Polanyi *Tacit Dimension* docling+OCR render came out 39% near-empty (~46% of the book lost) and silently passed the old gate. On cascade exhaustion a render is now refused (`NeedsMocr`, `render.py` exit 3) rather than writing lossy pages; re-run with `--allow-mocr` to escalate.
- SKILL.md: explicit directive that PDF→text is always the Python cascade (never `pdftotext`/manual OCR/hand-rolled mocr); `[mocr]` config docs; common-mistakes row.

## [denubis-bibliography] 0.4.0

Adds `fetch.py`, a helper for the missing-paper fetch path. Resolving a human group + collection name into the numeric `groupID` and `collectionKey` that `add-item-by-id` needs used to be improvised as a multi-line `python3 -c "…"` block in bash, which broke on shell quoting. The helper does it in one tested call.

**New:**
- `fetch.py` — resolves `--group`/`--collection` (by name or numeric groupID) to a target and fetches via `add-item-by-id`. Pure functional core (`resolve_target`, `parse_add_item_response`) with 13 unit tests in `tests/test_bibliography_fetch.py`; thin httpx shell.
- Structural confirm-gate: a bare run resolves and previews without writing; `--fetch` is required to write to the library. Unknown/ambiguous names list the available targets and exit non-zero.

**Changed:**
- SKILL.md "Fetching a missing paper" now drives resolution + fetch through `fetch.py` instead of raw curl plus hand-parsed JSON. `create-collection` remains a raw-curl escape hatch for new collections.

## [denubis-hook-rtk-rewrite] REMOVED

Plugin deleted. RTK (Rust Token Killer) ambient command-rewriting corrupted verbatim-read output — `rtk read --max-lines` cherry-picks non-contiguous lines, `rtk grep` reorders and caps results, `rtk find`/`ls` truncate file lists. RTK is no longer used anywhere in this marketplace. Removed the plugin directory, its test (`test_rtk_rewrite.bats`), and its architecture context doc.

## [denubis-00-getting-started] 1.4.2

Removes all RTK handling from `/setup` (supersedes 1.4.1 — there is no RTK plugin left to disable).

**Changed:**
- Step 2 no longer references `denubis-hook-rtk-rewrite` (deleted) in its enablement checks.
- Removed the RTK wiring step (old 5d) and renumbered; the standalone-hook-removal step now exempts the approver (`approver.py`), which is intentionally standalone.

## [denubis-plan-and-execute] 2.32.3

Removes RTK from agent and skill commands so subagents never invoke the deleted `rtk` binary.

**Changed:**
- code-reviewer, task-implementor, task-bug-fixer, systematic-debugging, requesting-code-review, design-write, executing-an-implementation-plan, impl-plan-write: `rtk git …` → `git …`, `uv run rtk ruff …` → `uv run ruff …`.

## [denubis-hook-claudemd-reminder] 1.1.3

**Changed:**
- `git-command-reminder` no longer matches `rtk`-prefixed git commands (RTK purged); regex simplified from `^(rtk\s+)?git\s+…` to `^git\s+…`. Removed the two `rtk`-specific tests.

## [denubis-00-getting-started] 1.4.1

Stops `/setup` from re-enabling RTK ambient command-rewriting. RTK's output
filtering corrupts verbatim-read commands (grep/find/ls/cat/head); it is now
opt-in only, invoked by hand for build/test/lint noise.

**Changed:**
- Step 2 treats `denubis-hook-rtk-rewrite` as intentionally disabled (no longer
  flagged as a missing plugin to enable) and warns if it is `true`.
- Step 5d no longer symlinks `rtk-rewrite.sh` into the dispatcher drop directory;
  it now verifies RTK is *not* wired as an ambient hook. See `~/.claude/RTK.md`.

## [denubis-bibliography] 0.3.0

Documents a confirm-gated path to fetch a missing paper into Zotero via the
`zotero-api-plus` plugin (v0.3.0+), closing the skill's long-standing "does not
fetch papers" gap. Documentation-only in this plugin; the HTTP capability lives
in the separate `zotero-api-plus` Zotero plugin.

**New:**
- SKILL.md "Fetching a missing paper" section: capability probe (`/api/plus`),
  resolve-first dedup guard, target selection via `selected-collection` /
  `libraries` / `create-collection`, and a mandatory HALT-and-confirm before any
  write to the user's library. Per-item `pdf` status handling
  (`present` / `fetched` / `unavailable` / `error`).

**Changed:**
- Removed the now-false "never fetches papers" / "does not fetch papers" claims.
  Fetching is supported behind explicit confirmation when `zotero-api-plus` is
  installed; paywalled papers with no open-access copy remain metadata-only.

**Verified:**
- End-to-end on `10.1007/s13347-024-00760-w` (Conradie & Nagel, CC-BY):
  `create-collection` → `add-item-by-id` (PDF attached) → `ingest.py` rendered
  24 pages via pymupdf4llm.

## [denubis-crash-recovery] 1.0.0

First user-ready release. Identifies and resumes Claude Code sessions that ended abnormally (kernel kill, terminal disconnect, process crash). Combines liveness-file detection (via `denubis-plan-and-execute`'s patched wrapper, ≥2.32.2) with JSONL-tail-only heuristics; deterministic Python rule table classifies every session as `live`, `hard_crash`, `borderline`, `concluded`, or `irrecoverable`; SQLite at `~/.claude/crash-recovery.db` is the source of truth; `~/llm-resume.md` regenerates byte-identically from DB state.

**New:**
- `crash-recovery` CLI with nine subcommands: `init`, `scan`, `render`, `triage`, `regenerate`, `note`, `history`, `prune`, `list-live`.
- `denubis-crash-recovery:triage` skill orchestrates scan + annotation prompt + gated prune.
- SQLite schema: `sessions`, `scan_runs`, `classification_history` with `classifier_version` column for forward-compat re-classification.
- Deterministic rule table; one assertion per row via parametrised tests.
- Atomic resume-file write (`tempfile + os.replace`).

**Requires:**
- `denubis-plan-and-execute ≥ 2.32.2` for the wrapper patch.
- Linux for the `scan` subcommand: it reads `/proc/sys/kernel/random/boot_id` for reboot detection and exits with code 2 on non-Linux platforms. The remaining subcommands (`init`, `render`, `triage`, `note`, `history`, `prune`, `list-live`) are filesystem/DB-only and run anywhere — but `triage` invokes `scan` internally, so the practical effect is "this plugin needs Linux".

**Out of scope (future plans):**
- byobu/tmux-resurrect helpers.
- OOM-hardening for the wrapper itself.
- LLM judgement on borderline cases (deterministic rules only; user annotates manually via `crash-recovery note`).
- Automatic pruning (explicit `prune --dry-run` then `--confirm` only).

## [denubis-plan-and-execute] 2.32.2

Wrapper patch: claude-wrapper.sh now writes a per-PID liveness file at `~/.claude/run/<pid>.live` containing `cwd`, `started`, `argv`, and `boot_id` at startup; on clean exit (status 0) or Ctrl-C (status 130), the file is removed. Any other exit status leaves the file in place. This is the writer side of the denubis-crash-recovery plugin's session triage; install both plugins together for the full crash-recovery workflow.

**Changed:**
- `claude-wrapper.sh`: write `~/.claude/run/$$.live` at startup (atomic via temp+mv), inspect Claude's exit status post-invocation, conditionally remove the liveness file.
- `claude-wrapper.sh`: the post-session transcript-archive prompt ("Press Enter to archive transcript") now fires only on clean Claude exit (status 0). Previously, abnormal exits (SIGKILL 137, SIGSEGV 139, generic non-zero 1, Ctrl-C 130) silently bypassed the prompt because `set -euo pipefail` aborted the wrapper before reaching it; making the cleanup block reachable for non-zero exits required adding `|| EXIT_CODE=$?` to the claude invocation, which also made the transcript-archive block reachable. The exit-0 gate preserves the previous effective behaviour intentionally.

**Compatibility:**
- The wrapper itself runs cross-platform: on non-Linux hosts the `cat /proc/sys/kernel/random/boot_id` falls through to `echo unknown`, so the wrapper writes `boot_id=unknown` rather than crashing.
- `crash-recovery scan` (the reader side, in the `denubis-crash-recovery` plugin) is Linux-only by design — it exits with code 2 and a clear error on non-Linux platforms. The wrapper-side fallback exists so that the `denubis-plan-and-execute` plugin remains usable on macOS / BSD for the rest of its features.
- `crash-recovery scan` also refuses to run when `CRASH_RECOVERY_RUN_DIR` is on a network or union filesystem (NFS, CIFS, sshfs, FUSE-family, etc.) because the atomic-rename semantics liveness-file writes depend on are not guaranteed there. The wrapper itself does NOT make this check — it just writes the file; the reader-side guard catches the unsafe configuration before any scan-time damage.
- `CRASH_RECOVERY_RUN_DIR` env-var overrides the default `~/.claude/run/` path (used in tests, and as the workaround for users whose `$HOME` is network-mounted).

## [denubis-bibliography] 0.2.3

Cascade now catches image-only pages that pymupdf4llm renders as placeholder markers. Discovered when Levenson 1973 (`10.1037/h0035357`, J. Consulting and Clinical Psychology) needed a manual `docling+OCR` one-off under 0.2.2 — the paper's 8 pages were emitted as `**==> picture [W x H] intentionally omitted <==**` markers, which are ~50 chars and slipped just above the empty-page threshold, so the cascade did not escalate.

**Fixed:**
- `renderer.quality_assessment` now strips pymupdf4llm's `==> picture [WxH] intentionally omitted <==` placeholder before measuring page content length. A page whose only content is one or more such markers correctly registers as empty and triggers cascade escalation. Real pages with embedded image markers (e.g. Vanlissa 2024 page 1, with three markers in 1908 chars of real content) still pass — only the marker-only case changes behaviour.

**New:**
- `tests/test_bibliography_renderer.py` — 14 unit tests covering empty pages, marker-only pages, marker+content pages, multi-marker pages, U+FFFD ratio (Stephens 2000 regression), and threshold edges.
- `SKILL.md` — quality-check description updated to explain the marker-stripping; provenance addendum records the discovery.

**Verified:**
- Existing unit tests for `bbt.parse_pdf_paths` and skill descriptions still pass (485 tests in the python suite).
- Heuristic is renderer-specific: docling and EasyOCR don't emit image placeholders for image-only pages (they produce actual empty pages, which the existing heuristic catches).

## [denubis-bibliography] 0.2.2

Defensive Windows hardening ahead of a colleague's first run on Windows. No behaviour change on Linux/macOS.

**Fixed:**
- `parse_pdf_paths` did not handle Windows drive-letter colons. The BBT `file = {label:path:mime}` field on Windows contains `C:\Users\...`, whose colon collided with the previous naive `split(":")`. Symptom on 0.2.0–0.2.1: `ingest.py` reported `no PDF attachment in this item` for items that clearly had a PDF. Parser now handles both unescaped (`C:\...`) and BibLaTeX-escaped (`C\:\...`) forms, plus forward-slash variants (`C:/...`).

**New:**
- `bbt.py` — Better BibTeX parsing helpers, extracted from `ingest.py` so the parser is unit-testable without httpx or a running Zotero. Single public function so far (`parse_pdf_paths`); add to it when BBT formats change.
- `tests/test_bibliography_bbt.py` — 14 unit tests covering Linux/macOS, Windows unescaped, Windows escaped, forward-slash variants, multi-attachment entries (PDF + HTML snapshot), multiple PDFs per item, case variations, and negative cases.
- `SKILL.md` — new **Platform notes** section documenting PowerShell quirks (`curl.exe`/`Invoke-RestMethod` instead of BSD `curl`; `Get-Content` for stdin batch DOIs; drive-letter colon handling), plus two new Common-mistakes rows for the PowerShell `curl` alias and the 0.2.1-on-Windows symptom.

**Untested:**
- Windows is still not exercised end-to-end. Hardening done defensively from the Linux side based on parser mental-simulation. If Windows BBT emits a shape the tests don't cover, add it to `tests/test_bibliography_bbt.py` before re-tuning the parser.

## [denubis-bibliography] 0.2.1

Patch: `ingest.py`'s PEP 723 dependency block was missing `easyocr`, so the docling+OCR fallback path crashed with `ImportError: EasyOCR is not installed` whenever the cascade escalated past docling-no-OCR. Caught when `ingest.py 10.1006/ceps.1994.1033` (Schraw 1994) reached the OCR step in a fresh uv environment.

**Fixed:**
- `ingest.py` — `dependencies = [..., "easyocr"]` added to the PEP 723 block. Verified by re-running the Schraw DOI end-to-end through ingest.py: `1 rendered, 0 cached, 0 failed`.

The 0.2.0 release was only manually verified via `render.py` invoked with `--with easyocr` explicitly; the ingest.py path was not exercised end-to-end before release.

## [denubis-bibliography] 0.2.0

Auto-escalating renderer cascade. PDFs that pymupdf4llm can't handle — Unicode-replacement-character output (Stephens 2000) or no-text-layer scans (Schraw 1994) — now fall back automatically to docling, then docling+OCR, without the user dropping into one-off shell scripts.

**New:**
- `renderer.py` — shared rendering module with quality heuristic (>50% near-empty pages or >0.5% U+FFFD chars triggers escalation) and cascade orchestrator `render_pdf_with_fallback`. `render.py` and `ingest.py` both delegate to it, removing the previously duplicated render block.
- docling+EasyOCR fallback path. `EasyOcrOptions(lang=["en"])` pinned explicitly because recent docling builds default to RapidOCR (downloads ONNX models from `modelscope.cn`; unreliable outside China).
- `meta.json` schema additions: `renderer` (`pymupdf4llm` or `docling`), `ocr` (bool), and `renderer_note` (only when escalation fired; records the chain). Pre-existing fields (`source_pdf`, `page_count`, `sha256_prefix`) are unchanged.
- `SKILL.md` — "auto-escalating cascade" section under Render. New Dependencies subsection documents docling + easyocr install (~1-2 GB first run; cached afterward), Apache-2.0 licence summary, and the EasyOCR pin rationale.
- `SKILL.md` — three new Common-mistakes rows: treating OCR substitutions as faithful transcription, assuming docling defaults to EasyOCR, bypassing the cascade and silently rendering empty pages.

**Changed:**
- `ingest.py` PEP 723 dependency block adds `docling`.
- `render.py` is now a thin CLI entry into `renderer.render_pdf_with_fallback`.
- Render-failure semantics: previously, a PDF with no text layer silently produced 16 empty `.md` files. Now, if every renderer fails the quality check, `render.py` exits non-zero and `ingest.py` logs the paper as a per-paper failure.

**Verified:**
- Schraw 1994 (`schrawAssessingMetacognitiveAwareness1994`) — 1980s Acrobat PDFWriter PDF, no embedded text layer. pymupdf4llm and docling-no-OCR both produced 16/16 empty pages; docling+OCR produced 43 KB of clean text across 16 pages, structurally usable for quote location.
- Regression: Arksey & O'Malley 2005 still renders via pymupdf4llm on the first try (`renderer: pymupdf4llm`, `ocr: false` in `meta.json`); no spurious escalation.

## [denubis-bibliography] 0.1.1

Documentation patch from the BJET-RR 42-paper rendering pass on 2026-05-12. No behaviour changes; closes a workflow gap that was sending the user to the Zotero UI when the on-disk bib looked stale.

**New:**
- `SKILL.md` — "Refreshing the on-disk bib" section. Documents BBT's HTTP pull-export endpoint (`curl http://localhost:23119/better-bibtex/library?/<libraryID>/library.biblatex`) as the on-demand refresh path. Explicit note that BBT JSON-RPC has no `autoexport.run`-style method, verified against the published method list at <https://retorque.re/zotero-better-bibtex/exporting/json-rpc/>. Output is byte-identical to BBT's auto-export — verified against `2026-bbs-jt-em-bjet-AI-metacognitive-1` (libraryID 27, 42 entries, 47 KB).
- `SKILL.md` — four new Common-mistakes rows: bouncing the user to the Zotero UI for a stale auto-export refresh; assuming the first `item.search` hit is the canonical copy when items live in multiple libraries; Wiley chapter DOIs (`10.1002/<book>.chN`) failing `ingest.py` because Crossref returns empty `author` for them; giving up on `blockquote.py` NO MATCH without trying adjusted substrings (Unicode apostrophes, HTML-rendered table cells, paraphrases).
- `SKILL.md` — Provenance addendum noting the 2026-05-12 BJET-RR session and the empirical scope (35 articles + 8 burst chapter PDFs + 7 late adds = 42 papers, 0 render failures).

## [denubis-crash-recovery] 0.1.0

New plugin. Identify and resume Claude Code sessions that ended abnormally; classifies live/crashed/concluded sessions deterministically and renders `~/llm-resume.md`. This release ships the plugin scaffold, SQLite schema, and `crash-recovery init` subcommand. Subsequent phases land the classification rule table, scan/render/note/prune subcommands, the triage skill, and the wrapper patch in `denubis-plan-and-execute`.

**New:**
- `plugins/denubis-crash-recovery/` plugin scaffold (plugin.json, LICENSE, README).
- `crash-recovery` CLI (typer-based) with `init` subcommand creating `~/.claude/crash-recovery.db` (overridable via `CRASH_RECOVERY_DB`).
- SQLite schema for `sessions`, `scan_runs`, `classification_history` tables; WAL journal mode set persistently in init.
## [denubis-bibliography] 0.1.0

New plugin. Renders PDFs from a Zotero corpus to per-page markdown so future Claude sessions can engage with paper content via verified, page-keyed blockquotes. WIP — documents only what has been proven end-to-end.

**New:**
- `using-bibliography` skill: cite-key → BBT lookup → PDF file path → per-page markdown render under `~/zettelkasten/papers/<citekey>/`. Hard preconditions documented (Zotero running, BBT loaded, config + zettelkasten present, `pymupdf4llm` installed).
- `ingest.py`: PEP 723 self-contained CLI. Takes DOIs, resolves first-author surname via Crossref (BBT search does not index DOIs), filters BBT search results by exact DOI, exports BibLaTeX, parses the `file = {…}` field, renders idempotently with SHA-prefix cache. `--force` to re-render. Verified end-to-end on 8 methodology DOIs (Keshav 2007, Scherbakov 2025, Wohlin 2014, Arksey 2005, Levac 2010, Tricco 2018, Naeem 2024, Magesh 2025).
- `render.py` and `blockquote.py`: standalone single-purpose utilities. `blockquote.py` exits non-zero with `NO MATCH` rather than fabricating a quote, per Magesh & Scherbakov span-verification grounding.
- Documented note-creation process: literature-note template (per-project, in git) and permanent-note template (central zettelkasten, in git). Wikilinks for note↔note, pandoc cite syntax for note→source. Two-bib resolution at pandoc render time.
- Bootstrap-in-fresh-project section: skill prompts user with the BBT auto-export setup steps rather than silently creating directories.

**Known gaps (explicit in SKILL.md):**
- No paper fetching — Zotero is the only thing that talks to publishers.
- No auto-build of central `~/zettelkasten/references.bib` (designed only).
- No `note new` command — literature notes are written by hand from the template.
- No post-hoc quote verification across an existing note.
- No SSL bypass for EZProxy (designed: dated stamp file in project dir).

## [denubis-git-commit] 1.2.1

Tune commit-splitting guidance to concern-driven rather than file-count.

**Changed:**
- `commit` skill: replaced file-count splitting table (1-2 = 1 commit, 3-4 = 2 commits, 5+ = 3+ commits) with concern-driven guidance. A 30-file refactor doing one thing is one commit; two unrelated fixes in one file are two commits.

## [denubis-extending-claude] 1.7.2

Shorten skill descriptions to reduce skill-listing budget pressure.

**Changed:**
- 6 skill descriptions tightened to ~110-170 chars: `creating-a-plugin`, `maintaining-a-marketplace`, `maintaining-project-context`, `testing-skills-with-subagents`, `writing-claude-md-files`, `writing-skills`. Triggers preserved; trailing rationale clauses dropped.

## [denubis-plan-and-execute] 2.32.1

Shorten skill descriptions to reduce skill-listing budget pressure; remove scholar name-drops and parenthetical enumerations.

**Changed:**
- 22 skill descriptions tightened. Notable cuts: `using-ast-grep` (378→176), `systematic-debugging` (345→120, drops Toulmin), `critical-peer-review` (310→159), `impl-plan-write` (273→148), `restate-our-assumptions` (258→162, drops Popper/Lakatos/Haraway), `exec-refactoring-rubric` (drops Mantyla/Fowler). Triggers preserved; trailing rationale and technique-name dropping removed since user-side trigger words don't include scholar surnames.

## [denubis-research-agents] 1.1.1

Shorten skill descriptions to reduce skill-listing budget pressure.

**Changed:**
- 3 skill descriptions tightened: `investigating-a-codebase` (309→136), `researching-on-the-internet` (297→138), `using-research-agents` (226→171, fixes parenthetical enumeration).

## [denubis-plan-and-execute] 2.32.0

Bound the code-review fix loop to a single re-review cycle, then HALT for user direction. The previous unbounded "review → fix → re-review until zero issues" loop generated runaway agent ceremony for tiny edits.

**Changed:**
- `requesting-code-review` skill: at most one fix-then-re-review cycle, then HALT. Four user-resolution options on HALT: fix-now (user-authorised), defer to a future phase plan (mark review complete and append issues to the named plan file), accept remaining issues, or halt for discussion.
- `code-reviewer` agent: writes findings to `code-review-findings-{SCOPE}.md` (e.g. `phase-2`, `pre-merge`, `plan-validation`) in the plan directory so per-scope findings coexist rather than clobbering each other. Re-review mode reads `PRIOR_FINDINGS_FILE` and reports each prior issue as Resolved / Partially resolved / Unresolved.
- `code-reviewer` agent: Python tooling MUST be wrapped in `uv run` (e.g. `uv run pytest`, `uv run ruff check`); bare invocations are forbidden.
- `executing-an-implementation-plan` skill: per-phase and pre-merge review sections updated to call the bounded skill with `SCOPE: phase-N` / `SCOPE: pre-merge`. Removed the now-unreachable three-strike rule. Test analysis (5b) gates on terminal outcome rather than strict zero-issues so accept/defer paths still proceed to test coverage.
- `impl-plan-write` skill: plan-validation finalization uses the bounded one-cycle behaviour with `SCOPE: plan-validation`. Step 3 finalization completes on terminal outcome rather than strict zero-issues.

## [denubis-plan-and-execute] 2.31.0

Revise `exec-session-naming` skill: structured slug format with project code, verb-noun slot, issue number, and phase; anti-drift pane targeting so tmux window names no longer get schmeared onto the focused window.

**Changed:**
- Slug format is now `<Person>/<p3>:<verb>-<noun>:#<issue>:P<phase>` (e.g. `Adela/mel:design-ontology:#19:P2`). Components drop when unavailable; `<p3>:<verb>-<noun>` is always present.
- Project code (`p3`) strips leading `<$USER>-` or `<Person>-` prefix before taking the first 3 alphanumeric chars, so `brian-ed3d-plugins` → `ed3`, not `bri`.
- Slot is now `<verb>-<noun>`. For canonical skills (`starting-a-design-plan`, `starting-an-implementation-plan`, `executing-an-implementation-plan`, `systematic-debugging`) the verb is fixed (`design`/`plan`/`exec`/`debug`) and Haiku picks the noun. For non-canonical skills, Haiku picks both verb and noun. Haiku is fed the full conversation up to the skill invocation.
- `tmux rename-window` now uses `-t "$TMUX_PANE"` to pin the rename to the window containing Claude's own pane (anti-drift). Previously the rename targeted whichever window the user was focused on, which caused names to land on the wrong window.
- `$TMUX_PANE` is now re-read at apply time rather than during context gathering, to ensure the lock file key and rename target reflect the current pane.

## [denubis-plan-and-execute] 2.30.1

Complete the M25 skill-rename ripple. Internal refactor; no behaviour change.

**Changed:**
- Frontmatter `name:` fields aligned with prefixed directory names across 20+ worker skills (`coding-tdd`, `coding-verify`, `design-clarify`, `exec-session-naming`, etc.). Directory renames + most cross-references landed in e180b55; the `name:` field inside SKILL.md frontmatter had been missed.
- `family:` taxonomy field added to every worker skill, grouping into `coding-effectively` / `starting-a-design-plan` / `starting-an-implementation-plan` / `executing-an-implementation-plan`.
- Agent / command / doc / test cross-references swept for old skill names (`test-driven-development`, `verification-before-completion`, `asking-clarifying-questions`, `session-naming`).
- Root `CLAUDE.md`: `ed3d-plugins` → `denubis-plugins` identity + `ed3d-basic-agents:` → `denubis-basic-agents:` prefix updates; "HALT When Things Feel Sideways" working-philosophy section added.
- `scripts/m25-rename-skills.sh` committed as the tool that produced the ripple (two-pass placeholder replacement, frontmatter `family:` addition after replacements).

## [denubis-extending-claude] 1.7.1

Internal refactor ripple; no behaviour change.

**Changed:**
- Cross-reference updates inside `creating-a-plugin/SKILL.md` and `testing-skills-with-subagents/SKILL.md` swept for old `denubis-plan-and-execute` skill names affected by M25 (primarily `test-driven-development` → `coding-tdd`).

## [denubis-plan-and-execute] 2.30.0

Rate-limit statusline: persistent per-user cache, active-hours pace display, Theil–Sen forecast.

- Persistent cache at `$XDG_CACHE_HOME/claude-statusline/rate-{window}` with `fcntl.flock` + atomic rename; each line records `timestamp|used_pct|pid|session_id` for provenance.
- Display `5h:22% < 20%` (under pace, green) or `7d:19% ≮ 14%` (not-less-than pace, red). Pace = elapsed fraction of *active hours* (07:00–22:00 local); 7d budget = 7 × 15h = 105h.
- Theil–Sen median-of-pairwise-slopes estimator over last 24h (cap 500 for O(n²) bound); unfiltered so the slope is %/clock-second and composes directly with clock-time.
- DayStop cell: ETA to end-of-today's active-pace target, or `DayStop:go to sleep!` when already past. WeekStop cell: ETA to 100%; suppressed when reset comes first.
- Setup: add `"refreshInterval": 30` to the `statusLine` block in `~/.claude/settings.json` so samples accumulate on a timer rather than only on redraw events.

## [denubis-plan-and-execute] 2.27.0

Replace tautological UAT gates with coherence review for foundational phases.

**New:**
- Coherence-reviewer agent (Opus): checks conformance, traceability, baked-in assumptions, forward fitness, and situated accountability against design intent. Grounded in Perry & Wolf (1992), Gotel & Finkelstein (1994), Ford et al. (2017), Haraway (1988).
- Coherence-review skill: dispatch and presentation for phases without human-judgment UAT
- Deterministic routing rubric in execution skill: Phase Type and Popper UAT entry presence determine path (no LLM judgment)
- Popper three-way sort in implementation planning: automatable predictions → test requirements, human judgment → UAT entries, deferred → future phase with back-reference
- Worked example for Popper sort (Token Service, 4 decisions across 3 buckets)

**Changed:**
- Human-uat-gate scoped to phases where human judgment adds signal that automation cannot
- UAT items reframed as "interact and evaluate" rather than "confirm these / probe boundaries"
- Execution skill example workflow shows both routing paths (infrastructure→coherence, functionality→UAT)
- Coherence reviewer's situated accountability check skips with "Nothing to add" for infrastructure phases without domain-encoding decisions
- No-findings coherence review enumerates what was checked and why nothing stood out

**Fixed:**
- `.denubis/` → `.ed3d/` path inconsistency for implementation-plan-guidance.md in writing-implementation-plans
- Knodel & Popescu (2007) attribution clarified (compliance comparison, not reflexion models); added Murphy, Notkin & Sullivan (2001) reference

## [denubis-extending-claude] 1.7.0

Transcript archiving moved to standalone `transcript-archive` plugin.

**Changed:**
- Removed `/transcript` command and skill — now provided by the separate [`transcript-archive`](https://github.com/Denubis/claude-code-research-transcript-hook) marketplace plugin
- Removed `transcript` and `idw2025` keywords from plugin metadata

## [denubis-plan-and-execute] 2.26.0

Rewrite worktree skill for compatibility with Claude Code's built-in `claude -w` support.

**New:**
- LFS handling: automatic `assume-unchanged` on dirty LFS-tracked files to prevent pre-commit stash failures in worktrees
- `.ed3d/worktree-setup.md`: project-specific worktree setup instructions (database creation, migrations, service config)
- `.worktreeinclude` awareness: suggests creating one when `.env` files exist without it
- Issue-based worktree naming via `gh issue view`
- Worktree skill is now user-invocable (`/using-git-worktrees`)
- `how-to-customize` documents `.ed3d/worktree-setup.md` alongside existing guidance files

**Changed:**
- Worktree skill rewritten to layer on top of `claude -w` rather than reimplementing worktree management
- Two worktree locations documented: `.worktrees/` (mid-session) and `.claude/worktrees/` (claude -w)
- `.gitignore` check uses `git check-ignore` instead of rigid grep pattern
- Setup steps merged to enforce explicit ordering: auto-detect dependencies first, then `.ed3d/worktree-setup.md` instructions
- Removed stale brainstorming Phase 4 cross-reference

## [denubis-plan-and-execute] 2.25.0

Incorporate lessons from Cantrill's "The Peril of Laziness Lost" and Oxide RFD 576 on LLM coding discipline.

**New:**
- `coding-effectively`: "Virtuous Laziness" section — 4-point pre-addition checklist, deletion test, code-as-liability framing
- `refactoring-rubric`: "Accretion (Layercake)" smell in Additional Structural Smells — detects new code added without consolidating what it supersedes
- `code-reviewer` agent: accretion quality check (Important severity), scoped to diff context; Consolidation Opportunities output section
- `requesting-code-review`: bug-fixer constraint requiring targeted edits, not wholesale file regeneration

**Changed:**
- `coding-effectively`: new common mistake ("I'll add a new module for this"), three new red flags for monotonic growth
- `code-reviewer`: new Important-severity entries for superseded code and deletion opportunities

## [denubis-plan-and-execute] 2.24.0

Three-subagent refactoring pipeline replacing the non-functional code-simplifier dispatch.

**New:**
- `refactoring-rubric` skill: Mantyla taxonomy checklist, Fowler smell-to-refactoring mapping, evidence grading, ast-grep structural detection rules
- `smell-assessor` agent (Sonnet, purple): structured smell detection against Mantyla taxonomy using measurement data + LLM reasoning
- `refactoring-executor` agent (Opus, magenta): applies reviewed refactoring prescriptions with ast-grep preference and revert-on-red discipline
- Preparatory refactoring: planner can insert "preparatory-refactor" phases when codebase investigation finds structural impediments
- `Phase Type:` header field for implementation plan phases (infrastructure, functionality, preparatory-refactor)
- Tier 3 deferred smells registry with detection approaches for future codebase-level refactoring

**Changed:**
- `executing-an-implementation-plan` section 3d: replaced code-simplifier dispatch with measurement → smell-assessor → critical-peer-review → refactoring-executor pipeline with gate short-circuits
- `writing-implementation-plans`: extended codebase investigation with structural readiness question for phases modifying existing files
- Turn budget table: removed code-simplifier, added smell-assessor and refactoring-executor (150 turns each)

## Windows compatibility fixes

Cross-cutting patch release for Windows/Git Bash support.

**Fixed:**
- `uv run python3` → `uv run python` in all hook commands (`python3` doesn't exist on Windows)
- Hardcoded `/tmp` path in shortcut-detector.py → `tempfile.gettempdir()` for cross-platform temp dirs
- Restored `.gitattributes` to force LF line endings on `.sh`/`.py` files (prevents broken shebangs on Windows clones)

**Affected plugins:**
- [denubis-plan-and-execute] 2.21.0 → 2.21.1
- [denubis-hook-shortcut-detection] 2.0.2 → 2.0.3
- [denubis-hook-claudemd-reminder] 1.1.1 → 1.1.2
- [denubis-hook-branch-bg] 0.2.2 → 0.2.3

## [denubis-00-getting-started] 1.4.0

Windows/Git Bash setup guide and full plugin catalogue.

**New:**
- `/setup` skill now detects platform (Windows/macOS/Linux) and adjusts steps accordingly
- Windows line-ending check (warns if `core.autocrlf=true` would break hook shebangs)
- uv availability check with Windows-specific PATH guidance
- Windows users are warned about Unix-only plugins and offered to disable them

**Changed:**
- README updated with complete 13-plugin catalogue (was 7), grouped into tiers: Core, Recommended, Infrastructure (Unix-only), Terminal-specific, and Onboarding
- Installation section now offers tiered plugin sets with cross-platform guidance
- Added Prerequisites table, Windows Setup section, and Forking instructions

## [denubis-plan-and-execute] 2.23.0

ADR enrichment of design plan and database architecture templates.

**New:**
- Decision Record section in `writing-design-plans` skill template (DR[N] subsections with Status, Confidence, Reevaluation triggers, Consequences, Alternatives)
- Writer guidance for decision identification with brainstorming mapping and Fowler's superseding rule
- ADR fields (Status, Confidence, Reevaluation triggers, structured Consequences) in `template-database.md` Design Decisions section

## [denubis-plan-and-execute] 2.22.0

Post-session transcript archival via claude-wrapper.

**New:**
- claude-wrapper pre-assigns `--session-id` for fresh interactive sessions
- After session exit, prompts "Press Enter to archive transcript, or Ctrl-C to skip"
- Enter launches a new interactive session running `/transcript <uuid>`
- Resumed sessions get a reminder to run `/transcript` next time

## [denubis-extending-claude] 1.6.0

Transcript skill now supports archiving prior sessions by UUID.

**New:**
- `/transcript <session-uuid>` reads the JSONL transcript directly instead of analysing the current conversation
- Step 0 derives transcript path from CWD and reads the JSONL file
- Archive command passes `--session-id` and `--transcript` for prior sessions
- Command file forwards arguments to the skill
## [denubis-plan-and-execute] 2.21.0

Enhanced critical-peer-review with research-backed methodologies (ACH, GRADE, ABP, pre-mortem) and merged Codex variant improvements for broader artifact scope, mandatory checklists, and pattern-level defect tracking.

**New:**
- `critical-peer-review` agent (Opus, red): dedicated subagent for falsification-first audit — previously only a skill with no agent, causing dispatch failures
- ACH matrix step (Heuer, 1999): evaluates evidence individually against all hypotheses to break narrative coherence bias
- GRADE downgrade criteria (Guyatt et al., 2008): five-factor checklist for evidence quality assessment
- Assumption-Based Planning step (Dewar/RAND, 2002): extracts hidden load-bearing assumptions and flags those lacking evidence
- Pre-mortem step (Klein, 2007): assumes the conclusion is wrong and works backward to surface alternative failure scenarios
- Diagnostic timeout step (Croskerry, 2003): forced metacognitive reflection before finalising findings
- Artifact classification step: reviewer must declare type before reviewing (debugging-analysis, incident-analysis, design-plan, implementation-plan, generated-artifact, technical-reasoning)
- Artifact-specific mandatory checklists for all five artifact types
- Pattern-Level Review Rule: classify defects as local-only or pattern-level, require full sweep for systemic issues
- Per-finding fields: Type, Scope, Evidence grade, Pattern level, Next proof step

**Changed:**
- Skill and agent now in sync with 12-step protocol (was 8 steps)
- Output format expanded with Source Inventory, Hidden Assumptions, ACH Matrix, GRADE factors, and Pre-Mortem sections
- Evidence grading scoped to causal/behavioural claims only; non-causal plan findings no longer forced into the grading model
- Severity table expanded with richer descriptions (impossible step, critical omission, vague verification path, ACH/GRADE findings)
- Citation verification extended with plan-specific checks (referenced files/modules exist, constraints represented accurately)
- Provenance checks now include branch/commit-range verification
- Methodological references section added to both skill and agent
## [denubis-plan-and-execute] 2.20.1

**Fixed:**
- ✗MAIN warning now shows alongside location name instead of replacing it

## [denubis-plan-and-execute] 2.20.0

Statusline v2: upgraded status bar with boss HP context bar, rate limit burn-rate projections, location-first line 1 with MAIN warning, and tmux window rename. New session-naming skill for domain-specific session identification.

**New:**
- Boss HP context bar: 20-char bar with colour per 200k-token segment (green→cyan→yellow→magenta→red for 1M context)
- Rate limit display with burn-rate projection and time-to-exhaustion warnings
- tmux window rename as statusline side-effect with lock file deference
- Session-naming skill: Haiku subagent generates domain-specific session slugs
- Red `✗MAIN` warning when on main/master outside a worktree
- Agent name display (`agt:<name>`) when agent is active

**Changed:**
- Statusline refactored from single script to uv-managed package at `scripts/workflow_statusline/`
- Line 1 redesigned: location-first, model removed from line 1
- Context bar expanded from 10 to 20 characters with segment-aware colouring
- Four skills (design plan, impl plan, execution, debugging) invoke session-naming
- Implementation skills invoke critical-peer-review at completion
- Systematic debugging enforces context clear between hypothesis generation and testing

## [denubis-hook-rtk-rewrite] 1.1.0

Add rewrites for mypy, env, wc, psql, and aws CLI commands.

**New:**
- `mypy` and `uv run mypy` → `rtk mypy` / `uv run rtk mypy`
- `env` → `rtk env` (bare env and env with pipes; skips `env VAR=val cmd` assignments)
- `wc` → `rtk wc`
- `psql` → `rtk psql`
- `aws` → `rtk aws`

## [denubis-plan-and-execute] 2.19.0

Epistemic discipline overhaul for systematic debugging; new critical peer review skill.

**New:**
- `critical-peer-review` skill: falsification-first audit of debugging analyses, postmortems, and incident investigations — checks evidence grades, internal consistency, scope claims, and overclaiming
- Evidence grading framework (demonstrated/plausible/possible/speculative) with boundary requirements: "demonstrated" requires both positive and negative borders tested on production path
- Phase 3d self-audit: dispatches clean subagent for hostile peer review before presenting analysis to human
- Investigation write-to-file requirement: analyses written to file with structured format so peer reviewers can be pointed at the document directly
- Ripple rule and full editing pass requirement when fixing review findings

**Changed:**
- Systematic debugging rewritten from "root cause" framing to "causal chain" framing — "root cause" is a social stopping point, not an objective fact (Dekker, Hollnagel)
- "Root cause confirmed" language replaced with evidence-graded language: never write "confirmed" or "root cause found"
- Third Iron Law added: "No claiming beyond your evidence"
- Bayesian updates now use posterior credibility language, not binary confirmed/falsified
- Toulmin qualifier field now uses evidence grades instead of free-text confidence
- Output template restructured: Causal Analysis with Evidence Grading table, Claim Verification table, Epistemic Boundary section, Peer Review section
- Phase numbering updated: seven phases (1, 2, 3, 3b, 3c, 3d, 4, 5)

## [denubis-git-commit] 1.2.0

Fast test gate and shell injection hardening for /commit.

**New:**
- Pre-commit fast test gate: discovers and runs `(fast)` test suites from `.ed3d/testing-guidance.md` before committing

**Changed:**
- Commit messages written via Write tool to `.commit-msg.tmp`, committed with fixed `git commit -F .commit-msg.tmp` command — no shell involvement in message content, immune to injection, and the Bash command is allowable once for all future commits

## [denubis-plan-and-execute] 2.18.0

Standalone PR and merge skills with defensive test gates.

**New:**
- `make-pr` skill (user-invocable): discovers project test commands from `.ed3d/testing-guidance.md` → CLAUDE.md → `.ed3d/implementation-plan-guidance.md` → fallback pytest; syncs with remote and rebases before testing; blocks on any test failure; pushes and creates PR via `gh`
- `merge-to-main` skill (user-invocable): same test discovery and sync; runs gates pre-merge AND post-merge; reverts merge automatically if post-merge tests fail; cleans up branch and worktree
- `.ed3d/testing-guidance.md` convention for project-specific test suites and gates

**Changed:**
- `finishing-a-development-branch` refactored to delegate Options 1 and 2 to `merge-to-main` and `make-pr` respectively; retains menu/orchestration role

## [denubis-plan-and-execute] 2.17.0

Epistemic discipline improvements and session isolation, inspired by upstream ed3d-plugins.

**New:**
- Systematic debugging: second Iron Law (no changes without written predictions), "Read the Documentation" phase, mandatory Bayesian update with human checkpoint, preexisting bug protocol
- Session isolation: SCRATCHPAD_DIR for parallel planning/execution sessions

**Fixed:**
- Slash command names in handoff instructions (starting-a-design-plan, starting-an-implementation-plan)

## [denubis-extending-claude] 1.5.0

Model-tier testing guidance, anti-flakiness rules, and marketplace skill.

**New:**
- Testing skills with subagents: model-tier guidance (RED at production, GREEN one tier down), "No Blaming the Model" section, no-silent-flaky rule
- Maintaining-a-marketplace skill (adapted from upstream ed3d-plugins)

## [denubis-hook-branch-bg] 0.2.2

Reduce base lightness to 0.12 — still too bright at 0.15.

**Changed:**
- Base lightness 0.15 → 0.12, branch range 0.11–0.19 → 0.08–0.16

## [denubis-hook-branch-bg] 0.2.1

Reduce base lightness from 0.18 to 0.15 — two clicks darker per user feedback.

**Changed:**
- Base lightness 0.18 → 0.15, branch range 0.14–0.22 → 0.11–0.19

## [denubis-git-commit] 1.1.0

Avoid command substitution injection warnings in commit commands.

**Changed:**
- Replace `git commit -m "$(cat <<'EOF'...)"` with `printf > /tmp/commit-msg.txt && git commit -F` approach
- No `$()` or backticks in the commit command, so Claude Code's injection detection doesn't trigger

## [denubis-plan-and-execute] 2.16.0

Remove workflow state machinery from statusline and all skills.

**Changed:**
- Statusline now derives all data from session JSON — no external state files, no Bash permission prompts
- Added session-level code churn (+lines/-lines) to statusline line 1
- Removed workflow breadcrumb (feature/skill/context) from statusline
- Haraway lens now conditional ("only when someone bears invisible cost") instead of mandatory on every decision
- Approval prompts must summarise what's being approved (key deliverables, AC coverage, flags raised)

**Removed:**
- `workflow-state.sh` and `workflow-state-wrapper.sh` (state writer scripts)
- `workflow-statusline.sh` (Bash duplicate of statusline renderer)
- "Workflow Status Line" sections from all 16 skills
- `~/.claude/workflow-state/` directory dependency

## [denubis-hook-branch-bg] 0.2.0

Fix colour differentiation — visible repo identity and worktree distinction.

**Changed:**
- Use `git-common-dir` instead of `--show-toplevel` so all worktrees of the same repo share a colour family
- `main`/`master` sits at the exact base colour (H=base, L=0.18, S=0.60); branches offset from it
- Branch hash offsets hue (±40°), lightness (±0.03), and saturation (±0.10)
- Lightness 0.10 → 0.18 (doubles perceptible colour range while maintaining WCAG AAA contrast)

**Fixed:**
- Worktrees appeared as unrelated colours (different `--show-toplevel` paths → different hues)
- At L=0.10 only ~3 hue groups were perceptible (brown/green/purple); now 12+ distinguishable

## [denubis-hook-branch-bg] 0.1.0

SessionStart hook for visual terminal differentiation via background colour.

**New:**
- Sets terminal background colour via OSC 11 escape sequence on session start
- Repo path controls hue (project identity), branch controls saturation (branch differentiation)
- Fixed 10% lightness for dark terminal backgrounds
- Process tree walk to find controlling TTY device, bypassing Claude Code's sandbox
- Caches nothing — deterministic colour from hash, computed each time

## [denubis-hook-rtk-rewrite] 1.0.0

Initial release as a tracked plugin (previously an unversioned file at `~/.claude/hooks/`).

**New:**
- Convention file for dispatcher auto-discovery (priority 50)
- bats test suite (33 tests)
- README with rewrite rule documentation and maintenance instructions

**Fixed:**
- `uv run pytest/ruff/playwright` no longer strips the `uv run` wrapper (was invoking system tool instead of venv tool)
- `uv pip list/install/...` now rewrites to `rtk uv pip ...` (preserves uv's pip wrapper)

**New patterns:**
- `uv run ty check` / `uvx ty check`
- `bandit` / `uv run bandit` / `uvx bandit`

## [denubis-hook-pretooluse-dispatcher] 1.1.0

**New:**
- Auto-discovery of plugin hooks via `hooks/pretooluse-bash.sh` convention file
- Plugins declare priority with `# dispatcher-priority: N` comment (default 50)
- Cache with hash-based invalidation (marketplace changes, settings changes, drop dir changes)
- `--list` diagnostics flag showing discovered hooks, sources, and cache state
- Environment variable overrides for all paths (testability)

**Changed:**
- Drop directory kept for non-plugin hooks (e.g., rtk-rewrite.sh); plugin hooks no longer need symlinks

## [denubis-hook-gh-fork-guard] 1.2.0

**Changed:**
- Replaced `gh-fork-guard-wrapper.sh` with `pretooluse-bash.sh` convention file for auto-discovery
- No manual symlink required — dispatcher discovers it from the marketplace

## [denubis-plan-and-execute] 2.15.1

**Changed:**
- Phase 3c now includes Quine-Duhem awareness: falsification experiments must interrogate their own auxiliary hypotheses before concluding, and require corroboration via a different method
- Added mandatory human checkpoint when experiment and corroboration disagree
- Added subagent delegation protocol for falsification experiments
- Credit: Ben Recht, ["Devezer's Urn"](https://www.argmin.net/p/devezers-urn) for the Quine-Duhem framing

## [denubis-hook-pretooluse-dispatcher] 1.0.0

Single PreToolUse:Bash dispatcher solving Claude Code's parallel hook execution conflict.

**New:**
- Drop directory `~/.claude/hooks/pretooluse-bash.d/` for numbered hook scripts
- Sequential execution with deterministic merge: deny > updatedInput > additionalContext
- README documenting the drop directory convention and merge rules

## [denubis-plan-and-execute] 2.15.0

**New:**
- Phase 3c (Toulmin Claim Verification) in systematic-debugging skill — every factual claim in a bug analysis must be individually verified via falsification experiments before proceeding to implementation

## [denubis-hook-gh-fork-guard] 1.1.0

**Changed:**
- Removed self-registration as PreToolUse:Bash hook — now called via the pretooluse-bash dispatcher
- Added wrapper shell script for dispatcher integration

## [denubis-00-getting-started] 1.3.0

**Changed:**
- Setup now configures the PreToolUse:Bash dispatcher, drop directory, and symlinks instead of registering standalone hooks

## [denubis-00-getting-started] 1.2.0

**New:**
- RTK (Rust Token Killer) verification step in setup — checks binary, rewrite hook, and settings registration

## [denubis-hook-claudemd-reminder] 1.1.1

**Fixed:**
- Regex now matches rtk-rewritten commands (`rtk git status`, `rtk git log`)
- Use `uv run python3` for reliable Python resolution in hook context

## [denubis-hook-gh-fork-guard] 1.0.1

**Fixed:**
- Use `uv run python3` for reliable Python resolution in hook context

## [denubis-hook-shortcut-detection] 2.0.2

**Fixed:**
- Use `uv run python3` for reliable Python resolution in hook context

## [denubis-plan-and-execute] 2.14.1

**Fixed:**
- Use `uv run python3` for code-quality-guard hook invocation

## [denubis-plan-and-execute] 2.14.0

Architecture documentation maintenance system.

**New:**
- `update-architecture-docs` inner skill for detecting contradictions and proposing architecture doc changes
- `maintain-architecture` wrapper skill and `/maintain-architecture` command for standalone maintenance sessions
- Architecture doc templates (DFD context, DFD process, database, personae, glossary, constraints, state)
- `docs/architecture/` directory convention with hierarchical DFD numbering

**Changed:**
- `writing-design-plans` now invokes `update-architecture-docs` after proleptic challenge
- `dba-reviewer` and `howto-develop-with-postgres` reference `docs/architecture/database.md` instead of `docs/database.md`
- Removed "Before Commit: Database Documentation" section from `writing-design-plans` (superseded by architecture docs step)

## denubis-hook-gh-fork-guard 1.0.0

PreToolUse hook that prevents Claude from interacting with any GitHub repo other than the user's fork.

**New:**
- Hard DENY on `gh` commands with `--repo`/`-R` targeting non-fork repos
- Hard DENY on `gh api` paths referencing non-fork repos
- Hard DENY on `gh repo` subcommands with explicit non-fork targets
- Advisory context injection on repo-interacting commands without explicit `--repo`
- Configurable via `ALLOWED_GH_REPO` environment variable (defaults to `Denubis/denubis-plugins`)

## denubis-plan-and-execute 2.13.0

First-class database documentation as a living project document.

**New:**
- `docs/database.md` convention — universe of discourse, Mermaid ERDs, data flow diagrams, data dictionary with business definitions, design decisions with rationale, denormalisation register
- `writing-design-plans` creates or updates `docs/database.md` when designs involve schema work
- `dba-reviewer` validates `docs/database.md` exists and is current during reviews; gains Edit/Write tools to update it

**Changed:**
- Missing or stale `docs/database.md` is now a HALT condition in DBA review

## denubis-plan-and-execute 2.12.0

Database schema design review and subagent turn budget management.

**New:**
- `dba-reviewer` agent — opus-model schema reviewer that halts for human decisions on normalisation, key selection, constraint completeness, and PostgreSQL anti-patterns
- Parallel DBA review in `requesting-code-review` — fires alongside code-reviewer when database changes are detected; DBA HALTs take priority
- Schema Design section in `howto-develop-with-postgres` — normalisation forms (1NF-BCNF), natural vs surrogate key decision rules, constraint strategy, relationship modelling, PG type anti-patterns
- Null/empty response detection — halts and tells the human when a subagent exhausts its turn budget

**Changed:**
- All subagent invocations now have explicit `max_turns`: task-implementor (45), bug-fixer (30), code-reviewer (25), test-analyst (20), code-simplifier (20), proleptic-challenger (15), project-claude-librarian (15), dba-reviewer (15)
- "Flaky tests" treated as halt condition — the DBA agent investigates root causes rather than accepting "flaky" as an explanation

## denubis-plan-and-execute 2.11.1

Fix code-reviewer subagent returning empty output to parent.

**Fixed:**
- Code-reviewer agent exhausting turns on mandatory skill loading before producing review output
- Missing `max_turns` on code-reviewer Task invocations (now set to 25)

**Changed:**
- Skill loading in code-reviewer is now optional (max 1 turn) — key review criteria are inlined in the prompt
- Added "Output Priority" section: structured review is the primary deliverable, agent must produce it even if investigation is incomplete
- Added `uvx bandit -r .` security scan to Python project verification commands

## denubis-plan-and-execute 2.11.0

GitHub issue lifecycle tracking across the plan-and-execute workflow.

**New:**
- Design plans gain a `**GitHub Issue:**` field linking to a GitHub issue (`#123`, `org/repo#123`, or URL)
- `design-planned` label (yellow) applied when a design plan is committed
- `implementation-planned` label (blue) replaces `design-planned` when an implementation plan is created
- Labels removed when a PR is created or branch is merged
- `workflow-state.sh` gains `--issue` flag to carry the issue reference across skills
- Labels are auto-created on the repo if they don't exist

**Changed:**
- `starting-a-design-plan` Phase 1 asks for GitHub issue reference
- `writing-design-plans` applies label after commit
- `starting-an-implementation-plan` transitions label after branch setup
- `finishing-a-development-branch` removes label on merge/PR (new Step 4b)

## denubis-plan-and-execute 2.10.0

Anti-patterns, worktree enforcement, performance fix, and fence fix.

**New:**
- "I Think This Should Work" anti-pattern in systematic-debugging and executing-an-implementation-plan
- Worktree requirement precondition in executing-an-implementation-plan
- Integration section in executing-an-implementation-plan (required workflow skills)
- cc-search-chats reference in debugging Phase 1 for searching past sessions

**Fixed:**
- Session-start hook: replaced sed/awk pipeline with bash parameter substitution (no subprocess spawns)
- Writing-implementation-plans: 4-backtick fence for infrastructure task template with nested code blocks

## denubis-plan-and-execute 2.9.0

Hard gates and data flow diagrams for the design pipeline.

**New:**
- HARD-GATE in brainstorming: no implementation until design is approved
- Anti-pattern callout: "This Is Too Simple To Need A Design"
- DFD Level 0 (context diagram) and Level 1 (pipeline decomposition) in starting-a-design-plan
- DFD Process 4.0 decomposition in brainstorming skill
- EnterPlanMode interception in using-plan-and-execute: routes through starting-a-design-plan if brainstorming hasn't happened

**Changed:**
- Mermaid diagrams use `<br>` for line breaks (VSCode compatibility)

## denubis-plan-and-execute 2.8.0

Redesigned workflow status line breadcrumbs and added experimental discipline.

**Changed:**
- Status line breadcrumb: `feature ❯ step ❯ human_verb` → `feature ❯ skill_name ❯ context_phrase`
- Smart location: worktree-aware display with `@branch` when it adds information
- `workflow-state.sh`: `--step`/`--human` replaced by `--skill`/`--context`
- Skill colours by category (design=blue, planning=magenta, execution=green, defensive=yellow, gates=cyan)
- All 14 skill files updated with new `--skill`/`--context` transition tables

**New:**
- No cut-and-try discipline in systematic-debugging and executing-an-implementation-plan: state falsifiable predictions before experiments, do the reading first, pause for feedback on contradiction
- Worktree detection in statusline (compares git-common-dir to git-dir)

## denubis-plan-and-execute 2.7.0

Code quality guards as a PreToolUse hook.

**New:**
- `code-quality-guard.py` — PreToolUse hook that checks Write/Edit operations against 6 code quality rules
- Blocking checks: E2E JavaScript injection (use Playwright APIs), `metadata.create_all()` outside Alembic
- Warning checks: Alembic migration edits, debug statements in production code, shortcut/deferral patterns, test weakening (skip/xfail)

## denubis-git-commit 1.0.0

Git commit as a proper skill, so `/commit` actually works.

**New:**
- `commit` skill — analyses changes, drafts messages, splits commits by concern, matches repo style conventions

## denubis-plan-and-execute 2.6.1

**Removed:**
- `commands/commit.md` — alias to `commit-commands:commit`, which is no longer installed

## denubis-plan-and-execute 2.6.0

Workflow status line for multi-tab awareness.

**New:**
- `scripts/workflow-state.sh` — state writer that skills call at workflow transitions, keyed by working directory
- `scripts/workflow-statusline.sh` — ANSI-coloured breadcrumb renderer for Claude Code's status line
- `docs/workflow-status-line.md` — setup documentation
- 14 skill files gain `## Workflow Status Line` sections documenting their transition points

**How it works:**
- Skills write JSON state to `~/.claude/workflow-state/<hash>.json` at each transition
- Status line renders: `feature ❯ phase ❯ step ❯ human action`
- Level 4 (human action) only appears when Claude is waiting; colours escalate with effort: dim white (Approve) → cyan (Review) → yellow (Respond) → bold magenta (Think) → red bg (ENGAGE)
- Guard pattern (`[ -x ~/.claude/bin/workflow-state ] && ...`) makes it opt-in — workflows unchanged without install

## denubis-plan-and-execute 2.5.0

Three-lens design review mode for implementation planning.

**New:**
- `writing-implementation-plans` gains a third review mode: "Review design decisions per phase (three-lens analysis)"
- Applies Popper (falsification → human-testable UAT), Lakatos (only when degenerating or genuinely progressive), and Haraway (perspective, benefit, cost) to each design decision
- Separates WHAT (decisions for human judgement) from HOW (implementation tasks for subagents)
- Lens analysis is ephemeral (conversation only) — phase files remain subagent-ready

**Changed:**
- Lakatos lens fires selectively: omitted for routine choices, present only when there's evidence of degeneration or progression worth flagging
- Requirements checklist and test requirements updated for the new mode

## denubis-hook-shortcut-detection 2.0.1

Data-driven phrase tuning from transcript mining across 708 saved sessions.

**Changed:**
- Removed "instead of" from medium-signal phrases (310 hits, ~99% false positives — overwhelmingly legitimate technical explanations)
- Added "directly rather than" as high-signal phrase (2/3 real hits were genuine process-bypassing)

**Fixed:**
- Synced local plugin.json version with marketplace (was 1.1.0, should have been 2.0.0 from E-STOP rewrite)

## denubis-plan-and-execute 2.4.0

Dependency management skills and rationale documentation.

**New:**
- `controlled-dependency-upgrade` skill — methodical one-at-a-time upgrade cycle with changelog review, falsifiable package audit, and per-package commits using uv
- `restate-our-assumptions` skill — periodic philosophical audit of dependency rationale through Popper (falsification), Lakatos (research programmes), and Haraway (situated knowledge)

**Changed:**
- `writing-design-plans` now documents new dependencies in `docs/dependency-rationale.md` with falsifiable claims before committing designs

## denubis-extending-claude 1.4.0

Librarian gains dependency and test documentation responsibilities.

**Changed:**
- `project-claude-librarian` now updates `docs/dependency-rationale.md` when dependency files change during a branch
- `project-claude-librarian` now maintains `tests/test-pseudocode.md` — human-readable test logic organised by domain, updated when test files change

## denubis-hook-shortcut-detection 2.0.0

E-STOP behavior and reliable loop prevention.

**Changed:**
- Blocks now surface the detected phrase to the user for go/no-go decision instead of asking Claude to justify itself
- Replaced message-counting loop prevention with session-keyed lockfile (one detection per session, no re-trigger loops)
- Added `suppressOutput: true` to hide hook logs from chat window

**Fixed:**
- Loop prevention no longer breaks due to system-injected messages inflating user message counts

## denubis-hook-skill-reinforcement 1.1.1

**Changed:**
- Added `suppressOutput: true` to hide hook logs from chat window

## denubis-hook-claudemd-reminder 1.1.1

**Changed:**
- Added `suppressOutput: true` to hide hook logs from chat window

## denubis-basic-agents 2.0.1

**Changed:**
- Added `suppressOutput: true` to SessionStart hook

## denubis-plan-and-execute 2.3.1

**Changed:**
- Added `suppressOutput: true` to SessionStart hook

## denubis-plan-and-execute 2.3.0

Merged upstream test planning and AC traceability features.

**New:**
- `test-analyst` agent - Analyzes test coverage and suggests test strategies
- Acceptance criteria (AC) traceability in implementation plans
- AC coverage check in final code review
- Scoped AC identifiers for cross-plan uniqueness
- Verbatim task name requirement (prevents paraphrasing that loses context)
- `user-invocable: false` for sub-skills (entry points remain invocable)

**Changed:**
- `writing-design-plans` now includes test planning workflow
- `writing-implementation-plans` adds AC traceability and skill activation during investigation
- `executing-an-implementation-plan` tracks AC coverage
- `proleptic-challenger` generates only genuine objections (no forced categories)

**Philosophy:**
- Dynamic skill activation during investigation (belt-and-suspenders with hooks)
- Tests tied to acceptance criteria at design time
- Verbatim task names preserve context through compaction

**Upstream commits:** fa258cb..bd4341f from ed3dai/ed3d-plugins

## denubis-hook-shortcut-detection 1.1.0

Loop prevention to avoid blocking repeatedly when Claude explains itself.

**Fixed:**
- Hook no longer fires repeatedly when Claude re-explains after being blocked
- After blocking, skips the next assistant message (Claude's explanation)
- Re-arms after user sends a message (user stop)

## denubis-plan-and-execute 2.2.0

Python-focused coding standards for code-reviewer agent.

**New:**
- `coding-effectively` skill - Main orchestrator for coding standards
- `python-idioms` skill - Python 3.14+, t-strings, ty, security, tooling
- `functional-core-imperative-shell` skill - FCIS pattern for testability
- `defense-in-depth` skill - Validation at system boundaries
- `writing-good-tests` skill - pytest patterns, mock strategy
- `property-based-testing` skill - Hypothesis patterns
- `howto-develop-with-postgres` skill - Transactions, ACID, naming
- `docs/coding-effectively-design.md` - Design decisions document

**Changed:**
- `code-reviewer` agent now references Python-specific skills
- Removed dependency on `ed3d-house-style` plugin

## denubis-extending-claude 1.3.0

Added upstream sync skill and rename automation script.

**New:**
- `syncing-with-upstream` skill - Documents process for integrating changes from upstream ed3d-plugins
- `scripts/rename-upstream.sh` - Automates ed3d-* to denubis-* renaming after cherry-picks

## denubis-plan-and-execute 2.1.0

Proleptic reasoning and human UAT gates.

**New:**
- `proleptic-challenger` agent - Generates counterarguments at phase transitions based on Kudina, Ballsun-Stanton & Alfano (2025) proleptic reasoning framework (DOI: 10.1007/s44204-025-00247-1)
- `proleptic-challenge` skill - Documents when and how to invoke the challenger (design finalisation, between phases, during UAT)
- `human-uat-gate` skill - Presents acceptance criteria and waits for explicit human verification after code review
- `/how-to-customize` command - Documents `.ed3d/` guidance files for project-specific customisation

**Changed:**
- `writing-design-plans` now invokes proleptic challenge before committing design
- `executing-an-implementation-plan` now includes proleptic challenge between phases and UAT gate after code review
- `requesting-code-review` now leads to proleptic challenge → UAT gate flow
- `starting-a-design-plan` loads `.ed3d/design-plan-guidance.md` before clarification (if exists)
- `starting-an-implementation-plan` loads `.ed3d/implementation-plan-guidance.md` at start (if exists)
- Code reviewers now receive implementation guidance for project-specific standards (if exists)

**Philosophy:**
- Proleptic reasoning forces deliberate evaluation before phase transitions
- "Drunk tutor" framing: both proposals AND counterarguments may be flawed
- Human UAT ensures implementations meet actual needs, not just automated checks
- Guidance files enable project-specific customisation without modifying plugin code

## [denubis-hook-shortcut-detection] 1.0.0

Initial release of shortcut detection hook.

**New:**
- Stop hook that reads Claude's transcript for shortcut phrases
- Detects high-signal phrases: "let me try a different approach", "simpler approach", "for simplicity", etc.
- Detects medium-signal phrases: "instead of", "easier to", "more efficient", etc.
- Blocks response and requires Claude to explain the problem, what was tried, and ask for explicit approval

## denubis-extending-claude 1.2.0

Added transcript archiving skill with markdown output.

**New:**
- `transcript` skill - Archive conversations with IDW2025 research metadata (Three Ps: Prompt/Process/Provenance)
- `/transcript` command to invoke the skill
- **SUMMARY.md output** - Human-readable markdown summary of archived sessions
- Integrates with `claude-transcript-archive` CLI tool

**Outputs:**
- `SUMMARY.md` - Markdown summary with Three Ps, artifacts, statistics
- `index.html` - Full HTML transcript (via claude-code-transcripts)
- `session.meta.json` - Complete structured metadata
- `raw-transcript.jsonl` - Raw conversation data

## denubis-00-getting-started 1.1.0

Renamed from ed3d-00-getting-started.

**Changed:**
- Renamed plugin from `ed3d-00-getting-started` to `denubis-00-getting-started`
- Updated all references from ed3d-plugins to denubis-plugins
- Updated author and license info

## denubis-hook-skill-reinforcement 1.1.0

Renamed from ed3d-hook-skill-reinforcement.

**Changed:**
- Renamed plugin from `ed3d-hook-skill-reinforcement` to `denubis-hook-skill-reinforcement`
- Removed "EXPERIMENTAL" label (validated by practice)
- Updated author and license info

**Proleptic Review Notes:**
- Claim: Skills should be auto-invoked via hook reminders
- Objection: Adds overhead to every prompt
- Response: Small latency cost vs. quality benefit of using appropriate skills

## denubis-hook-claudemd-reminder 1.1.0

Renamed from ed3d-hook-claudemd-reminder.

**Changed:**
- Renamed plugin from `ed3d-hook-claudemd-reminder` to `denubis-hook-claudemd-reminder`
- Updated reference from `ed3d-extending-claude` to `denubis-extending-claude`
- Updated author and license info

**Proleptic Review Notes:**
- Claim: CLAUDE.md should be maintained before commits
- Objection: Adds friction to commit workflow
- Response: Documentation drift is real; small reminder cost is worth it

## [REMOVED] ed3d-playwright

Removed JavaScript/TypeScript E2E testing plugin. Not relevant to Python/SQL/LaTeX workflow.

**Removed:**
- `playwright-explorer` agent (browser automation via MCP)
- `playwright-patterns` skill (test writing patterns)
- `playwright-debugging` skill (debugging test scripts)

Same reasoning as ed3d-house-style removal: wrong ecosystem.

## denubis-extending-claude 1.1.0

Renamed from ed3d-extending-claude.

**Changed:**
- Renamed plugin from `ed3d-extending-claude` to `denubis-extending-claude`
- Updated all internal references

**Proleptic Review Notes:**
- TDD for skills validated: pressure scenarios verify behavior change
- "One excellent example" principle validated (use Python for Brian's workflow)
- project-claude-librarian useful for maintaining documentation

## denubis-plan-and-execute 2.0.0

Renamed from ed3d-plan-and-execute with significant philosophy changes.

**Changed:**
- Renamed plugin from `ed3d-plan-and-execute` to `denubis-plan-and-execute`
- **task-implementor now uses Opus** (was Haiku) - fewer mistakes, fewer review cycles
- Renamed `task-implementor-fast` to `task-implementor` (no longer optimizing for speed)
- Updated Python references (pytest, ruff instead of npm/eslint)

**New:**
- **Halt-on-non-obvious-failures policy**: If test fails in non-obvious way, STOP immediately and report. No grinding for 30 minutes working around problems.

**Proleptic Review Notes:**
- Kept "block on ALL severities" (quality over velocity)
- Three-phase workflow validated (not for simple tasks, but boundary guidance could be clearer)
- /clear between phases validated (artifacts are committed, can re-read)

## denubis-research-agents 1.1.0

Renamed from ed3d-research-agents.

**Changed:**
- Renamed plugin from `ed3d-research-agents` to `denubis-research-agents`
- Updated author and license info

**Proleptic Review Notes:**
- Design validated: response-only output prevents file pollution while design docs capture findings
- Shallow cloning (`--depth 1`) addresses performance concerns
- Sequential exploration appropriate for iterative investigation (parallelization better for independent checks)

## [REMOVED] ed3d-house-style

Removed TypeScript/React-focused house style plugin. Not relevant to Python/SQL/LaTeX workflow.

**Removed skills:**
- howto-code-in-typescript (and typebox, type-fest sub-resources)
- programming-in-react (and useEffect, react-testing sub-resources)
- coding-effectively (TypeScript-focused)
- All other Ed's opinionated standards

May create denubis-house-style with Python/SQL/LaTeX focus later.

## denubis-basic-agents 2.0.0

Renamed from ed3d-basic-agents and customized for Python/academic workflows.

**New:**
- `python-developer` agent - Sonnet-based agent with Python 3.14 idioms:
  - T-strings for security-sensitive string processing (SQL, HTML, shell)
  - Deferred annotations (no string quotes for forward references)
  - Bracketless exception handling (PEP 758)
  - Finally block discipline (PEP 765)
  - Unified compression module with zstd preference (PEP 784)
  - concurrent.interpreters for CPU-bound parallelism (PEP 734)
- `academic-researcher` agent - Opus-based agent with academic rigor (citations, argument structure, LaTeX conventions) baked in

**Changed:**
- Renamed plugin from `ed3d-basic-agents` to `denubis-basic-agents`
- Updated `using-generic-agents` skill to document domain agents alongside generic agents
- Model characterizations reframed as "heuristics, not absolute truths"
- Added explicit "when to use domain agents" guidance

**Proleptic Review Notes:**
- Addressed objection that "unprompted" agents lack domain guidance by adding domain variants
- Addressed objection that model tier hierarchy is oversimplified by reframing as heuristics
- Kept mandatory skill-checking (latency cost is small vs. quality benefit)

## ed3d-plan-and-execute 1.6.2

Fixes "Re-read skill" task dependency ordering.

**Fixed:**
- "Re-read skill" task must be re-pointed to Finalization task after granular tasks are created (was incorrectly blocked by "Create implementation plan")
- Added "After Planning: Update Dependencies" step to ensure correct task ordering

## ed3d-plan-and-execute 1.6.1

Fixes task tracking to include dependencies and absolute paths.

**Fixed:**
- Tasks now use addBlockedBy to enforce execution order (NA→NB→NC→ND, then next phase)
- Task descriptions include absolute paths for design file and output file, so tasks remain actionable after compaction

## ed3d-plan-and-execute 1.6.0

Adds granular task tracking to implementation plan writing to survive context compaction.

**New in `writing-implementation-plans`:**
- **Granular per-phase tasks:** Instead of one task per phase, now creates sub-tasks for each step:
  - Phase NA: Read [Phase Name] from design plan
  - Phase NB: Dispatch codebase-investigator to verify current state
  - Phase NC: Research external dependencies (if applicable)
  - Phase ND: Write phase file to disk
- **Finalization task:** Explicitly states "fix ALL issues including minor ones" — model cannot rationalize skipping minor issues
- **Plan validation as tracked task:** Must complete with zero issues before handoff

**New in `writing-design-plans`:**
- **Phase markers:** Design plans now require `<!-- START_PHASE_N -->` / `<!-- END_PHASE_N -->` markers around each implementation phase, enabling granular parsing

**New in `starting-an-implementation-plan`:**
- **Orchestration tasks:** Tracks Branch setup, Create implementation plan, Re-read skill, Execution handoff
- **Restore context step:** Re-reads skill before handoff to restore instructions post-compaction
- **Terminology clarification:** Renamed "Phase 1/2/3" to descriptive names (Branch Setup, Planning, Execution Handoff) to avoid confusion with implementation plan phases

**Fixed:**
- Code reviewer step was being forgotten after compaction — now tracked as explicit Finalization task
- Minor issues were being skipped — task text now makes fixing them mandatory

## ed3d-plan-and-execute 1.5.1

Updates task tracking references for compatibility with new Claude Code task system.

**Changed:**
- All references to `TodoWrite` now prefer `TaskCreate`/`TaskUpdate`/`TaskList` (the new task tools in Claude Code)
- Backwards-compatibility notes added for older Claude Code versions that still use `TodoWrite`

## ed3d-extending-claude 1.0.1

Updates task tracking references for compatibility with new Claude Code task system.

**Changed:**
- Tool tables and examples now reference `TaskCreate`/`TaskUpdate` instead of `TodoWrite`
- Backwards-compatibility notes added for older Claude Code versions

## ed3d-house-style 1.0.1

Updates task tracking references for compatibility with new Claude Code task system.

**Changed:**
- Persuasion principles documentation now references `TaskCreate`/`TaskUpdate` instead of `TodoWrite`
- Backwards-compatibility notes added for older Claude Code versions

## ed3d-plan-and-execute 1.5.0

Promotes experimental execution workflow to stable.

**Changed:**
- Execution workflow now uses just-in-time phase loading (reads one phase at a time, not all upfront)
- Code review happens once per phase instead of between every task
- TodoWrite structure: three entries per phase (Read, Execute, Code review) with absolute paths and titles
- Subagents receive phase file path and read it themselves

**Removed:**
- Experimental skill and command (merged into stable)
- Task grouping by subcomponent (plan phases now define grouping via markers)
- Task-level code review (replaced with phase-level review)

## ed3d-plan-and-execute 1.4.3

Removes misleading directive from implementation plan header.

**Fixed:**
- Removed "For Claude: REQUIRED SUB-SKILL" directive from plan header template — was being parsed by task-implementor subagent when it should only be used at the top-level orchestrator

## ed3d-plan-and-execute 1.4.2

Simplifies experimental execution workflow.

**Changed:**
- Experimental skill now reads first 10 lines (not 3) to capture Goal in header
- Subagents (task-implementor, bug-fixer) now read entire phase file instead of extracted sections
- Removed context window extraction logic — simpler approach, let subagents see full phase context

## ed3d-plan-and-execute 1.4.1

Adds experimental execution workflow and task markers. (1.4.0 was a buggy mis-push.)

**New:**
- **Task and subcomponent markers** in implementation plans: `<!-- START_TASK_N -->`, `<!-- END_TASK_N -->`, `<!-- START_SUBCOMPONENT_A (tasks 3-5) -->`, etc.
- **Experimental execution skill** (`executing-an-implementation-plan-experimental`) with just-in-time phase loading, context windows for subagents, and marker-based extraction
- **Experimental command** (`/execute-implementation-plan-experimental`) to invoke the experimental workflow

**Changed:**
- `writing-implementation-plans` now generates markers in all task templates (backwards compatible — old execution skill ignores them)

## ed3d-plan-and-execute 1.3.3

Fixes execution handoff to use absolute paths, preventing wrong-directory issues after /clear.

**Fixed:**
- Execution handoff now captures absolute paths via `git rev-parse --show-toplevel` and verifies plan directory exists before outputting command
- After `/clear`, users land in the original session directory (often repo root, not worktree) — absolute paths ensure execution happens in the correct directory regardless

**Changed:**
- `/execute-implementation-plan` command now accepts two arguments: `[absolute-plan-dir]` and `[absolute-working-dir]`
- Command verifies both paths exist and changes to working directory before engaging skill

## ed3d-plan-and-execute 1.3.2

Fixes execution handoff to pass plan directory instead of single phase file.

**Fixed:**
- Execute-implementation-plan instructions now pass the plan directory (e.g., `@docs/implementation-plans/YYYY-MM-DD-feature/`) instead of a single phase file — prevents agent from only implementing the first phase

## ed3d-plan-and-execute 1.3.1

Improves resolution of Definition of Done in design plans.

**Changed:**
- Definition of Done is now written to the design document immediately after user confirmation (Phase 3), rather than being reconstructed later during documentation (Phase 5)
- Design document file is created in Phase 3 with DoD and placeholders for Summary/Glossary
- writing-design-plans skill now appends body sections and generates only Summary/Glossary

**Fixed:**
- Corrected stale skill name references ("subagent-driven-development", "executing-plans") to "executing-an-implementation-plan"
- Reinforced that Minor issues from code review must be fixed (model was skipping them)
- Changed `/compact` to `/clear` between phases, with warning to copy next command first

## ed3d-plan-and-execute 1.3.0

Adds legibility header to design plans for human reviewers.

**New:**
- **Phase 3: Definition of Done** — New checkpoint after clarification to confirm deliverables before brainstorming
- **Legibility header** — Design plans now include Definition of Done, Summary, and Glossary sections at the top
- **Subagent extraction** — Uses fresh-context subagent to generate legibility header after writing body
- **Glossary transparency** — Subagent reports omitted "obvious" terms so user can request additions

**Changed:**
- Phases renumbered 1-6 (was 1, 2, 2b, 3, 4, 5)
- Task invocations in skills now use XML block format

## ed3d-plan-and-execute 1.2.0

Added external dependency research capabilities to implementation planning.

**Changed:**
- **writing-implementation-plans**: Added tiered external dependency research workflow. Phases involving external libraries now trigger research via `internet-researcher` (for docs/standards) with escalation to `remote-code-researcher` (for source code) when documentation is insufficient.

**New capabilities:**
- Decision framework for when to research external dependencies
- Tiered research approach: docs first, source code when needed
- External dependency findings section in phase output templates
- Updated per-phase workflow to include research step
- New rationalizations to prevent skipping external research

## ed3d-plan-and-execute 1.1.0

Corrects design plan level of detail. These changes were a missed port from the internal plugin marketplace and were intended for 1.0.0. This release represents the plugin "as intended."

**Changed:**
- **writing-design-plans**: Design plans now stay at component/module level, not task level. Contracts/interfaces can be fully specified; implementation code cannot.
- **brainstorming**: Added guidance on level of detail in Phase 3. Validates boundaries, not behavior.
- **writing-implementation-plans**: Strengthened codebase verification as source of truth. Implementation plans generate code fresh from investigation, never copy from design.
- **README**: Added "Philosophy: What Each Phase Produces" section explaining archival vs just-in-time distinction.

## ed3d-research-agents 1.1.0

Added `remote-code-researcher` agent for investigating external codebases by cloning and analyzing their source code.

**New agent:**
- `remote-code-researcher` - Answers questions about external libraries/frameworks by cloning repos to temp directories and investigating the actual source code. Combines web search (to find repos) with codebase investigation (to analyze cloned code).

## All plugins 1.0.0

Initial release of ed3d-plugins collection.
