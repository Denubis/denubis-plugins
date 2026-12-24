# Mail, phase 2: one session writes to another

**Contract:** [the accepted design](../../design-plans/2026-12-24-mail-between-sessions.md). This plan adds what
the design leaves open and does not repeat it. **Tables and queries:** `schema.py`, `postgres_addresses.py`
and `mail_store.py`.
**Locks and indexes:** [schema-and-queries.md](schema-and-queries.md). **State:** [todo.md](todo.md),
[worklog.md](worklog.md).

## What each piece adds

| Piece | What it adds |
|---|---|
| 1. Tables | The record can hold mail |
| 2. Who is calling | The service can tell which session a process belongs to |
| 3. One address for one conversation | A session keeps its address when it is resumed in another pane or its pane moves to another window |
| 4. What the programs report | `/clear` gives the pane a new address and ends the old one, also when the service was down at that moment |
| 5. Mail in the service | The service can store, read, answer and withdraw mail |
| 6. Pings to idle sessions | Mail starts a turn in an idle session |
| 7. Pings at a stop and a start | Mail is told when a turn ends and when a session starts |
| 8. Clean-up | Addresses not used for 30 days end |
| 9. Tools, commands and skill | **Any session can write to any other, which is told and can answer** |
| 10. Live proof | Every pair of programs has asked and answered on real sessions |

All ten are built on the branch `mail` and go to `main` together after piece 10, with one restart of the
service. The migration runs at that restart, so no session registers between it and the code of piece 3.

This plan is phase 2: AC4, AC9 and AC10 belong to phases 3 and 4, which get plans of their own.

## Where it is built

- Branch `mail`, in a worktree of its own, on the last commit of the
  [supervision split](../2026-12-11-supervision-lifecycle-restructure-and-peer-review/outcome-4-restructure.md).
  "Where to look in the supervision package" in the plugin's README says which module owns what.
- Paths are under `plugins/denubis-external-agents/`, modules under `src/denubis_supervision/`. No module may
  pass the 1,000 lines of `tests/test_supervision_module_size.py`, and no new function may have a long parameter
  list (`tests/test_supervision_lint_rules.py`). A part is given what it needs when it is built, never the service.

| Work | Implementer | Starts after | Checker |
|---|---|---|---|
| Pieces 1 to 10, one at a time, because they share `sessions.py`, `delivery.py` and the hooks. Only piece 9 was built beside piece 4: it needs piece 5 and touches neither | A fresh worker for each (Opus at `high`), in that worktree | The piece before is accepted | A fresh Astra at `medium`, which reads the diff against the piece and runs only the narrowest check of what it doubts |
| Version, changelog; merge into local `main` | The coordinating session | 10 | The supervising session accepts the merge |
| Push, release with the one restart, removal of the worktree and branch | Brian says when | 10 | |

**Checks of every piece**, run by its implementer:

- `uv run --frozen --all-packages pytest -q tests/test_supervision_*.py tests/test_mail_*.py`: all pass, no
  fewer than before.
- The same with `DENUBIS_LIVE_TESTS=1` and `--all-extras` for the PostgreSQL tests of the piece: none skipped.
- `scripts/lint.sh` over the touched files.
- Each new test fails when the code it is for is taken out.

## Who proves each criterion

| Criterion | Piece | How |
|---|---|---|
| AC1, AC2 | 10 | Nine live pairs, idle and working |
| AC3 | 7 | The real service and hook, with `codex --no-daemon`, which has no socket. Piece 10 shows the idle half live |
| AC5 | 10 | Live: resume, moved window, compaction |
| AC6 | 10 | Live, with the stand-ins for `/clear` named there |
| AC7 | 7 | The real service on PostgreSQL, stopped and started with one message in each state |
| AC8 | 6, 7 | Piece 6: an answer pushes once, and the reply after it starts no turn. Piece 7: that reply is told once, at the next stop |
| AC11 | 8 | Rows with their times set back |
| AC12 | 9 | The permission hook's tests; the tool texts compared with the design; a start without mail prints nothing |
| AC13 | 5 | Requests to the service on PostgreSQL |

No human check is left inside phase 2. The design's trial covers what only Brian can judge or type.

## Open points, settled

"Seen" was read in source or records, or run. "Documented" is the program's own documentation.

| | Answer | Source |
|---|---|---|
| a | The calling process decides which session writes. The service looks among its parents for a live session's pane process, then for an app server in its own record of owned processes | Seen: `ProcessOwner` keeps number, start time and session of each app server it starts. `codexw` starts its app server inside the pane, so there the pane is found |
| b | A teammate in a pane of its own is allowed, like any session. The permission hook does not change | Documented: such a teammate is a separate Claude Code instance, and `agent_id` is for "the subagent or in-process teammate the hook fires in" ([hooks](https://code.claude.com/docs/en/hooks), read 24 December 2026). No recorded event was found |
| c | A new `processes.py` owns `/proc`. Piece 2 says what each caller needs | Seen: `mail_caller.py` and `process_owner.py` both parse `/proc/<pid>/stat` |
| d | Codex runs no Stop hook for a sub-agent. It does run one for `codex exec`, for a Codex that serves another program as a tool (`mcp`), and for a side chat that it stores. A Stop names its pane only when the first line of the transcript can be read and shows none of these | Seen, Codex 0.179.0: `run_turn_stop_hooks` in `core/src/hook_runtime.rs`; `SideChatStorage::Attached` in `tui/src/app_server_session.rs`. No stored side chat was found among this machine's transcripts |
| e | The start hook cannot supply the address. It gets neither the server's address nor its token; only commands that the agent runs do. The sender sees `later`, and the session is told at its next stop. Any `supervision-ctl` command, `mail read` included, registers both, and then it can be woken until Antigravity or the service restarts | Seen: no such variables in the hook at 1.5.25 and 1.6.3. Documented for commands in Antigravity's `conversations` skill |
| f | `CodexRpcClient.user_conversations()`: the loaded conversations whose `threadSource` is `user` or absent and that have no parent. The check before a ping and `codexw.py` both use it | Seen: `codexw.py` takes the last loaded conversation, whatever it is |
| g | See "Texts" | |
| h | The ping text stays. In phase 1's finished run each program answered rightly after one ping, and the looking around before that only read. Piece 10 prints what each session did before `mail_read` | Seen: phase 1's record |
| i | [schema-and-queries.md](schema-and-queries.md) | Seen: `tests/test_mail_store.py`, run on PostgreSQL 18.7 |

**Antigravity's sub-agents**, seen live with 1.6.4 on 25 December (piece 10): it runs its start and its stop hook for
their conversations. The row in `conversation_summaries.db` may come after the start hook: in three of four runs the
hook was heard first, by up to 0.9 seconds. So until there is a row the service treats the parent as unknown at a
start. A sub-agent's stop was heard about 22 seconds after its row in three runs, and not before its parent's turn
ended in the fourth. No stop before a row was seen, and Antigravity's documentation promises no order.

**Windows opened with plain `codex` have no mail.** They share one background server, which the first of them
starts. Seen in a trial with 0.179.0: the hooks and tools of every such window carry the first window's pane
number and stand below that window's program, or below no pane once it has closed. Nothing they are given names
their own window. The server's command line holds `--managed-daemon` (seen in 0.179.0 and 0.180.0), so the service
takes no pane from a caller below it (piece 2, step 6). `codexw` and `codex --no-daemon` stand inside their own
panes and have mail; AC3 is proved with the second.

## Texts

Beside each question that `mail_read` returns and that is still open, from `mail_text.how_to_answer`:

| Reader | Text | Size |
|---|---|---|
| Claude Code, Codex | `Answer with mail_send: reply_to "m-k3v7q2ab", a subject and a body.` | 67 characters |
| Antigravity, the human | `Answer with supervision-ctl mail send --reply-to m-k3v7q2ab --subject "..." --body-file FILE (- reads standard input).` | 118 characters |

Beside a read that could not hold all unread mail, in `more`: `2 more unread. Read them with mail_read.`, for
Antigravity and the human `supervision-ctl mail read`. The number in `left` alone does not say what it counts or what to do.

What the client tells a sender when a try got no answer:

| When | Text |
|---|---|
| The request was written twice, and neither was answered | `No answer came from the service, so m-k3v7q2ab may have been stored. Read it by that id before you send again: if it is there, it was.` |
| It was written twice, and the second was refused | `The first try got no answer, so m-k3v7q2ab may have been stored. Read it by that id before you send again: if it is there, it was. The second try was refused: <why>` |
| It was never written | `Nothing was sent. <what the client found>` |

What a request answers when it refuses, from `mail_text.py` as well:

| When | Text |
|---|---|
| The recipient's address has ended | `That conversation has ended.` |
| No such address, or its conversation is not known yet | `No session has the address ag-7h2kd53mzx. Look it up in the list of sessions.` |
| The recipient's or the caller's conversation is on a read-only review | `A conversation on a read-only review neither sends nor gets mail.` |
| `to` is `human` | `The human takes only replies. Put a question to them in your question queue.` |
| `to` is a group, until phase 4 | `Mail goes to one address. Groups are not available yet.` |
| The message is unknown, or not the caller's | `You have no message m-k3v7q2ab. Closed mail is deleted after 7 days.` |
| An answer to a withdrawn question | `m-k3v7q2ab was withdrawn: "<reason>"` |
| The caller is neither the human nor a registered session, its address has ended or has no known conversation yet, or another program runs in that session's pane | `This program has no mail address: above it the service finds neither an open agent session nor the human's terminal.` |
| The message id belongs to another sender | `That message id is in use. Send again.` |
| The caller runs in a window opened with plain `codex` | `Windows opened with plain codex share one server, so this one cannot be told from the others. Quit it and run: codexw resume` |
| No PostgreSQL | `Mail is unavailable: the service keeps no PostgreSQL record.` |

## Piece 1: tables

**For:** the rules that the database keeps whatever the code does.
**Files:** `schema.py` (the migration `add_mail`, grants, `TABLES`), `migrate.py`, new `mail_store.py`,
`store_postgres.py`, new `tests/test_mail_store.py`.

1. Begin with failing tests: each refusal by a `CHECK`; the fill, with two addresses on one conversation; each
   race marked * in [schema-and-queries.md](schema-and-queries.md), asserting that the second transaction waited.
2. `MailStore` holds the queries, one method for each row of "The order of locks". `PostgresStore` gets one
   public `transaction()` for it. `store.py` and `store_memory.py` get no mail.
3. The migration is number 6. An upgrade grants the service's and the reader's role their privileges on the
   tables that it creates, and leaves the grants on older tables as they are.

## Piece 2: who is calling

**For:** no tool can name a wrong session, and phase 3 can recognise the human.
**Files:** new `processes.py`; `mail_caller.py`, `process_owner.py`, `daemon.py`, `requests.py`, `callers.py`;
their tests, new `tests/test_processes.py`, `tests/test_mail_calling_session.py` and
`tests/test_supervision_shared_codex.py`.

1. `processes.read_process(pid)` returns number, parent, group, session, state, terminal, start time and name, or
   None when the process has gone. It reports an exited process and raises when it cannot read. `with_command=True`
   adds the command line, which `process_owner.py` does without: it looks at every process again and again while it
   stops one, and the command line is read from the other process's memory.

   | Caller | Needs | Its own rule |
   |---|---|---|
   | `process_owner.py` | group, state, start time | Must see an exited leader. Keeps its `ps` fallback |
   | `mail_caller.py` | parent, session, terminal, start time, name, command | An exited or unreadable process makes the caller unknown |

2. `mail_caller.Caller.lineage` holds pairs of number and start time.
3. The daemon's request handler puts the number of the calling process (`SO_PEERCRED`) in a `ContextVar`, beside
   `caller_gone`. macOS does not give it, so mail is refused there and supervision goes on as before.
4. `Callers.calling_session()` finds the registration as point (a) says and changes nothing;
   `ProcessOwner.presence_of(pid, start_time)` answers the second half, also for a server that outlived the service
   that started it. The session's program must be the nearest agent program among the parents. The record has no
   start time for a pane's process, so tmux must still name that process for the pane, and the process must stand
   below the pane's tmux server. The window is not compared: a pane that moved to another one is the same session.

   | Program | What stands above its hooks, tool server and commands | Found by |
   |---|---|---|
   | Claude Code, Antigravity | The program, in its pane | The pane |
   | `codexw`, `codex --no-daemon` | Codex's server, inside the pane | The pane |
   | Codex started by the service | The app server, outside the pane | `presence_of` |
   | Plain `codex` | The server that all such windows share | Never (step 6) |

5. `Caller.CALLING_PROCESS`, new in `requests.py`, calls it first. When it finds no session, or another program is
   nearer, the request is refused and nothing was registered. Only then, for Antigravity: if the conversation that
   the command reports is the registered one, that registration gets the command's server address and token. If it
   is another one, as in a sub-agent's shell, the request goes on as the pane's session and refreshes nothing.
   `process_raw_line` in `daemon.py`, which keeps the token, follows the same rule. A mail request never changes a
   conversation, a pane or an address.
6. A process whose command line holds both `app-server` and `--managed-daemon`, anywhere above the caller, means
   a window opened with plain `codex`. `calling_session()` then finds nothing, and every request that names the
   caller by pane, conversation or `registration`, a registration included, is refused with the text for it. Without
   this a second such window takes over the first one's registration, or ends the registration and links of another
   program that runs in that pane by then. The conversation counts because a stop hook that cannot read its
   transcript names nothing else.

First tests: a nested program that reports another conversation leaves the pane's registration as it was; the
start hook of a second plain `codex` window leaves the registration of the pane that it names as it was, and
its tools are refused with the text; a process below a pane; below an app server that the service started; below a
server that is neither (refused); `codex exec` in a Claude pane (refused); a reused number (refused).
`codex exec` in a Codex session's pane writes as that session, as a sub-agent's shell does.

## Piece 3: one address for one conversation

**For:** the service's half of AC5 and AC6.
**Files:** `sessions.py`, `callers.py`, `store.py`, `store_postgres.py`, `store_memory.py`, new
`postgres_addresses.py`, `dispatches.py`, `workers.py` (`handle_new_session`), `schema.py` (`_ADD_MAIL`), `cli.py`;
new `tests/test_mail_addresses.py`, on both stores.

1. A registration with a known conversation gets that conversation's address, in any pane or window, and clears
   its `ended_at`. Only an unknown conversation makes a new address. No request can name an address. A command
   that names no conversation counts as the pane's session, also after the pane moved to another window.
   `supervision-ctl` names the conversation of the shell it runs in, for all three programs, because the
   registration of its pane may have ended before the command comes. The migration points every open
   registration with a known conversation at that conversation's address.
2. A registration without a conversation gets an address that nobody can see or write to. When the
   conversation is learnt, from a hook or from a worker's first turn, this address becomes the conversation's. If
   the conversation has one already, the registration takes that one and the first one ends. The links are safe:
   they refer to the registration, not to its address. An address that never learns a conversation ends after 30
   days, like any other (piece 8).
3. `Callers.register_presence`, which handles the request, takes `source`: `startup`, `resume`, `clear`,
   `compact`, `fork` or none. `clear` ends the address of the pane's previous conversation, if `calling_session()`
   finds that pane's registration. `Sessions` is told only which registration was cleared. Every other source,
   and a `clear` from elsewhere, only replaces the registration. The address ends also when another pane has the
   same conversation open, because a quit program leaves its pane registered and must not keep the address alive.
   A session that does run in the other pane takes it back when it next registers.
4. `Workers.handle_new_session` keeps the registration, and with it link, grant and dispatches, for all three
   programs. It ends the old address. `begin_conversation` then leaves the registration as that of a worker just
   started: the pane's new process, the folder of the `new`, and no conversation or server address of the ended
   process. Only Codex tells which conversation it began, and keeps its server. For the others the registration
   gets an address that nobody can see, and the start hook of the new program completes it.
5. Ending an address only sets `ended_at` here. Piece 5 adds the closing of its mail in the same transaction.
   `Sessions._leave_address` is the one place that ends an address.

First tests: resumed in another window; two panes on one conversation; `clear` against `startup`; a `clear`
that names another pane (no address ends); `new`.

## Piece 4: what the programs report

**For:** the hooks' half of AC5 and AC6.
**Files:** `hooks/supervision-claude.py`, `hooks/supervision-codex.py`, `scripts/agy_hook.py`, `tmux.py`,
`cli.py`, `callers.py`, `sessions.py`, `events.py`, `store.py` and both stores' addresses, `process_owner.py`,
`agy_transcript.py`, `build.py`, `adapters/agy.py`, `adapters/codex_connection.py`, `codexw.py`; the hooks' tests,
new `tests/test_mail_hooks.py` and `tests/test_mail_antigravity_hooks.py`.

1. The start hooks of Claude and Codex pass on `source`, which both programs give in the same five words.
2. Their Stop hooks send what the start hook sends, without `source`, in one field `registration`. If the pane's
   registered conversation is another one, `Callers.take_missed_clear` first registers this one through
   `Callers.register_presence` with `source` `clear`: that is a clear the service missed. It does so only for a
   process that `calling_session()` finds in that pane, and not for a conversation whose address has ended: Codex's
   server completes a turn that ran when its window was given a `new`, and that late stop must not take the pane
   back. So a conversation that was cleared, and resumed while the service was down, is registered at its next
   start. Otherwise the event is handled as today. The pane stands inside `registration`, because a `tmux_pane`
   beside it would record a stop from elsewhere on the pane's session. Below the server that windows opened with
   plain `codex` share, such a stop is refused.

   At its first stop, a conversation that was started, resumed or forked while the service was down looks the same
   as a clear. So the address before it ends and its open deliveries close. Resuming that conversation opens the
   address again.

   A `supervision-ctl` command registers the conversation of its shell by the same rules, for all three programs, so
   one that runs before the first stop finds the missed clear. If its conversation has ended, as in a shell that
   outlived a clear, nothing is registered and the command acts for the pane's session. A command from outside the
   pane registers its conversation and ends no address.

   A program that runs inside another agent's session does not register that session's pane, with a command or
   otherwise (`Caller.started_inside`): it is refused, and must be started in a pane of its own. Only `codexw` in the
   shell of a Codex session is not seen, because the parents of its request are those of that session's own hooks.
3. `tmux.codex_session(transcript)` replaces `is_codex_child`, for both hooks and `cli.py`. It reads `source` and
   `thread_source` on the transcript's first line:

   | Answer | When | Start hook | Stop hook |
   |---|---|---|---|
   | `pane` | Neither of the next two | Registers | Names its pane |
   | `other` | `source` is `exec`, `mcp` or a sub-agent, or `thread_source` is neither absent nor `user` | Does nothing | Names no pane |
   | `unknown` | The line cannot be read | Registers, as now | Names no pane |

   Under an app server that the service started, a hook's environment has no pane. With the answer `pane` both
   hooks then send an empty one, and the service takes the pane and the server's address of the registration that
   `calling_session()` finds. The server's owner record then names the new registration, also when an earlier
   service started it (`ProcessOwner.assign_socket`): a clean-up stops a server whose session has ended.

4. Antigravity gives no source, and its Stop hook sends `registration` too. For a conversation that is not the
   pane's registered one, the service asks `agy_transcript.parent_of(conversation)`, which reads
   `parent_conversation_id` in `~/.gemini/antigravity-cli/conversation_summaries.db`, opened read-only. An empty
   value means no parent. A database that is locked or has another shape is as good as none:

   | Answer | At a start | At a stop |
   |---|---|---|
   | No parent | Counts as a clear | Counts as a clear |
   | A parent | It is a sub-agent's. Nothing changes, and a pane without a registration gets none | The stop is refused. It is not recorded on the pane's session, whose waiting wakes and mail it would take |
   | No row, or no such file | A live registration keeps its conversation. One that has none yet takes this one, and so does a pane without a registration | Counts as a clear |

   What a stop counts as a clear follows the rules of step 2. So does a command whose conversation has ended. Any
   other command follows the column for a start.

   After an unknown start in a pane that kept its registration, `has_push_wake_endpoint` is false for it until
   the next stop in that pane, because a ping could reach a conversation that was cleared. The stop of a
   sub-agent answers only for its own conversation. Wakes that came in the meantime are then pushed, unless the
   stop told them. The service remembers this in memory (`Events.hold_pushes`): after a restart it has no token
   either, and cannot ping.
5. An Antigravity start without an address clears the recorded one, which belonged to an earlier process, and
   the token in memory with it. `update_presence` keeps an old value where the new one is null, unless `forget`
   names it: here `forget=("endpoint_addr",)`. A command may lack the address and clears nothing.
6. `user_conversations()` as in point (f), and `codexw.py` uses it.

First tests: a recorded hook input of each program for each source; a clear found at Stop, and the same Stop
from a process outside that pane (no address ends); each cell of the two tables; a supervision event for a pane
after an unknown start (no ping, told at the stop).

## Piece 5: mail in the service

**For:** AC13, and the default that AC8 needs.
**Files:** new `mail.py`; `requests.py`, `mail_text.py`, `sessions.py`, `service.py` (only to make `Mail`), the
wire contract; new `tests/test_mail_requests.py`. For the ending of an address `mail_store.py`,
`postgres_addresses.py` and the stores; for `mail_sessions` `processes.py`, `mail_caller.py`, `adapters/base.py`
and `listing.py`.

| Row of `OPERATIONS` | Takes | Gives |
|---|---|---|
| `mail_sessions` | nothing | `address`; `sessions`: `address`, `program`, `project`, `window`, `title`, `can_wake`, `state` |
| `send_mail` | `message_id`, made by the client; `to` or `reply_to`; `subject`, `body`; optional `wants_answer` (false), `wake` | `message_id`; `recipients`: `waking` or `later` for each address, as it stands at that moment |
| `read_mail` | optional `message_id` | `messages`, `left`, `to_answer`, `awaiting_answer`; `more`, a sentence, when `left` is not 0 |
| `confirm_mail` | `message_ids` | `confirmed`, a number |
| `withdraw_mail` | `message_id`, `reason` | `message`, as `read_mail` shows it; `recipients`: for each address `withdrawn` if it had not read the message, else `read`, `answered` or `ended`. The record keeps `withdrawn` for a question that was read and not answered |

All have `caller=Caller.CALLING_PROCESS`. Tools and commands come with piece 9. `mail_sessions` has
`arguments="caller"`, the others `pass_caller=True`. `reviewer_allowed` stays false, which refuses them to a worker
on a read-only review. Without PostgreSQL there is no `Mail`, and `service.mail` refuses all five.

- `window` is `<session>:<index>`, as a person sees it, and `title` the pane's title, on one line and at most as long
  as a subject. `TmuxController.places` asks tmux once for all panes. Both are left out where it does not answer in time.
- `state` is what each adapter's `check_presence` reports: `running`, `idle`, `waiting` or `unknown`. The sessions
  are asked side by side, and one that does not answer within 2 seconds is `unknown`. Antigravity is not asked,
  because its answer holds no state and costs a process without a time limit.
- `mail_sessions` leaves out conversations on a review and panes whose program has been quit. A quit program
  leaves its pane registered, so a new `processes.programs_below(pane_pids)` decides, for `waking` as well. A
  conversation that is open in two panes is listed once, with the pane that a ping would go to.
- A message in `messages` has `message_id`, `from`, `sent_at`, `subject`, `body`, and in `standing` the design's
  standing sentence; an answer also `reply_to`, an open question `how_to_answer`, a withdrawn one its reason in
  `withdrawn`. Subject and body stay as they were written: the sender's words and the service's are in different
  fields. Only inside a sentence of the service does text from a request lose its brackets and quotation marks.
- Every request is refused with `NO_ADDRESS` unless `MailStore.session` finds the caller's registration with an
  address that has not ended and whose conversation is known. A conversation on a review has no mail in any of
  its panes: `MailStore.session` refuses the second pane with `ON_REVIEW`, by the statement that `sessions` and
  `send` use.
- Whether the recipient is on a review is asked inside `send`, after `stored`: so it covers replies, and a second
  try is still answered from its message.
- An address ends in one place: `Addresses.end`, which on PostgreSQL is `MailStore.end` and closes its mail in the
  same transaction. It returns the askers, and `Sessions._leave_address` hands them back for piece 6.
- Without `wake`, a message wakes, except a reply that did not close a question. A reply to a message that
  wanted no answer closes nothing: that message stays unread if it was.
- An answer to a withdrawn question is refused, also when the question had been answered before.
- `waking` needs a message that wakes and a registration whose program still runs and for which
  `has_push_wake_endpoint` holds. When two panes have one conversation open, the ping goes to the one seen last
  that can be woken.
- `check_subject`, `check_body` and a check for an empty reason run before `MailStore` is called. The database
  refuses the same, but PostgreSQL's own log then quotes the refused row.
- A repeated id is answered from the stored message only to its own sender, and also when the recipient has
  ended since. The second request is not compared with the message. One that is itself malformed, or addressed
  to `human` or a group, is refused before the record is asked; no client changes a message under one id.

First tests: one for each refusal; an answer, a second answer, an answer to a withdrawn question; a reply to an
unread message that wanted no answer; a send repeated with its id, also after the recipient has ended; more
than 32 KiB unread, and 70 messages without a body; a read that is never confirmed.

## Piece 6: pings to idle sessions

**For:** AC8, and what AC1 needs.
**Files:** `delivery.py`, `events.py`, `mail.py`, `mail_store.py`, `schema.py`, `sessions.py`, `service.py`,
`adapters/claude.py`, `adapters/codex.py`; new `tests/test_mail_delivery.py`.

1. `WakeDelivery` has a list of sources and knows neither events nor mail. Queue, threads, retries, busy handling
   and lock are single, for each registration. One attempt for a session (`drain`) asks a source only when
   everything of the one before it was tried, so a fault in mail holds back no supervision. `EventSource` in
   `events.py` is the first and holds what the queue knew of events; `MailSource` in `mail.py` is the second.
   Without PostgreSQL there is no second. Once the service is stopping no push begins.

   | `Source` in `delivery.py` | Does |
   |---|---|
   | `waiting(owner)` | What a push would tell this registration now, oldest first, each under an id for retries, logs and `doctor` |
   | `prepare(owner, item)` | Looks again at the moment of the push. Gives a `Telling`, or `skip` or `defer` |
   | `push(presence, telling)` | Gives the text to the program |
   | `taken(owner, told, deadline)` | Records that exactly `telling.told` was told, after the program took it. Mail's record has the deadline of a hook that it is written in |
   | `outstanding(owner)` | The ids for which a failure is still worth reporting. Changes nothing |

   A `Telling` is the `text`, how it begins in the conversation's history (`evidence`), and what is marked (`told`).
   At a stop supervision tells through `prepare_for_stop` and `claim_at_stop`; for mail see piece 7.
2. Mail pushes when `waiting` has a message that wakes and has not been announced, **or** `ended_questions`
   returns a row. The text names the oldest unannounced message and counts all unread ones, and all those
   counted are marked. So a ping also tells of the quiet ones, which are then not told again at the next stop. For
   `ended_questions` the text is `no_answer`, one line for each. `MailStore.untold` returns both, and `mark_told`
   takes back what was told. The sender's program stands in `participants`. The project is that of the sender's
   latest registration, and is left out of the text when the session has begun another conversation since.
3. Mail belongs to an address and a push to a pane. Of the panes with one conversation, the one that `waking` was
   said of is told. The source has nothing for another pane, and has the receiver of the right one look instead.
4. `MailSource.ping` asks for a look after the commit of a send that wakes. `Sessions` has the same callable, as
   `tell_of_mail`, for each asker of an address that ended, and for the address of a registration that ended while
   its address goes on: another pane may have the conversation, or the session moved to another window. If the look
   for a pane fails, nobody gets an error, since what there is to tell is stored: the sender sees `later`, and
   every session is looked at as soon as it can be.
5. After an uncertain Codex push, `_confirmed` looks for the evidence of the text that was pushed, and what that
   text told is marked. More may have come since the text was made, so the queue then looks again at once.
6. Mail reaches Codex through `CodexAdapter.wake_alone`: `user_conversations()` must show the recorded
   conversation and no other. Otherwise there is no ping, and it is tried again with the delays of a refusal, up to
   30 seconds. The next hook alone would not do: Codex keeps a cleared conversation loaded for 60 seconds after its
   window let go of it, and an idle session has no next hook. A supervision wake is not held back by this.
7. Claude's `wake` puts nothing before a text. Nothing read the `[dispatch=<uuid>] ` that stood there; `send` and
   `steer` keep theirs.
8. `ClaudeAdapter` writes only to the socket of the registration. The fallback to the service's own environment
   could have sent one session's mail to another.
9. An idle session runs nothing when its pane is moved to another window, so the service follows the pane when it
   looks for it (`Sessions.registration_now`): the same tmux server, pane and process in another window is the
   same session. It gets a new registration there, with its address, its conversation and the way to reach it. The
   old registration ends as when the session registers itself there, so its links end and its mail is told through
   the new one. Two known limits. A push that is on its way during the move may be told twice, because the new
   registration has a queue of its own. And the hold on the pushes of an Antigravity session, set while the
   service cannot tell a clear from a sub-agent (piece 4), ends with the old registration, so mail may then start
   a turn in a conversation that was just cleared.

First tests: a stop between push and mark (one ping repeated); a busy Codex; two messages during one push; a
withdrawn question (no ping); an asker with no other mail whose question's recipient ends (one ping); a second
user conversation in the app server.

## Piece 7: pings at a stop and a start

**For:** AC3, AC7, and the second half of AC8.
**Files:** `delivery.py`, `daemon.py`, `events.py`, `callers.py`, `sessions.py`, `workers.py`, `mail.py`,
`mail_store.py`, `store_postgres.py`, `service.py`, the hooks of Claude and Codex; new
`tests/test_mail_stop_and_start.py`.

1. `collect` adds mail's text below supervision's, within the same deadline and size. The hook's answer keeps
   its form: `{"decision": "block", "reason": …}`, for Antigravity `{"decision": "continue", "reason": …}`.
   Supervision's texts are prepared first and claimed last, so that no wake is claimed and then lost while mail
   is looked for. A quarter of the time is kept for that claim: PostgreSQL ends mail's statements before it, also
   the one that records what was told before (`transaction(deadline)` gives each what is left when it begins), and
   tmux gets no longer either.
2. At a stop all mail is told that has not been announced, quiet mail too, and the questions that will get no
   answer. It is marked, so the stop of the turn that it causes has nothing to tell. Neither one session nor two
   can go round in circles, whatever a program does when a stop hook blocks twice. As for supervision, a stop
   during a compaction and an Antigravity stop with `continuationActive` tell nothing.
3. Mail is told and marked only when `Callers.speaks_for` says that the calling process runs in the session whose
   pane and conversation the hook names. That is asked once there is something to tell, because it costs a question
   to tmux. A stop whose input holds an `agent_id` is a helper's and is told no mail.
4. A `ContextVar` `after_reply` beside `caller_gone` holds what the request handler calls once it knows whether the
   reply was written. A reply that cannot be written, or that is an error, counts as not sent. Until then the
   source is `on_offer` in the receiver, so the queue does not ask it. Then the queue looks: it first records what
   was sent, and tries that again if it fails. A session never misses such a text. It may hear it twice when the
   service ends between the reply and the record.
5. A registration that names a `source` other than `clear` returns `mail_waiting`, the text of
   `mail_text.waiting_mail`, when there is any, and marks it in the same way. The start hooks of Claude and Codex
   print `{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": <mail_waiting>}}`, and
   nothing without it. A question that will get no answer is told at the next stop.
6. A start makes worthless what the conversation was told before. So `announce_again` first counts all its open
   mail as not told, whoever reports the start: if no answer arrives, or the caller cannot be looked up, the next
   stop or ping tells it. The receiver holds this as `again` until it is recorded, within the hook's deadline or
   before the next look for mail. It takes the place of any record of what was told before, by a push or an answer
   on its way too. `Sessions` asks for the text before it lets any push begin, or a session resumed in the pane of
   another one would be told twice.
7. `announce_again` runs alone, and the next stop tells, in two cases: at an Antigravity start that names the
   conversation of its pane's session, and when a stop shows a conversation whose start the service missed. A later
   look that finds a question read but not announced uses `waiting_mail`. After a compaction of an Antigravity
   session nothing runs: the service cannot compact one, and no hook reports one.
8. `WakeDelivery.resume`, which `Events.resume_wakes` calls, has the queue of a session look, and that asks every
   source since piece 6. So a start of the service looks at mail as it does at events.
   `start_daemon_epoch` leaves out the supervisors to which it sends a restart event; the attempt that
   delivers that event asks about their mail.

First tests: the hook's connection closed before the reply; a stop during a push; the service stopped and started
with one message in each state; a linked supervisor with waiting mail, which gets both after a restart; a start
and a stop from a process outside the pane they name (no text, nothing marked); a reply that nobody asked for,
told once at the next stop; a Codex session without a socket.

## Piece 8: clean-up

**For:** AC11.
**Files:** `retention.py`, `mail_store.py`, `sessions.py`, `processes.py`; `tests/test_mail_retention.py`.

`RecordCleaner`, at the start of the service and each hour, takes three steps. A step that fails is one line in the
log and keeps no other from its work.

1. Delete old events, as before.
2. End the addresses that have not run for 30 days. First `note_running` refreshes `seen_at` for the addresses whose
   program still runs, or a session left open for a month would lose its address. If that fails, no address ends.
   Then `Sessions.end_addresses` ends those that `long_unused` returns, as a clear does. It holds the registration
   lock throughout, so a conversation that is resumed meanwhile waits and then takes its address back. After that
   it has the askers told, as at a clear.
3. Run `forget_closed` for 7 days.

Of the open registrations of an address, only the one seen last is refreshed, even when its program was quit and
another pane still runs the conversation. Supervision finds a conversation's session by `seen_at` and does not look
at programs, so refreshing the pane that runs would change which one it finds.

An address whose conversation is not known ends too. It has no mail, and it is opened again when its session names
a conversation.

## Piece 9: tools, commands and skill

**For:** AC12.
**Files:** `requests.py` (`tool` and `command` of four rows), `mcp_server.py`, `cli.py`, `client.py`,
`protocol.py`, `mail.py` and `mail_text.py` (`more`), the wire contract, new
`skills/mail-between-sessions/SKILL.md`, `README.md`, new `tests/test_mail_clients.py`.

- Tools `mail_sessions`, `mail_send`, `mail_read`, `mail_withdraw`; commands `mail sessions`, `send`, `read`,
  `withdraw`. The descriptions are the design's, but until phase 4 `mail_send` says "Write to another session."
  and `mail_sessions` leaves out "and named lists".
- `client.py` makes the message id. If the connection breaks after the request was written, or the service fails
  on the way (`internal_error`), it sends once more with the same id. After a whole reply to `read_mail` it sends
  `confirm_mail` with the ids it holds. The rows of `OPERATIONS` say which requests get this: `names_message` and
  `confirm_with`.
- The service refuses a body over 16 KiB. It reads at most 1 MiB of a request and then closes the connection, so its
  refusal of a longer one would not arrive. `client.py` refuses that one itself, in the words of `check_body`.
- `mail send` takes `--body TEXT` or `--body-file FILE`, where `-` is standard input. `Command.one_of` asks for
  exactly one of them, and of `--to` and `--reply-to`.
- A command's name may be two words, the first in `COMMAND_GROUPS`. With `as_tool` it prints what the tool gives.
- A worker on a read-only review is offered the tools and refused when it calls them. Its program asks for the tool
  list when it starts, before the supervisor has bound it, so the list cannot know of the review.
- The skill holds the channel table and the commands. Its listing line is the design's.

First tests: both clients against the real service, with the reply lost once; the texts and their sizes.

## Piece 10: live proof

**For:** AC1, AC2, AC5, AC6.
**Files:** new `tests/test_mail_live.py` with the cases, and `tests/mail_live_sessions.py`, which starts the
programs with the plugin's hooks, tools and skill and reads their transcripts. They use `_private_hub` and
`_observable_daemon` of `tests/test_supervision_live_matrix.py`. `tests/test_mail_ping_live.py`, phase 1's trial
with a made-up ping, goes. Sessions get their work in the first prompt, by mail or through the service's adapter;
nobody types into a terminal.

One session of each program waits with a random word that no other knows, and serves several cases. In the cases
of AC5 a correspondent writes to it: a pane that the service takes for a Claude session, where no model runs.

| Case | How | What it asserts |
|---|---|---|
| Nine pairs, idle | The asker is told what is wanted and not how: ask the other for its word, end the turn, say the word when it comes | The question starts a turn in the other session, and the answer, with the word, one in the asker. Each is told once |
| At work, each program | All three programs ask one session that runs a command of at least 30 seconds, which ends only when all have asked | The command finishes and its result is said. The pings come in that turn (Antigravity) or after its answer. No message is named first twice. Every asker gets the word |
| Resume, each program | End the program and start it with its resume option | The address, the unread message and the question read but not answered, all there before, are still there. The session is reminded, and answers when a message asks it to |
| Moved window, each program | `tmux join-pane` into the correspondent's window | The same without the reminder |
| Compaction, each program | Claude Code and Antigravity: `/compact` as the first prompt of the resumed conversation. Codex: its adapter's `compact` | As for resume |
| Clear, each program | Claude Code: `/clear` as the first prompt of the resumed conversation. Codex: `thread/start` with the source `clear`, as in phase 1. Antigravity gives a `/clear` in a first prompt to the model as words, so a stand-in: its stop hook with an id that has no row, run in its own shell | The pane has a new address. Mail to the old one is refused. The session waiting for an answer is told. Nothing reaches the cleared conversation |
| Codex, told twice in one turn | Its mail asks it to run a second command, and a message comes while that runs | The stop hook holds the one turn open twice, and the turn ends by itself |
| Antigravity's sub-agents | One session starts a sub-agent | The parent keeps its address and is told of mail afterwards. The test prints which hooks ran for the sub-agent, and when its row was written |
| `codex --no-daemon`, idle | A question from another session | `later`, and no new turn within 20 seconds |
| Two plain `codex` windows | The first starts the shared server, in a `CODEX_HOME` of the test's own. The second is asked to list the sessions | Neither is registered, the tool answers with the text about `codexw`, and a registration made for the first window's pane beforehand is still there |

Antigravity keeps its real home, where a plugin that is installed cannot be replaced or left out by a workspace. So
the skill stands in the workspace, and a `uv` first on the `PATH` of its pane has the installed plugin's hooks run
this checkout's scripts. The case of the sub-agents asserts that they did.

A stand-in runs in the session's own shell, or `calling_session()` would not find its pane. A resumed Antigravity
is first told to run `supervision-ctl register`, or nothing could wake it (open point e).

A live run that fails twice for a reason in the program, not in mail, is reported with its record, not repaired
by a change of the texts.

## What phase 2 leaves for phases 3 and 4

- **Phase 3** needs no migration: the row `human`, `withdrawn_by` and the caller check are there. It adds the
  commands `mail` and `mail show` and lets `CALLING_PROCESS` return the human.
- **Phase 4** needs none either: `audience`, `audience_name`, `mail_list_members` and its grants are there, and
  `send_mail` already locks and stores several recipients. It adds the groups to `to`, `mail_list`, and the
  design's full descriptions. `MailStore.send` refuses a message when one of its recipients has ended, so phase 4
  decides what a group does then. To a group with nobody in it, `send` stores nothing and answers with no recipients.

## What goes

One `/proc` parser of two; `is_codex_child`; the choice of the last loaded conversation in `codexw.py`; Claude's
fallback to the service's own socket; and the knowledge of events inside `WakeDelivery`, which moves to its source.

## Start

```text
/denubis-plan-and-execute:executing-an-implementation-plan docs/implementation-plans/2026-12-24-mail-between-sessions <the worktree>
```
