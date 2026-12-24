# Mail, phases 3 and 4: the human watches and writes, and groups

**Contract:** [the accepted design](../../design-plans/2026-12-24-mail-between-sessions.md), phases 3 and 4.
**Before it:** [phase 2](../2026-12-24-mail-between-sessions/plan.md), whose pieces 1 to 10 this plan continues.
It repeats neither. **Locks and statements:** phase 2's
[schema-and-queries.md](../2026-12-24-mail-between-sessions/schema-and-queries.md).
**State:** [todo.md](todo.md), [worklog.md](worklog.md).

## What each piece adds

| Piece | What it adds |
|---|---|
| 11. The human reads and writes | **From a terminal Brian can write to any session, read the reply, and withdraw a message** |
| 12. All mail on one screen | **`supervision-ctl mail` lists what is unread or unanswered, and `mail show` opens one without marking it** |
| 13. Groups | **Brian or a session can tell a project, a list or everyone something, and interrupts nobody** |
| 14. Live proof | AC4, AC9 and AC10 have been seen on real sessions |

All four go out in one release with phase 2, with one restart of the service. No migration is needed: the row
`human`, the audiences and `mail_list_members` are there since piece 1.

## Where it is built

Paths are under `plugins/denubis-external-agents/`, modules under `src/denubis_supervision/`. Phase 2's rules
hold: no module over 1,000 lines, and the checks under "Checks of every piece" in its plan.

| Work | Implementer and worktree | Starts after | May run beside | Checker |
|---|---|---|---|---|
| 11 | A fresh worker (Opus at `high`); branch `mail-human`, from `mail`, in a worktree of its own | 6 and 8 have joined `mail` | 7 | A fresh Astra at `medium` |
| 12 | The same kind; the same worktree, on the new tip of `mail` | 7 and 11 have joined | 10 | A fresh Astra |
| 13 | The same | 12 has joined | 10 | A fresh Astra |
| 14 | The same | 10 and 13 have joined | nothing | A fresh Astra, which reads the runs' records |
| Version, changelog, merge into local `main` | The coordinating session | 14 | | The supervising session |
| Push, release, restart | Brian says when | | | |

- Pieces 11, 12 and 13 share `requests.py`, `mail_store.py`, the text for a person and the README, so they come one
  after another. Piece 11 keeps out of the files of piece 7: `mail.py`, `delivery.py`, `daemon.py`, `events.py`,
  `sessions.py` and the hooks. Piece 10 adds only its own test file.
- If piece 10 finds a fault in mail itself, its repair joins `mail` first, and 12 or 13 is rebased.
- The coordinating session joins each piece, runs the offline suite and the PostgreSQL tests of mail on the joined
  tree, and says so to whoever is still building. After 14 it removes the worktree of `mail-human` and
  deletes that branch with `git branch -d`.

## Who proves each criterion

| Criterion | Piece | How |
|---|---|---|
| AC4 | 13, then 14 | Tests on PostgreSQL for each kind of group; then live: no turn starts, and each session is told once |
| AC9 | 11, then 14 | The real command in a terminal without an agent above it, and below an agent; then live with each program |
| AC10 | 12, then 14 | One message in each open state; `mail show` changes no row |

Only Brian can judge whether the screen tells a tired reader what they need. That is in the design's trial.

## Questions settled

"Seen" was read in source or run on 25 December 2026. "Inferred" was not run.

| Question | Answer | Source |
|---|---|---|
| Who counts as the human? | A process with a terminal and no agent program above it, as `find_caller` already says | Seen in a private tmux 3.8 server: see the next table |
| One code path for the human and a session? | One. The same request and statement serve both. The human sees all mail, a session its own | The design's "sees only its own" |
| Text or JSON? | The service adds `"reader": "human"` to what it answers the human, a refusal included. The command then prints text, unless `--json` is given. A session gets JSON, as now. So a session cannot be shown a sender's words as if they were the service's | Phase 2 keeps the two apart by fields. The service decides who writes, so it also says who reads |
| Does an ended or reviewing recipient spoil a group message? | No. It is left out. A message to one address is still refused | Design: a group is the sessions running at the sending, and groups skip reviews |
| A group message that wants an answer? | There is none. `wants_answer` and `wake` are refused in words, before the database refuses them (`mail_messages_plain_group`). Anybody may reply; such a reply is quiet | Design, "Tables" |
| When does a group message close? | Each delivery when it is read. The message is deleted 7 days after the last one closed. A session that stays idle for weeks keeps it open; the sender or Brian can withdraw it | Design, "What is kept" |
| How many recipients in one transaction? | No limit is needed. 2,000 took 27 ms | Phase 2's `schema-and-queries.md` |
| Who may change a list? | Brian and any session. Lists have no owner | Design, "Used by" |

| Where Brian runs the command | The writer |
|---|---|
| A shell in a pane, the first command of a pane, a pipe such as `mail \| less`, tmux's `display-popup` | `human` (seen) |
| A pane in which an agent was quit or suspended | `human`: the shell stands above the command, the agent does not (seen with stand-ins for the agent) |
| ssh with a terminal | `human` (inferred: the login shell opened the terminal and stands above the command) |
| `!` in Claude Code, or a program that Brian starts in a session's shell | That session, as the design says |
| tmux's `run-shell` and the `#(...)` of a status line, `setsid`, ssh without a terminal, a systemd unit, cron | Refused: no terminal (the first three seen, the others inferred) |
| A window that an agent opens with `tmux new-window` | `human`. The design accepts this ([ADR 0024](../../architecture/decisions/0024-agents-run-with-brians-authority-and-the-decision-table-is-not-a-security-boundary.md)). The skill tells sessions not to run mail there |

**How Brian learns that an answer has come.** By looking: `mail` says it in its first line, and `mail read` shows it.
Brian sends a question, goes on with something else, and must remember to look. `mail send --wants-answer` therefore
ends by naming the command that shows the answer. Nothing that exists can show a count for now. A Byobu cell runs
without a terminal, so the service refuses it, and Claude Code's status line and the question queue run below Claude
Code, so they would see that session's mail. A count needs a request that anyone may make and that returns only
a number. The design does not hold one, so no piece builds it. Recommended after the week of trial: that request, and
a Byobu cell beside the quota cells of `denubis-plan-and-execute`.

## What Brian sees

Every line fits in 80 columns, save a long folder name. The width is the terminal's, and 80 where there is none.
Subjects are cut to one line in `mail` and whole in `mail show`. Times are local.

All samples show one set of mail, on 25 December at 14:10. Only `m-h5t2n6vz` is a question that Brian asks later.

`supervision-ctl mail`:

```text
1 reply for you. Read it with: supervision-ctl mail read
4 open messages, oldest first:

m-k3v7q2ab  unanswered question, 2 h  Which of the two branches has the fix for…
  from  ag-7h2kd53mzx  codex   plugins, main:4
  to    ag-q5m2xw7rta  claude  thesis, main:2, waiting for you
m-x7d2m4qe  unread, 41 min  The staging host is back
  from  ag-q5m2xw7rta  claude  thesis, main:2
  to    ag-c4v6n2pjye  agy     brian-ed3d-plugins, not running
m-w2c6t4zd  unread by 1 of 3, 5 min  Leave the test suite alone until nine
  from  you
  to    project brian-ed3d-plugins: 1 idle
m-p5d3r7ka  unread, 1 min  It is on maple-3
  from  ag-q5m2xw7rta  claude  thesis, main:2
  to    you

Read one:  supervision-ctl mail show MESSAGE_ID
Write:     supervision-ctl mail send --to ADDRESS --subject "..." --body "..."
```

- The first line says what needs Brian. The others are `No mail for you.`,
  `1 question of yours will get no answer. See: supervision-ctl mail read`, and, for both at once,
  `1 reply for you, and 1 question will get no answer: supervision-ctl mail read`. It stands once more at the very end
  when the text is longer than the terminal is high, because it has scrolled away by then.
- With one message the second line is `1 open message:`. With none, `No mail for you. No open messages.` is all. A
  question that will get no answer is closed. If that is all there is, its line stands first and `No open messages.`
  below it.
- At most 50 messages are listed: the oldest open ones, and with `--all` the latest closed ones in the room that is
  left. Then `1950 are not shown. See all with: supervision-ctl mail --json`, or `mail --all --json`. The second line
  counts all of them, and the JSON holds all.
- A session that runs has its window as tmux names it behind the folder. An age is counted from the sending, for closed
  mail too, and is `just now` below a minute. Where fewer than 20 columns are left for a subject, it has a line of its
  own.
- `--all` lists closed mail too, in the same order. The second line is then `4 open messages and 2 closed, oldest
  first:`. A closed entry says `read`, `answered`, `withdrawn` or `ended`, and nothing of what the recipient is doing.
- States of open mail: `unread`, `unread question`, `unanswered question` (read, and owed an answer), and for a group
  `unread by 1 of 3`. What a recipient is doing: `idle`, `working`, `waiting for you`, `not running`, or
  nothing where the program does not say. A group counts those that have not read it.

`supervision-ctl mail show m-k3v7q2ab`:

```text
m-k3v7q2ab  unanswered question, 2 h
Subject  Which of the two branches has the fix for the login page that reloads
         for ever, and is it safe to merge it today?
From     ag-7h2kd53mzx  codex   plugins, main:4
To       ag-q5m2xw7rta  claude  thesis, main:2, waiting for you
         told 12:04, read 12:06

| heron-12 and otter-7 both touch the login page.
| I need the name of one branch.
```

A withdrawn message, and one to a group:

```text
m-r6y3s5nf  withdrawn, 1 d
Subject  Please run the export again
From     you
To       ag-c4v6n2pjye  agy     brian-ed3d-plugins
         told 24 Dec 11:20, withdrawn 24 Dec 11:31
Reason   The export was right after all.

| The file of this morning looks too short.
```

```text
m-w2c6t4zd  unread by 1 of 3, 5 min
Subject  Leave the test suite alone until nine
From     you
To       project /home/brian/people/Brian/brian-ed3d-plugins
         ag-7h2kd53mzx  codex   plugins, main:4, idle
           not told yet
         ag-b6r4y2nd7k  agy     brian-ed3d-plugins
           told 14:07, read 14:07
         ag-m3z5t7wq2c  claude  mail
           told 14:06, read 14:06

| A long run is using the database.
```

- A question that was answered has a line for its answer: `mail show m-w4b2k7sd` has `Answer   m-p5d3r7ka`, and
  `mail show m-p5d3r7ka` has `Answers  m-w4b2k7sd`.
- An open message to Brian ends with `Unread. Mark it as read with: supervision-ctl mail read m-p5d3r7ka`.
- A delivery that closed before its recipient was told says `never told`. Nothing is said about telling Brian: nobody
  does.
- A question that was read and then withdrawn is `read` in every command, because somebody may be acting on it.
  `mail show` begins with `read, then withdrawn, 1 d`, and its times end with `withdrawn 14:05`.

`supervision-ctl mail read`:

```text
1 reply for you.

m-p5d3r7ka  14:09
Subject  It is on maple-3
From     ag-q5m2xw7rta
Answers  m-w4b2k7sd

| The repair of the import is the last commit on maple-3.

Reply with:
  supervision-ctl mail send --reply-to m-p5d3r7ka --subject "..." --body "..."
```

With nothing unread it prints `No replies for you.` For a question whose recipient has ended it prints
`No answer will come to m-h5t2n6vz: that conversation has ended.`, once: directly below `1 reply for you.`, and alone
when there is no reply.
When not all fits, `2 more unread. Read them with: supervision-ctl mail read` stands last. Several replies share one
`Reply with:`, which then says `--reply-to MESSAGE_ID`.

`supervision-ctl mail read m-p5d3r7ka` shows that message alone, without the first line and without `Reply with:`, since
it may be one between two others. A withdrawn one has `, withdrawn` behind its time and a line `Reason`.

The other commands answer the human in a line or two:

| Command | Piece | Text |
|---|---|---|
| `mail send` | 11 | `Sent m-w4b2k7sd. ag-q5m2xw7rta is being told now.`, or `… is told when it next stops or starts.` With `--wants-answer` also `See its answer with: supervision-ctl mail read` |
| `mail send`, to a group | 13 | `Sent m-w2c6t4zd to 3 sessions. Each is told when it next stops or starts.` For a list with members that got nothing also `Not sent to ag-c4v6n2pjye: not running, or on a review.` |
| `mail withdraw` | 11 | `Withdrawn: m-w2c6t4zd. Already read by 2.` For one recipient its address stands in place of the number. A question that was read and not answered counts as read, because somebody may be acting on it. Also `Already answered by ag-q5m2xw7rta.` and `The conversation of ag-q5m2xw7rta had ended.` For another's message also `Its sender is not told: ag-7h2kd53mzx.` |
| `mail sessions` | 11 | For each a line and the title of its pane, as below. Then `Write with:` and the command. With nobody to list, `No session that takes mail is running.` Piece 13 puts the lists with their members above that, as below |
| `mail list NAME` | 13 | `reviewers: 2 members`, then one line for each, then `Write with:` and the command. After the last one is taken out, `reviewers: no members, so the list is gone.` |
| Any refusal | 11 | The sentence alone, on standard error, with status 1 |

Piece 11 builds the screen of `mail read`, and piece 12 adds its line `No answer will come`. Piece 12 builds `mail` and
`mail show`, for groups too: `MailStore.send` can store such a message already.

In `mail sessions` each session has a line with its address, program, folder name, window as tmux names it, what it is
doing, and `cannot be woken` where that is so. The title of its pane stands below, cut to one line, because it tells
apart the sessions that share a folder:

```text
ag-7h2kd53mzx  codex   brian-ed3d-plugins, main:3, idle
                       AGENTS.md audit
ag-q5m2xw7rta  claude  thesis, main:2, waiting for you
                       ✳ Chapter three, second draft
```

The lists stand below the sessions. A member that is not among them has quit or is on a review:

```text
Lists, each written to with --to list:NAME
  reviewers: ag-7h2kd53mzx, ag-c4v6n2pjye (takes no mail now)
```

When the service does not answer, nobody can say who reads, so the command prints the error as all others do.

**Three rules of the text**

- Only the renderer makes lines: a control character, a line separator or an unseen format character, such as one that
  turns the direction of writing, is shown as `\u001b`, so a message cannot move the cursor or hide text. A tab becomes
  spaces. The two joiners stay, because letters and pictures need them.
- Every line of a body begins with `|`, also an empty one and one that the renderer had to break. No line of the
  service begins so, so no line of a body can look like the service's.
- The renderer never breaks a command, also below 80 columns, so that it can be copied. Where a command does not fit
  behind its words, it stands on the next line, indented by two spaces. Nothing stands behind a command, no full
  stop either.

## Piece 11: the human reads and writes

**For:** AC9.
**Files:** new `operation.py`, `mail_view.py`; `requests.py`, `callers.py`, `service.py`, `cli.py`, `client.py`,
`mail_store.py`, `mail_text.py`; the importers of what moves; the skill, `README.md`, the wire contract; new `tests/test_mail_human.py`;
`tests/test_mail_clients.py`, `tests/test_mail_calling_session.py`, `tests/test_supervision_requests.py`.

1. A commit of its own, without a change of behaviour: `Caller`, `Option`, `option`, `Command`, `Operation` and
   `DEFAULT_IO_TIMEOUT` move from `requests.py` to `operation.py`. `requests.py` has 956 lines, and the three rows of
   this plan would not fit. The table stays one literal, because `supervision_wire_contract.py` reads it as one.
2. `Callers._calling` returns `mail_caller.HUMAN` when `calling_session()` finds none and `find_caller` names the
   human. It asks for the session first, and refuses below the shared Codex server before that, as now. After
   `find_caller` it asks `caller_gone`, as `calling_session` does for a session: the number of a caller that has gone
   may be another process's by then. Such a request is refused with `NO_ADDRESS`. Only the rows with
   `CALLING_PROCESS` reach this, and all of them are mail's.
3. `human` is no registration, and `presence_id` is a UUID in PostgreSQL, so a query with it fails.
   `check_mcp_permission` passes the human, and `handle_request_with_context` gives the daemon no registration
   for them. Otherwise a token in the environment of Brian's shell would make the daemon ask for it.
4. `MailStore.session("human")` returns `{"address": "human", "harness": "human"}`. `_ONE_MESSAGE` opens every
   message to `human`; `_closings` does already. `how_to_answer` and `_reading` give the human the commands.
5. The service adds `reader` to the result, or to the details of the error. The three `Response.failure` calls of
   `handle_request_with_context` become one function, which does it. A refusal that only the client words would come as
   JSON, so the service refuses a body that is too long, and the client only one that the service could not read.
6. Each mail command gets `--json`. `cli._shown` prints `mail_view`'s text when the reply names the human and `--json`
   is not given. `mail_view.py` holds pure functions from a reply, a width and a moment to text.
7. `mail read` and `mail withdraw` take the message id as a plain word, as `mail show` will:
   `mail read m-p5d3r7ka`. No release has the flag `--message-id` yet, so it goes, from the README, the skill and
   the wire contract too.
8. `NO_ADDRESS` also has to fit a script of Brian's: `This program has no mail address: above it the service finds
   neither an open agent session nor the human's terminal.`
9. The skill says: run mail commands in your own shell. In a tmux window that you open they would count as the
   human's. It also says that a reply to `human` shows `later`, because they read when they look.

First tests, all with real processes: a command in a terminal without an agent writes as `human`, and the recipient's
`standing` is the design's sentence; the same command below a stand-in for each program writes as that session; the
first command of a pane in a private tmux server is the human, and one from `run-shell` is refused; a pane whose agent
has quit; a caller that has gone, which is refused and not taken for the human; a shell whose environment holds
`ANTIGRAVITY_CSRF_TOKEN`; a refusal as text, and with `--json` as JSON; a body with `\x1b[2J`, a direction mark and a
line that copies the service's words; each screen of this piece above, word for word, at 80 columns and at 60, where
each command stays whole; the human reads by id a message of two others, and it stays unread.

**The human in tests.** Nobody types. `run_in_terminal` in `tests/test_mail_caller.py` opens a terminal of its own for a
command. If the tests themselves run below an agent, that agent stands above this command. So the end-to-end tests start
it as the first command of a pane in a private tmux server (`tmux -S <socket> -f /dev/null new-window -d <command>`),
which systemd adopts. The command writes to a file that the test reads.

## Piece 12: all mail on one screen

**For:** AC10.
**Files:** new `mail_overview.py`; `mail.py`, `mail_store.py`, `mail_text.py`, `mail_view.py`, `requests.py`, `cli.py`,
`client.py`, `README.md`, the skill, the wire contract; new `tests/test_mail_overview.py`.

| Row of `OPERATIONS` | Takes | Gives |
|---|---|---|
| `list_mail`, command `mail` | `closed_too` (`--all`) | `messages`, oldest first: `message_id`, `sent_at`, `subject`, `state`, `closed_at`, `from`, `to`. For the human also `replies` and `no_answer`, two numbers |
| `show_mail`, command `mail show` | `message_id` | `message`, as `read_mail` shows it; `state`, the same as in `list_mail`; `from`; `to`, with `told_at`, `read_at`, `closed_at` and `close_reason` for each recipient; `group`, if it went to one; `answers`, the ids of replies |

`from` and each of `to` hold `address`, `program`, `project`, and `window` while the session runs; `to` also `doing`
while the message is open: `idle`, `running`, `waiting` or `not_running`. What is not known is left out, as are
`closed_at` in `list_mail` and `answers` where there is nothing. For a group in `mail`, `to` holds `group`,
`recipients`, `unread` and a count for each `doing`: thirty deliveries make one entry. A session that got such a message
sees only `group` there, since its one delivery says nothing of the others. The answers to a group message are seen by
their writers, its sender and the human. Neither row has a tool. Both have `wait=30` and `large_reply`.

One function, `mail_overview.state`, gives `state` to both, from the deliveries that the caller may see: `unread`,
`unread question`, `unanswered question`, or how it closed. So a session that has read its copy of a group message sees
it as closed, while the sender and the human see it as open until all have read it. `mail_overview.py` turns the rows of
the record into these replies and asks nobody anything.

1. `MailStore.overview(address, closed_too)` and `MailStore.deliveries(address, message_id)`. A session gets the messages
   it sent, and those it received with its own delivery only. Whether one is open follows the same rule. Each method
   reads the record as it was at one moment, and all that `mail` or `mail show` says of messages comes from that one
   reading. Mail may change while the programs are then asked what they do: `replies` counts the rows of the list
   itself.
2. The program of an address stands in `participants`. Its project is that of its latest registration, also of a
   closed session, and is left out where no registration shows the address any more: a session that begins another
   conversation keeps its registration. One statement, `_PEOPLE`, says both here and for the ping.
3. `doing` comes from `Mail._states`, asked once for each recipient of open mail, in the pane that a ping would go to,
   which `MailSource.panes` chooses. All are asked at once and have 2 seconds together, however many there are.
   An address without a running program is `not running`.
4. `mail` is a command and begins others. A `Command` whose name is a group's own word puts its options on the group's
   parser, and the words below it become optional. `supervision_wire_contract.cli_commands` lists it too. `--json` may
   stand before the later word as well as behind it. `mail --all read` is refused, because `--all` would do nothing.
5. A question of Brian's whose recipient ended closes, and no session is there to be told. `_ENDED_QUESTIONS` finds
   it for `human` as it does for a session, for `mail` in the same reading as the list. `mail` counts what it returns,
   `read_mail` gives the human `no_answer`, its ids, and both show it when there is nothing else. The client confirms
   them with the messages. `confirm_mail` marks them with `_MARK_TOLD`, which gets the condition that the caller sent
   the message.
6. A reply to the human that wants an answer is refused: `The human takes no questions by mail. Send this without
   wants_answer, and put the question in your question queue.` The design gives questions to Brian one route.

First tests: AC10 with one message in each open state, and every row of the tables the same after `mail` and
`mail show`; each screen of `mail` and `mail show` above, word for word, at 80 columns and at 60; a group message
that one of two has read, for that one, the other, the sender and the human; a question that nobody has read, in
`mail show`; a session sees no mail of two others, in either command, and one delivery of a group message that it
received; a recipient that quit; `mail`, `mail --all` and `mail show ID` on the command line; a question of the human's
whose recipient is cleared, told once, also when it is all there is, and again when the reply was lost.

## Piece 13: groups

**For:** AC4.
**Files:** new `mail_groups.py`; `mail.py`, `mail_store.py`, `mail_text.py`, `mail_view.py`, `processes.py`, `requests.py`,
the skill, `README.md`, the wire contract; new `tests/test_mail_groups.py`; `tests/test_mail_clients.py`,
`tests/test_mail_requests.py`, `tests/test_mail_store.py`.

1. `mail_groups.py` turns `to` into a group and its sessions: those that `mail_sessions` lists at that moment, without
   the sender. They need a running program. A conversation open in two panes is one session.
2. A project is what `git -C <folder> rev-parse --path-format=absolute --git-common-dir` names, asked once for each
   distinct folder, without the `GIT_*` variables of the service. It is shown and stored as the folder that holds
   `.git`, or as the repository itself when it is bare. A folder that Git does not know, that is gone, or for which Git
   takes over 2 seconds stands for itself.
3. `project` means the caller's own folder, and `project:<folder>` may be relative to it. That is the folder of the
   session's registration, and for the human the working folder of the calling process (`/proc/<pid>/cwd`). The
   tool server cannot say it: Codex starts it in the plugin's folder. `~` is the home folder, because no shell replaces
   one that stands behind a colon. When the caller's folder cannot be read, or its command has ended:
   `The service cannot see the folder that this runs in. Give it in full: project:<folder>`
4. `MailStore.send` locks the addresses in their order, then leaves out of a group whoever has ended or gone on a review
   since. The sender is still refused as now. A second try of a stored message finds it, whatever the group is by then:
   so that a group is empty, or a list unknown, is said only after the record has been asked for the message.
   Known limit: `not_sent_to` of a second try compares with the list as it is then.
5. To the sender: `"recipients": {"later": 3}`. For a list also `not_sent_to`, the addresses of members that get
   nothing: they do not run, or are on a review. Nobody left is a refusal, because the id would name nothing:
   `Nobody else is running there, so nothing was sent.`
6. `_check` refuses `wake` and `wants_answer` for a group:
   `Mail to a group wakes nobody and asks nothing. Write to one address for that.` Without `wake`, `_send`
   already stores a group message as one that does not wake, and the database refuses any other.
   Something that begins as a group's name and goes on as none, such as `project:`, is a malformed request:
   `A group is "project", "project:<folder>", "list:<name>" or "all".`
7. **Why a group is never pinged.** Mail's source from piece 6, in `mail.py`, pushes only when an unannounced
   message has `wakes`, or when an asked conversation ended. A group message never has it. The three ways
   that piece 7 adds (`collect` at a stop, `mail_waiting` at a start, `resume_wakes` when the service starts) keep this:
   the first two tell all unannounced mail to a session that is running a turn or starting, and the third
   only asks the source again. A test of this piece holds each of the three to it.
8. A ping for a direct message also counts quiet mail (piece 6). So a group message can be told by it, once, and the
   session was woken by the direct message.
9. A message to a group shows its reader `to`: `project:/home/brian/people/Brian/brian-ed3d-plugins`,
   `list:reviewers` or `all`. So the reader knows that others have it, and can write to the same group.
10. `mail_list` with tool and command (`mail list NAME --add ADDRESS --remove ADDRESS`, both repeatable). It answers with
    the members after the change, each with its program, folder, window and what it is doing, and with neither option
    it only shows them.
    - The first `--add` with a new name makes the list. Without `--add` an unknown name is refused:
      `No list is called reviewers.`
    - To take out an address that is no member changes nothing and is no error.
    - One address to add that is unknown, ended, without a conversation, on a review or `human` refuses the whole
      change, by the checks that `send` uses, and in its words behind the address: `The list is unchanged, because of
      ag-c4v6n2pjye. That conversation has ended.` The caller's own address may be added.
11. `mail_sessions` gives `lists`, each name with its members. An address that ends leaves its lists, and a resumed one
    does not come back. A list whose last member went is gone; messages sent to it keep its name.
12. The descriptions become the design's full ones. `to` is described as `An address, "project", "project:<folder>",
    "list:<name>" or "all"`. The skill gets the groups, the lists, and when to use them: for what several need to know,
    never for a question. `TO_GROUP` goes.

First tests: a repository with a linked worktree, a folder below it, a neighbour, and a folder outside Git; `project`
from a session, from a tool and from the human in another folder; a member that quit, one on a review, one that ends
between choosing and storing; a group of the sender alone; one message to 30 sessions, which is one entry in `mail`;
`wake` and `wants_answer`; no push for a group at the send and when the service starts, and one telling at the next
stop; a list made, shown, emptied and unknown, and each address that refuses a change; a list changed by two at once,
and while a member ends; the screens of this piece, word for word; the sizes of the tools' texts.

## Piece 14: live proof

**For:** AC4, AC9, AC10.
**Files:** new `tests/test_mail_human_live.py`. `tests/mail_live_sessions.py` holds what it shares with piece 10. The
human is a shell in a pane of the hub's private tmux server, which runs what the test asks and writes the output to a
file. Nobody types. One session of each program does for all cases: Antigravity in a repository, Codex in its linked
worktree and Claude Code in a folder outside.

| Case | How | What it asserts |
|---|---|---|
| The human asks, each program | `mail send --to ADDRESS --wants-answer` to an idle session, which alone knows a random word | The session starts a turn, its transcript holds the design's sentence on the human's terminal, and `mail read` in another pane shows the word |
| The same command inside a session, each program | Its first prompt has it run `supervision-ctl mail send` in its shell | The message is from the session's address |
| The screen | One session asks another that runs a command of 30 seconds. Meanwhile `mail`, `mail show`, `mail` | The question is listed each time as unread, and its row in the record stays as it was. The session then reads and answers it |
| Groups | The three sessions are idle. The human writes to `project:<repository>`, to a list of two, and to `all` | No new turn in any within 20 seconds. Then the service gives each a harmless prompt through its adapter, as `LiveHub.prompt` does. At the end of that turn each is told once of just the mail it should have. A second prompt brings no word of mail. What a session has left unread it reads when it is asked to |
| Start | Each of the three quits with a message to `all` unread, and is resumed | It is told at the start (Antigravity: at its next stop) |
| No answer | The human asks Claude Code, which is then cleared | `mail` says that a question will get no answer, and `mail read` says which |

As in piece 10, a run that fails twice for a reason in the program is reported with its record, not repaired in the texts.

## What goes

`TO_GROUP` and its row in phase 2's table of texts; the flag `--message-id`; two of the three ways in which the
service builds a failure; the shortened tool descriptions of phase 2.

## Start

```text
/denubis-plan-and-execute:executing-an-implementation-plan docs/implementation-plans/2026-12-25-mail-for-the-human-and-groups <the worktree>
```
