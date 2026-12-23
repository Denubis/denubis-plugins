# denubis-plugins

You are the owner and long-term maintainer of this codebase, and its design is up to you.

Last verified: 2026-12-22

Shared source repository for Claude Code, Codex, and Antigravity CLI plugins (`plugins/`), plus workspace experiments (`experiments/`). Single-developer marketplace; direct merge to `main` is canonical (`.ed3d/merge-policy`).

## Runtime and tooling

- Python targets 3.14 or newer; modern 3.14 syntax is intentional. A script declaring an older PEP 723 floor follows "Python runtime" in `docs/architecture/constraints.md`.
- Invoke repository Python and tools through `uv run`; prefer console entry points over `python -m`. Authority: `ccchat:v1:claude:64611e50-8793-451a-82ca-0b4fc5264e02:uuid:e3d35d8d-bfe1-4677-adc1-e92ef3ad6e9d` and `ccchat:v1:claude:64611e50-8793-451a-82ca-0b4fc5264e02:uuid:8fc827c0-b9d3-4e7d-8f92-268a7743e930` (raw records: `/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/64611e50-8793-451a-82ca-0b4fc5264e02.jsonl:58` and `:69`).
- Python hooks launch through `uv` at the repository floor, never through a bare `python3`; follow "Hook launcher contract" in `docs/architecture/constraints.md`. A hook that reaches a local service makes one call and exits 0 when the service is absent.
- Resolve a cited chat message with `cc-search-chats context <ccchat locator> --json`. A bare message UUID does not resolve.

### Context7

- Claude Code: `mcp__context7__resolve-library-id`, `mcp__context7__query-docs`
- Codex: `mcp__context7__resolve_library_id`, `mcp__context7__query_docs`
- Prohibited: `npx ctx7`
- Reason: call the authenticated MCP tools, in the order given. A shell subprocess does not inherit the MCP credential and falls back to a separate quota.

## Commands

- `uv sync --all-packages --all-extras` — set up a fresh checkout or worktree (`.ed3d/worktree-setup.md`).
- `uv run --frozen --all-packages pytest -q` — full Python suite. `DENUBIS_LIVE_TESTS=1` adds the live Postgres, tmux, and harness tests.
- `bats tests/<name>.bats` — one shell integration suite.
- `scripts/lint.sh [--staged] [FILE...]` — lint, format, type, complexity, and dead-code report for Python.
- `scripts/lint.sh --other` — the TypeScript plugins' tests, `shellcheck`, and every bats suite. The commit hook adds `--staged`, which runs only those that the staged files need.
- `claude plugin validate . --strict` — validate the Claude marketplace and plugin manifests.
- `uv run --frozen python3 plugins/denubis-git-commit/scripts/check_durable_records.py` — check durable-record citations.
- `scripts/install_antigravity_plugins.sh` — validate and install the Antigravity-compatible plugins.

## Repository layout

- `plugins/<name>/` — self-contained plugins. Shared skills live once under `skills/<skill>/SKILL.md`. A plugin has a manifest for each harness it supports: `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`, and a root `plugin.json` for Antigravity. `hooks/`, `agents/`, `scripts/`, `docs/`, and `README.md` appear where needed.
- `.claude-plugin/marketplace.json` and `.agents/plugins/marketplace.json` — the Claude Code and Codex plugin catalogues.
- `instructions/` — source and compiler for each harness's global instructions.
- `experiments/` — experimental workspace packages.
- `scripts/` — linting, Antigravity installer, and maintenance tools.
- `docs/` — architecture, decisions, plans, audits, review rubrics, open work, and the archive index.
- `tests/` — repository tests and skill evaluations.

## Repository contracts

- **Version sync:** a plugin version bump updates, in the same release change, every versioned file the plugin has and a top-of-file `CHANGELOG.md` entry. The versioned files are `.claude-plugin/plugin.json` with its `.claude-plugin/marketplace.json` entry for a Claude Code plugin, and `.codex-plugin/plugin.json` for a Codex plugin. The Antigravity `plugin.json` holds only `name`, and `.agents/plugins/marketplace.json` holds no version. Tests travel with the implementation they establish.
- **Single-concern plugins:** each plugin owns one coherent concern unless its orchestration boundary explicitly requires a mixed bundle. Every plugin name starts with `denubis-`, which sets this fork apart from upstream `ed3d-plugins`; hooks-only plugins also carry the `hook-` infix (ADR 0050).
- **Schema constants from the authoritative source:** derive CHECK values, enum members, and valid-state tuples from the authoritative implementation at the point of use, never from memory or documentation.
- **Conflicting external sources:** record both with citations and verification dates, label each claim `observed` or `documented`, and gate behaviour on the conservative intersection until the conflict is resolved.

## Finding aids

- User guide and plugin catalogue: `README.md`, and `plugins/<name>/README.md` where present.
- Cross-cutting architecture, documentation conventions, and constraints: `docs/architecture/README.md`.
- Design decisions: `docs/architecture/decisions/`.
- Open work: `docs/issues.md`. Retired documents: `docs/archive/README.md`.
- Reviews of instruction, skill, hook, evidence, or deployment-control changes: `docs/review-rubrics/instruction-control.md`.
- Lint, test, and hook gates: `.ed3d/testing-guidance.md` when present, otherwise `pyproject.toml` and `.pre-commit-config.yaml`.
- Task-invocation syntax and directive structure: `denubis-extending-agents:writing-claude-directives`.
- Repository search flags, scope, and negative-result handling: `denubis-plan-and-execute:using-code-search`.
- Project memory: resolve the Git common directory, inventory its parent's `.notes/` including hidden and ignored files, and open relevant bodies and sources (`denubis-project-notes:scanning-project-notes`).
