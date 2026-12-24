# ADR 2026-12-06-bbs-any-to-any-supervision-core — Any-to-any tmux supervision core with Antigravity promoted to first-class peer and Future Mail deferred

**Status:** Accepted (2026-12-06). Establishes the v1 `denubis-supervision` architecture
for `denubis-external-agents` and retires the October 2026 draft design and implementation
artefacts. Repoints ADRs
[0011](0011-same-family-sessions-use-native-infrastructure.md),
[0028](0028-a-pane-sessions-you-should-know-offer-is-mail-to-its-supervisor.md),
[0035](0035-adr-0013-stands-for-a-claude-worker-obviously-safe-dialogs-may-be-answered.md),
[0036](0036-the-claude-supervision-mode-is-project-neutral-and-charsheets-backlog-is-not-its-workload.md),
[0037](0037-claude-driver-is-a-sibling-script-over-shared-tooling-and-supervision-is-binding-based-for-any-harness-pair.md),
[0039](0039-supervision-is-per-instance-on-brians-command-over-named-panes-in-the-supervisors-window-and-nothing-re-arms.md),
[0040](0040-the-shared-supervision-library-is-an-installable-package-in-this-plugin-and-the-daemon-lives-in-the-private-repository.md),
[0041](0041-the-prompt-exchange-is-the-record-not-a-directory-telemetry-comes-from-hooks-and-askuserquestion-is-denied-with-questions-living-in-open-questions.md),
and
[2026-11-08-bbs-critiques-need-demonstrated-flaws](2026-11-08-bbs-critiques-need-demonstrated-flaws.md)
to this decision record. Amended 2026-12-24: a held Claude permission request ends only
for its own call.

## Authority evidence

Human rulings in Antigravity session `cc454af0-b088-4122-9481-3118d89c0cb9`
(`/home/brian/.gemini/antigravity-cli/brain/cc454af0-b088-4122-9481-3118d89c0cb9/.system_generated/logs/transcript.jsonl`):

- Line 1 (2026-12-03T23:57:57Z): goal is an any-to-any tmux supervision loop.
- Line 62 (2026-12-04T00:05:37Z): push past smug stops and catch rabbit holes.
- Line 66 (2026-12-04T00:12:17Z): shared local service hub from the start; `agy` is a first-class peer.
- Line 77 (2026-12-04T00:14:18Z): build supervision core first as shared bedrock for future mail.
- Line 94 (2026-12-04T00:18:08Z): full redesign allowed; turn-boundary `Stop` + `PermissionRequest` + on-demand check-in.
- Line 112 (2026-12-04T00:25:42Z): two-part split accepted; retire superseded drafts and worktrees.
- Line 177 (2026-12-04T02:27:13Z): catch review-fix epicycles; verify against plans rather than speculative edge-case armour.
- Line 184 (2026-12-04T02:29:21Z) and line 209 (2026-12-04T02:37:36Z): generalise as cross-model peer review / paper review transport and one-shot proposer/verifier `"go review this"` split.
- Line 215 (2026-12-04T02:41:57Z): expose `tail`/`inspect` via MCP/hub rather than hunting transcript files.
- Lines 219–220 (2026-12-04T02:42:39Z, 02:43:02Z): approval babysitting is core across harnesses.
- Line 346 (2026-12-06T03:23:26Z): design acceptance and authorisation to build implementation plan.

Exact raw-record resolvers:

```sh
sed -n '1p;62p;66p;77p;94p;112p;177p;184p;209p;215p;219p;220p;346p' /home/brian/.gemini/antigravity-cli/brain/cc454af0-b088-4122-9481-3118d89c0cb9/.system_generated/logs/transcript.jsonl
```

Brian approved this amendment in Antigravity transcript line 2264
(`USER_EXPLICIT`, `step_index` 2263, 2026-12-10T01:52:19Z):
“ok, hooks updated, you've bene restarted, please go get sol to do the work. those ADRs seem fine”

```sh
sed -n "2264p" /home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl
```

Earlier rulings select Option A (“And option A please.”, line 788), accept the
shared socket (line 800), require side-by-side panes and cleanup (line 921),
and approve `codexw` and durable open questions (line 1024). The approval and
dialog-check rulings are recorded in [ADR 0012](0012-approvals-answerable-from-the-surface-and-the-pane.md).

```sh
sed -n '788p;796p;800p;921p;1008p;1024p;1041p;1043p;1047p;1054p;1060p;1062p;1106p' /home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl
```

November 2026 Codex `0.163.0` live experiment record in Claude Code session
`f31135e5-0253-441f-8140-bdd86e8940bc`
(`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f31135e5-0253-441f-8140-bdd86e8940bc.jsonl`,
line 1776):

```sh
sed -n '1776p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f31135e5-0253-441f-8140-bdd86e8940bc.jsonl
```

Amendment of 24 December 2026, to the `claude` entry of decision 3. The end of any other
call of the session dropped a held permission request, so the supervisor's answer was refused.
Brian's words in Claude Code session `360d1dac-28fc-42b8-9d48-db649f5eaecf`:

- Line 26307 (2026-12-23T23:33:57Z, record `2239cbf5-3397-4793-9e52-fbaf52f32f68`): “right,
  go add supervision fixes because your agent approval commands are not showing up in the
  superbvision infra”
- Line 26819 (2026-12-23T23:39:04Z, record `ecc75551-ed2c-4529-8862-9442264236f2`), below a
  pasted report of the fault: “:( please fucking fix this as a priority.”

```sh
sed -n '26307p;26819p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl
```

Implemented in `plugins/denubis-external-agents/src/denubis_supervision/`.

## Context

Earlier October 2026 design notes explored cross-provider messaging and a standalone
supervision infrastructure split across multiple draft plans. Live experiments in November
2026 established concrete transport constraints for Codex and Claude Code, while
Antigravity (`agy 1.5.25`) matured with a multi-Language-Server `agentapi` surface capable
of full peer participation when launched with scrubbed `ANTIGRAVITY_*` environment
variables. Keeping fragmented October drafts beside the implemented `denubis_supervision`
package created conflicting authority and stale references.

### Preserved summary of the November 2026 Codex `0.163.0` live experiment

Scrubbed empirical summary preserved from the 2026-11-02 and 2026-11-03 live probe
(private `codex app-server`, CLI `0.163.0`, `gpt-6-luna` low, transcript locator
`f31135e5-0253-441f-8140-bdd86e8940bc` line 1776):

- **Passed behaviours:**
  - TUI attached to `--remote unix://SOCK -C DIR` opened a composer and exposed a thread
    ID before any turn.
  - Attaching after one turn rendered history with preserved settings (`low`, `on-request`,
    `workspace-write`).
  - First message into an empty thread via `turn/start` (without `thread/resume`) was
    accepted on both TUI-created and API-created threads and rendered in the TUI.
  - External `send`, draft preservation during send, busy refusal / `steer` / queued turn
    behaviour, disconnect survival, and single-action RPC `accept` approval with stale
    retry refusal all passed.
  - Claude inbox socket accepted posts from non-child processes; default priority arrived
    mid-turn while `"priority": "later"` held until turn end (and woke an idle session).
  - Hook post-back (2026-11-03): untrusted hooks stayed silent until approved via `/hooks`;
    trust applied to a loaded thread without restart; `PermissionRequest` fired mid-turn
    without altering pending RPC/TUI approval state; `session_id` matched the thread ID;
    stdin carried `session_id`, `cwd`, `model`, `transcript_path`, `turn_id` (plus
    `last_assistant_message`/`stop_hook_active` on `Stop` and `tool_name`/`tool_input` on
    `PermissionRequest`).
- **Observed failures and required client changes:**
  1. **Empty-thread attach failure (`FAIL`):** `thread/resume` and TUI `resume` both failed
     with `"no rollout found for thread id"`, causing the TUI to exit and close its pane.
     *Required fix:* `send` must never resume a thread with no rollout; `new` must respawn
     the TUI without a thread ID and diff the loaded thread list, refusing unless exactly
     one ID is new.
  2. **Compaction notification defect (`client defect`):** The pane compacted in ~2 s, but
     `thread/compacted` never arrived on `0.163.0`, causing a 180 s client timeout.
     *Required fix:* `compact` must confirm completion on the `contextCompaction` item
     followed by `turn/completed`.
  3. **Context meter sampling (`pass, weak`):** Context percentage matched in two narrow-band
     samples (`95% = 95%`), but fresh usage events were not schema-guaranteed.

## Decision

1. **Single v1 supervision core (`denubis_supervision`).** The any-to-any tmux
   hub uses the shared Unix socket in ADR 0040 and the `agent_record` Postgres
   schema (`participants`,
   `participant_presence`, `supervisor_instances`, `supervision_edges`,
   `approval_mandates`, `approval_audit`, `dispatches`, `returns`, `events`). Claude
   and Codex have MCP clients. Antigravity uses `supervision-ctl` over the local
   socket under `/tmp` and ships without an MCP server registration
   (`mcp_config.json`). The supervision package's only `capture-pane` call is
   the server-only Antigravity approval-dialog check in
   [the input guard](../../../plugins/denubis-external-agents/src/denubis_supervision/adapters/agy_input_guard.py).
2. **Antigravity as supervisor and worker.** Option A boots each Antigravity
   worker side by side with `tmux split-window -h -c <cwd>` and
   `agy --add-dir <cwd> --prompt-interactive`. Spawn and replacement scrub
   inherited `ANTIGRAVITY_*` variables, then bootstrap registration supplies the
   worker's own Language Server and RAM-only CSRF token for `agy agentapi`.
   Worker and reviewer panes split side by side and are retired through the hub.
3. **Explicit capability negotiation per harness:**
   - `codex`: full capability set over private Unix-socket WebSocket JSON-RPC, stripping
     queued-question tools from the model catalogue and incorporating all three `0.163.0`
     client fixes. `codexw` attaches hand-launched supervisors to a daemon-known
     private app-server socket so the hub can wake idle supervisors.
   - `claude`: `send`/`wake` via `$CLAUDE_CODE_MESSAGING_SOCKET` (`"priority": "later"`
     with unique `[dispatch=<id>]` prefix), `steer` (default priority), `interrupt`
     (`Escape`), `--disallowed-tools AskUserQuestion`, single-action `allow`/`deny` via
     held `PermissionRequest` hook. An unanswered request ends when its own call finishes,
     when Claude stops the hook, or when the hold runs out. The end of another call or of
     the turn, and a prompt closing in the pane, do not end it. Also
     `compact-nag` handover suppression on `Stop`, and explicit refusal of direct
     `compact` (`context = "unknown"`, directing a handover prompt).
   - `agy`: `send`, `wake`, `steer`, `interrupt`, `compact` and server-only
     `approve` through the guarded bridge in ADR 0012.
   - AC-13 halts on the third consecutive valid rejection. It writes a ticket in
     the project open-questions file, resolved via `git rev-parse --git-common-dir`
     for a linked worktree, and posts a pane notice. [ADR 0005](0005-questions-are-durable-tickets-in-notes.md)
     governs the ticket.
4. **Asynchronous cross-model `review-pass`.** Bind a different-harness reviewer
   to a review dispatch and persist the dispatch and verified return in Postgres.
   Stage a gitignore-filtered tree under `/tmp`. Explicit external-file and ignored
   includes require `--include-confirmed`. Run Codex with `-s read-only`, Claude with
   mutation, shell and agent tools disallowed, and Antigravity with `--settings`
   rules denying `write_file`, `edit_file`, `command` and `run_command`.
   Verify quote provenance against staged bytes, wake the receiving supervisor
   with the durable result, and tear down the ephemeral reviewer and staging tree.
5. **v1 Supervision Core vs. Future Mail Milestone split:** General asynchronous
   cross-session local mail, broadcast mailboxes, and persistent offline queues are
   deferred to a separate Future Mail Milestone. v1 owns synchronous, same-window,
   explicitly bound supervision edges, epicycle review gates, and asynchronous review passes.
   That milestone's design is accepted: [ADR 2026-12-24, mail](2026-12-24-bbs-mail-between-sessions.md).
   [ADR 2026-12-22](2026-12-22-bbs-explicit-cross-window-meta-supervisor.md) amends the
   same-window rule only for explicit requests to meta-supervise named windows.

## Consequences

- The superseded October 2026 draft design and implementation plans are deleted from
  `docs/`, and ADRs 0011, 0028, 0035, 0036, 0037, 0039, 0040, 0041, and 2026-11-08 point
  here for the living supervision architecture.
- Provider hook manifests are split into explicit `hooks/claude-hooks.json` and
  `hooks/codex-hooks.json` (retiring bare `hooks/hooks.json`), with stdlib-only fail-open
  (`<500 ms` connect) PEP 723 hook scripts.
- Living supervision documentation in
  [`plugins/denubis-external-agents/README.md`](../../../plugins/denubis-external-agents/README.md)
  tracks the implemented `denubis_supervision` boundary.
