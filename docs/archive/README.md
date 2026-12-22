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
| `37bc034c:docs/2026-04-16-skill-coherence-review.md` | Decisions and progress log of a review of every skill in April 2026 | The skills themselves |

These handovers were written for a later session to pick up. None records finished work:

| Document | What it was | What happened |
|---|---|---|
| `37bc034c:docs/handover-adr-enrichment.md` | Proposal, 2026-04-08, to add status, consequences, confidence, and re-evaluation fields to the design and architecture templates | The confidence and re-evaluation fields were not added. Decisions moved to [`docs/architecture/decisions/`](../architecture/decisions/README.md) |
| `37bc034c:docs/handover-branch-bg-colour.md` | Measurements and a proposed colour mapping, 2026-10-09 | `denubis-hook-branch-bg` 0.3.0 shipped a different design; `plugins/denubis-hook-branch-bg/scripts/palette.py` generates it |
| `37bc034c:docs/handover-codex-watch-mod.md` | Proposed Claude Code mod to watch Codex and show which session is waiting, 2026-10-09 | Not built. `denubis_supervision` now watches workers ([ADR 2026-12-06](../architecture/decisions/2026-12-06-bbs-any-to-any-supervision-core.md)); the waiting-session view is ISSUE-18 |
| `37bc034c:docs/handover-statusline-mod.md` | Proposed Claude Code mod for the status line and the Fable quota, 2026-10-09 | Not built. ISSUE-15 and ISSUE-17 |
| `37bc034c:docs/handover-usage-forecast-model.md` | First measurements and a proposed model for weekly quota, 2026-10-09 | `scripts/usage_profile.py` holds the measurements; the model is ISSUE-16 |

## Retired earlier

| Document | What it was | Where the subject lives now |
|---|---|---|
| `7f7d3d04:deployment/instruction-control/foa4008439`, retired 2026-10-21 (local tag `instruction-control-candidate-foa4008439`) | A candidate set of global instructions for one machine that was never adopted, with its manifest and tests | [`docs/architecture/instruction-control/0-context.md`](../architecture/instruction-control/0-context.md) |
