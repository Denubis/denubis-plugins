# Mail, phase 2: one session writes to another

**Contract:** [the accepted design](../../design-plans/2026-12-24-mail-between-sessions.md). This plan adds what
the design leaves open and does not repeat it. **Tables, queries and locks:**
[schema-and-queries.md](schema-and-queries.md). **State:** [todo.md](todo.md), [worklog.md](worklog.md).

## What works after each piece

| Piece | What Brian can see afterwards |
|---|---|
| 1. Tables | Nothing new. The record can hold mail |
| 2. Who is calling | Nothing new. The service can tell which session a process belongs to |
| 3. One address for one conversation | A session keeps its address when it is resumed in another pane or its pane moves to another window |
| 4. What the programs report | `/clear` gives the pane a new address and ends the old one, also when the service was down at that moment |
| 5. Mail in the service | Nothing new. The service can store, read, answer and withdraw mail, but no session has a tool for it |
| 6. Pings to idle sessions | Nothing new, because nobody can write yet |
| 7. Pings at a stop and a start | Nothing new, for the same reason |
| 8. Clean-up | Addresses not used for 30 days end |
| 9. Tools, commands and skill | **Any session can write to any other, which is told and can answer** |
| 10. Live proof | Every pair of programs has asked and answered on real sessions |

Sessions get the tools only when everything behind them works, so `main` can be released after any piece.
Piece 10 should pass before piece 9 is released. Groups are phase 4, writing as the human is phase 3.

## Where it is built

- It starts after pieces 5 and 5b of the
  [supervision split](../2026-12-11-supervision-lifecycle-restructure-and-peer-review/outcome-4-restructure.md).
  `OPERATIONS`, `Operation`, `Command` and `Caller` in `requests.py`, and `Callers` in `callers.py`, are named
  as the first half of piece 5 leaves them.
- Branch `mail`, in a worktree of its own, from `main` as it is then; it goes to `main`. First bring in `mail-parts`
  (`ae0884a3`) and `mail-ping` (`f7e707bb`).
- Paths are under `plugins/denubis-external-agents/`, modules under `src/denubis_supervision/`. No module may
  pass the 1,000 lines of `tests/test_supervision_module_size.py`, and none with a ceiling of its own may grow.

| Work | Implementer | Starts after | Checker |
|---|---|---|---|
| Pieces 1 to 10, one at a time, because they share `sessions.py`, `delivery.py` and the hooks | A fresh worker for each (Opus at `high`), in that worktree | The piece before is accepted | A fresh Astra at `medium`, which reads the diff against the piece and runs only the narrowest check of what it doubts |
| Version, changelog; merge into local `main` | The coordinating session | 10 | The supervising session accepts the merge |
| Push, release, removal of the worktree and branch | Brian says when | 10 | |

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
| AC3 | 7 | The real service and hook, with a Codex session that has no socket. Piece 10 shows the idle half live |
| AC5 | 10 | Live: resume, moved window, compaction |
| AC6 | 10 | Live, with the stand-ins for `/clear` named there |
| AC7 | 7 | The real service on PostgreSQL, stopped and started with one message in each state |
| AC8 | 6 | An answer pushes once; the reply after it pushes nothing |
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
| i | [schema-and-queries.md](schema-and-queries.md) | Seen: run on PostgreSQL 18.7 |

**One fact is open:** whether Antigravity runs its start and stop hooks for the conversations of its sub-agents.
Neither its documentation nor the records on this machine say. The rule in piece 4 is safe either way, and
piece 10 records the answer.

## Texts

Beside each question that `mail_read` returns and that is still open, from `mail_text.how_to_answer`:

| Reader | Text | Size |
|---|---|---|
| Claude Code, Codex | `Answer with mail_send: reply_to "m-k3v7q2ab", a subject and a body.` | 67 characters |
| Antigravity | `Answer with supervision-ctl mail send --reply-to m-k3v7q2ab --subject "..." --body-file FILE (- reads standard input).` | 118 characters |

What a request answers when it refuses, from `mail_text.py` as well:

| When | Text |
|---|---|
| The recipient's address has ended | `That conversation has ended.` |
| No such address, or its conversation is not known yet | `No session has the address ag-7h2kd53mzx. mail_sessions lists the addresses.` |
| The recipient is on a read-only review | `That session is on a read-only review and takes no mail.` |
| `to` is `human` | `The human takes only replies. Put a question to them in your question queue.` |
| `to` is a group, until phase 4 | `Mail goes to one address. Groups are not available yet.` |
| The message is unknown, or not the caller's | `You have no message m-k3v7q2ab. Closed mail is deleted after 7 days.` |
| An answer to a withdrawn question | `m-k3v7q2ab was withdrawn: <reason>` |
| The caller is not a registered session, or another program runs in that session's pane | `This program has no mail address: it is not the session registered in its pane.` |
| No PostgreSQL | `Mail is unavailable: the service keeps no PostgreSQL record.` |

## Piece 1: tables

**For:** the rules that the database keeps whatever the code does.
**Files:** `schema.py` (the migration `add_mail`, grants, `TABLES`), new `mail_store.py`, `store_postgres.py`, new
`tests/test_mail_store.py`.

1. Begin with failing tests: each refusal by a `CHECK`; the fill, with two addresses on one conversation; each
   race marked * in the SQL file, asserting that the second transaction waited.
2. `MailStore` holds the queries, one method for each row of "The order of locks". `PostgresStore` gets one
   public `transaction()` for it. `store.py` and `store_memory.py` get no mail.
3. The migration takes the next free number: 6 after piece 5b, or 7 if
   the undisturbed restart of the service went in before it. Run it
   on an empty copy of the live schema at the migration before.

## Piece 2: who is calling

**For:** no tool can name a wrong session, and phase 3 can recognise the human.
**Files:** new `processes.py`; `mail_caller.py`, `process_owner.py`, `daemon.py`, `requests.py`, `callers.py`;
their tests, new `tests/test_processes.py`.

1. `processes.read_process(pid)` returns number, parent, group, session, state, terminal, start time, name and
   command, or None when the process has gone. It reports an exited process and raises when it cannot read.

   | Caller | Needs | Its own rule |
   |---|---|---|
   | `process_owner.py` | group, state, start time | Must see an exited leader. Keeps its `ps` fallback |
   | `mail_caller.py` | parent, session, terminal, start time, name, command | An exited or unreadable process makes the caller unknown |

2. `mail_caller.Caller.lineage` holds pairs of number and start time.
3. The daemon's request handler puts the number of the calling process (`SO_PEERCRED`) in a `ContextVar`, beside
   `caller_gone`.
4. `Caller.CALLING_PROCESS`, new in `requests.py`. `Callers.resolve` first registers what the client reports, as
   for `REGISTER_IF_KNOWN`, so that an Antigravity command supplies address and token. It ignores the result and
   looks for the session as point (a) says; `ProcessOwner.presence_of(pid, start_time)` answers the second half.
   The session's program must be the nearest agent program among the parents, or the request is refused.

First tests: a process below a pane; below an app server that the service started; `codex exec` in a Claude pane
(refused); a reused number (refused). `codex exec` in a Codex session's pane writes as that session, as a
sub-agent's shell does.

## Piece 3: one address for one conversation

**For:** the service's half of AC5 and AC6.
**Files:** `sessions.py`, `store.py`, `store_postgres.py`, `store_memory.py`, `service.py`
(`_handle_new_session`); tests on both stores.

1. A registration with a known conversation gets that conversation's address, in any pane or window, and clears
   its `ended_at`. Only an unknown conversation makes a new address.
2. A registration without a conversation gets an address that nobody can see or write to. When the
   conversation is learnt and has an address, the registration takes that one and the first one ends. The
   links are safe: they refer to the registration, not to its address.
3. `register_presence` takes `source`: `startup`, `resume`, `clear`, `compact`, `fork` or none. `clear` ends
   the address of the pane's previous conversation. Every other source only replaces the registration.
4. `_handle_new_session` keeps the registration, gives it the new conversation's address, and ends the old one.
5. Ending an address only sets `ended_at` here. Piece 5 adds the closing of its mail in the same transaction.

First tests: resumed in another window; two panes on one conversation; `clear` against `startup`; `new`.

## Piece 4: what the programs report

**For:** the hooks' half of AC5 and AC6.
**Files:** `hooks/supervision-claude.py`, `hooks/supervision-codex.py`, `scripts/agy_hook.py`, `tmux.py`,
`cli.py`, `events.py`, `agy_transcript.py`, `adapters/codex.py` (`codex_connection.py` once piece 7 of the split
is in), `codexw.py`; the hooks' tests.

1. The start hooks of Claude and Codex pass on `source`, which both programs give in the same five words.
2. Their Stop hooks send the fields that the start hook sends. If the pane's registered conversation is another
   one, `record_event` first registers this one with `source` `clear`: that is a clear the service missed.
3. `tmux.codex_session(transcript)` replaces `is_codex_child`, for both hooks and `cli.py`. It reads `source` and
   `thread_source` on the transcript's first line:

   | Answer | When | Start hook | Stop hook |
   |---|---|---|---|
   | `pane` | Neither of the next two | Registers | Names its pane |
   | `other` | `source` is `exec`, `mcp` or a sub-agent, or `thread_source` is neither absent nor `user` | Does nothing | Names no pane |
   | `unknown` | The line cannot be read | Registers, as now | Names no pane |

4. Antigravity gives no source. The service asks `agy_transcript.parent_of(conversation)`, which reads
   `parent_conversation_id` in `~/.gemini/antigravity-cli/conversation_summaries.db`, opened read-only:

   | Answer | The new conversation in the pane |
   |---|---|
   | No parent | Counts as a clear |
   | A parent | Is a sub-agent's. The hook changes nothing |
   | No row, or no such file | Takes the pane, and the old address stays. The next Stop asks again |

5. An Antigravity start without an address clears the recorded one, which belonged to an earlier process.
   `update_presence` keeps an old value where the new one is null, so this needs its own argument.
6. `user_conversations()` as in point (f), and `codexw.py` uses it.

First tests: a recorded hook input of each program for each source; a clear found at Stop; each row of the two
tables.

## Piece 5: mail in the service

**For:** AC13, and the default that AC8 needs.
**Files:** new `mail.py`; `requests.py`, `mail_text.py`, `sessions.py`, `service.py` (only to make `Mail`), the
wire contract; new `tests/test_mail_requests.py`.

| Row of `OPERATIONS` | Takes | Gives |
|---|---|---|
| `mail_sessions` | nothing | `address`; `sessions`: `address`, `program`, `project`, `window`, `can_wake`, `state` |
| `send_mail` | `message_id`, made by the client; `to` or `reply_to`; `subject`, `body`; optional `wants_answer` (false), `wake` | `message_id`, `recipients`: address and `waking` or `later` |
| `read_mail` | optional `message_id` | `messages`, `left`, `to_answer`, `awaiting_answer` |
| `confirm_mail` | `message_ids` | `confirmed`, a number |
| `withdraw_mail` | `message_id`, `reason` | the message and how each delivery closed |

All have `caller=Caller.CALLING_PROCESS`, `pass_caller=True`, and neither `tool` nor `command` yet.
`reviewer_allowed` stays false, which refuses them to a worker on a read-only review.

- `state` is what each adapter's `check_presence` reports: `running`, `idle`, `waiting` or `unknown`. The sessions
  are asked side by side, and one that does not answer within 2 seconds is `unknown`.
- `mail_sessions` leaves out workers on a review and panes whose program has been quit. A quit program leaves
  its pane registered, so a new `processes.programs_below(pane_pids)` decides.
- A message in `messages` has `message_id`, `from`, `sent_at`, `subject`, `body`, the design's standing sentence,
  for an open question `how_to_answer`, and for a withdrawn one its reason.
- Without `wake`, a message wakes, except a reply that did not close a question.
- `waking` needs a message that wakes and a session for which `has_push_wake_endpoint` holds.

First tests: one for each refusal; an answer, a second answer, an answer to a withdrawn question; a send repeated
with its id; more than 32 KiB unread; a read that is never confirmed.

## Piece 6: pings to idle sessions

**For:** AC8, and what AC1 needs.
**Files:** `delivery.py`, `events.py`, `mail.py`, `adapters/claude.py`, `adapters/codex.py`; new
`tests/test_mail_delivery.py`.

1. `WakeDelivery` takes a list of sources. A source says what waits for a session, the text, and what to do once
   the text was taken. Its present knowledge of events moves into the first source, in `events.py`; mail is the
   second, in `mail.py`. Queue, threads, retries, busy handling and lock stay single, and supervision goes first.
2. Mail pushes when `waiting` has a message that wakes and has not been announced. The text names the oldest
   unannounced one and counts all unread ones, and all those counted are marked. For `ended_questions` the text
   is `no_answer`, one line for each.
3. `notify` is called after the commit of a send that wakes, and for each asker that `end_deliveries` returns.
4. After an uncertain Codex push, `_confirmed` looks for the source's own text in place of `[supervision] event=`.
5. Before a Codex ping, `user_conversations()` must show no conversation but the recorded one. Otherwise there is
   no ping, and the next hook settles it.
6. Claude's `wake` puts `[dispatch=<uuid>] ` before every text. Nothing in the package reads it there, so mail's
   ping goes without it and stays as the design has it.
7. Remove the fallback in `ClaudeAdapter._resolve_socket_path` to the service's own environment, which could
   send one session's mail to another.

First tests: a stop between push and mark (one ping repeated); a busy Codex; two messages during one push; a
withdrawn question (no ping); a second user conversation in the app server.

## Piece 7: pings at a stop and a start

**For:** AC3, AC7.
**Files:** `delivery.py`, `daemon.py`, `binding.py`, `sessions.py`, `mail.py`, the hooks of Claude and Codex.

1. `collect` adds mail's text below supervision's, within the same deadline and size. The hook's answer keeps
   its form: `{"decision": "block", "reason": …}`, for Antigravity `{"decision": "continue", "reason": …}`.
2. A `ContextVar` `after_reply` beside `caller_gone` holds what the request handler calls once the reply is
   written. Mail is marked there. Until then the receiver keeps the ids on offer, so no push repeats them. A
   reply that cannot be written marks nothing.
3. A registration that names a `source` returns `mail_waiting`, the text of `mail_text.waiting_mail`, when there
   is any, and marks it in the same way. The start hooks of Claude and Codex print
   `{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": <mail_waiting>}}`, and nothing
   without it.
4. An Antigravity start runs `announce_again` instead, and so does the service's own `compact` of an
   Antigravity session. A later look that finds a message read but not announced uses `waiting_mail`.
5. `resume_wakes` asks both sources, so a start of the service looks at mail as it does at events.

First tests: the hook's connection closed before the reply; a stop during a push; the service stopped and started
with one message in each state; a Codex session without a socket.

## Piece 8: clean-up

**For:** AC11.
**Files:** `retention.py`, `mail.py`, `processes.py`; `tests/test_mail_retention.py`.

`EventPruner`, each hour: refresh `seen_at` of the registrations whose program still runs; end the addresses that
`long_unused` returns for 30 days, as a clear does; run `forget_closed` for 7 days. The first step comes first, or
a session left open for a month would lose its address.

## Piece 9: tools, commands and skill

**For:** AC12. From here sessions can use mail.
**Files:** `requests.py` (`tool` and `command` of four rows), `mcp_server.py`, `cli.py`, `client.py`, the wire
contract, new `skills/mail-between-sessions/SKILL.md`, `README.md`.

- Tools `mail_sessions`, `mail_send`, `mail_read`, `mail_withdraw`; commands `mail sessions`, `send`, `read`,
  `withdraw`. The descriptions are the design's, but until phase 4 `mail_send` says "Write to another session."
  and `mail_sessions` leaves out "and named lists".
- `client.py` makes the message id. If the connection breaks after the request was written, it sends once more
  with the same id. After a whole reply to `read_mail` it sends `confirm_mail` with the ids it holds.
- `mail send` takes `--body TEXT` or `--body-file FILE`, where `-` is standard input.
- The skill holds the channel table and the commands. Its listing line is the design's.

First tests: both clients against the real service, with the reply lost once; the texts and their sizes.

## Piece 10: live proof

**For:** AC1, AC2, AC5, AC6.
**Files:** new `tests/test_mail_live.py`. It uses `LiveHub`, `_private_hub` and `_observable_daemon` of
`tests/test_supervision_live_matrix.py`, and `_session` and `_steps` of `tests/test_mail_ping_live.py`. Sessions
get their work in the first prompt or by mail; nobody types into a terminal.

| Case | How |
|---|---|
| Nine pairs, idle | The asker's first prompt has it ask by mail for a random word that only the other session was given. The answer must start a turn in the asker |
| Nine pairs, working | The same while the other runs a command of 30 seconds, which must finish |
| Resume | End the program, start it with its resume option, read the mail that was waiting |
| Moved window | `tmux break-pane` |
| Compaction | Codex and Antigravity: the service's own `compact`. Claude Code: its start hook with a recorded `compact` input |
| Clear | Codex: `thread/start` with the source `clear`, as in phase 1. Claude Code and Antigravity: the start hook with a recorded input |
| Antigravity's sub-agents | One session starts a sub-agent. The test prints which hooks ran for it. The parent must keep its address |
| Plain `codex`, idle | `later`, and no new turn within 20 seconds |

A live run that fails twice for a reason in the program, not in mail, is reported with its record, not repaired
by a change of the texts.

## What phase 2 leaves for phases 3 and 4

- **Phase 3** needs no migration: the row `human`, `withdrawn_by` and the caller check are there. It adds the
  commands `mail` and `mail show` and lets `CALLING_PROCESS` return the human.
- **Phase 4** needs none either: `audience`, `audience_name`, `mail_list_members` and its grants are there, and
  `send_mail` already locks and stores several recipients. It adds the groups to `to`, `mail_list`, and the
  design's full descriptions.

## What goes

One `/proc` parser of two; `is_codex_child`; the choice of the last loaded conversation in `codexw.py`; Claude's
fallback to the service's own socket; and the knowledge of events inside `WakeDelivery`, which moves to its source.

## Start

```text
/denubis-plan-and-execute:executing-an-implementation-plan docs/implementation-plans/2026-12-24-mail-between-sessions <the worktree>
```
