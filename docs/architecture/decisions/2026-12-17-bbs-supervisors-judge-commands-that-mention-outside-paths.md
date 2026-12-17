# ADR 2026-12-17-bbs-supervisors-judge-commands-that-mention-outside-paths — A path in a command's text is shown to the supervisor and does not refuse the approval

**Status:** Accepted (2026-12-17). Records a human ruling. Amends the directory limit of
[ADR 0022](0022-mandate-rails-are-expiry-and-directory-only-and-the-blind-approve-is-soft-retired.md).

## Authority evidence

Brian, 2026-12-17T08:18:56Z, asked "Should a supervising agent be allowed to use its own
judgement to approve a worker's command that mentions a file outside the allowed folder?":
"yes especially if it is temporary work, as I have said multiple times"

```sh
sed -n '12712p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl
```

The request that raised it read `/proc/loadavg` before a test run. The daemon refused the
supervisor's authority over it as "outside rails".

## Decision

- A path outside the grant's folder that appears in a command's text does not refuse an
  approval. The daemon names those paths to the supervisor, who judges whether the command
  is safe and needed for the task, then approves, declines or passes it to the human.
- The grant's expiry still applies, and the worker's own working directory must still be
  inside the grant's folder or a temporary directory.
- `/var/tmp` is a temporary directory, as `/tmp` is.

## Consequences

A supervisor can approve a command that changes files outside the folder. Its judgement is
the control. The ruling is about commands: a file change whose target is outside the folder
and outside temporary directories is still refused.
