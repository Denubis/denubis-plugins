# Architecture — denubis-plugins

This directory covers cross-cutting system boundaries, limits that apply across plugins,
and decision records. A single plugin's setup and behaviour belong to its own manifests,
sources, and `plugins/<name>/README.md`; the plugin catalogue is in the
[repository README](../../README.md).

## Living documents

- [`instruction-control/0-context.md`](instruction-control/0-context.md) — how global and
  project instructions, output style, hooks, skills, project memory, transcripts,
  decisions, and tests combine in Claude Code, Codex, and Antigravity sessions.
- [`plugins/denubis-hook-branch-bg/0-context.md`](plugins/denubis-hook-branch-bg/0-context.md)
  — how the terminal colours reach tmux and the terminal, and the command that generates
  the colour table.
- [Supervision package guide](../../plugins/denubis-external-agents/docs/how-supervision-works.md#where-to-look-in-the-supervision-package)
  — how the daemon, clients, stores and harness adapters share request and process ownership.
- [`constraints.md`](constraints.md) — limits that apply across the repository or between
  plugins, and how each is verified.
- [`decisions/README.md`](decisions/README.md) — the decision records and how to write one.

## Conventions

- **One owner per fact:** do not repeat plugin lists, version numbers, or module internals
  here when a manifest, plugin README, or source file already states them. Link to the
  owner.
- **Boundary by behaviour:** document a cross-cutting behaviour by the system boundary that
  owns it, not by marketplace folder. Each system page is a `0-context.md`; add deeper
  levels only when they protect a useful design boundary.
- **Current state only:** living architecture describes the implemented system. Prospective
  designs stay in `docs/design-plans/` until they ship. Retired documents are indexed in
  [`docs/archive/README.md`](../archive/README.md) and read from Git history.
- **Evidence pointers:** a current technical claim cites a resolvable file and symbol or
  structural location; a historical claim also cites the commit. A ruling cites the raw
  transcript record and its exact resolver.
- **External observations:** a machine-local or external fact names the artifact, the
  observation date, and an identity such as a digest. It is a snapshot, not source truth.
