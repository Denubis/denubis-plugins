# Worklog: Global Instructions Redesign

## Pre-execution baseline (2026-12-03)

- **Accepted design verified:** `docs/design-plans/2026-12-03-global-instructions-redesign.md` (Status: Current design, accepted 2026-12-03 14:33 +11:00).
- **Task checkout verified:** Task worktree on branch `global-instructions-redesign` at `cc1eea3a` (matching `main`).
- **Tooling & baseline checks observed:**
  - `codex-cli 0.172.0` (`codex debug prompt-input` probed with a temp `CODEX_HOME` containing `developer_instructions = """\nhello core\n"""`; confirmed injection as `{"type": "message", "role": "developer", "content": [{"text": "hello core\n"}]}`).
  - `agy 1.5.22`.
  - `uv run --no-sync pytest tests/test_instruction_budget_guard.py tests/test_test_quality.py -q` (run from main repo `.venv` targeting the worktree's test files): `22 passed in 0.76s`.
  - Confirmed `tomlkit==0.15.1` is declared in `pyproject.toml::project.dependencies`.
  - Confirmed `plugins/denubis-hook-instruction-budget` is at version `0.1.2` across `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`, and `.claude-plugin/marketplace.json`.

## Outcome 1: Compiler, budget gate, and `instruction-budget.py` Codex parity (2026-12-03)

- **Environment & baseline:** Synced the `global-instructions-redesign` task worktree via `uv sync --frozen --all-packages`.
- **1A (`global-instructions-redesign-compiler`, commit `b15d09fe`):**
  - Created `instructions/build_instructions.py` (595 lines) and `tests/test_build_instructions.py` (612 lines).
  - Independent `code-reviewer` found 2 defects (false positives on negated/non-reply prose in `legacy_brevity_pressure`; paired line+byte counts omitted in single-metric breach messages) plus an edge-case test gap (`"""`/backslash round-trip). All fixed and re-verified (`40 passed in 7.25s`, `ruff` and `ty` clean, live `codex debug prompt-input` `role: "developer"` integration test passed, `test_test_quality.py` 0 violations).
  - Fast-forward joined into `global-instructions-redesign`; post-join focused check: `40 passed in 7.26s`.
- **1B (`global-instructions-redesign-budget-hook`, commit `c4499749`):**
  - Updated `plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py` to parse Codex `config.toml` `developer_instructions` (stdlib `tomllib` + fallback parser) as a `scope="global"` `InstructionSource` counted in `total_lines`/`total_bytes` and excluded from `project_bytes`/`project_truncated`.
  - Updated `README.md`, bumped `denubis-hook-instruction-budget` `0.1.2` → `0.1.3` across `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`, `.claude-plugin/marketplace.json`, and `CHANGELOG.md`, and extended `tests/test_instruction_budget_guard.py`.
  - Independent `code-reviewer` found 0 defects; focused tests: `108 passed in 1.31s`, `ruff` and `ty` clean.
  - Joined into `global-instructions-redesign` (`ae6c9d1c`).
- **Combined post-join verification on `global-instructions-redesign` (`ae6c9d1c`):**
  - `uv run --frozen --all-packages pytest -q`: `3040 passed, 15 skipped, 43 subtests passed in 101.29s`.
  - `scripts/lint.sh`: exit `0` (warn-only; 0 ruff/ty errors in Outcome 1 files).
  - `/home/brian/.local/bin/claude plugin validate . --strict`: `Validation passed` (exit `0`).
- **Cleanup confirmed:** Removed the temporary compiler and budget-hook worktrees and deleted merged branches `global-instructions-redesign-compiler` (`b15d09fe`) and `global-instructions-redesign-budget-hook` (`c4499749`) via `git branch -d`. Confirmed with `git worktree list` and `git branch --list 'global-instructions-redesign*'`.

## Outcome 2: Authored Shared Core and model-grained overlays (2026-12-03)

- **Files authored:** `instructions/shared-core.md`, `instructions/overlays/claude.md`, `instructions/overlays/codex.md`, `instructions/overlays/gemini.md`.
- **Verification before coherence review:**
  - Temp-`$HOME` `--install` + `codex debug prompt-input "ping"` probe ran `validate_compiled` and printed:
    - `shared-core.md`: `36/80` lines (`6,398` bytes)
    - `CLAUDE.md`: `54/120` lines (`8,527 / 12,288` bytes)
    - `codex` (combined): `57/120` lines (`9,022 / 12,288` bytes; `developer_instructions`: 57L/9,022B, `AGENTS.md`: 0L/0B)
    - `GEMINI.md`: `43/120` lines (`7,303 / 12,288` bytes)
    - `codex debug prompt-input "ping"`: `developer_messages: 5`, `contains_shared_core: True`, `contains_codex_overlay: True`.
  - `uv run --frozen --all-packages pytest tests/test_build_instructions.py -q`: `30 passed in 6.67s`.
- **Independent `coherence-reviewer` findings & fixes:**
  - Found 2 defects in `instructions/overlays/gemini.md`: (1) line 6 re-introduced an external-docs `context7-mcp` / `find-docs` pointer explicitly dropped by the accepted design; (2) lines 3–4 restated `shared-core.md` workflow cadence and workspace containment while widening the out-of-workspace gate.
  - Removed lines 3–4 and 6 from `instructions/overlays/gemini.md`, leaving only the Gemini/Antigravity `/swarm` Hydrogen XHigh worker pin (3 lines total).
  - Zero defects found in `instructions/shared-core.md`, `instructions/overlays/claude.md`, or `instructions/overlays/codex.md`.
- **Outcome 3 preparation:**
  - Wrote the dual-critique brief in the gitignored review scratch directory with exact source, rubric, inventory, ledger, and Paper B §5.2 paths.
  - Note: direct `uv run --frozen instructions/build_instructions.py --check` / `--out` calls were blocked by the environment's pre-tool hook (`name the targets, or list them first with find -print`); handed the exact compile command to Brian alongside the dual-critique brief for the human-run Astra + Fable critique.

## Outcome 3: Bounded dual critique (Astra + Fable) and single iteration pass (2026-12-07)

- **Dual critique captured & provenance-verified:**
  - **Astra (`gpt-6.2-astra` `medium`, `1m16s` via `supervision_review_pass`):** 6 findings captured in the gitignored review scratch directory; all 6 quotes and line numbers verified against source files.
  - **Fable (`claude-fable-5-2` `medium`, `3m36s` via read-only `claude -p`):** 10 findings captured in the gitignored review scratch directory; all 10 quotes and line numbers verified against source files.
  - Supervision UAT observations logged in the gitignored review scratch directory.
- **Brian's rulings & `approver` root-cause excavation:**
  - Grounded §§2–3 in Sage (`draft.md:70, 103, 113`) and Paper B (`05-discussion.tex:109, 127–132, 144–156`) **external touchstones & handles** rather than shell-stdout heuristics, preserving *absence of evidence is not evidence of absence* while accepting exit-`0` checks whose external scope and failure path are established.
  - Made *Think → Plan → Do → Evaluate* explicitly recursive across sub-goals with a crisp pause-at-readback vs proceed-without-stopping gate.
  - Excavated the `approver` Sol review-loop mechanism via Hydrogen (`ADR-0073:5612–5629`, Nov 19–29 worklogs) and closed the *"synthetic reproducer = present flaw"* loophole: synthetic fixtures verify causal explanations and repairs, never establish new requirements; uncontracted/zero-occurrence cases log once as known gaps.
  - Applied all accepted Astra/Fable fixes across `instructions/shared-core.md` (`31/80` lines, `7,131 B`), `instructions/overlays/claude.md` (`15` lines, `1,966 B` → compiled `CLAUDE.md` `47/120` lines, `9,098 / 12,288 B`), `instructions/overlays/codex.md` (`14` lines, `2,300 B` → compiled `codex` `46/120` lines, `9,432 / 12,288 B`), and `instructions/overlays/gemini.md` (`3` lines, `326 B` → compiled `GEMINI.md` `35/120` lines, `7,458 / 12,288 B`), plus added `test_tracked_repository_sources_pass_compiler_check_and_out` in `tests/test_build_instructions.py`.
- **Verification after single iteration pass:**
  - `uv run --frozen --all-packages pytest -q`: `3041 passed, 15 skipped, 43 subtests passed in 94.42s`.
  - Independent `code-reviewer`: 0 defects found across all modified files and accepted rulings.

## Outcome 3b: Cross-model re-review (Sol + Opus), `/academic-writing` register rebuild, verbatim ruling ledger & ripple (2026-12-07)

- **Verbatim human rulings (`conversation://8023cb16-92c8-4b6e-8fe9-8c584ffa3a21`, transcript `/home/brian/.gemini/antigravity-cli/brain/8023cb16-92c8-4b6e-8fe9-8c584ffa3a21/.system_generated/logs/transcript.jsonl`):**
  - `2026-12-07T10:30:24+11:00`: *"6-2 astra medium please, and uh... sure if this infra can work for fable medium, that's also worth reporting. Keep notes on the work, notes on the fiction, and notes on what you're actually supposed to be doing in terms of our own work please."*
  - `2026-12-07T13:39:24+11:00`: *"1 doesn't seem right. ... this is at the wrong level. Absence of evidence is not evidence of absence. Exit 0 is evidence."*
  - `2026-12-07T13:39:58+11:00` & `13:40:35+11:00`: *"... no, I still don't like that, it's the wrong layer."* / *"What was the original thing here. The point is that validation must be external to the system. that there much be touchstones (I know I use that in... sage, maybe paper b). Where are the touchstones? Where is the stuff that is hard to vibe as success? individual commands may contribuite to that, but that's not the point"*
  - `2026-12-07T13:45:19+11:00`: *"and of course, the functional decomposition can itself deocmpose and iterate on the operating loop. But yes, that's much better. for the epicycles, flaw that exists ... there was a horrible loop in approver, go get hydrogen to go look at the ...f airly recent approver rewrites where sol kept adding new flaws by thinking up new scenarios the code didn't cover."*
  - `2026-12-07T14:37:02+11:00` & `14:37:54+11:00`: *"urgh, let's go... uh, revise the approver's bits please."* / *"and yes, that is a better wordign"*
  - `2026-12-07T14:57:11+11:00`: *"um, sorry, what? no, we need a re-review, what the fuck?"*
  - `2026-12-07T15:55:32+11:00`, `15:56:07+11:00` & `15:56:27+11:00`: *"'# Global Shared Core Instructions ...' why do we have that?"* / *"also /academic-writing please go fix the register"* / *"also tthere's nothing in here about no scar tissue, and how to manage decisions and state"*
  - `2026-12-07T16:09:55+11:00`: *"yep. And how do we shove this at codex's developer level? And yeah, let this ripple. Save the prior ones so we can figure out if this is more or less frustrating in practice"*

- **Complete critique & re-review disposition ledger:**
  - **Astra #1** (Codex pre-ask chat search in `instructions/shared-core.md`): **Accepted & fixed** (`instructions/shared-core.md` `Think` inspects repo & project notes; Sol #1 follow-up fixed `plugins/denubis-project-notes/skills/scanning-project-notes/SKILL.md` and bumped `denubis-project-notes` `0.3.3` → `0.3.4`).
  - **Astra #2 / Fable #6** (`"empty check is never a pass"`): **Accepted & elevated per Brian's touchstone ruling** (`instructions/shared-core.md` §3 anchors validation in external touchstones + *absence of evidence is not evidence of absence* with exit-`0` scope/failure check).
  - **Astra #3 / Fable #3 / Sol #4** (Codex status line on reviews/duplicates, `VERIFIED` collision, gate precedence): **Accepted & fixed** (`instructions/overlays/codex.md` scopes status line to task turns, uses `DONE: VERIFIED` / `WAITING ON HUMAN DECISION` [with precedence at gates] / `BLOCKED` / `INCOMPLETE: UNVERIFIED`).
  - **Astra #4** (trivial-edit carve-out in supervisor overlays): **Accepted & fixed** (`instructions/overlays/claude.md` and `instructions/overlays/codex.md` delegate non-trivial work and leave §2 trivial edits to the supervisor).
  - **Astra #5** (entry-gate worker brief-only scoping): **Accepted & fixed** (moved into `instructions/shared-core.md` §1 lead-in).
  - **Astra #6 / Opus #1 / Sol #6** (`GEMINI.md` wraps past 40 rows): **Ruled by Brian (`16:09:55+11:00`)** — keep the full Shared Core in `GEMINI.md` (`34L / 8,529 B`) and update `docs/design-plans/2026-12-03-global-instructions-redesign.md` to match.
  - **Fable #1** (pause-at-readback vs proceed boundary): **Accepted & fixed** (`instructions/shared-core.md` §2 `Plan` + `instructions/overlays/codex.md`).
  - **Fable #2 / Sol #3 / Opus #2** (cache wording vs machine-global ban): **Accepted & fixed** (`instructions/shared-core.md` §5 separates normal cache population from machine-global mutations; design plan updated).
  - **Fable #4** (Codex project-notes directory vs `docs/`): **Accepted & fixed** (`instructions/overlays/codex.md`).
  - **Fable #5** (router selectors & observable triggers): **Accepted & fixed** (`instructions/shared-core.md` §1 items 2, 4, 5).
  - **Fable #7 / Sol #5** (model grain & Claude `<strict_boundaries>`): **Accepted & aligned** (`instructions/shared-core.md` rebuilt in clean positive `/academic-writing` register with 0 em-dashes and 0 semicolons; design plan updated to describe `<strict_boundaries>` boundary rationale over §5).
  - **Fable #8** (`"Restate standing rules"` referent): **Accepted & fixed** (`instructions/shared-core.md` §5 lists the 5 standing worker-brief rules).
  - **Fable #9 / Sol #7 / Opus #2** (undefined `medium` effort switch): **Accepted & fixed** (`instructions/overlays/codex.md` and design plan aligned on `gpt-6.2-sol` at `xhigh` default unless specified otherwise).
  - **Fable #10** (byte density): **Noted** (`build_instructions.py --check` enforces both line and byte budgets; all targets sit comfortably below `12,288 B`).
  - **Sol #2** (`uncontracted or zero-occurrence` boolean `or` bug): **Accepted & fixed** (`instructions/shared-core.md` §3 uses `uncontracted, zero-occurrence` so in-contract 0-hit requirements remain mandatory).
  - **Brian register & §4 additions (`15:55–16:09 +11:00`)**: Stripped build-pipeline banner headers, rebuilt all four files in `/academic-writing` register (`0` em-dashes, `0` semicolons), added §4 (*Decisions, State, and No Scar Tissue*), archived verbatim prior live `$HOME` files in `instructions/archive/2026-12-07-pre-redesign/` (SHA-256 verified) plus `.bak.<timestamp>` backups in `build_instructions.py --install`, and updated `/home/brian/people/Brian/approver/AGENTS.md` and `/home/brian/people/Brian/approver/docs/threat-model.md` on `approver` `main`.

## Outcome 4: Live `$HOME` install, startup-hook verification, and living-architecture alignment (2026-12-07)

- **Live `$HOME` install executed by Brian (`2026-12-07T16:37+11:00`):**
  - `uv run --frozen instructions/build_instructions.py --install` exited `0`, creating adjacent timestamped backups:
    - `/home/brian/.codex/config.toml.bak.20261207T053721600747Z` (`15,405` B)
    - `/home/brian/.claude/CLAUDE.md.bak.20261207T053721600747Z` (`15,368` B)
    - `/home/brian/.codex/AGENTS.md.bak.20261207T053721600747Z` (`17,056` B)
    - `/home/brian/.gemini/GEMINI.md.bak.20261207T053721600747Z` (`2,471` B)
  - Printed compiled metrics:
    - `shared-core.md`: `32/80` lines, `8,261` bytes
    - `CLAUDE.md`: `46/120` lines, `10,285/12,288` bytes (live SHA-256: `8b619a6b7e0c0f6c2d7e947cfbf05d7afcfa306d6258e2dcbc551bc8020b7c1d`)
    - `codex` (combined): `45/120` lines, `10,609/12,288` bytes (`developer_instructions`: `45L/10,609B`, `AGENTS.md`: `0L/0B`, live SHA-256: `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`)
    - `GEMINI.md`: `34/120` lines, `8,529/12,288` bytes (live SHA-256: `c5eba8ef33451ebf5e618caac3fe220df210b49dabc93192e957fbc7b0b8992c`, observed live in `<RULE[user_global]>`)
  - Post-install `uv run --frozen instructions/build_instructions.py --diff`: exited `0` with empty stdout (zero drift).
  - Live `codex debug prompt-input "ping" | rg -c "Entry-Gate Skill Router"`: returned `1` and exited `0`.
  - Live startup budget hook probes (`printf '{"hook_event_name":"SessionStart","cwd":"%s"}\n' "$PWD" | uv run --script plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py --provider codex` and `--provider claude`): both exited `0` with empty stdout.
- **Living architecture updated:** Reconciled `docs/architecture/instruction-control/0-context.md` with the compiled `instructions/` pipeline, Codex `developer_instructions` (`role: "developer"`) delivery, Antigravity `GEMINI.md` surface, `denubis-hook-instruction-budget` `0.1.3`, `denubis-project-notes` `0.3.4`, and observed `2026-12-07` SHA-256 digests.
- **Final mechanical & traceability verification (2026-12-07):**
  - `uv run --frozen --all-packages pytest -q`: `3042 passed, 15 skipped, 43 subtests passed in 94.88s`.
  - `uv run --frozen ruff check instructions/build_instructions.py tests/test_build_instructions.py`: `All checks passed!`.
  - `/home/brian/.local/bin/claude plugin validate . --strict`: `Validation passed`.
  - Fresh `test-analyst` traceability review across AC1–AC6 and `docs/architecture/instruction-control/0-context.md`: complete traceability confirmed, 0 defects or contradictions found.

## Live UAT Failure Observations & Root-Cause Diagnosis (2026-12-08)

- **Observed failure A — Codex (`gpt-6.2-astra`) in `/media/brian/storage/people/Lise` (`01a21683`, `2026-12-08T10:05–11:46+11:00`):**
  1. `~/.codex/config.toml` lacked `project_doc_fallback_filenames = ["CLAUDE.md"]`, so `Lise/CLAUDE.md` (including its `.docx` conflict rule) was never loaded.
  2. Emptying `~/.codex/AGENTS.md` (`0` B) injected `"The previously provided AGENTS.md instructions no longer apply"` on thread resume (`L4453`, leaving 40 minutes with no globals until compaction at `L4816`) and allowed Codex's trailing `<multi_agent_mode>` developer block (`item [4]`) to cancel Astra's delegation rule from `developer_instructions` (`item [2]`).
  3. Astra spawned a fragment watcher (`L4846`) without verifying startup (hung on an approval prompt while `part006` arrived, `L5211`), and at `L5397` (*"I'm so lost. What questions do you have for me, what are you actually proposing?"*) followed OpenAI's `model.base_instructions` (*"take these steps yourself... and flag any assumptions"*) + our `"Reversible-step bias"` to mutate `Working Draft Brown Article.docx` in place instead of answering first.
- **Observed failure B — Claude (`Fable 5.2`) in `Lise` (`lise-codex-1208`, `2026-12-08T16:04+11:00`):**
  - Instead of fixing upstream Zotero data via `using-bibliography` (`copy_item.py` / `update_item.py`) or stopping (`BLOCKED`) and listing what needed fixing in chat, Fable hand-typed `Nosek (2018)`, rendered `Egami (n.d.)`, kept three unsourced claims `"without attribution for now"`, and **wrote workflow apologies / caveats directly into the `.docx` manuscript itself** (*"The document says so"*, *"The table states what the paper's first page shows"*).
  - Root cause in `shared-core.md` §4: `No scar tissue` only forbade *historical/past-review archaeology*, missing **blocker/workaround scar tissue** (baking broken-input excuses, hand-typed citation hacks, or half-finished pipeline notes into a deliverable instead of fixing the upstream source or stopping and telling Brian what needs fixing).
- **Remediation plan recorded in `todo.md`** prior to `/compact`.

## Post-UAT Generalised Remediation, Opus Falsification Check & Re-Install (2026-12-08)

- **Verbatim human rulings (`8023cb16-92c8-4b6e-8fe9-8c584ffa3a21`, `/home/brian/.gemini/antigravity-cli/brain/8023cb16-92c8-4b6e-8fe9-8c584ffa3a21/.system_generated/logs/transcript.jsonl`):**
  1. `2026-12-08T16:09+11:00`: `"generalise please."` / `"not just zotero. Come on."`
  2. `2026-12-08T16:13:09+11:00`: `"1 yes. (it's fine if these things go into logs, but not the document itself, or a pre-revision commit or something) 2 yes 3 yes"`
  3. `2026-12-08T16:55:00+11:00` → `16:57:20+11:00`: `"ok, any issues that we need to deal with? is a second crosscheck wise?"` followed by executing `uv run --frozen instructions/build_instructions.py --install` and `--diff` directly in `fish`.
- **TDD & implementation changes:**
  - `tests/test_build_instructions.py`: Added `test_install_sets_and_preserves_project_doc_fallback_filenames` (covering absent key, existing list preservation, initial-entry order preservation, and `--diff` drift detection) and `test_codex_prompt_input_orders_agents_after_multi_agent_and_loads_claude_fallback` (unconditionally verifying `<multi_agent_mode>` precedes `AGENTS.md` and `CLAUDE.md` loads in a fallback repo via live `codex debug prompt-input`). Observed expected red-phase failures (`KeyError: 'project_doc_fallback_filenames'` and missing fallback load) before implementation.
  - `instructions/build_instructions.py`: Managed `project_doc_fallback_filenames` alongside `developer_instructions` in `update_codex_config_toml` and `compute_diffs`, preserving existing fallback entries, comments, and unrelated TOML tables.
  - `instructions/shared-core.md` & `instructions/overlays/codex.md`: Added generalised upstream-integrity rule (§2 `Do`) and compensatory anti-scar-tissue rule (§4 `No scar tissue`, explicitly permitting diagnostics/blockers in chat, worklogs, and archives while keeping deliverables and pre-revision commits clean), pre-mutation confirmation gate (§2 `Plan` + `instructions/overlays/codex.md` `Subject to that gate...`), live running-and-delivering check for background processes/monitors/workers (§3), and `<!-- AGENTS.md -->` delimiter at top of `instructions/overlays/codex.md`. Zero em-dashes, zero semicolons.
- **Bounded cross-model review (`claude-opus-5-5` at `xhigh`, captured in the gitignored review scratch directory):**
  - Caught 5 real defects, all fixed before install: (1) explicit `Subject to that gate` precedence on the go-ahead sentence in `instructions/shared-core.md:12` and `instructions/overlays/codex.md:3`; (2) removed conflicting `zero file mutations` upstream clause from `instructions/overlays/codex.md:3` so Codex can repair in-scope semantic owners and write worklogs; (3) enabled `[features] multi_agent = true` and made `assert multi_agent_indices` unconditional in `tests/test_build_instructions.py`; (4) removed weaker duplicate background-worker sentence from `instructions/overlays/codex.md:12`; (5) exercised all `--diff` and order-preservation assertions promised by comments in `tests/test_build_instructions.py`.
- **Live `$HOME` re-install & external touchstone verification (`2026-12-08T16:57+11:00`):**
  - `uv run --frozen instructions/build_instructions.py --install` backed up `/home/brian/.codex/config.toml.bak.20261208T055716069067Z` (plus modified Markdown targets) and installed:
    - `shared-core.md`: `32/80` lines, `9,219` B
    - `/home/brian/.claude/CLAUDE.md`: `46/120` lines, `11,243/12,288` B (SHA-256: `c8a12aa27c20a83a6dd7300b19d6315c35fa695932dac451b09777f3de344eac`)
    - `/home/brian/.codex/config.toml` (`developer_instructions` + `project_doc_fallback_filenames = ["CLAUDE.md"]`): `32` lines / `9,219` B
    - `/home/brian/.codex/AGENTS.md`: `12` lines / `2,553` B (combined Codex: `44/120` lines, `11,772/12,288` B; SHA-256: `0de5139bc550a6391ee425c35c57b6095be9d99e3a230232f9282cfa0d130690`)
    - `/home/brian/.gemini/GEMINI.md`: `34/120` lines, `9,487/12,288` B (SHA-256: `56de4a75864af9069b7216acd2d7351ca5348020894019d624e1d56153c8b133`)
  - Post-install `uv run --frozen instructions/build_instructions.py --diff`: exit `0`.
  - Live `codex -C /media/brian/storage/people/Lise debug prompt-input "ping"` verified: Shared Core at line `389` (`role: "developer"`), `<multi_agent_mode>` at line `495`, global `AGENTS.md` overlay + `--- project-doc ---` `Lise/CLAUDE.md` at line `521` (after `<multi_agent_mode>`).
  - Live `instruction-budget.py` probes (`--provider codex` and `--provider claude` in `/media/brian/storage/people/Lise`): both exited `0` with empty stdout.

## Post-UAT Pass 2: Retirement of All-Caps Status Tags & Restoration of Standalone Question Context (2026-12-08)

- **Observed live Codex UAT friction (`2026-12-08T20:55+11:00`) & verbatim human rulings (`8023cb16-92c8-4b6e-8fe9-8c584ffa3a21`):**
  1. `2026-12-08T21:07:31+11:00`: During a design audit (`Future Ready Sample.xlsx`), Codex emitted a stripped two-line yes/no prompt followed by `WAITING ON HUMAN DECISION — confirm whether the prototype should read one three-tab Excel workbook.` Brian reported: `"::Sigh:: well, we ... uh lobotomised it with all caps?"`
  2. `2026-12-08T21:15:23+11:00`: `"please fix"`
- **Root cause verified against `instructions/archive/2026-12-07-pre-redesign/AGENTS.md`:**
  - Pre-redesign globals contained zero all-caps status tags (`AGENTS.md:22` used plain prose `"Distinguish observation, inference, and uncertainty"`, and `AGENTS.md:170-173` forbade coined labels while requiring every question to carry enough standalone context and consequences in full, plain words).
  - The redesign's invented `End-of-turn status` template (`DONE: VERIFIED`, `WAITING ON HUMAN DECISION`, `BLOCKED`, `INCOMPLETE: UNVERIFIED`) plus `VERIFIED`/`UNVERIFIED`/`BLOCKED` in `instructions/shared-core.md` induced robotic form-filling stamps and stripped question trade-offs.
- **Fixes applied & verified (`67 passed`, `ruff` & `ty` clean, `0` em-dashes/semicolons, `0` uppercase status tokens via `rg -o '\b[A-Z_]{3,}\b'`):**
  - `instructions/overlays/codex.md` (`8` compiled lines, `2,101` B): Deleted the `End-of-turn status` block, replacing it with plain-prose evidence reporting (`Complete evidence over brevity` explicitly forbidding status-code footers), and restored standalone context + how-the-answer-changes-the-next-step guidance on Codex's question tool.
  - `instructions/shared-core.md` (`32` lines, `9,352` B): Replaced all uppercase status tokens in §§2–3 with plain English (`verified observations`, `unverified inferences`, `genuine blockers`, `without coined status tags`), restored `"with enough context and consequences to stand on its own without internal references, coined labels, or bundled lists"` in §2 `Plan`, and added `"avoiding internal jargon or coined labels"` in §5.
  - Updated `docs/design-plans/2026-12-03-global-instructions-redesign.md` to record this tombstone and retire the status-container requirement.
- **Live `$HOME` re-install & SHA-256 verification (`2026-12-08T21:27+11:00`):**
  - `/home/brian/.claude/CLAUDE.md`: `46` lines / `11,376` B (SHA-256: `0bc32508bc6c65db1ff7852d722894ad4d958028a71256cbf17c987c88d142c7`)
  - `/home/brian/.codex/config.toml` (`developer_instructions` + `project_doc_fallback_filenames = ["CLAUDE.md"]`): `32` lines / `9,352` B
  - `/home/brian/.codex/AGENTS.md`: `8` lines / `2,101` B (combined Codex: `40` lines / `11,453` B; SHA-256: `20ef374f70a6f5d08660dae6ee9c0209ff32f7dc6c5b63de942c301b044b6eda`)
  - `/home/brian/.gemini/GEMINI.md`: `34` lines / `9,620` B (SHA-256: `4d440fc92973fc8f0a2e01a9768e6d59b4dd8fbeb86f4bf87050bb4455924172`, observed live in `<RULE[user_global]>`)
  - Updated `docs/architecture/instruction-control/0-context.md` with observed `2026-12-08` digests.

## Post-UAT Pass 3: On-Disk Working Ledger (`todo` + `worklog`) & Push/Pop Tangent Tracking (2026-12-10)

- **Observed live UAT friction (`2026-12-10T10:26:03+11:00`) & verbatim human rulings (`8023cb16-92c8-4b6e-8fe9-8c584ffa3a21`):**
  1. `2026-12-10T10:26:03+11:00` (`transcript.jsonl:736`): During multi-turn campaign session prep, Antigravity failed to keep an active `todo` or `worklog` updated across tangents (`"argh, how do we deal with tangent tracking ... because... it's not maintaining... a todo or worklog or referring to them or... just... doing anything besides vibing on current convo"`).
  2. `2026-12-10T10:29:44+11:00` & `10:29:52+11:00` (`transcript.jsonl:738–739`): `"yep, it can absolutely maintain its own todo and worklog"` / `"yeah, these seem reasonable."`
- **Root causes identified & fixed at their semantic owners:**
  1. Recorded `docs/architecture/decisions/2026-12-10-bbs-live-worklog-needs-no-approval.md` (and indexed it in `docs/architecture/decisions/README.md`), widening `2026-11-10-bbs-pre-compaction-worklog-needs-no-approval` so sessions may create and update their active task-list and worklog files continuously during work without pausing for a note-maintenance proposal.
  2. Updated `instructions/shared-core.md` (§§1, 2, 4) and `instructions/overlays/codex.md` (§1) to broaden §1 item 4 beyond code-only labels, bind an on-disk `todo` and `worklog` at multi-step task entry (explicitly rejecting ephemeral harness checklist widgets as substitutes), push tangents to `todo` alongside the paused parent step before switching, log completed outcomes in `worklog` and re-read `todo` to resume the parent goal, and carve out active task `todo`/`worklog` updates from both the project-notes proposal gate and the pre-mutation pause.
  3. Updated `plugins/denubis-plan-and-execute/skills/using-plan-and-execute/SKILL.md` (bumping `denubis-plan-and-execute` `4.4.0` → `4.4.1` across manifests, `.claude-plugin/marketplace.json`, and `CHANGELOG.md`) to replace `"only when the work is long enough"` with the on-disk working-ledger and tangent-tracking loop, and updated `plugins/denubis-project-notes/skills/{scanning-project-notes,recording-project-notes}/SKILL.md` (`0.3.4`).
- **Live `$HOME` & Antigravity plugin re-install verified (`2026-12-10T10:48+11:00`):**
  - `/home/brian/.claude/CLAUDE.md`: `46` lines / `11,854` B (SHA-256: `30f4ec936c554b5a9adabf8fb350fd4ae9f246cd05b527ea21bff6cb7abd266a`)
  - `/home/brian/.codex/config.toml` (`developer_instructions` + `project_doc_fallback_filenames = ["CLAUDE.md"]`): `32` lines / `9,830` B
  - `/home/brian/.codex/AGENTS.md`: `8` lines / `2,116` B (combined Codex: `40` lines / `11,946` B; SHA-256: `290fa561d6110ff6b3c8ddd1d95651cce5b7aa02c618a07199c3132642265e76`)
  - `/home/brian/.gemini/GEMINI.md`: `34` lines / `10,098` B (SHA-256: `05e2d9bc6e96ec1ca0721aa87c52ac7129ec3edf0e63626ca2003d1dc98f8ecc`, observed live in `<RULE[user_global]>`)
  - `/home/brian/.gemini/config/plugins/denubis-plan-and-execute/skills/using-plan-and-execute/SKILL.md`: verified updated on disk after `./scripts/install_antigravity_plugins.sh`.
  - Updated `docs/architecture/instruction-control/0-context.md` with observed `2026-12-10` digests.
