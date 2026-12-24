# Checks by hand

One of these checks needs a reboot and the other a killed process. No automated test covers
either from end to end. Both use the short `crash-recovery` command from the
[README](../README.md#use).

## A session that was running at a reboot

This checks that a session is reported as a crash after a reboot, even when an unrelated
process now has the process number of its launcher.

1. In any project, start a session with `claudew` and send one message.
2. Check that `crash-recovery list-live` lists the session's folder.
3. Save your other work, then reboot with the session still running.
4. Run `crash-recovery triage`.

The session must be under "Probable system-crash victims", with `hard_crash` and
`liveness_boot_id_mismatch`. If it is not, look at `current_boot_id()` in `liveness.py` and
at the order of the rules in `classify.py`.

## An idle session whose launcher was killed

This checks that the liveness file shows what the transcript cannot: the last turn was
finished, but the launcher was killed.

1. In any project, start a session with `claudew`, send one message, and wait for the
   reply. Type nothing more.
2. Find the launcher's process number with `crash-recovery list-live`, then kill it from
   another terminal: `kill -9 <pid>`.
3. Check that `~/.claude/run/<pid>.live` is still there.
4. Run `crash-recovery triage`.

The session must be under "Needs investigation", with `borderline` and
`liveness_dead_pid_concluded_tail`. It is not listed as a crash victim, because the finished
turn leaves nothing to resume. If it is `concluded`, the scan ignored the liveness file:
look at the liveness lookup in `scan.py` and at the order of the rules in `classify.py`.
