# ADR 2026-12-17-bbs-temporary-files-are-inside-every-grant — A supervisor may approve work on temporary files

**Status:** Accepted (2026-12-17). Records a human ruling. Amends the directory limit of
[ADR 0022](0022-mandate-rails-are-expiry-and-directory-only-and-the-blind-approve-is-soft-retired.md).

## Authority evidence

Brian, 2026-12-16T22:32:28Z, after a Claude worker's write under `/tmp` was refused as
"outside rails" and passed to them: "um, what the fuck? why is my decsion needed? It's a
fucking tmpdir. WHAT THE FUCK?"

```sh
sed -n '4640p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl
```

## Decision

A path inside `/tmp` or the system temporary directory, after symlinks are resolved, is
inside every live grant. Everywhere else, ADR 0022's directory limit stands. The
supervisor still judges the request, and the expiry still applies.

## Consequences

The human is no longer asked about throwaway files. A request with a
target the daemon can see outside both places is still refused. The daemon does not look
for paths inside Claude and Antigravity shell commands, so the supervisor reads those.
