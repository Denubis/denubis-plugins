# How supervision and mail work

For somebody who changes the code. What a person types is in the [README](../README.md), and what a
session does is in the skills [`supervising-codex`](../skills/supervising-codex/SKILL.md) and
[`mail-between-sessions`](../skills/mail-between-sessions/SKILL.md).

## The parts

| Part | What it does |
|---|---|
| `supervision-daemon` | The service. It listens on a private Unix socket, and keeps its record in PostgreSQL and Antigravity's access tokens in memory only |
| `supervision-ctl` | The commands, for people and sessions. It uses the standard library only |
| `supervision-mcp` | The same operations as tools for Claude Code (`.mcp.json`) and Codex (`codex-mcp.json`) |
| `supervision-migrate` | Creates and upgrades the tables |
| `codexw` | Opens Codex by hand with a server of its own, so that the service can recognise and wake it |
| `hooks/`, `hooks.json` with `scripts/agy_hook.py` | Tell the service that a session starts, stops or asks for permission, and bring a session what waits for it |
| `hooks/mail-permission.py` | Lets a Claude Code session use the mail tools without a prompt, and refuses them to its sub-agents |
| `scripts/supervision_ctl.py` | `supervision-ctl` for a session that has the plugin but not the installed tools |
| `scripts/agy_approver_intake.py` | Runs the Antigravity approver, passes its answer on unchanged and reports it to the service |
| `scripts/tmux-send-guard` | Refuses to type into a pane that is not in the caller's window or runs no agent. The sender of the [Fable consultation](../skills/consulting-a-fable-advisor/SKILL.md) asks it first |
| `scripts/codex_supervisor.py` | The older monitor for one Codex pane. The service does not use it. It has [an installer for its own hooks](../skills/supervising-codex/hooks/README.md) |

## How each program connects

- **Claude Code** has a socket of its own for messages. While a supervisor may answer, the
  `PermissionRequest` hook waits for the answer.
- **Codex** is driven through `codex app-server` on a private socket: the service starts one for each
  worker, and `codexw` for a window that a person opens.
- **Antigravity** has no tools from this plugin
  ([the decision](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-06-bbs-any-to-any-supervision-core.md)):
  `supervision-ctl` works inside its sandbox and brings the address and token of its server with it.
  The service reads the screen of an Antigravity pane for two things only: an open approval dialog
  and a required sign-in.

## Where to look in the supervision package

| Question | Modules in `src/denubis_supervision` |
|---|---|
| Where does a socket request go? | [`daemon`](../src/denubis_supervision/daemon.py) accepts connections. [`protocol`](../src/denubis_supervision/protocol.py) decodes requests and encodes replies. [`service`](../src/denubis_supervision/service.py) assembles the components and routes each request. [`callers`](../src/denubis_supervision/callers.py) identifies the session. [`mail_caller`](../src/denubis_supervision/mail_caller.py) finds the agent program that a process runs under. |
| Which operations and timeouts do clients share? | [`requests`](../src/denubis_supervision/requests.py) holds the operation table, and [`operation`](../src/denubis_supervision/operation.py) defines what a row can say. [`cli`](../src/denubis_supervision/cli.py) parses commands. [`mcp_server`](../src/denubis_supervision/mcp_server.py) exposes tools. [`client`](../src/denubis_supervision/client.py) calls the daemon, sends a message once more when no answer comes, and confirms mail that was read. [`inspection`](../src/denubis_supervision/inspection.py) renders terminal output. |
| Who owns a process? | [`build`](../src/denubis_supervision/build.py) creates the daemon's shared resources. [`process_owner`](../src/denubis_supervision/process_owner.py) tracks process groups and cleans them up. [`processes`](../src/denubis_supervision/processes.py) reads processes from `/proc` and finds the agent program in a pane. [`health`](../src/denubis_supervision/health.py) checks the installation and sweeps stale groups. |
| Which session and worker does a pane represent? | [`tmux`](../src/denubis_supervision/tmux.py) checks pane identity and launch policy. [`sessions`](../src/denubis_supervision/sessions.py) registers and expires presences. [`binding`](../src/denubis_supervision/binding.py) manages links, grants and restarts. [`workers`](../src/denubis_supervision/workers.py) launches, controls and retires workers. |
| What can a supervisor see or send? | [`listing`](../src/denubis_supervision/listing.py) assembles worker lists, inspections and tails. [`session_messages`](../src/denubis_supervision/session_messages.py) handles voice messages and replies. [`agy_transcript`](../src/denubis_supervision/agy_transcript.py) reads Antigravity history and tells a sub-agent's conversation from a session's. |
| What creates a wake? | [`event_keys`](../src/denubis_supervision/event_keys.py) defines stored keys and routes. [`events`](../src/denubis_supervision/events.py) records events and notifies waiters. [`delivery`](../src/denubis_supervision/delivery.py) tells each session what its sources, events and mail, have waiting, one text at a time, and serialises retries and acknowledgements. [`wake`](../src/denubis_supervision/wake.py) formats messages. |
| How does one session write to another? | [`mail`](../src/denubis_supervision/mail.py) answers the requests of mail and is the source of its pings. [`mail_groups`](../src/denubis_supervision/mail_groups.py) finds the sessions of a project, a list or all. [`mail_store`](../src/denubis_supervision/mail_store.py) keeps messages, answers, lists and what each session was told. [`mail_overview`](../src/denubis_supervision/mail_overview.py) decides how a message stands, for `mail` and `mail show`. [`mail_text`](../src/denubis_supervision/mail_text.py) words the notices of mail and checks what a sender may write. [`mail_view`](../src/denubis_supervision/mail_view.py) shows mail to the human as text. |
| Who can answer a request? | [`pending_requests`](../src/denubis_supervision/pending_requests.py) checks ownership and evidence. [`grants`](../src/denubis_supervision/grants.py) validates authority and paths. [`approvals`](../src/denubis_supervision/approvals.py) routes answers and records decisions. [`permission_holds`](../src/denubis_supervision/permission_holds.py) waits for Claude answers. [`agy_dialogs`](../src/denubis_supervision/agy_dialogs.py) watches Antigravity dialogs. |
| How does a review finish? | [`dispatches`](../src/denubis_supervision/dispatches.py) records dispatches, returns and decisions. [`review_gate`](../src/denubis_supervision/review_gate.py) verifies manifests and writes escalation tickets. [`review_runs`](../src/denubis_supervision/review_runs.py) manages runs and results. [`review_pass`](../src/denubis_supervision/review_pass.py) executes reviewers and verifies quotations. [`review_staging`](../src/denubis_supervision/review_staging.py) selects and copies files. |
| Where do records live? | [`store`](../src/denubis_supervision/store.py) defines the storage protocol. [`store_memory`](../src/denubis_supervision/store_memory.py) and [`store_postgres`](../src/denubis_supervision/store_postgres.py) implement it. [`postgres_addresses`](../src/denubis_supervision/postgres_addresses.py) gives each conversation its address in PostgreSQL. [`schema`](../src/denubis_supervision/schema.py) owns the database definitions. [`migrate`](../src/denubis_supervision/migrate.py) applies migrations. [`retention`](../src/denubis_supervision/retention.py) deletes old events and closed mail, and ends unused addresses. |
| How do the harnesses connect? | [`adapters/base`](../src/denubis_supervision/adapters/base.py) defines capabilities and results. [`adapters/claude`](../src/denubis_supervision/adapters/claude.py) sends socket messages and coordinates held permissions. [`adapters/agy`](../src/denubis_supervision/adapters/agy.py) talks to the language server. [`adapters/agy_approvals`](../src/denubis_supervision/adapters/agy_approvals.py) tracks calls. [`adapters/agy_input_guard`](../src/denubis_supervision/adapters/agy_input_guard.py) checks the pane before input. |
| How does a Codex worker start? | [`codexw`](../src/denubis_supervision/codexw.py) opens a Codex session by hand. [`codex_defaults`](../src/denubis_supervision/codex_defaults.py) selects model and effort. [`adapters/codex_launch`](../src/denubis_supervision/adapters/codex_launch.py) starts the server and worker. [`adapters/codex`](../src/denubis_supervision/adapters/codex.py) handles turns, control and quota. [`legacy_classifier`](../src/denubis_supervision/legacy_classifier.py) recognises legacy screens. |
| How does Codex report and answer requests? | [`adapters/codex_connection`](../src/denubis_supervision/adapters/codex_connection.py) implements WebSocket and RPC. [`adapters/codex_watcher`](../src/denubis_supervision/adapters/codex_watcher.py) follows the socket across reconnects. [`adapters/codex_threads`](../src/denubis_supervision/adapters/codex_threads.py) checks ancestry. [`adapters/codex_approvals`](../src/denubis_supervision/adapters/codex_approvals.py) handles decisions and replies. [`adapters/codex_paths`](../src/denubis_supervision/adapters/codex_paths.py) resolves command and file targets. |

`service` and its parts are built in one place, `build_service(socket_path, store)` in `build`, so that
the adapters, the reviews and the service share one process owner and one tmux controller. Tests
build it the same way.

A review reads a copy. `review_staging` copies the files that Git does not ignore, and those that the
supervisor confirmed, into a new repository without commits, and keeps the way back to confirmed files
from elsewhere. It walks a folder without ignore rules only if Git says that it is in no repository
and neither the folder nor a parent has a `.git` that is more than an empty directory. If Git cannot
answer, the review stops before a file is copied.

## Which session a pane belongs to

A pane belongs to one session at a time. An interactive session that starts or resumes there replaces
the old one, whose links and running reviews then end. `/clear` does the same, because a new
conversation begins. If the service was stopped at that moment, it finds out when the session next
runs `supervision-ctl` or ends a turn. Antigravity does not say why a conversation began. If the
service cannot tell a clear from a sub-agent, it starts no turn in that session until a turn ends
there.

A moved pane gets a new registration in its window. The session keeps its address and is told of its
mail there. A reviewer's pane is the exception: if it is moved, the review fails and the pane is closed.

These register a session:

- its start, resume or clear, and in Claude Code and Codex also a compaction;
- every `supervision-ctl` command that it runs, except `workers`, `doctor` and those of mail;
- the tools `supervision_spawn` and `supervision_bind`.

A `claude -p` or `codex exec` run inside a session is not registered and does not take its pane. If it,
or a sub-agent of Codex or Antigravity, uses a supervision command, it acts for the session that owns
the pane. The supervisor of that session also receives the permission requests of a `claude -p` run. A
conversation that began as `codex exec` and is resumed interactively is not registered until it runs
`supervision-ctl register`. Another agent program started from a session's own shell, such as `codexw`
in Claude Code, is refused the pane.

Windows opened with plain `codex` share one background server, and whatever that server starts names
the pane of the first window. So the service cannot tell them apart and refuses them all. `codexw` and
`codex --no-daemon` are registered as usual.

For mail, the service does not believe what a caller says of itself: it looks for the agent program
above the calling process. If there is none and the process has a terminal, the caller is the human.
Without a terminal, as in cron or tmux's `run-shell`, it is refused.

## How a wake is delivered

Each session has one queue. The events of its workers come first, oldest first, and then its mail as
one text. A stop hook can take several at once.

- **A busy Codex thread** is tried again after half a second, and then at up to four seconds. Its own
  stop speeds this up.
- **A failed push** is tried again after 1, 2, 4, 8 and 16 seconds, and then every 30. `doctor` lists
  it in `wake_failures` while it still matters.
- **A Codex turn whose start is not confirmed** is looked for three times in about eight seconds
  before the text is sent again. So a wake can come twice, under the same event or message id.
- **A wake that a stop hook takes** is marked before the answer is written: if the hook gives up in
  that moment, the wake is lost. Mail is marked afterwards: it can come twice and is not lost.
- **Mail waits while a Codex server shows a second conversation of a person,** as it does for about a
  minute after `/clear`. Otherwise it could reach the cleared one.

`supervision-ctl mail send` names the message itself and asks once more when no answer comes, so
nothing is stored twice. `mail read` marks what it printed only after the client has confirmed it.

## How a permission request is answered

What a supervisor does with a request is in the
[skill](../skills/supervising-codex/SKILL.md#uniform-single-wake-turn-supervision-loop). This is what
the service does.

**Grants.** An answer needs a grant on that link: a task, a folder, an end in the future, and a
supervisor of another program than the worker. The service resolves symbolic links and compares paths
with the folder of the grant, `/tmp`, `/var/tmp` and the system's temporary folder. For Codex these are
the folder of the command and the targets of a file change, for Claude Code the targets of the tool and
the working folder of Bash, and for Antigravity the target in the tool's arguments. A path in the text
of a command refuses nothing.

**Claude Code.** The hook holds the request for up to 280 seconds. It ends sooner when that call
finishes, or when Claude Code stops the hook, as it does on a No in the pane. After a Yes in the pane
the request stays listed until the call finishes, and a supervisor's answer changes nothing. To know
that a call has finished, the hook reports each one with a digest of the agent, tool and input, and no
text. The oldest waiting request with that digest ends. The report is not stored and wakes nobody.

**Codex.** One [watcher](../src/denubis_supervision/adapters/codex_watcher.py) for each worker follows
its server and offers each request once, on the link that owns it. A second link does not take the
requests over. A link that is made after that one has ended gets those that still wait. A worker without a server
of its own gets a wake from each hook instead.

A request from a helper thread counts as the worker's own when Codex's
[thread records](../src/denubis_supervision/adapters/codex_threads.py) show that the helper descends
from the worker, at any depth. Otherwise it is offered once as `unverified` and cannot be approved.
The end of a helper's turn is kept in the history and wakes nobody. Codex does not send a helper's
open request again after a reconnection, so it is then marked `not_visible`. After a restart of the
service it is not known at all.

When the watcher loses its server, the supervisor gets one `lost_sight` wake, and the service tries
again in the background. `inspect` and `tail` try at once.

**Antigravity.** The approver runs first. If it said `auto_approve` and a dialog appears all the same,
the service answers the dialog. Of the rest, only an explicit `force_ask` wakes the supervisor without
a dialog, after three seconds. Otherwise the request is listed once the dialog is seen. Each call has a
key of its own, so a late answer cannot reach a newer call with the same id.

## What the record keeps

The service clears the record when it starts and every hour after that. A step that fails is logged and
tried again an hour later, and the others go on.

- An event is deleted seven days after its link was retired or its session ended. The results that
  `review-result` reads and the log of approvals stay.
- A message is deleted seven days after it closed for its last recipient. Unread mail and unanswered
  questions stay.
- The address of a conversation that has not run for 30 days ends, and its mail closes. An open
  session counts as running, however long it has been idle. A conversation that is resumed later gets
  its address back, and the mail that closed meanwhile stays closed.

Of a session without a supervisor only stops and errors are stored, without their text, because
`wait_presence_event` returns them. If one step of a repair refuses to stop a process, `owner_records`
keeps it, so that the next repair can try again.

## Requests for another program

Another program on this computer, such as a voice bridge, can use five requests that have no command
and no tool. It sends them with `SupervisionClient.call(method, params)` over the private socket. The
socket trusts everybody who is logged in as you and cannot tell whether a person speaks. A reviewer is
refused with `mandate_violation`.

**`send_presence_message(presence_id, content)`** writes to a running Antigravity session, which shows
it as a system message with the title `human:voice`. It returns `ok`, `presence_id`,
`conversation_id`, `delivery_mode`, `baseline_step_index` and `baseline_event_id`. The two baselines
are taken before it sends, and are `-1` and `null` when there is nothing yet. A session that is not
known or has ended gives `not_found`. `service_unavailable` means that the message was not confirmed.

**`wait_presence_event(presence_id=None, after_event_id=None, approval_fingerprint=None, timeout=25.0)`**
returns `timed_out`, `event`, `approval_fingerprint` and `approvals_changed`.

- With `baseline_event_id` as `after_event_id`, it returns the first stop or error after the message. A
  stop after which Antigravity goes on by itself does not count.
- With the fingerprint of `list_human_approvals`, it also returns when those requests change. `event`
  can then be `null`. A fingerprint alone, without a session, watches all sessions.
- Set the client's `io_timeout` to `timeout` and five seconds more.

**`read_presence_replies(presence_id, after_step_index=None, limit=10)`** reads the transcript of an
Antigravity session. It returns:

- `replies[]`: `step_index`, `created_at` and `content` of what the model said. With an
  `after_step_index` this is the first page after that step, and without one the last page. Both begin
  with the oldest;
- `messages[]`: the same with a `role`, `user` or `assistant`, and what the person said as well;
- `pending_questions[]`: `step_index` and `questions`, whatever the page. They can be there before a
  stop, so look also when a wait has timed out;
- `latest_step_index`, or `-1` without a transcript, and `latest_event_id`, from which to wait on;
- `truncated`, which is true if only Antigravity's shortened transcript exists;
- `presence_id` and `conversation_id`.

A last line that is still being written waits for the next read. A damaged transcript gives
`internal_error`. The answer can be up to 64 MiB.

**`list_human_approvals(presence_id=None)`** returns `approval_fingerprint` and `pending`, the requests
that a person has to answer: those of Antigravity that no supervisor answers, and those of Claude Code
and Codex workers that no grant covers. Each has `harness`, `presence_id`, `request_id`, `edge_id`,
`project`, `pane_id`, `tool_name`, `summary`, `command_or_path`, `approver_reason`, `age_seconds` and
`can_answer`. Use the same `presence_id` here and in the wait, or the fingerprints differ.

**`human_answer_approval(harness, presence_id, request_id, decision, reason=None)`** answers one of
them. Copy the three identifiers from the list. The decision is `accept` or `decline`. Set
`io_timeout` to 30 for Codex. `settled` is true when the answer is confirmed, and false with the status
`already_settled` when the request was closed before. If the answer cannot be confirmed, look at the
session, and do not send it again.

## Offers from teammates

Claude Code's "You should know" shows its offers above the prompt of the session that made them, also
in the pane of a teammate that nobody reads. The hook `hooks/supervisee-offers.py` brings such an offer
to the team's lead, with the teammate, pane, session id, model and folder
([the decision](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/0028-a-pane-sessions-you-should-know-offer-is-mail-to-its-supervisor.md)).
It runs in every session after each tool call, and acts only in one that leads a team. It finds the
teammates in `~/.claude/teams/` and their session ids in their transcripts. What it has forwarded is
remembered in `@ysk_forwarded` on the lead's pane. It stores nothing else.
