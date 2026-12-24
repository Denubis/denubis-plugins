# Archive index

Retired documents are removed from the working tree and read from Git history. A path
written as `<commit>:<path>` opens with:

```bash
git show <commit>:<path>
```

Open work is tracked in [`docs/issues.md`](../issues.md), not here.

## Retired on 2026-12-22

Commit `37bc034c` is a snapshot that holds all of them as they were when they were retired.

| Document | What it was | Where the subject lives now |
|---|---|---|
| `37bc034c:CLAUDE.md` | The project instruction file, written for Claude Code | [`AGENTS.md`](../../AGENTS.md), which every harness reads |
| `37bc034c:.ed3d/tools.md` | Tool versions and paths observed on Brian's machine in July and August 2026, plus the Context7 rule | The Context7 rule and commands are in [`AGENTS.md`](../../AGENTS.md). Versions are read from the installed tools |
| `37bc034c:docs/2026-04-16-skill-coherence-review.md` | Decisions and progress log of a review of every skill in April 2026 | The skills themselves |
| `37bc034c:docs/architecture/constraints.md` | The constraints page as it stood, with the crash-recovery build record and a dated history of every change to the page | [`docs/architecture/constraints.md`](../architecture/constraints.md) holds the constraints in force |
| `37bc034c:docs/architecture/database.md` | The crash-recovery database described column by column | [`plugins/denubis-crash-recovery/docs/database.md`](../../plugins/denubis-crash-recovery/docs/database.md); `db.py` owns the columns |
| `37bc034c:docs/architecture/glossary.md` | Definitions of skill, hook, and crash-recovery terms, May to August 2026 | The plugin READMEs, skills, and code that use each term |
| `37bc034c:docs/architecture/personae.md` | A description of the one person who uses these plugins and how he works, May to September 2026 | [`AGENTS.md`](../../AGENTS.md) records that the marketplace has one developer, and the [repository README](../../README.md) lists its requirements |
| `37bc034c:docs/architecture/plugins/<plugin>/0-context.md` (every page except `denubis-hook-branch-bg`) | A context diagram and contract summary for each plugin | Each plugin's manifests, skills, sources, and README. The plugin catalogue is in the [repository README](../../README.md) |

These handovers were written for a later session to pick up. None records finished work:

| Document | What it was | What happened |
|---|---|---|
| `37bc034c:docs/handover-adr-enrichment.md` | Proposal, 2026-04-08, to add status, consequences, confidence, and re-evaluation fields to the design and architecture templates | The confidence and re-evaluation fields were not added. Decisions moved to [`docs/architecture/decisions/`](../architecture/decisions/README.md) |
| `37bc034c:docs/handover-branch-bg-colour.md` | Measurements and a proposed colour mapping, 2026-10-09 | `denubis-hook-branch-bg` 0.3.0 shipped a different design; `plugins/denubis-hook-branch-bg/scripts/palette.py` generates it |
| `37bc034c:docs/handover-codex-watch-mod.md` | Proposed Claude Code mod to watch Codex and show which session is waiting, 2026-10-09 | Not built. `denubis_supervision` now watches workers ([ADR 2026-12-06](../architecture/decisions/2026-12-06-bbs-any-to-any-supervision-core.md)); the waiting-session view is ISSUE-18 |
| `37bc034c:docs/handover-statusline-mod.md` | Proposed Claude Code mod for the status line and the Fable quota, 2026-10-09 | Not built. ISSUE-15 and ISSUE-17 |
| `37bc034c:docs/handover-usage-forecast-model.md` | First measurements and a proposed model for weekly quota, 2026-10-09 | `scripts/usage_profile.py` holds the measurements; the model is ISSUE-16 |

## Retired on 2026-12-24

| Document | What it was | Where the subject lives now |
|---|---|---|
| `8c34a501:docs/implementation-plans/2026-12-11-supervision-lifecycle-restructure-and-peer-review/worklog.md` | The supervision plan's worklog as it stood, with the planning evidence of 2026-12-11 and the entries up to 2026-12-12 | [`worklog.md`](../implementation-plans/2026-12-11-supervision-lifecycle-restructure-and-peer-review/worklog.md) holds the entries from 2026-12-17 |
| `0ad12afe:docs/test-plans/2026-02-18-maintain-arch-docs.md` | The manual test plan for the two architecture-documentation skills, February 2026 | [`maintain-architecture`](../../plugins/denubis-plan-and-execute/skills/maintain-architecture/SKILL.md), the one skill that replaced them |
| `0ad12afe:docs/test-plans/2026-05-08-crash-recovery.md` | The manual test plan for `denubis-crash-recovery` 1.0.0, May 2026 | [`plugins/denubis-crash-recovery/README.md`](../../plugins/denubis-crash-recovery/README.md) |
| `ae6ad8b9:plugins/denubis-plan-and-execute/docs/coding-effectively-design.md` | The design of the `coding-effectively` skill and the skills it routes to, with the Python tools and conventions it assumed | [`coding-effectively`](../../plugins/denubis-plan-and-execute/skills/coding-effectively/SKILL.md) and the skills in its table, which take tools and conventions from each project instead |

The worklog's retired entries cite prompt and return files that were never tracked. They
exist only on Brian's machine.

## Retired earlier

| Document | What it was | Where the subject lives now |
|---|---|---|
| `4aa5c1b6:docs/design-plans/2026-10-24-claude-supervision-spec.md`, `4aa5c1b6:docs/design-plans/2026-10-24-supervision-infrastructure.md` with its plan folder `4aa5c1b6:docs/implementation-plans/2026-10-24-supervision-infrastructure`, and the folder `4aa5c1b6:docs/design-plans/2026-10-09-cross-provider-messaging`, retired 2026-12-10 | The October 2026 specification and designs for supervision and for mail between agents | [ADR 2026-12-06](../architecture/decisions/2026-12-06-bbs-any-to-any-supervision-core.md) and the [design of 4 December 2026](../design-plans/2026-12-04-any-to-any-supervision-loop.md) |
| `7f7d3d04:deployment/instruction-control/foa4008439`, retired 2026-10-21 (local tag `instruction-control-candidate-foa4008439`) | A candidate set of global instructions for one machine that was never adopted, with its manifest and tests | [`docs/architecture/instruction-control/0-context.md`](../architecture/instruction-control/0-context.md) |
