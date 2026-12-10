# ADR 0040 — The shared supervision library is an installable package in this plugin; the daemon lives in the private repository and depends on it, never the reverse

**Status:** Accepted (2026-10-24). Rules where ADR 0039's local service lives and
answers the ADR 0034 question of how the private repository reaches the Codex classifier.
Extends ADR 0037's package into something the private repository can depend on.

## Authority evidence

Original human messages in session `3d3778b3-cc7f-4fd5-9aaa-8bc5704aeb29`
(`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/3d3778b3-cc7f-4fd5-9aaa-8bc5704aeb29.jsonl`):

- Line 1561, `user` record `61032644-c726-48c3-940f-c8836dce4b16` (2026-10-23T23:34:39Z,
  2026-10-24 10:34 Australia/Sydney), answering "Does the daemon live in the private
  permission-queue repository, with this plugin shipping only the hook clients and the
  driver verbs?": "I mean, there or here is fine, noting that we're building infra here
  that depends on there? or vice versa? So long as we're consistent, and building a
  library that handles common things, rather than a bunch of oneoff scripts"
- Line 1571, `user` record `2d4947e5-5805-4a98-9475-c09df5915509` (2026-10-23T23:35:27Z),
  answering "Is that the ruling: shared library in this plugin as an installable package,
  daemon in the private repository depending on it, and the private repo's path-load of
  `codex_supervisor.py` replaced by that dependency?": "ok, that's fine."

Exact raw-record resolver:

```sh
sed -n '1561p;1571p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/3d3778b3-cc7f-4fd5-9aaa-8bc5704aeb29.jsonl
```

The first answer was indifferent on the address and firm on the principle; the second
accepted the concrete direction derived from that principle, which is what this ADR
records.

Brian approved this amendment in Antigravity transcript line 2264
(`USER_EXPLICIT`, `step_index` 2263, 2026-12-10T01:52:19Z):
“ok, hooks updated, you've bene restarted, please go get sol to do the work. those ADRs seem fine”

```sh
sed -n "2264p" /home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl
```

The shared socket follows the earlier ruling at line 800: “Sure sockets are fine.
Proper liunx sockets seem much more traditional than whatever nonsense we're trying
here? Is this multi-client friendly?”

```sh
sed -n '796p;800p' /home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl
```

## Context

ADR 0039 rules that supervision events and mail go through one local Postgres-backed
service, with hooks making one call each. ADR 0034 moved the permission-queue
experiment, which reads Claude's session registry, to Brian's private repository
because it is deployment-specific. The plugin must work independently on macOS.

## Decision

1. The shared library is an installable Python package inside this plugin, a uv
   workspace member of this repository, growing out of ADR 0037's package. It owns:
   the service protocol and message types; the Record schema and its migrations; tmux and
   pane inspection; Claude and Codex session-registry reading and screen classification;
   the hook client; and the driver verbs behind `codex_supervisor.py` and
   `claude_supervisor.py`.
2. The private repository owns deployment of the daemon, including the Postgres
   credentials, opt-in user unit and permission-queue viewer. Hooks, command-line
   clients and the viewer share a multi-client Unix socket at
   `/tmp/denubis-supervision-<uid>/hub.sock` by default, with directory mode `0700`
   and socket mode `0600`. `DENUBIS_SUPERVISION_SOCKET` overrides the path.
   Production startup requires a reachable Postgres store and fails closed when
   it is unavailable. Volatile storage requires explicit test-mode selection.
   The multi-session viewer uses `AgySupervisionBridge` to surface escalated
   approvals from the watched tmux server and return decisions to the daemon.
3. The deployment dependency runs from the private repository to this plugin.
   Pin permission-queue to the merged revision that contains the installable
   `denubis-supervision` package.
4. The private repository's path-load of `codex_supervisor.py` is replaced by that
   dependency. The Codex screen classifier (`BUSY_SPINNERS`, `classify_snapshot`,
   `ObservationKind`, `held_sessions`, `_main_rollout`) has one owner, the package, and
   no copies.
5. Anything a hook, driver, or the daemon needs twice is written once, in the package.
   One-off scripts are not the pattern.

## Consequences

- The package needs a version the private repository can pin; the repository's existing
  plugin version-bump contract (plugin.json, marketplace.json, CHANGELOG together) covers
  it, and the package version moves with the plugin's.
- `codex_supervisor.py` and `claude_supervisor.py` are thin entry points, so the
  `supervising-codex` skill's invocation, `uv run --no-project --no-config python
  plugins/denubis-external-agents/scripts/codex_supervisor.py`, keeps working; whether
  that invocation becomes a console entry point is an implementation choice.
- The ADR 0034 question "should permission-queue keep loading `codex_supervisor.py` from
  this checkout" is answered: no, it depends on the package.
- The daemon's own design, schema and tests are the private repository's work; this
  plugin's work is the package, the hooks, and the drivers as clients of a protocol the
  package defines.
