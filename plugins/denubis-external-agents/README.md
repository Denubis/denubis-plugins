# denubis-external-agents

Your Claude Code, Codex and Antigravity sessions can write to each other, supervise each
other and review each other's work.

**In a terminal**, type:

| Command | What you get |
|---|---|
| `supervision-ctl mail` | The mail between your sessions, and whether an answer waits for you |
| `supervision-ctl mail sessions` | Every running session, with its address, project and tmux window |
| `supervision-ctl mail send --to ADDRESS --subject "..." --body "..." --wants-answer` | A question to one session |
| `supervision-ctl mail read` | The answers to you |
| `supervision-ctl doctor` | A check of the service, its sessions and its workers |
| `codexw` | Codex with mail and supervision. Plain `codex` has neither |
| `codex-ponytail BRANCH`, `claude-ponytail BRANCH` | Codex or Claude Code with [Ponytail](docs/ponytail-launchers.md), in a worktree of that branch |

**In a session**, type one of these and then what you want:

| What you want | Claude Code | Codex |
|---|---|---|
| Have it supervise workers in panes beside it | `/denubis-external-agents:supervising-codex` | `$supervising-codex` |
| Have Codex review a file or folder: name it, and what worries you | `/denubis-external-agents:codex-peer-review` | `$codex-peer-review` |
| Have Fable advise on a question: name the model and the effort | `/denubis-external-agents:consulting-a-fable-advisor` | `$consulting-a-fable-advisor` |
| Have it write to another session | Say so in words | Say so in words |

In Antigravity, say what you want and name the skill: "Use the `supervising-codex` skill to
supervise a Codex worker that ...".

More: [mail](#mail-between-sessions), [supervision](#supervise-workers),
[when something does not work](#when-something-does-not-work),
[all commands](#all-commands-of-supervision-ctl), [setting up a computer](#set-up-a-computer) and
[updating](#update).

## Mail between sessions

### Look

```fish
supervision-ctl mail
```

The first line says whether anything needs you:

```text
1 reply for you. Read it with: supervision-ctl mail read
2 open messages, oldest first:

m-k3v7q2ab  unanswered question, 2 h  Which of the two branches has the fix?
  from  ag-7h2kd53mzx  codex   plugins, main:4
  to    ag-q5m2xw7rta  claude  thesis, main:2, waiting for you
m-p5d3r7ka  unread, 1 min  It is on maple-3
  from  ag-q5m2xw7rta  claude  thesis, main:2
  to    you
```

`supervision-ctl mail show MESSAGE_ID` opens any message, with when it was told, read and
answered. Looking marks nothing as read. `--all` adds closed mail. The list stops at 50
messages and says how to see the rest.

### Ask a session, and read its answer

```fish
supervision-ctl mail sessions
supervision-ctl mail send --to ADDRESS --subject "..." --body "..." --wants-answer
supervision-ctl mail read
```

Nothing tells you that an answer has come. Look with `supervision-ctl mail`.

For a longer text, use `--body-file FILE`, or `--body-file -` for standard input. To answer a
message, use `--reply-to MESSAGE_ID` in place of `--to`. To take one back, whoever sent it, use
`supervision-ctl mail withdraw MESSAGE_ID --reason "..."`.

### Tell a group

```fish
supervision-ctl mail send --to project --subject "..." --body "..."
```

| `--to` | Who gets it, of the sessions that are running then |
|---|---|
| `project` | Those in the repository that you are in, with all its worktrees |
| `project:FOLDER` | Those in the repository that holds this folder |
| `list:NAME` | The members of a list |
| `all` | Every session |

Mail to a group wakes nobody and cannot ask a question. Each session hears of it when it next
stops or starts.

A list begins with its first member and ends with its last:

```fish
supervision-ctl mail list reviewers --add ADDRESS --add ADDRESS
supervision-ctl mail send --to list:reviewers --subject "..." --body "..."
```

### Limits

- **Codex needs `codexw`.** A window opened with plain `codex` has no mail and no supervision
  tools. `codexw resume` opens the same conversation with both.
- **An Antigravity session that you started by hand cannot be woken at first.** It hears of mail
  at its next stop, until it has run one `supervision-ctl` command. Ask it to run
  `supervision-ctl mail sessions`.
- **A busy session hears of its mail when its turn ends.** `supervision-ctl mail sessions` says
  which sessions cannot be woken when they are idle. They too hear of it at their next stop.
- **`/clear` ends an address.** The session leaves its lists, and a question to it gets no
  answer: `supervision-ctl mail` says so. Compacting, resuming and moving to another window keep
  the address, until the conversation has not run for 30 days.
- **A session cannot ask you anything by mail.** It can answer you, and asks in its own window.
- **Mail approves nothing.** A message from you answers no permission prompt.
- **Closed mail is deleted after 7 days.** Mail closes when it is read, and a question when it is
  answered. Mail stays on this computer, in the database and in the sessions' transcripts.
- **A session on a read-only review has no mail.**

Claude Code sessions use mail without asking you, and refuse it to their sub-agents.

A session knows from the skill [`mail-between-sessions`](skills/mail-between-sessions/SKILL.md)
when to write and how to answer.

## Supervise workers

Start Claude Code, `codexw` or Antigravity inside tmux and type the command
[above](#denubis-external-agents) with the task, for example:

```text
/denubis-external-agents:supervising-codex Have a Codex worker fix the failing tests in tests/api, and review its diff.
```

The session opens its workers in panes of its own window, gives them work and is woken when
one stops or asks for permission. To have it take over a worker that you started yourself, name
the pane. If that is in another window, say that it may supervise there.

### Permission prompts of a worker

You can answer a worker's prompt in its pane. To let the supervisor answer, tell it for which
task, in which folder and until when. Then:

- It can answer only a worker of another program: a Claude Code session for a Codex worker, but
  not for a Claude Code worker.
- It answers one action at a time. What it may not answer, it brings to you, with the pane.
- A Claude Code worker holds its request for the supervisor for 280 seconds. After that, only an
  answer in its pane counts. Claude Code shows the prompt of a worker's sub-agent in the pane only
  after that time.
- A Claude Code worker edits files in its folder without asking, whatever your own default is. Its
  supervisor reads the diff.

### Models

A Codex worker or reviewer runs on the latest Astra at `medium` unless you name another,
whatever `~/.codex/config.toml` says. Any other model runs at `xhigh` unless you name the effort.
Astra and Fable are refused without an effort, and so is an effort other than `medium` without a
model ([the decision](https://github.com/Denubis/denubis-plugins/blob/main/docs/architecture/decisions/2026-12-22-bbs-codex-defaults-to-astra-medium.md)).
`codexw` and `codex-ponytail` add no model: they use your own configuration.

### Limits

- **A restart of the service ends the links between supervisors and workers.** The workers go on.
  Each supervisor that still runs is told, and links them again. Permission to answer prompts has
  to be given again too.
- **`/clear`, another session in the same pane, or a move to another window ends a link.** The
  supervisor of that worker is told, and can link the pane again. If you move the supervisor's own
  pane or type `/clear` in it, its workers go on without one, its reviews end, and nobody is told.
- **Only a Codex worker can be compacted from outside.** For a Claude Code or Antigravity worker,
  type `/compact` in its pane.
- **`supervision-ctl workers` answers a supervisor only.** In a terminal of your own,
  `supervision-ctl status` lists all sessions and links, and
  `supervision-ctl inspect --edge-id EDGE` shows one link, with the requests that wait.

### Be asked before Codex uses these tools

Codex sessions use the supervision and mail tools without asking you. To be asked, put this whole
entry into `~/.codex/config.toml` and start a new session:

```toml
[mcp_servers.sup]
command = "supervision-mcp"
args = ["--harness", "codex"]
env_vars = ["TMUX_PANE", "TMUX"]
default_tools_approval_mode = "prompt"
```

It takes the place of the plugin's own entry, so it has to name the command too. With the mode alone,
Codex stops with `invalid transport`. Remove the entry to go back.

## When something does not work

Begin with `supervision-ctl doctor`. If the service does not answer, it says where it looked and
how to read the service's log.

| What you see | What to do |
|---|---|
| "Windows opened with plain codex share one server" | Quit that window, and open the conversation with `codexw resume` |
| "registered supervisor required", or a session that is missing from `supervision-ctl mail sessions` | Have that session run `supervision-ctl register` |
| "supervision-daemon unavailable ... Operation not permitted" when Codex runs `supervision-ctl` in its shell | Its tools work all the same. To allow the commands too, set `network_access = true` under `[sandbox_workspace_write]` in `~/.codex/config.toml`. Every command that Codex runs may then use the network |
| "supervision-daemon unavailable" | [Start the service](#4-start-the-service) |
| "Schema ... was built by migrations ..." | [Rebuild the record](#rebuild-the-record) |
| "Schema ... has newer or unrecognised migrations" | The service is older than the database. Bring the plugins checkout up to date and [update](#update) |
| A supervisor that forgot its workers after a restart | Tell it to link them again, and name the panes |
| A Codex worker whose server is gone | Tell the supervisor to link the pane again and start a new session in it. It has to send the task again |
| A Claude Code worker that shows `waiting` with no request listed | Answer in its pane |
| A Codex request marked `not_visible` | Answer in its pane |
| An answered prompt that still stands in a Codex pane | Make sure that it was answered, then press `n`, which removes only this prompt. If it was not answered, `n` refuses it and stops the turn. Do not press `Esc`: it also hides the prompts that wait behind this one, and leaves them unanswered |
| Hooks that fail in open sessions after an update | [Reload or restart those sessions](https://github.com/Denubis/denubis-plugins/blob/main/README.md#updating) |

### Read the report of doctor

`"ok": true` means that all checks passed. Otherwise look at these fields:

| Field | What it shows |
|---|---|
| `environment` | The service's own PATH, database role, and where it finds tmux, codex, claude, agy and uv. `failures` names what is missing. Correct it and restart the service |
| `version`, `database_versions`, `package_path` | Which installation is running |
| `servers` | Each session's pane, as `live`, `moved` to another window, `dead-pane`, `dead-server` or `identity-mismatch`. `"observed": false` means that tmux could not be asked |
| `wake_failures` | Sessions that could not be told of something that waits for them. The service goes on trying |
| `in_progress` | Work that is running, such as a review. This is no fault |
| `orphaned_groups`, `owner_records`, `leftover_sockets` | Processes and files that a session left behind |
| `cleanup_errors` | What the last repair could not remove |

Use one tmux server for each login. The panes of a second one look dead.

To repair, first read which sessions and processes are listed, then type:

```fish
supervision-ctl doctor --repair
```

It ends the registrations of sessions that are gone and their links, registers moved sessions in
their new window, and stops the processes left behind. If a supervisor's pane is gone, that can
stop the server of a worker that still runs, or end a review. `ended_presences` and
`retired_edges` list what it ended. If something is still in `cleanup_errors`, repair again. If
that does not help, make sure that the listed processes belong to the abandoned work, stop them
by hand, and repair once more.

### Rebuild the record

A database built by migrations 1 to 3 cannot be upgraded, and the service refuses it. Rebuilding
deletes everything in it. End your workers first. Then type these one
at a time from the root of the plugins checkout, as a PostgreSQL superuser, and stop if one fails:

```fish
systemctl --user stop permission-queue-supervision-daemon.service
pg_dump --format=custom --exclude-table-data='*.events' --file=$HOME/agent_record-before-rebuild.dump agent_record
chmod 600 $HOME/agent_record-before-rebuild.dump
dropdb agent_record
createdb --owner=agent_record_owner agent_record
uv run --frozen --all-packages --all-extras supervision-migrate --dsn "dbname=agent_record"
systemctl --user start permission-queue-supervision-daemon.service
supervision-ctl doctor
```

If you run the service yourself, stop and start that instead of the `systemctl` lines. If the role
`agent_record_owner` does not exist, leave out `--owner`. The dump holds the prompts that were sent
to workers, so keep it private. It leaves out the events, and the review results with them.

The new database does not know the sessions that are open. Run `supervision-ctl register` in each,
or start them again.

## All commands of supervision-ctl

`supervision-ctl COMMAND --help` lists the options. The mail commands print text in your terminal,
and JSON to a session or with `--json`. `inspect` prints text, and the others print JSON.

In your own terminal, use the commands for mail and repair, `status`, and those that take
`--edge-id`. Leave `register`, `spawn`, `bind` and `review-pass` to a session: in a plain shell,
the first three register your pane as an Antigravity session.

| Command | What it does |
|---|---|
| **Look** | |
| `supervision-ctl status` | Lists all sessions, supervisors and links, and the wakes that failed |
| `supervision-ctl workers` | Lists the workers of the session that asks, and their waiting requests |
| `supervision-ctl inspect` | Shows one link: the worker, what the supervisor may approve, waiting requests, last events |
| `supervision-ctl tail` | Shows the last events of a link, and a Codex worker's last messages |
| `supervision-ctl wait` | Waits for the next event of a link |
| **Start and link** | |
| `supervision-ctl spawn` | Opens a worker in a new pane |
| `supervision-ctl bind` | Links a worker to its supervisor, and can allow the supervisor to answer its prompts |
| `supervision-ctl register` | Registers the session that runs it |
| **Instruct** | |
| `supervision-ctl send` | Gives a worker a task |
| `supervision-ctl steer` | Sends a worker a message during its turn |
| `supervision-ctl interrupt` | Stops a worker's turn |
| `supervision-ctl compact` | Compacts a Codex worker |
| `supervision-ctl new` | Starts a fresh session in the worker's pane |
| **Answer and review** | |
| `supervision-ctl approve` | Answers one permission request |
| `supervision-ctl return` | Records what a worker delivered |
| `supervision-ctl review` | Records the supervisor's verdict on it |
| `supervision-ctl review-pass` | Has another program review files, read-only |
| `supervision-ctl review-result` | Shows the result of such a review, also after its pane has closed |
| **End** | |
| `supervision-ctl retire` | Ends a link and closes the worker's pane. `--no-kill-pane` leaves it open |
| **Mail** | |
| `supervision-ctl mail` | Lists the mail that is unread or unanswered |
| `supervision-ctl mail sessions` | Lists the running sessions, your address and the lists |
| `supervision-ctl mail send` | Writes to a session or a group, or answers a message |
| `supervision-ctl mail read` | Shows your unread mail and marks it as read, or shows one message |
| `supervision-ctl mail show` | Shows any message and what became of it, and marks nothing |
| `supervision-ctl mail withdraw` | Takes back a message |
| `supervision-ctl mail list` | Shows or changes the members of a list |
| **Repair** | |
| `supervision-ctl ping` | Says whether the service answers |
| `supervision-ctl doctor` | Checks the service, its sessions and its processes. `--repair` cleans up |

## Set up a computer

You need tmux, `uv`, PostgreSQL, and those of `claude`, `codex` and `agy` that you use.

### 1. Install the plugin

Follow the [repository's README](https://github.com/Denubis/denubis-plugins/blob/main/README.md#install-for-codex-cli)
for each program. In Codex, then trust the plugin's hooks in `/hooks`. Antigravity gets no tools for
mail and supervision, on purpose: it uses `supervision-ctl`.

### 2. Install the command-line tools

They are installed apart from the plugin. From the root of the plugins checkout:

```fish
uv tool install --force "./plugins/denubis-external-agents[daemon]"
```

This puts `supervision-ctl`, `codexw`, `supervision-mcp`, `supervision-migrate` and
`supervision-daemon` into `~/.local/bin`. If permission-queue runs the service on this computer,
leave out `[daemon]`. Do not add `--editable`: such an installation reads the checkout, which the
sandbox of a session in another repository does not let it do.

`claudew` and `agyw` come from
[another plugin](https://github.com/Denubis/denubis-plugins/blob/main/plugins/denubis-plan-and-execute/README.md#runtime-wrappers-and-statusline).

### 3. Create the database

From the root of the plugins checkout:

```fish
createdb agent_record
uv run --frozen --all-packages --all-extras supervision-migrate --dsn "dbname=agent_record"
```

The second command makes the tables. It applies what is missing and can be run again. The service
never changes the tables by itself: it refuses to start until they match.

- The service and this command use the schema `public`. For another, give both the same `--schema`.
- Log in as a user who may act as the owner of the tables.
- New tables belong to the role `agent_record_owner`, if it exists and may create tables in the
  schema, and otherwise to you. `agent_record_app` and `agent_record_reader` get their rights on the
  new tables, if these roles exist. The command creates no roles.

### 4. Start the service

If permission-queue is installed, it runs the service:

```fish
systemctl --user start permission-queue-supervision-daemon.service
```

Otherwise, start it yourself and leave it running:

```fish
supervision-daemon --dsn "postgresql:///agent_record"
```

Run only one of them. The service listens on `/tmp/denubis-supervision-<uid>/hub.sock`, which only
you can open. `--socket` or `DENUBIS_SUPERVISION_SOCKET` names another place, and
`DENUBIS_SUPERVISION_DSN` or `AGENT_RECORD_DSN` can stand in for `--dsn`.

### 5. Connect the command approver (optional)

The approver has its own repository, is installed in `~/.claude/hooks/approver/`, and sets up its
own hooks for Claude Code and Codex. Keep them: the plugin adds its own beside them.

For Antigravity, put the plugin's wrapper around the approver in `~/.gemini/config/hooks.json`.
Without it, the service does not hear of Antigravity's permission requests, and no supervisor can
answer them.

```json
{
  "agy-approver": {
    "PreToolUse": [
      {
        "matcher": ".*",
        "hooks": [
          {
            "type": "command",
            "command": "uv run --script --python '>=3.14' --no-project ~/.gemini/config/plugins/denubis-external-agents/scripts/agy_approver_intake.py --event PreToolUse"
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": ".*",
        "hooks": [
          {
            "type": "command",
            "command": "uv run --script --python '>=3.14' --no-project ~/.gemini/config/plugins/denubis-external-agents/scripts/agy_approver_intake.py --event PostToolUse"
          }
        ]
      }
    ]
  }
}
```

The wrapper passes the approver's answer on unchanged, also when the service is not running. For an
approver in another place, give `--approver-python` and `--approver-script`, or set
`DENUBIS_AGY_APPROVER_PYTHON` and `DENUBIS_AGY_APPROVER_SCRIPT`.

### 6. Check that it works

Inside tmux:

```fish
supervision-ctl doctor
```

Then start a session and look for it in `supervision-ctl mail sessions`.

## Update

First update the plugin in each program, as the
[repository's README](https://github.com/Denubis/denubis-plugins/blob/main/README.md#updating) says.
Then bring the plugins checkout up to date and type these one at a time from its root, in this order:

```fish
uv tool install --force ./plugins/denubis-external-agents
systemctl --user stop permission-queue-supervision-daemon.service
uv run --frozen --all-packages --all-extras supervision-migrate --dsn "dbname=agent_record"
systemctl --user start permission-queue-supervision-daemon.service
supervision-ctl doctor
```

These are the [tools](#2-install-the-command-line-tools), the service, the
[database](#3-create-the-database) and the service again. If you run the service yourself, without
permission-queue, install `"./plugins/denubis-external-agents[daemon]"` instead, and stop and start
your own in place of the `systemctl` lines.

The restart ends the links between supervisors and workers. Each supervisor that still runs is told,
and links them again.

## For somebody who changes the code

[How supervision works](docs/how-supervision-works.md) says which module owns what, how sessions are
recognised, how wakes and approvals are delivered, and how another program can use the service.
