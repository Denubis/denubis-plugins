# Dual Critique Brief: Global Instructions Redesign (Shared Core & Overlays)

**Working root:** a checkout of the branch below
**Branch:** `global-instructions-redesign`
**Critique directory:** a gitignored scratch directory (write your critiques here, e.g. `astra.md`, `fable.md`, plus any cross-critique notes).

## Files to Critique

### Authored Sources
- Shared Core: `instructions/shared-core.md`
- Claude Overlay: `instructions/overlays/claude.md`
- Codex Overlay: `instructions/overlays/codex.md`
- Gemini / Antigravity Overlay: `instructions/overlays/gemini.md`

### Compiled Outputs (generated via `uv run --frozen instructions/build_instructions.py --out <output directory>`)
- `instructions/archive/2026-12-07-critiqued-draft/CLAUDE.md`
- `instructions/archive/2026-12-07-critiqued-draft/codex-developer-instructions.md`
- `instructions/archive/2026-12-07-critiqued-draft/AGENTS.md`
- `instructions/archive/2026-12-07-critiqued-draft/GEMINI.md`

## Governing Authorities & Rubrics
- Accepted design: `docs/design-plans/2026-12-03-global-instructions-redesign.md`
- Instruction-control review rubric: `docs/review-rubrics/instruction-control.md`
- Settled inventory & prior-revisions ledger: `docs/implementation-plans/2026-12-03-global-instructions-redesign/global-instructions-inventory.md`, `docs/implementation-plans/2026-12-03-global-instructions-redesign/prior-revisions-ledger.md`
- Paper B §5.2: `/home/brian/people/Shawn/2026-mq-llm-dh-judgement-paper-b/paper/sections/05-discussion.tex`

## Critique Rules (Bounded, Evidence-Only)
1. **Scope:** Review the Shared Core **and** all three model-specific overlays (Claude, Codex, Gemini).
2. **Demonstrated present flaws only:** Report only flaws that exist now — contradictions, vague triggers, missing failure boundaries, model-grain clashes, or budget risks. Zero speculative future edge cases or epicycles.
3. **Required proof per finding:** Exact file path and line numbers, exact quoted text, the scenario that fails, the consequence, and the rule/principle it violates.
4. **No approval tokens:** Do not issue a general approval or verdict; list only demonstrated findings (or state clearly that none were found).
5. **Bounded to one pass:** Brian will adjudicate Astra's and Fable's critiques side-by-side and authorise one bounded iteration pass.
