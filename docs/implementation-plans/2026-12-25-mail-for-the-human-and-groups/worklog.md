# Worklog: mail, phases 3 and 4

- 2026-12-25: who counts as the human was tried with `find_caller` in a private tmux 3.8 server. The first command of a pane, a command below a shell, one in a pipe and one in `display-popup` are the human. `run-shell`, a `#(...)` of the status line and `setsid` in a pane are nobody.
- 2026-12-25: the statement for `mail` ran on the PostgreSQL server of the test suite with 20,000 messages. The figures are in [statements-and-locks.md](statements-and-locks.md).
- 2026-12-25: `argparse` accepts a word that is a command with options of its own and also begins others. The later word decides which command runs.
- 2026-12-25: the lock of a list was tried as the service's role on the PostgreSQL server of the test suite. `FOR UPDATE` was refused for want of the right. `LOCK TABLE ... IN SHARE ROW EXCLUSIVE MODE` was allowed, put two changes of a new list in order, and met `end` in both orders without a deadlock. The corrected statement for `mail` ran there too, for each kind of reader of a group message.
