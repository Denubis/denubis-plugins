# Any-to-Any External Peer Review Skill

**Closed 24 December 2026.** Replaced by the
[11 December design](2026-12-11-supervision-lifecycle-restructure-and-peer-review.md), which
owns its decisions. Until that is built, the review skill is
[codex-peer-review](../../plugins/denubis-external-agents/skills/codex-peer-review/SKILL.md).

## Purpose

Refactor `plugins/denubis-external-agents/skills/codex-peer-review/` onto the shared `denubis-supervision` any-to-any `review-pass` infrastructure so that any live CLI harness (**Claude Code**, **Codex CLI**, or **Antigravity CLI (`agy`)**) can invoke a provenance-checked, cross-model critical peer review against a *different* harness using one generalised external peer-review skill rather than a Codex-only bash script.

## Authority Sources

| Decision or prompt | Exact source | Resolver | Resolution condition |
|---|---|---|---|
| Seed question: refactor `codex-peer-review` onto any-to-any infra and generalise as a peer review skill | `antigravity:72fff05e-8764-479c-9c7b-8914ecefcdaa` line 2655 (`2026-12-10T06:05:49Z`) | `sed -n '2655p' /home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl` | One `USER_INPUT` record asking *"oh, and do we need to refactor the other codex peer review skill to use this infra and generalise it as a peer review skill within the aegis of any to any?"* |
| Capture notes as the start of a design plan | `antigravity:72fff05e-8764-479c-9c7b-8914ecefcdaa` line 2668 (`2026-12-10T06:10:14Z`) | `sed -n '2668p' /home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl` | One `USER_INPUT` record stating *"take notes into the start of a design plan"* |
| Supervision `review-pass` as the shared transport for cross-model critical peer review & paper review | `docs/design-plans/2026-12-04-any-to-any-supervision-loop.md` (`2026-12-09`) | `sed -n '1,45p' docs/design-plans/2026-12-04-any-to-any-supervision-loop.md` | Accepted design plan locking cross-harness `review-pass`, gitignore staging, `--include-confirmed`, and `grep -nF` quote provenance |
| Proposer never verifies its own work | `docs/architecture/decisions/2026-11-08-bbs-proposer-never-verifies.md` | `sed -n '1,120p' docs/architecture/decisions/2026-11-08-bbs-proposer-never-verifies.md` | Accepted ADR requiring an independent verifier |
| Critiques require demonstrated flaws | `docs/architecture/decisions/2026-11-08-bbs-critiques-need-demonstrated-flaws.md` | `sed -n '1,189p' docs/architecture/decisions/2026-11-08-bbs-critiques-need-demonstrated-flaws.md` | Accepted ADR prohibiting speculative edge-case epicycles |

## Current State (Observed 2026-12-10)

- **`plugins/denubis-external-agents/skills/codex-peer-review/SKILL.md` & `codex-peer-review.sh`:**
  - Invokes standalone `codex-peer-review.sh` directly against OpenAI's `codex` CLI (`gpt-6-sol` / lowest-priority `-sol` slug via `codex_supervisor.py --default-model` at `xhigh`, with Astra/Fable gated behind explicit human model+effort naming).
  - Stages the target's git repo (minus gitignored files and binaries) plus the `critical-peer-review` rubric into `/tmp`, gates extra out-of-repo files behind `--include <path> --include-confirmed`, writes `./.review/<target>.<timestamp>.REVIEW.md` (with self-ignoring `.gitignore`), and relies on the caller manually running `grep -nF` checks before presenting the review source-tagged as Codex's voice.
  - Only mentions `supervision_review_pass` / `supervision-ctl review-pass` in one row of its Quick Reference table.
- **`denubis-supervision` `review-pass` (merged to `main` in `denubis-external-agents` `0.25.0`):**
  - Already supports all 6 cross-harness directions (`Claude ↔ Codex ↔ agy`), refuses same-harness review passes, stages gitignore-clean snapshots, gates external paths behind `--include-confirmed`, enforces read-only reviewer flags (including mechanical `agy` file+shell deny), runs automatic `grep -nF` quote+line verification (`provenance.verified` / `provenance.unverified`), persists durable results in PostgreSQL (`agent_record`, readable via `supervision-ctl review-result --pass-id / --dispatch-id / --edge-id`), supports configurable `--timeout` (default `1800` s), and auto-retires the reviewer pane.
- **`plugins/denubis-academic/skills/paper-review/SKILL.md`:**
  - Already cross-references `review-pass` for cross-model manuscript review passes (`0.21.1`).

## Proposed Direction (Draft for Discussion)

1. **Generalise the skill under `plugins/denubis-external-agents/skills/`** so any caller (`Claude`, `Codex`, or `agy`) can request an independent cross-model critical peer review against a different harness via `supervision-ctl review-pass` (or `supervision_review_pass` MCP tool where available).
2. **Preserve non-negotiable invariants from `codex-peer-review`:**
   - **Disclosure boundary:** repo minus gitignored files & binaries; explicit `--include` manifest + `--include-confirmed` gate for out-of-repo or gitignored paths.
   - **Model & effort attribution:** report exact reviewer harness, model, and effort from the run; keep Astra/Fable explicit human naming/effort gate intact.
   - **Provenance gate:** mechanical `grep -nF` quote+line verification (`review-pass` already performs this) before any finding is presented; discard confabulations rather than presenting fabricated quotes.
   - **Separate voice:** present findings source-tagged as the external reviewer's voice without silently merging or re-ranking into the host model's own verdict.
   - **Focus-note discipline:** require a target path and a one-line focus note rather than hand-built orientation READMEs or manual `context/` folders.
3. **Daemon-up vs daemon-down behaviour:**
   - Primary path: `supervision-ctl review-pass` / `supervision_review_pass` when `supervision-daemon` is reachable.
   - Fallback (to be decided below): keep `codex-peer-review.sh` only when the daemon is unavailable (or retire it once `systemd --user` keeps the daemon running reliably).

## Open Design Questions (To Settle Before Implementation)

1. **Skill naming & backwards compatibility:** Should the generalised skill be named e.g. `external-peer-review` (with `codex-peer-review` kept as a thin redirect/alias or retired), or should `codex-peer-review` itself be renamed in place?
2. **Default target harness selection:** When the user asks for an external peer review without naming a target harness:
   - Claude caller → default `codex` (Sol) or `agy`?
   - `agy` caller → default `codex` (Sol) or `claude`?
   - Codex caller → default `claude` or `agy`?
   - Should the skill support optional multi-critic fan-out (e.g. launching two parallel cross-harness `review-pass` runs) or stay strictly single-critic per invocation?
3. **On-disk `./.review/<target>.<timestamp>.REVIEW.md` artefact:** Should `review-pass` (or a thin skill helper) continue writing a gitignored `./.review/...REVIEW.md` file alongside the durable PostgreSQL `agent_record` return, or is Postgres + `supervision-ctl review-result --pass-id` sufficient?
4. **Rubric injection:** How should `review-pass` load the `critical-peer-review` rubric (and optional `paper-review` rubric) cleanly across Claude, Codex, and `agy` caches without assuming a single checkout path?
5. **Fate of `codex-peer-review.sh` and `codex_supervisor.py --default-model`:** Once `permission-queue-supervision-daemon` runs as a `systemd --user` service, should `codex-peer-review.sh` stay as a daemon-down fallback or be retired (consistent with Brian's rule against keeping legacy code around once superseded)?
6. **Interaction with `denubis-academic:paper-review`:** Should `paper-review` delegate its cross-model pass directly to this generalised skill/transport so both code/technical reviews and manuscript reviews share one provenance & attribution pipeline?
