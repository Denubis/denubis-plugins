# Implementation Plan: Global Instructions Redesign (Shared Core & Model-Grained Overlays)

- **Design:** `docs/design-plans/2026-12-03-global-instructions-redesign.md` (Status: Current design, accepted 2026-12-03)
- **Working root:** the repository root of the worktree that has branch `global-instructions-redesign` checked out
- **Task branch:** `global-instructions-redesign` (base: `main` @ `cc1eea3a`)
- **Intended integration branch:** `main`
- **Supporting notes:** `docs/implementation-plans/2026-12-03-global-instructions-redesign/global-instructions-inventory.md`, `docs/implementation-plans/2026-12-03-global-instructions-redesign/prior-revisions-ledger.md`; settled parameters are in `docs/design-plans/2026-12-03-global-instructions-redesign.md` (Goals, Dual critique contract, and Decisions)
- **Governing rubric:** `docs/review-rubrics/instruction-control.md`

## Current repository evidence

- **Existing task worktree:** The worktree for branch `global-instructions-redesign` is clean except for the untracked accepted design (`docs/design-plans/2026-12-03-global-instructions-redesign.md`) and uncommitted working notes. No `instructions/` directory exists yet (verified via `ls -la` on the worktree root).
- **Dependencies & runtime (`pyproject.toml`):** Python `>=3.14`, `tomlkit==0.15.1` already declared in `[project.dependencies]`, `pytest>=8.0` and `ruff==0.16.9` / `ty==0.0.84` / `complexipy==8.0.1` / `vulture>=2.16` in `[dependency-groups.dev]`. All repository Python and tool invocations go through `uv run` (`CLAUDE.md:17-18`). Fresh worktrees require `uv sync --all-packages` (`.ed3d/worktree-setup.md`).
- **Installed CLIs verified on 2026-12-03:** `codex-cli 0.172.0` (`codex debug prompt-input` emits a JSON array of prompt items; a `developer_instructions` entry in `CODEX_HOME/config.toml` appears as a `{"type": "message", "role": "developer", "content": [{"text": ...}]}` entry alongside `model.base_instructions`), `agy 1.5.22`, and `/home/brian/.local/bin/claude` (`.ed3d/tools.md`).
- **Existing budget hook & tests:** `plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py` (PEP 723, `dependencies = []`, stdlib `tomllib`) currently reads `project_doc_max_bytes` and `project_doc_fallback_filenames` from `config.toml` (`_codex_config`, lines 278–301) and measures `AGENTS.override.md`/`AGENTS.md` + project docs, but does not measure `developer_instructions`. Current plugin version is `0.1.2` across `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`, and `.claude-plugin/marketplace.json`.
- **Prose-test guard (`tests/test_test_quality.py`):** `test_python_tests_have_no_detectable_markdown_wording_assertions` enforces `docs/review-rubrics/instruction-control.md:112-119` across all `tests/test_*.py` files: tests MUST NOT assert substrings on repository `.md` files directly. Automated tests may assert on program output (`build_instructions.py` stdout/stderr/exit code) and on `tmp_path` fixtures/outputs; semantic prose verification belongs to the bounded dual critique and human UAT.
- **External critique execution (human-run, ruled 2026-12-03):** Brian runs Astra and Fable himself so each writes into a shared gitignored critique directory. The executing session prepares the compiled artifacts and critique brief in that directory, does **not** dispatch Astra or Fable, and resumes once Brian returns with their written critiques and rulings.

## Scope & exclusions

- **In scope:** `instructions/build_instructions.py` (`--check`, `--out`, `--diff`, `--install`), `instructions/shared-core.md`, `instructions/overlays/{claude,codex,gemini}.md`, `plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py` (Codex `developer_instructions` accounting + `0.1.3` release sync + README), automated tests, one bounded dual critique by Astra and Fable followed by one human-ruled iteration pass, opt-in live `$HOME` install after UAT, and `docs/architecture/instruction-control/0-context.md` alignment once installed.
- **Out of scope:** Mechanical deny rules in `approver` / `~/.gemini/antigravity-cli/settings.json`; propagating the temporary 2-line 1-round review cap and draft-first override into `denubis-plan-and-execute` skills; modifying `~/.claude-sync` mechanics.

## Acceptance criteria ownership

| AC | Criterion | Primary evidence owner | Owning outcome |
|---|---|---|---|
| **AC1** | Budget enforcement: `shared-core.md <= 80` lines; each compiled target `<= 120` lines & `<= 12,288` bytes; +1 line or +1 byte fixture fails non-zero | Automated unit/CLI tests in `tests/test_build_instructions.py` + operational `build_instructions.py --check` on authored sources | Outcome 1 (mechanism & +1/+1 negative tests); Outcome 2 (authored sources pass `--check`) |
| **AC2** | Codex `developer_instructions` live verification: temp `CODEX_HOME` probed with `codex debug prompt-input` shows Shared Core in `role: "developer"`, preserves `model.base_instructions` and unrelated `config.toml` keys verbatim | Automated integration test in `tests/test_build_instructions.py` (invoking real `codex debug prompt-input`) + live probe on compiled authored Codex output | Outcome 1 (mechanism & TOML key preservation); Outcome 2 (authored Codex payload verified) |
| **AC3** | No withdrawn/contradictory rules (no Terra pre-ask, no brevity pressure, no inline `<!-- context7 -->`); includes Workspace Containment, No Epicycles (binding own safeguards), Think → Plan → Do → Evaluate, 6-item entry-gate router | Mechanical banned-pattern check inside `build_instructions.py --check` (tested with positive-control fixtures in `tests/test_build_instructions.py`) + semantic audit by Astra & Fable against `docs/review-rubrics/instruction-control.md` | Outcome 1 (banned-pattern engine); Outcome 2 (authored sources pass `--check`); Outcome 3 (semantic audit) |
| **AC4** | `instruction-budget.py` parity: Codex `developer_instructions` lines/bytes counted in combined Codex budget alongside `AGENTS.md` and project docs (without consuming `project_bytes` truncation cap) | Automated unit/subprocess tests in `tests/test_instruction_budget_guard.py` | Outcome 1 |
| **AC5** | Bounded dual critique: one fresh critique from Astra and one from Fable over Shared Core + all three overlays; Brian's rulings applied in one iteration pass; all checks re-pass | Provenance-checked critiques in `docs/implementation-plans/2026-12-03-global-instructions-redesign/critique-astra.md` and `docs/implementation-plans/2026-12-03-global-instructions-redesign/critique-fable.md` + recorded Brian rulings + fresh `--check` & `pytest` pass | Outcome 3 |
| **AC6** | Safe idempotent install & diff: `--diff` exits non-zero on drift and zero when synced; `--install` writes atomically with `config.toml` backup and preserves unrelated keys | Automated temp-`$HOME` tests in `tests/test_build_instructions.py` + live `$HOME` `--diff` / `--install` / `--diff` after UAT | Outcome 1 (temp `$HOME`); Outcome 4 (live `$HOME`) |

## Boundary flow

This plan changes what crosses the boundary from repository source into three live agent harnesses and the startup budget hook:

| Producer | Payload / transformation | Target surface & delivery role | Downstream consumer | Ordering / persistence | Failure route | Owning outcome |
|---|---|---|---|---|---|---|
| `instructions/shared-core.md` + `instructions/overlays/claude.md` | `build_instructions.py` concatenates core + Claude overlay, validates `<= 80` core / `<= 120` total lines / `<= 12,288` bytes and banned stale patterns | `~/.claude/CLAUDE.md` (startup user memory) | Claude Code startup loader; `instruction-budget.py --provider claude` | Atomic temp-file + rename on `--install` only | Budget/pattern breach fails before write; `--diff` exits non-zero on drift | Outcome 1 (compiler), Outcome 2 (source), Outcome 4 (live install) |
| `instructions/shared-core.md` + `instructions/overlays/codex.md` | `build_instructions.py` emits `codex-developer-instructions.md` (core + developer-role rules) and thin `AGENTS.md` (Codex-only lifecycle shim, or empty if all fits in `developer_instructions`); validates combined `<= 120` lines / `<= 12,288` bytes; updates `developer_instructions` key in `config.toml` via `tomlkit` preserving comments and unrelated keys | `~/.codex/config.toml` (`developer_instructions`, `role: "developer"`, additive to `model.base_instructions`) + `~/.codex/AGENTS.md` (`role: "user"`) | Codex `0.172.0` prompt builder; `instruction-budget.py --provider codex` | Timestamped backup of `config.toml` before write; pre-write TOML round-trip parse & key-preservation check; atomic rename | Parse/key-preservation failure aborts before rename; original `config.toml` untouched | Outcome 1 (compiler & hook), Outcome 2 (source), Outcome 4 (live install) |
| `instructions/shared-core.md` + `instructions/overlays/gemini.md` | `build_instructions.py` concatenates core + Gemini overlay, validates `<= 120` lines / `<= 12,288` bytes and absence of inline `<!-- context7 -->` duplication | `~/.gemini/GEMINI.md` (`<RULE[user_global]>`, top precedence) | Antigravity CLI (`agy 1.5.22`) startup loader | Atomic temp-file + rename on `--install` only | Budget/pattern breach fails before write; `--diff` exits non-zero on drift | Outcome 1 (compiler), Outcome 2 (source), Outcome 4 (live install) |
| `~/.codex/config.toml` (`developer_instructions`) | `instruction-budget.py::_codex_config` reads `developer_instructions` via stdlib `tomllib` (plus fallback parser) and emits a global `InstructionSource` (`scope="global"`, path `config.toml#developer_instructions` or `config.toml`) counted in `total_lines`/`total_bytes` but NOT `project_bytes` | `SessionStart:startup` `systemMessage` when combined chain exceeds `200` lines or `32,768` bytes | Human operator at Codex startup | Read-only inspection | Missing/unreadable `config.toml` or absent/empty `developer_instructions` yields no synthetic source and exits 0 | Outcome 1 |

## Execution

| Work | Implementer and worktree | Starts after | Checker |
|---|---|---|---|
| **1A — Compiler & budget gate** (`instructions/build_instructions.py`, `tests/test_build_instructions.py`) | `python-developer` (inherited model/effort); own worktree on branch `global-instructions-redesign-compiler` from `global-instructions-redesign` | Start | `code-reviewer` (read-only, fresh context) |
| **1B — `instruction-budget.py` Codex parity & `0.1.3` sync** (`plugins/denubis-hook-instruction-budget/...`, `.claude-plugin/marketplace.json`, `CHANGELOG.md`, `tests/test_instruction_budget_guard.py`) | `python-developer` (inherited model/effort); own worktree on branch `global-instructions-redesign-budget-hook` from `global-instructions-redesign` | Start | `code-reviewer` (read-only, fresh context) |
| **Outcome 2 — Author Shared Core & overlays** (`instructions/shared-core.md`, `instructions/overlays/{claude,codex,gemini}.md`) | Coordinator / `task-implementor` in the task worktree on branch `global-instructions-redesign` | 1A and 1B joined | `coherence-reviewer` (read-only, fresh context) |
| **Outcome 3 — Bounded dual critique & single iteration pass** | Coordinator in the task worktree on branch `global-instructions-redesign` (prepares the critique bundle in a gitignored scratch directory; Brian runs Astra & Fable himself; coordinator provenance-checks outputs and applies Brian's rulings in one pass) | Outcome 2 checked | Astra & Fable (human-run critique); `code-reviewer` (post-iteration check) |
| **Outcome 4 — Human UAT, opt-in live install & architecture sync** (`docs/architecture/instruction-control/0-context.md`) | Coordinator in the task worktree on branch `global-instructions-redesign` | Outcome 3 checked | Fresh read-only verifier (`test-analyst`) before handoff |

- **Shared files and their owner:** None between 1A and 1B (`1A` owns `instructions/build_instructions.py` and `tests/test_build_instructions.py`; `1B` owns `plugins/denubis-hook-instruction-budget/*`, `.claude-plugin/marketplace.json`, `CHANGELOG.md`, and `tests/test_instruction_budget_guard.py`). `todo.md` and `worklog.md` are owned solely by the coordinating session.
- **Join order and combined checks:**
  1. Join `global-instructions-redesign-compiler` (1A) into `global-instructions-redesign` after squashing private checkpoints into one coherent commit; rerun `uv run --frozen --all-packages pytest tests/test_build_instructions.py tests/test_test_quality.py -q`.
  2. Join `global-instructions-redesign-budget-hook` (1B) into `global-instructions-redesign` after squashing private checkpoints into one coherent commit; rerun `uv run --frozen --all-packages pytest -q`, `scripts/lint.sh`, and `claude plugin validate . --strict` on the combined tree.
- **Test runs:**
  - 1A implementer runs `uv run --frozen --all-packages pytest tests/test_build_instructions.py tests/test_test_quality.py -q` after edits, proving AC1/AC2/AC6 mechanism and prose-test compliance.
  - 1B implementer runs `uv run --frozen --all-packages pytest tests/test_instruction_budget_guard.py tests/test_marketplace_sync.py tests/test_codex_marketplace.py tests/test_hook_uv_script_contract.py -q`, proving AC4 and plugin release sync.
  - Coordinator runs the full suite (`uv run --frozen --all-packages pytest -q`) once after 1A+1B join, once after Outcome 3 iteration, and once after Outcome 4 architecture update; checkers rely on those recorded runs and run only the narrowest falsifying command if they doubt a claim.
- **Cleanup:** Remove the 1A agent worktree (`git worktree remove`) + `git branch -d global-instructions-redesign-compiler` after 1A's join passes; remove the 1B agent worktree + `git branch -d global-instructions-redesign-budget-hook` after 1B's join passes. Confirm both removals with `git worktree list` and `git branch --list` and record in `worklog.md`. The task worktree and its branch `global-instructions-redesign` remain until Brian authorises the final merge.

---

## Outcome 1: Compiler, aggressive budget gate, and `instruction-budget.py` Codex parity

**Goal:** `instructions/build_instructions.py` enforces all line/byte/banned-pattern budgets, compiles all three harness targets cleanly (`--check`, `--out`, `--diff`, `--install`) with TOML-preserving `config.toml` updates verified against live `codex debug prompt-input`, and `plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py` accounts for Codex `developer_instructions` in its combined startup budget.
**Depends on:** Worktree environment synced (`uv sync --all-packages` in task worktree and each concurrent agent worktree).
**Owns:** AC1 (enforcement mechanism & +1 line / +1 byte rejection), AC2 (Codex `developer_instructions` probe & TOML key preservation), AC3 (banned-pattern enforcement engine), AC4 (`instruction-budget.py` Codex parity), AC6 (`--diff` / `--install` contract on temp `$HOME`).

### Files and consumers
- Create (1A): `instructions/build_instructions.py` — compiler, aggressive budget checker (`<= 80` core lines, `<= 120` target lines, `<= 12,288` target bytes, banned stale pattern checks), `--out <dir>`, `--diff`, and atomic `--install` with `config.toml` backup and `tomlkit` key-preserving update (accepts `--source-dir` and `--home` flags for deterministic testing without touching `$HOME`).
- Create (1A): `tests/test_build_instructions.py` — behavioral tests for `--check` (pass + exact +1 line / +1 byte failures + positive-control banned-pattern failures), `--out`, `--diff` (drift vs synced), `--install` (atomic write, backup creation, `tomlkit` comment/key preservation, idempotency), and real `codex debug prompt-input` probe on a temp `CODEX_HOME`.
- Modify (1B): `plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py` — parse `developer_instructions` from `config.toml` (both `tomllib` and fallback parser) and include non-empty content as a `scope="global"` `InstructionSource` in `_codex_sources` / `inspect_instruction_budget` (counted in `total_lines` and `total_bytes`, excluded from `project_bytes` truncation cap).
- Modify (1B): `tests/test_instruction_budget_guard.py` — behavioral tests verifying Codex `developer_instructions` lines/bytes are counted in combined totals, trigger over-budget warnings when combined with `AGENTS.md`/project docs, do not consume `project_bytes` truncation budget, and stay silent when empty/absent.
- Modify (1B): `plugins/denubis-hook-instruction-budget/README.md`, `plugins/denubis-hook-instruction-budget/.claude-plugin/plugin.json`, `plugins/denubis-hook-instruction-budget/.codex-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `CHANGELOG.md` — document `developer_instructions` measurement and bump plugin `0.1.2` → `0.1.3`.
- First real consumers: `instructions/build_instructions.py` CLI invoked directly by Outcome 2–4 and tests; `instruction-budget.py --provider codex` invoked by Codex `SessionStart:startup` hook.

### Work
1. **1A (on branch `global-instructions-redesign-compiler`):** Write failing tests in `tests/test_build_instructions.py` covering:
   - budget pass at exact boundary (`80` core lines, `120` compiled lines, `12,288` bytes) and failure on `81` core lines, `121` compiled lines (Claude, Codex combined `developer_instructions` + `AGENTS.md`, Gemini), or `12,289` bytes;
   - banned stale pattern rejection with positive-control fixtures (withdrawn synchronous Terra pre-ask pattern, legacy brevity-pressure pattern, inline `<!-- context7 -->` block in Gemini);
   - `--out <dir>` writing `CLAUDE.md`, `codex-developer-instructions.md`, `AGENTS.md`, `GEMINI.md`;
   - `--diff` exiting non-zero on drift (printing unified diff) and `0` when synced against temp `--home`;
   - `--install` writing atomically to temp `--home`, creating a backup of existing `config.toml`, preserving unrelated keys/tables/comments via `tomlkit`, failing safely before rename if TOML round-trip verification fails, and being idempotent on re-run;
   - real `codex debug prompt-input` probe against a temp `CODEX_HOME` installed by `--install`, asserting the compiled Shared Core appears in a `role == "developer"` message while `model.base_instructions` and unrelated `config.toml` keys remain intact.
2. **1A:** Implement `instructions/build_instructions.py` (Python 3.14+, `tomlkit`, no prose-wording test hacks) until all tests pass; verify `tests/test_test_quality.py` passes.
3. **1B (on branch `global-instructions-redesign-budget-hook`):** Write failing tests in `tests/test_instruction_budget_guard.py` verifying Codex `developer_instructions` in `config.toml` contributes to `total_lines` and `total_bytes`, triggers `systemMessage` when combined total exceeds `200` lines or `32,768` bytes, does NOT contribute to `project_bytes` / `project_truncated`, and ignores absent/whitespace-only values.
4. **1B:** Update `plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py`, `README.md`, manifests, `.claude-plugin/marketplace.json`, and `CHANGELOG.md` (`0.1.2` → `0.1.3`) until all tests pass.
5. **Check, join, and clean up:** Dispatch independent `code-reviewer` for 1A and 1B; fix any demonstrated defect; squash and join 1A then 1B into `global-instructions-redesign`; run combined verification; remove both agent worktrees and branches.

### Verification
- Run (1A): `uv run --frozen --all-packages pytest tests/test_build_instructions.py tests/test_test_quality.py -q`
- Run (1B): `uv run --frozen --all-packages pytest tests/test_instruction_budget_guard.py tests/test_marketplace_sync.py tests/test_codex_marketplace.py tests/test_hook_uv_script_contract.py -q`
- Run (combined after joins): `uv run --frozen --all-packages pytest -q && scripts/lint.sh && claude plugin validate . --strict`
- Positive signal: All new and existing pytest cases pass (including the live `codex debug prompt-input` integration test showing `role == "developer"` content), `test_test_quality.py` reports 0 violations, `claude plugin validate . --strict` exits 0, and `git worktree list` shows both temporary agent worktrees removed.
- Failure signal: Any budget boundary test fails to exit non-zero on +1 line/+1 byte, `codex debug prompt-input` omits or mangles `developer_instructions`, `config.toml` loses comments/keys, `instruction-budget.py` double-counts `developer_instructions` into `project_bytes`, or `test_test_quality.py` flags a prose-wording assertion.

### Finished-work implication
None: automated evidence and the real `codex debug prompt-input` probe settle Outcome 1.

---

## Outcome 2: Authored Shared Core and model-grained overlays passing all compiler gates

**Goal:** `instructions/shared-core.md` (`<= 80` lines) and `instructions/overlays/{claude,codex,gemini}.md` are authored against the accepted design, `docs/implementation-plans/2026-12-03-global-instructions-redesign/global-instructions-inventory.md`, Sage guide, and Paper B §5.2, compile cleanly with `build_instructions.py --check` (`<= 120` lines and `<= 12,288` bytes per target, zero banned stale patterns), and pass a live temp-`CODEX_HOME` `codex debug prompt-input` probe.
**Depends on:** Outcome 1 joined into `global-instructions-redesign`.
**Owns:** AC1 (authored sources pass `--check`), AC2 (authored Codex payload verified in `role: "developer"`), AC3 (mechanical absence of banned stale patterns + drafted inclusion of required invariants).

### Files and consumers
- Create: `instructions/shared-core.md` — `<= 80` lines; top-of-file 6-line entry-gate skill router (`academic-writing`, `using-bibliography`/`literature-scout`/`annotated-bibliography`, `critical-peer-review`/`paper-review`, `using-plan-and-execute` [owner session only; workers brief-only], `scanning-project-notes`, `commit`), Think → Plan → Do → Evaluate + functional decomposition + readback + one pointed question at a time + no YOLO + trivial boundary, `VERIFIED`/`UNVERIFIED`/`BLOCKED` evidence floor + No Epicycles (binding own safeguards & fixing semantic owner) + temporary 2-line 1-round review cap & draft-first design override, Scope Integrity + continue-vs-pause boundary + 3-failure stop + Workspace Containment + commit/push/merge/branch authority with plan-checkpoint carve-out, and unowned cross-project hygiene (project-native test runner, expensive tests once, no change-detection tests / type suppression / empty catch, `docs/` versus the project notes directory, frustration/swearing retrieval signal, Australian English, `bash` tools / `fish` user commands).
- Create: `instructions/overlays/claude.md` — `<= 40` lines; XML-bounded strict gates, outcome + rationale over all-caps/bans, brief plan + progress updates on long thinking runs, Fable/Astra supervision & Opus/Sol defaults + human-naming gate, `ask` tool fallback pointer, 2-line `claude-sync` pointer.
- Create: `instructions/overlays/codex.md` — `<= 40` lines; zero brevity pressure, Scope Integrity + end-of-turn status container (`VERIFIED`/`UNVERIFIED`/`BLOCKED`/`WAITING ON HUMAN DECISION`) + reversible-step action bias, Codex-only worker-lifecycle hygiene & anti-experimental-memory guardrail, `medium` / `gpt-6.2-sol` execution routing; zero withdrawn Terra pre-ask check.
- Create: `instructions/overlays/gemini.md` — `<= 40` lines; positive framing (no long `"don't"` stacks), one-screen footprint, `/swarm` `gemini-4-hydrogen-xhigh` worker pin; zero inline `<!-- context7 -->` block.
- First real consumer: `uv run instructions/build_instructions.py --check` and `--out /tmp/global-instructions-out`, plus temp-`CODEX_HOME` `codex debug prompt-input`.

### Work
1. Author `instructions/shared-core.md` and `instructions/overlays/{claude,codex,gemini}.md`, checking every rule against the design's settled inventory (`docs/implementation-plans/2026-12-03-global-instructions-redesign/global-instructions-inventory.md`), `docs/review-rubrics/instruction-control.md`, Sage guide, and Paper B §5.2.
2. Run `uv run instructions/build_instructions.py --check` and `--out /tmp/global-instructions-out`; inspect exact line and byte counts for `shared-core.md` and all three compiled targets.
3. Run a temp-`CODEX_HOME` `--install` + `codex debug prompt-input` probe on the authored compiled Codex output to verify clean `role: "developer"` injection and `AGENTS.md` separation.
4. Dispatch a fresh `coherence-reviewer` against the authored files, compiled `--out` artifacts, and the accepted design to catch any structural omission or contradiction before spending external critique budget in Outcome 3.

### Verification
- Run:
  ```bash
  uv run instructions/build_instructions.py --check
  uv run instructions/build_instructions.py --out /tmp/global-instructions-out
  TMP_HOME=$(mktemp -d)
  uv run instructions/build_instructions.py --install --home "$TMP_HOME"
  CODEX_HOME="$TMP_HOME/.codex" codex debug prompt-input "ping"
  rm -rf "$TMP_HOME"
  ```
- Positive signal: `--check` and `--out` exit 0 with printed metrics showing `shared-core.md <= 80` lines and every compiled target (Claude, Codex combined `developer_instructions` + `AGENTS.md`, Gemini) `<= 120` lines and `<= 12,288` bytes; all 4 compiled files exist in `/tmp/global-instructions-out`; temp-`CODEX_HOME` `codex debug prompt-input` JSON contains the authored Shared Core inside a `role == "developer"` message.
- Failure signal: Non-zero exit from `--check` or `--install`, any line/byte cap breach, any banned stale pattern match, or missing/mangled `developer_instructions` in `codex debug prompt-input`.

### Finished-work implication
Deferred to Outcome 3 (dual critique adjudication) and Outcome 4 (complete-surface Human UAT).

---

## Outcome 3: Bounded dual critique (Astra + Fable) and single human-ruled iteration pass

**Goal:** A gitignored scratch directory holds the compiled Shared Core and all three overlays; Brian runs Astra and Fable himself so they write their critiques (and any cross-critique) into that directory; the executing session provenance-checks their cited lines, applies Brian's rulings in one iteration pass, and re-passes all automated checks.
**Depends on:** Outcome 2 checked.
**Owns:** AC5 (and semantic verification of AC3).

### Files and consumers
- A gitignored scratch directory containing the output of `build_instructions.py --out <dir>` (`CLAUDE.md`, `codex-developer-instructions.md`, `AGENTS.md`, `GEMINI.md`) plus a short `BRIEF.md` pointing to `instructions/shared-core.md`, `instructions/overlays/{claude,codex,gemini}.md`, `docs/review-rubrics/instruction-control.md`, and Paper B §5.2 (`/home/brian/people/Shawn/2026-mq-llm-dh-judgement-paper-b/paper/sections/05-discussion.tex`).
- Critiques written by Brian's Astra & Fable sessions, tracked as `critique-astra.md` and `critique-fable.md` in this directory.
- Updated sources: `instructions/shared-core.md` and `instructions/overlays/*.md` reflecting Brian's accepted rulings.
- First real consumer: Brian (running and adjudicating Astra and Fable) and `instructions/build_instructions.py --check`.

### Work
1. **Prepare critique workspace (no model dispatch):** Run `uv run instructions/build_instructions.py --out <dir>` on a scratch directory and write a `BRIEF.md` beside the output listing the exact source/compiled paths, `docs/review-rubrics/instruction-control.md`, Paper B §5.2, and the critique rule (demonstrated present flaws only: contradictions, vague triggers, missing failure boundaries, model-grain clashes, budget risks). Do **not** launch Astra or Fable.
2. **Human-run critique handoff:** Hand the scratch directory to Brian so Brian runs Astra and Fable himself and lets them write their critiques/arguments there.
3. **Provenance check & single iteration pass:** When Brian returns with the critique files and his rulings, verify every cited line/quote in `docs/implementation-plans/2026-12-03-global-instructions-redesign/critique-astra.md` and `docs/implementation-plans/2026-12-03-global-instructions-redesign/critique-fable.md` against the actual source/compiled files, apply only Brian's accepted rulings in one bounded edit pass to `instructions/shared-core.md` and `instructions/overlays/*.md`, and stop (no unsolicited extra critique round).
4. **Re-verify:** Re-run `uv run instructions/build_instructions.py --check`, refresh the compiled scratch copy (and `/tmp/global-instructions-out`), run `uv run --frozen --all-packages pytest -q`, and have a fresh `code-reviewer` verify the iteration diff against Brian's rulings.

### Verification
- Run: `uv run instructions/build_instructions.py --check && uv run --frozen --all-packages pytest -q`
- Positive signal: Both human-run critiques recorded in `docs/implementation-plans/2026-12-03-global-instructions-redesign/critique-astra.md` and `docs/implementation-plans/2026-12-03-global-instructions-redesign/critique-fable.md`, and provenance-verified against exact source lines; every accepted ruling reflected in `instructions/`; `--check` exits 0 within all line/byte caps; full pytest suite passes.
- Failure signal: Executing session dispatches Astra/Fable unasked, unverified/fabricated quotes are acted upon without source check, or iteration exceeds `80`/`120` line or `12,288` byte cap.

### Finished-work implication
Brian adjudicates the side-by-side Astra and Fable critiques before any edit is applied in this outcome.

---

## Outcome 4: Human UAT, opt-in live `$HOME` install, and living-architecture alignment

**Goal:** Brian reviews the final `--diff` against live `$HOME` targets and completes UAT; upon Brian's explicit approval, `--install` deploys atomically to `~/.claude/CLAUDE.md`, `~/.codex/config.toml` + `~/.codex/AGENTS.md`, and `~/.gemini/GEMINI.md`; live `codex debug prompt-input` and `--diff` verify zero drift; `docs/architecture/instruction-control/0-context.md` reflects the implemented system.
**Depends on:** Outcome 3 checked.
**Owns:** AC6 (live `$HOME` `--diff` and `--install`), living architecture alignment, and complete-surface Human UAT.

### Files and consumers
- Live targets (modified ONLY after Brian's explicit approval of `--diff`): `~/.claude/CLAUDE.md`, `~/.codex/config.toml` (`developer_instructions`, backed up first), `~/.codex/AGENTS.md`, `~/.gemini/GEMINI.md`.
- Modify: `docs/architecture/instruction-control/0-context.md` — update the current-surfaces table and diagram/notes to reflect the implemented `instructions/` compiler, Codex `developer_instructions` delivery, Antigravity `GEMINI.md` surface, and updated `instruction-budget.py` accounting.
- First real consumers: Live Claude Code, Codex (`0.172.0`), and Antigravity CLI (`1.5.22`) sessions; future sessions reading `docs/architecture/instruction-control/0-context.md`.

### Work
1. Run `uv run instructions/build_instructions.py --diff` and present the complete diff and compiled metrics to Brian alongside the Human UAT probes below.
2. Wait for Brian's explicit approval to run `--install` (never silently mutate `$HOME`).
3. Run `uv run instructions/build_instructions.py --install`, then verify:
   - `uv run instructions/build_instructions.py --diff` exits `0` (zero drift);
   - `codex debug prompt-input "ping"` shows the live Shared Core inside `role: "developer"` and preserves existing `~/.codex/config.toml` settings;
   - `printf '{"hook_event_name":"SessionStart","cwd":"%s"}\n' "$PWD" | uv run --script plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py --provider codex` and the matching `--provider claude` invocation each exit `0` with empty stdout (confirming combined global + repo instructions are within budget and no JSON/TOML error `systemMessage` is emitted).
4. Update `docs/architecture/instruction-control/0-context.md` so living architecture matches the deployed system, run `uv run --frozen --all-packages pytest -q` and `claude plugin validate . --strict`, and have a fresh `test-analyst` verify traceability from AC1–AC6 to observed evidence.

### Verification
- Run: `uv run instructions/build_instructions.py --diff && uv run --frozen --all-packages pytest -q && claude plugin validate . --strict`
- Positive signal: `--diff` exits 0 after `--install`; live `codex debug prompt-input` shows `developer_instructions` in `role: "developer"`; `pytest` and `claude plugin validate . --strict` exit 0; `git status` on `global-instructions-redesign` is clean of unintended edits.
- Failure signal: `--diff` reports residual drift after `--install`, live `config.toml` loses any pre-existing profile/MCP/plugin setting, or `docs/architecture/instruction-control/0-context.md` still describes global instructions as uncompiled/machine-only.

### Finished-work implication
Complete-surface Human UAT (collated below).

---

## Human UAT (complete built surface)

Run after Outcome 3's checks pass and before/during Outcome 4's live install:

1. **Voice, friction, and entry-gate clarity (`instructions/shared-core.md` + overlays):**
   - *Action:* Read the four compiled outputs in `/tmp/global-instructions-out/` (`CLAUDE.md`, `codex-developer-instructions.md`, `AGENTS.md`, `GEMINI.md`) side-by-side with `build_instructions.py --diff`.
   - *Judgment:* Do the Shared Core and each harness overlay match Brian's voice, intentional friction at judgment edges, and 6-door entry-gate priority without reintroducing dense prose walls or conflicting directives?
   - *Falsifier:* Any rule reads as generic nagging prose with no identifiable action boundary, contradicts a settled ruling from `docs/implementation-plans/2026-12-03-global-instructions-redesign/prior-revisions-ledger.md`, or feels wrong for the target model's grain.
2. **Live `$HOME` install approval & session behaviour check (after `--install`):**
   - *Action:* Start one fresh session in Claude Code, Codex, and Antigravity CLI on a real non-trivial task (e.g., an academic paragraph edit or a decomposable engineering task).
   - *Judgment:* Does the matching entry-gate skill fire at task entry, does Astra complete reversible steps through verification without a smug premature stop, and does Claude scope the full brief without hyper-literal narrowing?
   - *Falsifier:* A model bypasses an obviously applicable entry-gate skill, Astra stops mid-task without `VERIFIED`/`UNVERIFIED`/`BLOCKED`/`WAITING ON HUMAN DECISION`, or Claude refuses/narrows an explicitly requested brief.

## Git lifecycle

- **Task branch & worktree:** Work happens on branch `global-instructions-redesign` in its own worktree. Intended integration branch: `main`.
- **Authorised upon plan execution approval:**
  - Local private checkpoint commits on `global-instructions-redesign` and on temporary agent branches `global-instructions-redesign-compiler` and `global-instructions-redesign-budget-hook`.
  - Squashing each agent branch's checkpoints into one coherent commit per piece, joining them into `global-instructions-redesign` in dependency order, and folding any post-critique or post-UAT fixes into their owning outcome commit on `global-instructions-redesign` (preserving the exact tree and rerunning verification).
  - Removing the worktrees of `global-instructions-redesign-compiler` and `global-instructions-redesign-budget-hook` (`git worktree remove`) and deleting those merged branches (`git branch -d`) once joined and verified.
- **Not authorised without separate human instruction:**
  - Final merge of `global-instructions-redesign` into `main` (Brian starts this via `/denubis-plan-and-execute:merge-to-main`, unless Brian issues an explicit delivery request).
  - Pushing to any remote, running `claude-sync`, publishing, or removing the task worktree / branch `global-instructions-redesign`.
