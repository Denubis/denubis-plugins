# Architectural Decision Records

This directory holds short, dated records of architectural decisions whose
rationale would otherwise be lost. Format is loosely MADR (Markdown
Architectural Decision Records): each file has a status, context, decision,
and consequences section. One ADR per decision.

## Decisions

- [0001 — Wrapper exit-code capture under `set -e`](0001-wrapper-exit-code-capture-under-set-e.md)
- [0002 — Wrapper tests use `CLAUDE_REAL_BINARY`](0002-bats-tests-use-claude-real-binary-env-var.md)
- [0003 — Crash marker tracks the live transcript](0003-marker-tracks-live-transcript-via-sessionstart-hook.md)
- [0004 — Advisors cite by openable pinpoint and callers validate the lookup](0004-advisors-cite-by-openable-pinpoint-only.md)
- [0005 — Questions are durable tickets in `.notes`, and rulings go to a register there](0005-questions-are-durable-tickets-in-notes.md)
- [0006 — Astra and Fable require explicit model and effort](0006-astra-fable-require-explicit-model-and-effort.md)
- [0007 — The Codex supervisor reads session files; hooks cannot confirm a clear](0007-supervisor-reads-codex-session-files.md),
  with frozen evidence in [`0007-evidence-2026-09-28/`](0007-evidence-2026-09-28/)
- [0008 — The open-questions file holds open questions only](0008-open-questions-hold-open-questions-only.md)
  (amends 0005)
- [0009 — The Codex monitor announces once, and an idle pane gets no monitor](0009-monitor-announces-once-and-idle-panes-are-unwatched.md)
- [0010 — A spawned Codex has no queued-question widget, and `--spawn` takes `--cwd`](0010-spawned-codex-has-no-question-widget-and-takes-cwd.md)
- [0011 — Same-family sessions use their native infrastructure; the messaging system is cross-provider](0011-same-family-sessions-use-native-infrastructure.md)
- [0012 — Approvals are answerable from the side-monitor surface and from the pane; first answer wins](0012-approvals-answerable-from-the-surface-and-the-pane.md)
- [0013 — A driving supervisor answers only what its own task narrowly needs; anything with other implications pauses and escalates](0013-a-driving-supervisor-answers-only-what-its-task-narrowly-needs.md)
- [0014 — One supervisor may drive many supervisees, and all of them sit in the supervisor's own tmux window](0014-one-supervisor-many-supervisees-all-in-its-own-tmux-window.md)
- [0015 — Unacknowledged mail climbs an escalation ladder ending in an interrupt and Brian; a sender may withdraw a mooted message, leaving a tombstone](0015-unacknowledged-mail-climbs-an-escalation-ladder-and-withdrawals-leave-tombstones.md)
- [0016 — The escalation ladder's clocks run only while the supervisee is idle and unblocked; a block is listed, not nudged](0016-ladder-clocks-run-only-while-the-supervisee-is-unblocked.md)
- [0017 — Escalation ladder timing defaults, accepted as revisable](0017-ladder-timing-defaults.md)
- [0018 — Every session gets a ping that it has mail through its vendor's own channel, and pulls the body from the record; Claude-to-Claude mail goes through the record too](0018-every-session-gets-a-ping-through-its-own-channel-and-pulls-mail-from-the-record.md)
  (qualifies 0011; amended by 2026-12-24-bbs-mail-between-sessions)
- [0019 — Identity defaults: sub-agents send as their parent, a Codex pane keeps its address across clear by a hook binding, and a model-run whoami acknowledges identity](0019-identity-defaults-subagents-send-as-parent-codex-pane-binds-by-hook-whoami-acknowledges.md)
  (0025 withdrew clause (a); 2026-12-24-bbs-cleared-session-gets-fresh-address replaced clause (b))
- [0020 — The human surface runs outside the main byobu session, is reachable from anywhere over SSH or Tailscale, is launched from a terminal on this machine, and is whatever is durable and simple](0020-the-human-surface-runs-outside-byobu-reachable-over-ssh-durable-simple-tailscale-only.md)
- [0021 — The ladder runs whenever the supervisee is unblocked, busy or idle; an agent that keeps working past two nudges is interrupted; a blocked supervisor is Brian's item](0021-ladder-runs-while-unblocked-busy-or-idle-and-a-blocked-supervisor-is-brians-item.md)
  (amends 0016; amended by 2026-12-24-bbs-mail-between-sessions)
- [0022 — A supervisor's mandate carries expiry and a directory root as hard stops, no decision count; the screen-reading `--approve` keypress is soft-retired pending the hooks](0022-mandate-rails-are-expiry-and-directory-only-and-the-blind-approve-is-soft-retired.md)
- [0023 — A cited agent-to-agent message resolves by transcript locator, like every other citation; the record may prune a cited thread](0023-a-cited-agent-message-resolves-by-transcript-locator-and-the-record-may-prune-it.md)
  (supersedes property 10 of the 2026-08-09 design for the Postgres record; amended by 2026-12-24-bbs-mail-between-sessions)
- [0024 — Agents on this box act with Brian's authority; the record's decision table is not a security boundary against them, and no Postgres authentication change is made](0024-agents-run-with-brians-authority-and-the-decision-table-is-not-a-security-boundary.md)
- [0025 — Identity follows the pane: anything with its own pane is itself; a paneless sub-agent is not a messaging participant, and an attempt is an anomaly](0025-identity-follows-the-pane-and-paneless-sub-agents-do-not-message.md)
  (amends 0019, withdrawing clause (a); closes M14; amended by 2026-12-24-bbs-mail-between-sessions)
- [0026 — The record lives in its own database, `agent_record`, with owner, app, and reader roles; `local_mail` is left untouched](0026-the-record-lives-in-its-own-database-agent-record-with-three-roles.md)
- [0027 — The default Codex model is whatever the latest Sol-class release is, at xhigh, read from the catalogue rather than pinned](0027-the-default-codex-model-is-the-latest-sol-class-release-at-xhigh.md)
- [0028 — A pane session's "You should know" offer is mail from that pane to its supervising session; kept, not suppressed, with the sending pane identified](0028-a-pane-sessions-you-should-know-offer-is-mail-to-its-supervisor.md)
  (applies 0018 and 0025; amended by 2026-12-24-bbs-mail-between-sessions)
- [0029 — Zotero writes go through Zotero 10's stock local API, delete means trash, and zotero-api-plus is kept only for what stock cannot do](0029-zotero-writes-use-the-stock-local-api-and-delete-means-trash.md)
- [0030 — Start with a permission experiment; later messaging is not precluded](0030-permission-queue-starts-with-an-experiment-and-does-not-preclude-later-messaging.md)
- [0031 — `ruff format` covers Markdown code blocks; vendored upstream files are excluded](0031-ruff-formats-markdown-code-blocks-except-vendored-files.md)
- [0032 — PEP 723 scripts and workspace members carry the root lint standards in their own configuration](0032-pep-723-scripts-and-workspace-members-carry-the-root-lint-standards.md)
- [0033 — The Zotero local-API transport stays on httpx; pyzotero is not adopted](0033-the-zotero-transport-stays-on-httpx-pyzotero-is-not-adopted.md)
- [0034 — permission-queue leaves the plugins repository for its own private repository](0034-permission-queue-leaves-the-plugins-repository-for-its-own-private-repository.md)
  (supersedes the placement in 0030)
- [0035 — ADR 0013 stands for a Claude worker: the driving Codex supervisor may answer obviously safe, narrow dialogs; everything else is Brian's](0035-adr-0013-stands-for-a-claude-worker-obviously-safe-dialogs-may-be-answered.md)
  (applies 0013 and 0022)
- [0036 — The Claude supervision mode is project-neutral; charsheet is its first consuming project and charsheet's backlog is not plugin work](0036-the-claude-supervision-mode-is-project-neutral-and-charsheets-backlog-is-not-its-workload.md)
- [0037 — The Claude driver is a sibling `claude_supervisor.py` over shared plugin tooling; supervision works for any harness pair and resolves supervisees by binding](0037-claude-driver-is-a-sibling-script-over-shared-tooling-and-supervision-is-binding-based-for-any-harness-pair.md)
  (applies 0014; amends 0011 for pane drivers; resolves design decision D1;
  2026-12-06-bbs-any-to-any-supervision-core replaced its second driver script)
- [0038 — Hooks run under `uv run --script` at the repository Python floor; the 3.9 hook carve-out is retired](0038-hooks-run-under-uv-run-script-at-the-repository-python-floor.md)
- [0039 — Supervision is per instance, on Brian's command, over named panes in the supervisor's own window; nothing persists a binding and no monitor re-arms](0039-supervision-is-per-instance-on-brians-command-over-named-panes-in-the-supervisors-window-and-nothing-re-arms.md)
  (withdraws design decision D3; applies 0009, 0014 and 0018)
- [0040 — The shared supervision library is an installable package in this plugin; the daemon lives in the private repository and depends on it, never the reverse](0040-the-shared-supervision-library-is-an-installable-package-in-this-plugin-and-the-daemon-lives-in-the-private-repository.md)
  (completes 0039; extends 0037; closes the 0034 classifier ticket)
- [0041 — The prompt exchange is the Record, not a gitignored directory; telemetry comes from hooks; AskUserQuestion is denied and a worker's question lives in open-questions until a human answer moves it out](0041-the-prompt-exchange-is-the-record-not-a-directory-telemetry-comes-from-hooks-and-askuserquestion-is-denied-with-questions-living-in-open-questions.md)
  (resolves design decisions D2, D4 and D5; applies 0008 and 0039)
- [0042 — No durable record cites a gitignored object; the check for that, and proper note-taking, belong to the commit skill and run in every repository](0042-citation-and-memory-checks-belong-to-the-commit-skill-and-run-in-every-repository.md)
  (applies 0008 and 0041; extends `denubis-git-commit:commit`)
- [0043 — The notes directory holds nothing durable that other machines rely on; durable content lives in `docs/`, and a register citation of a path in the notes directory is a defect](0043-notes-hold-nothing-durable-that-other-machines-rely-on-durable-content-lives-in-docs.md)
  (applies 0042; amends 0005 and 0028; amended 2026-11-07: an exchange prompt is never evidence)
- [0044 — The ticket file stays in the notes directory: an open question is situational, and its answer moves to a record about its subject](0044-the-ticket-file-stays-in-the-notes-directory-because-open-questions-are-situational-and-answers-move-to-records-about-their-subject.md)
  (confirms 0005 and 0008; bounds 0043)
- [0045 — Python leaves `docs/`; logic shared across scripts becomes a library](0045-python-leaves-docs-and-shared-script-logic-becomes-a-library.md)
  (closes lint ticket L5; first library `denubis-agent-logs`)
- [0046 — Installed plugins take shared libraries as commit-pinned git dependencies; the release skill owns the pin step](0046-installed-plugins-take-shared-libraries-as-commit-pinned-git-dependencies-and-the-release-skill-owns-the-pin-step.md)
  (applies 0040 to 0045; closes ticket L5c)
- [0047 — agent-notice-log appends without a size limit](0047-agent-notice-log-appends-without-a-size-limit.md)
- [0048 — quiet-agents takes an idle notice by the report-received rule, not a time window](0048-quiet-agents-report-received-rule.md)
- [0049 — quiet-agents nudges only after an answered turn](0049-quiet-agents-nudges-only-after-an-answered-turn.md)
- [0050 — Hooks-only plugins carry the `hook-` infix](0050-hooks-only-plugins-carry-the-hook-infix.md)
  (adopted default, not a human ruling)
- [0051 — The instruction-delivery contract reads mods; quiet-agents' system-prompt section and its prompt context are permitted](0051-instruction-delivery-contract-reads-mods.md)
- [0052 — The default decision register is tracked in the repository in every project, never the notes directory](0052-the-default-decision-register-is-tracked-in-every-project-never-the-notes-directory.md)
  (duplicated the 2026-10-26 amendment to 0005; superseded by it)
- [2026-11-02-bbs-fresh-session-passes-context-floor — A freshly cleared session has no context to measure, so the context floor does not refuse it](2026-11-02-bbs-fresh-session-passes-context-floor.md)
- [2026-11-02-bbs-claude-codex-adapter-no-scraping — Claude drives Codex through a per-client adapter without reading its screen; a send needs no typing protection, and a clear is a new session](2026-11-02-bbs-claude-codex-adapter-no-scraping.md)
- [2026-11-07-bbs-adrs-named-by-date-slug — A new decision record is named by its date, the ruler's initials and a short slug; existing numbers stay](2026-11-07-bbs-adrs-named-by-date-slug.md)
  (replaces numbering for new records in every repository)
- [2026-11-07-bbs-codex-notes-use-shared-service — Codex's hook sends its notes through the shared local service, not straight into the supervisor's inbox](2026-11-07-bbs-codex-notes-use-shared-service.md)
  (applies 0039 item 4)
- [2026-11-07-bbs-new-codex-worker-starts-fresh — A worker made by `new` is a new worker; it does not inherit the old worker's folder, model or effort](2026-11-07-bbs-new-codex-worker-starts-fresh.md)
- [2026-11-08-bbs-critiques-need-demonstrated-flaws — A critique, or a check someone adds, is acted on only when it shows a flaw that exists now; reviewers are never told what to find](2026-11-08-bbs-critiques-need-demonstrated-flaws.md)
- [2026-11-08-bbs-proposer-never-verifies — Work is verified by a second, fresh worker before it reaches Brian; the proposer never verifies; Fable and Astra inspect, dispatch and evaluate](2026-11-08-bbs-proposer-never-verifies.md)
  (supersedes, for verification, the instruction design's retirement of proposer and verifier dispatch)
- [2026-11-08-bbs-questions-go-in-question-zone — Questions for Brian go in a question zone, a queue he takes one at a time with a key, each with its full context and no jargon; quiet-agents points at it](2026-11-08-bbs-questions-go-in-question-zone.md)
  (supersedes the quiet-agents nudge text of 2026-10-24)
- [2026-11-08-bbs-codex-push-needs-say-so — Codex, like Claude, needs Brian's explicit say-so to push, merge into the main branch, or delete a branch](2026-11-08-bbs-codex-push-needs-say-so.md)
- [2026-11-09-bbs-codex-continuation-review — Terra reviews Codex stops, inactivity and completion of all workers](2026-11-09-bbs-codex-continuation-review.md)
- [2026-11-10-bbs-history-failure-warns — History failure warns instead of blocking questions](2026-11-10-bbs-history-failure-warns.md)
- [2026-11-10-bbs-pre-compaction-worklog-needs-no-approval — Before it compacts, a session may write or update its own worklog note in the notes directory without asking first](2026-11-10-bbs-pre-compaction-worklog-needs-no-approval.md)
- [2026-11-10-bbs-compact-nag-leaves-engine-threshold — The compact-nag mod leaves Claude Code's own compaction point alone; it notes the need to prepare at 40%, the session asks for a compaction when it is ready, and past 50% each main-session stop gets an urgent note instead of a forced compaction](2026-11-10-bbs-compact-nag-leaves-engine-threshold.md)
  (its 40% and 50% are superseded by 2026-12-22-bbs-compact-nag-follows-the-real-compaction-point)
- [2026-11-10-bbs-own-agents-compact-at-half — Subagents of this repository's own agent types compact at about half their context window; every agent file carries `autoCompactWindow: 500000`](2026-11-10-bbs-own-agents-compact-at-half.md)
- [2026-11-15-bbs-quiet-agents-names-agents-once — quiet-agents' turn-end nudge names each agent once, and again only after the main conversation sends it new work](2026-11-15-bbs-quiet-agents-names-agents-once.md)
- [2026-11-15-bbs-waiting-agents-are-not-idle — quiet-agents treats an agent Claude Code lists as waiting on its own background work as not idle](2026-11-15-bbs-waiting-agents-are-not-idle.md)
- [2026-11-15-bbs-person-mutes-kept-agents — the person mutes a kept agent with `/quiet-agents mute`, which silences only the naming of it (reminder, idle line, status-line idle names, `/tidy`) until unmuted or stopped, and leaves its deliveries as they are](2026-11-15-bbs-person-mutes-kept-agents.md)
- [2026-11-15-bbs-reminder-rides-next-message — the quiet-agents reminder starts no turn of its own; it rides on the next prompt as context or on the next delivery from an agent as a leading line](2026-11-15-bbs-reminder-rides-next-message.md)
- [2026-11-15-bbs-plans-run-agents-in-worktrees — implementation plans run independent work with several agents in skill-made worktrees, each piece checked by another agent, squashed into a few coherent commits and joined without asking, and clean up each worktree and agent branch after its join; the final merge into the integration branch waits for the human's authorisation](2026-11-15-bbs-plans-run-agents-in-worktrees.md)
- [2026-11-16-bbs-compact-nag-resumes-after-its-compaction — After its own compaction of the main session, compact-nag starts the next turn, quoting the session's brief and its handover reply](2026-11-16-bbs-compact-nag-resumes-after-its-compaction.md)
- [2026-11-18-bbs-plan-approval-requests-checkpoint-commits — Approving a plan's execution is the explicit request for local checkpoint commits on that plan's work branch](2026-11-18-bbs-plan-approval-requests-checkpoint-commits.md)
- [2026-11-18-bbs-question-check-index-debounce — The question check does not re-index a chat index under five minutes old](2026-11-18-bbs-question-check-index-debounce.md)
- [2026-11-23-bbs-question-search-runs-after-queueing — A question joins the queue after its clarity read; the search for an earlier answer runs afterwards, never for a go-ahead, and not in Codex](2026-11-23-bbs-question-search-runs-after-queueing.md)
  (amends items 5 and 6 of 2026-11-08-bbs-questions-go-in-question-zone)
- [2026-11-24-bbs-codex-question-search-runs-after-showing — Codex shows a question with no check before it; the search for an earlier answer runs afterwards in the background, and the searcher is told to skip go-aheads](2026-11-24-bbs-codex-question-search-runs-after-showing.md)
  (amends, for Codex, item 5 of 2026-11-23-bbs-question-search-runs-after-queueing and item 6 of 2026-11-08-bbs-questions-go-in-question-zone)
- [2026-11-24-bbs-compact-nag-compaction-is-not-a-pause — A session compact-nag compacts says in its handover reply that it will carry on by itself, and no resume prompt is sent once another turn has begun](2026-11-24-bbs-compact-nag-compaction-is-not-a-pause.md)
  (proposed; amends 2026-11-16-bbs-compact-nag-resumes-after-its-compaction)
- [2026-12-06-bbs-any-to-any-supervision-core — Any-to-any tmux supervision core with Antigravity promoted to first-class peer and Future Mail deferred](2026-12-06-bbs-any-to-any-supervision-core.md)
- [2026-12-07-bbs-repeated-task-notices-pass — quiet-agents never drops a background task's notice as a repeat; another session's message and an unstamped meta notice are still muted on repeat](2026-12-07-bbs-repeated-task-notices-pass.md)
  (provisional: ruled "yes for now")
- [2026-12-07-bbs-no-stop-prompt-for-ended-agents — quiet-agents' reminder names no agent Claude Code lists as completed, failed or killed, and the notice context and system-prompt section except an ended agent](2026-12-07-bbs-no-stop-prompt-for-ended-agents.md)
  (ruled "I don't know? but yes, …"; narrows which agents 2026-11-15-bbs-quiet-agents-names-agents-once's reminder names)
- [2026-12-07-bbs-task-notices-left-alone — quiet-agents leaves every background task's notice alone: no framing context beside it, and never a drop](2026-12-07-bbs-task-notices-left-alone.md)
  (ruled "... yes, I don't think I ever authorised monitor and shell-task?" for monitor and shell-task notices; a background agent's completion notice is the assistant's interim decision, not approved by the person; amends 2026-12-07-bbs-repeated-task-notices-pass, whose exemption becomes a special case of it)
- [2026-12-10-bbs-live-worklog-needs-no-approval — A session may create and update its active task list and worklog continuously during work without asking first](2026-12-10-bbs-live-worklog-needs-no-approval.md)
  (widens 2026-11-10-bbs-pre-compaction-worklog-needs-no-approval)
- [2026-12-11-bbs-phone-questions-in-chat — State a waiting question's decision once in chat when a phone is attached](2026-12-11-bbs-phone-questions-in-chat.md)
  (amends the silence rule and its exceptions in 2026-11-08-bbs-questions-go-in-question-zone)
- [2026-12-12-bbs-a-permission-wake-carries-the-approvers-reason — The message that asks a supervisor for permission also says why the approver asked](2026-12-12-bbs-a-permission-wake-carries-the-approvers-reason.md)
- [2026-12-16-bbs-a-supervisors-grant-covers-codex-helpers — A supervisor's grant covers the helpers its Codex worker started, and a request a reconnect hides is shown, not recovered](2026-12-16-bbs-a-supervisors-grant-covers-codex-helpers.md)
- [2026-12-17-bbs-one-approve-per-permission-request — A permission request reaches the supervisor whole and is answered with one `approve`](2026-12-17-bbs-one-approve-per-permission-request.md)
- [2026-12-17-bbs-temporary-files-are-inside-every-grant — A supervisor may approve work on temporary files](2026-12-17-bbs-temporary-files-are-inside-every-grant.md)
- [2026-12-17-bbs-supervisors-judge-commands-that-mention-outside-paths — A path in a command's text is shown to the supervisor and does not refuse the approval](2026-12-17-bbs-supervisors-judge-commands-that-mention-outside-paths.md)
- [2026-12-17-bbs-codex-supervisors-use-the-supervision-tools-without-a-prompt — A Codex supervisor uses the supervision tools without Codex asking the human](2026-12-17-bbs-codex-supervisors-use-the-supervision-tools-without-a-prompt.md)
- [2026-12-17-bbs-supervised-claude-workers-start-in-accept-edits-mode — A Claude worker opened by a supervisor starts in accept-edits mode](2026-12-17-bbs-supervised-claude-workers-start-in-accept-edits-mode.md)
- [2026-12-17-bbs-supervisors-judge-work-before-accepting-it — A supervisor judges the work, the records and the code before accepting a return](2026-12-17-bbs-supervisors-judge-work-before-accepting-it.md)
- [2026-12-22-bbs-no-claude-made-agent-worktrees — Claude Code's own worktrees for agents are switched off in software](2026-12-22-bbs-no-claude-made-agent-worktrees.md)
  (accepted; covers every agent a session starts, not only those a plan runs; narrows 2026-11-15-bbs-plans-run-agents-in-worktrees while the plugin is loaded)
- [2026-12-22-bbs-compact-nag-follows-the-real-compaction-point — compact-nag times its notes from the point at which Claude Code really compacts, and says what a handover covers](2026-12-22-bbs-compact-nag-follows-the-real-compaction-point.md)
  (supersedes the 40% and 50% of 2026-11-10-bbs-compact-nag-leaves-engine-threshold)
- [2026-12-22-bbs-agents-commit-in-own-worktrees — An agent with its own worktree may commit locally on its branch outside an approved plan, and that work, like planned work, is cleaned up before it is squashed](2026-12-22-bbs-agents-commit-in-own-worktrees.md)
  (amends a consequence of 2026-11-18-bbs-plan-approval-requests-checkpoint-commits)
- [2026-12-22-bbs-opus-workers-default-to-high-effort — Opus workers run at high effort by default, and at xhigh for critical evaluations and the hardest long-running work](2026-12-22-bbs-opus-workers-default-to-high-effort.md)
  (amends 0027 for Opus only)
- [2026-12-22-bbs-codex-defaults-to-astra-medium — Codex starts on the latest Astra at medium when nobody names a model or effort](2026-12-22-bbs-codex-defaults-to-astra-medium.md)
  (amends 0006 and 0027)
- [2026-12-22-bbs-no-pinned-agent-models — Nothing shipped here fixes an agent to one release of a model](2026-12-22-bbs-no-pinned-agent-models.md)
  (extends 0027)
- [2026-12-22-bbs-check-before-reporting — An agent checks what can be checked before it reports, and says why beside any claim it could not check](2026-12-22-bbs-check-before-reporting.md)
- [2026-12-22-bbs-explicit-cross-window-meta-supervisor — Explicit opt-in cross-window meta-supervision on human request](2026-12-22-bbs-explicit-cross-window-meta-supervisor.md)
- [2026-12-23-bbs-the-record-keeps-only-what-something-reads — The supervision record keeps only what something reads, and drops events a week after nothing can wait for them](2026-12-23-bbs-the-record-keeps-only-what-something-reads.md)
- [2026-12-24-bbs-cleared-session-gets-fresh-address — A session that is cleared gets a fresh mail address, and mail to the old address does not follow it](2026-12-24-bbs-cleared-session-gets-fresh-address.md)
  (replaces clause (b) of 0019)
- [2026-12-24-bbs-mail-between-sessions — Any agent session in a pane can write to others by mail, is pinged and reads when it chooses; Claude sessions use the mail tools without a prompt](2026-12-24-bbs-mail-between-sessions.md)
  (amends 0015 to 0018, 0021, 0023, 0025, 0028 and 2026-12-23-bbs-the-record-keeps-only-what-something-reads; ends the deferral in 2026-12-06-bbs-any-to-any-supervision-core)
- [2026-12-24-bbs-the-update-script-reloads-open-sessions — An update reaches the sessions that are already open](2026-12-24-bbs-the-update-script-reloads-open-sessions.md)

## Status lifecycle

- **Proposed** — decision drafted during implementation; awaits acceptance
  in the post-implementation review.
- **Accepted** — decision has been used and the post-acceptance pass
  promoted it from Proposed.
- **Superseded by** the replacement's name or number — the replacement records the current decision. Retire the
  superseded document to Git or an explicit archive rather than layering corrections
  into a living decision.

## Naming

A new ADR is named `YYYY-MM-DD-<initials>-<slug>.md`: the date of the ruling, the lowercase
initials of the person whose ruling it records, and a kebab-case slug of at most five
words; if that name exists, change the slug
([2026-11-07-bbs-adrs-named-by-date-slug](2026-11-07-bbs-adrs-named-by-date-slug.md)).
ADRs 0001 to 0052 keep their four-digit numbers, assigned in authoring order and never
reused. A gap in them means that Git or an explicit archive holds a retired decision; it
is not an invitation to reconstruct the old argument in the living set.

## Decision-source integrity

Every accepted ADR identifies what selected the decision. When a human instruction or
approval selected it, include the raw source path and line plus an exact resolver
invocation that opens the original human message. Do not substitute a quotation,
paraphrase, model summary, or bare session identifier. When current technical evidence
determines the decision, label and cite that evidence without inventing human approval.

A missing, stale, ambiguous, or wrong-role source is an integrity defect: repair it when
found. When the source itself is gone, keep the quotation and say beside it that the source
is lost, how that was checked, and when. The ADR stays Accepted while the code still follows
it and nobody disputes it. In every other case return it to Proposed until a focused human
invocation resolves it.

## When to write an ADR vs. a constraint row

- **Constraint row** (in `../constraints.md`): an enforced invariant the
  codebase tests for. Lives close to verification evidence.
- **ADR** (here): a decision whose rationale needs preserving across time
  — what was considered, what was chosen, what consequences followed. ADRs
  may pair with a constraint row that locks the same decision in code; the
  ADR captures the *why* and the constraint row captures the *how to verify*.
