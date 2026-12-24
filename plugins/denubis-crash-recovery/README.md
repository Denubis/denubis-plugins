# denubis-crash-recovery

Finds the Claude Code sessions on this computer that ended abnormally, and gives you the
command that resumes each one. It reads the files that Claude Code and the `claudew`
launcher leave behind, and calls each session live, crashed, borderline, concluded or
irrecoverable by fixed rules. The result is kept in a database. `~/llm-resume.md` is
written from that database, so do not edit the file by hand.

## Install

```text
/plugin install denubis-crash-recovery@denubis-plugins
```

The [repository README](https://github.com/Denubis/denubis-plugins/blob/main/README.md#install-for-claude-code)
explains how to add the marketplace first. You also need [`uv`](https://docs.astral.sh/uv/).

Start your sessions with `claudew`, the launcher in `denubis-plan-and-execute` 2.32.2 or
later ([how to install it](https://github.com/Denubis/denubis-plugins/blob/main/plugins/denubis-plan-and-execute/README.md#claudew-scriptsclaude-wrappersh)).
It leaves a small liveness file in `~/.claude/run/` while a session runs, and that file is
the evidence of a crash. A session started any other way is never reported as a crash, or
as live. If it stopped in the middle of something, it is listed under "Needs
investigation"; if its ending is not recognised, the report only counts it.

## Use

In Claude Code, type `/denubis-crash-recovery:triage`. The skill runs the report, offers to
add notes and to prune, and writes `~/llm-resume.md`.

From a terminal, this command prints the report. It finds the newest installed version of
the plugin, and works in fish, bash and zsh:

```bash
uv run --project "$(printf '%s\n' ~/.claude/plugins/cache/denubis-plugins/denubis-crash-recovery/*/ | sort -V | tail -n 1)scripts/crash_recovery" crash-recovery triage
```

For daily use in fish, save it as a function once. It stays right after an update:

```fish
function crash-recovery --description "Find and resume crashed Claude Code sessions"
    set -l installed ~/.claude/plugins/cache/denubis-plugins/denubis-crash-recovery/*/
    uv run --project $installed[-1]scripts/crash_recovery crash-recovery $argv
end
funcsave crash-recovery
```

The rest of this page uses that short form. Run `crash-recovery init` once before the first
report.

| Command | What it does |
|---|---|
| `crash-recovery init` | Creates the database, or brings an older one up to date. Run it again when a command asks for it. |
| `crash-recovery triage` | Scans, then prints the report. Sessions that need no action are only counted; `--all` lists them too. |
| `crash-recovery regenerate` | Scans, then writes every session to `~/llm-resume.md`. |
| `crash-recovery scan` | Scans and updates the database only. |
| `crash-recovery render` | Writes `~/llm-resume.md` from the database, without a scan. |
| `crash-recovery list-live` | Lists the `claudew` sessions running now. `--json` gives JSON. |
| `crash-recovery history <uuid>` | Shows how a session's classification changed. |
| `crash-recovery note <uuid> "<text>"` | Puts your note on a session, which also protects it from pruning. `--clear` in place of the text removes the note. |
| `crash-recovery prune --dry-run` | Lists the concluded sessions whose transcripts are gone. |
| `crash-recovery prune --confirm` | Deletes those sessions and their history from the database. Nothing records what was deleted. |

`crash-recovery <command> --help` describes each command. Exit code 0 is success. 1 is a
valid call with no result, such as `history` for an unknown session or `prune` without
`--confirm`. 2 is a refused call, such as `note` for an unknown session.

## Settings

An option on the command line wins over the variable.

| What it sets | Option | Variable | Default |
|---|---|---|---|
| Database | `--db` | `CRASH_RECOVERY_DB` | `~/.claude/crash-recovery.db` |
| Liveness files | `--run-dir` | `CRASH_RECOVERY_RUN_DIR` | `~/.claude/run` |
| Claude Code transcripts | `--projects-root` | `CRASH_RECOVERY_PROJECTS_ROOT` | `~/.claude/projects` |
| tmux-resurrect snapshots | `--resurrect-dir` | `CRASH_RECOVERY_RESURRECT_DIR` | `~/.byobu-sessions` |
| Resume file | `--output` | `CRASH_RECOVERY_RESUME_PATH` | `~/llm-resume.md` |

`claudew` reads `CRASH_RECOVERY_RUN_DIR` too. Set it where both `claudew` and
`crash-recovery` get it, or the scan looks in a folder that `claudew` does not write to.

## Limits

- `scan`, `triage`, `regenerate` and `list-live` run on Linux only, because they read the
  kernel's boot id to tell whether the computer has restarted. The other commands work on
  any system that has the database.
- The folders for the liveness files and the resume file must be on a local filesystem.
  A network or FUSE filesystem (NFS, CIFS, sshfs) is refused, and the message names the
  setting to change.
- `prune` deletes only sessions whose transcripts disappeared since the last scan. The next
  scan calls such a session irrecoverable, and `prune` leaves it in the database.

## Repair

- **The scan finds no sessions.** Check that `~/.claude/projects` holds transcripts, and
  that `CRASH_RECOVERY_PROJECTS_ROOT` does not point elsewhere.
- **A crash is not reported.** Check that the session was started with `claudew`, and that
  `CRASH_RECOVERY_RUN_DIR` is the same for `claudew` and the scan.
- **`claudew` stops with `Permission denied`.** It cannot write its liveness file. Make
  `~/.claude/run/` writable by you.
- **Files ending in `.live.tmp` collect in `~/.claude/run/`.** Each is from a launch that was
  cut short, and the scan ignores them. While no `claudew` is starting, remove them:
  `find ~/.claude/run/ -name '*.live.tmp' -delete`.
- **The database is damaged.** Build it again. This loses your notes and the history of
  each session:

  ```bash
  rm ~/.claude/crash-recovery.db*
  crash-recovery init
  crash-recovery scan
  ```

## For maintainers

[The database](docs/database.md) explains the schema and how to change it.
[Checks by hand](docs/manual-checks.md) gives the two checks that no automated test covers.
