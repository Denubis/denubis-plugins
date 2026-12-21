# Global Instructions Redesign: Shared Core & Model-Grained Overlays

**Status:** Current design

## Purpose

Replace the drifted, near-duplicate global instruction files across Claude Code (`~/.claude/CLAUDE.md`, 175 lines), Codex (`~/.codex/AGENTS.md`, 197 lines), and Antigravity CLI (`~/.gemini/GEMINI.md`, 18 lines) with one tracked **Shared Core** plus **separate model-specific overlays**, compiled and budget-checked from `brian-ed3d-plugins`.

The current global files fail all three harnesses in opposite ways:
- **Zero budget headroom & patch-on-patch drift:** The 2026-11-08/09 rewrite started at `148 + 52 = 200` lines in Claude and `170` lines in Codex, broke budget within 24 hours, accumulated 4 hot-patches in 9 days, and drifted ahead of `~/.claude-sync` HEAD (`efd87ae`).
- **Astra-6.2 regressions:** Codex injects `AGENTS.md` in weaker `role: "user"`, still carries the withdrawn synchronous Terra pre-ask check (`AGENTS.md:173-175`, contradicting `ADR 2026-11-24`), and applies legacy brevity pressure that worsens `gpt-6.2-astra`'s documented 22.28% Blocker Deception rate (OpenAI System Card, 2026-11-17). Meanwhile `denubis-hook-carry-on` had to be disabled on 2026-11-30 after bad continuation calls, leaving Astra oscillating between smug premature stops and unauthorised machine-global mutations (`systemd-run --user` on 2026-12-02; `~/.local/opt/flyway` on 2026-12-03).
- **Fable 5.2 / Opus hyper-literalness:** Dense, unscoped prose and vague skill triggers (*"substantive software work"*) simultaneously cause models to bypass design/implementation skills and hyper-literalise scope onto a single slice of a file.
- **Antigravity (`GEMINI.md`) drift:** `~/.gemini/GEMINI.md` sits outside `claude-sync`, lacks Brian's core operating loop and epistemic floor, and retains a 13-line inline `<!-- context7 -->` block duplicating the installed `context7-mcp` skill.

This design applies Brian's Sage Research Methods guide (*Ask Me One Question at a Time*, intentional friction at judgment edges, functional decomposition + readback, one pointed question at a time) and Paper B (§5.2: *Procedure over pleading*, *Working with the grain*, *Stage-gated human checkpoints*, *Independence / External re-grounding / Orthogonal framing*, *Persistent external state with tombstones*).

## Authority Sources

| Decision or instruction | Exact source | Resolver | Resolution condition |
|---|---|---|---|
| Scope: rebuild Shared Core, move model-specific files out, critique with Astra & Fable then iterate; 6 core goals (one pointed question, functional decomposition, no YOLO, stop Astra smug premature stops, skills actually used, Think → Plan → Do → Evaluate) | Conversation `b8ef06d2-cc6f-468f-9ed4-ebf45e0b22b1` (2026-12-03 10:21 +11:00) | `cc-search-chats extract b8ef06d2-cc6f-468f-9ed4-ebf45e0b22b1 --provider antigravity --json` (after next index; live transcript `/home/brian/.gemini/antigravity-cli/brain/b8ef06d2-cc6f-468f-9ed4-ebf45e0b22b1/.system_generated/logs/transcript.jsonl`) | Human message beginning `"no, the scope is to rebuild the shared core, move the model specific files *out*..."` |
| Ground in Sage guide & Paper B | `b8ef06d2` (2026-12-03 10:11 & 10:21 +11:00); `/home/brian/people/Brian/sage-srm-guide/manuscript/draft.md`; `/home/brian/people/Shawn/2026-mq-llm-dh-judgement-paper-b/paper/sections/05-discussion.tex` | Direct file reads + `b8ef06d2` transcript | Both manuscripts verified on disk |
| Entry-gate skill priority (academic writing, literature/bib/lit-scout, peer review, functionally decomposable tasks, project notes, commit; drop external docs from global router) | `b8ef06d2` (2026-12-03 13:53 & 13:55 +11:00) | `b8ef06d2` transcript | Human messages naming peer review, `using-bibliography` check, and 6-item priority list |
| Option 2 compiled source + Codex `developer_instructions` (`role: "developer"`) + aggressive budget check | `b8ef06d2` (2026-12-03 14:22 & 14:23 +11:00) | `b8ef06d2` transcript | Human messages: `"right, we absolutely need a developer instructions..."` and `"option 2 sounds... fine. and the budget check needs to be agressive."` |
| Source lives in `brian-ed3d-plugins` | `b8ef06d2` (2026-12-03 14:24 +11:00) | `b8ef06d2` transcript | Human message: `"brian-ed3d-plugins please."` |
| Hard ceiling: `<= 80` lines core, `<= 120` lines / `<= 12 KB` per compiled global | `b8ef06d2` (2026-12-03 14:26 +11:00) | `b8ef06d2` transcript | Human message: `"recommended"` |
| Dual critique covers Shared Core AND all three model-specific overlays | `b8ef06d2` (2026-12-03 14:30 +11:00) | `b8ef06d2` transcript | Human message: `"3 shared core and each model specific overlay"` |
| Design accepted & approved for implementation planning | `b8ef06d2` (2026-12-03 14:33 +11:00) | `b8ef06d2` transcript | Human message: `"ok, let's move to implementation planning please."` |
| Prior revision tombstones (no nagging `UserPromptSubmit` hooks; anti-epicycles; 1-round review cap; plan-checkpoint commits; withdrawn Terra pre-ask check) | `ADR 0051`, `ADR 2026-11-18-bbs-plan-approval-requests-checkpoint-commits`, `ADR 2026-11-24-bbs-codex-question-search-runs-after-showing`, and `approver` `ADR-0073` | Tracked ADR files under `docs/architecture/decisions/` and `/home/brian/people/Brian/approver/docs/decisions/` | Each locator resolves to the recorded human message or ADR |
| Post-critique rulings (external touchstones & handles; recursive *Think, Plan, Do, Evaluate* with readback gate; `ADR-0073` synthetic-fixture boundary; clean `/academic-writing` register with no scar tissue & explicit durable-state owners; full Shared Core kept in `GEMINI.md`; pre-redesign archive) | Conversation `8023cb16-92c8-4b6e-8fe9-8c584ffa3a21` (2026-12-07 13:39–16:09 +11:00) | Live transcript `/home/brian/.gemini/antigravity-cli/brain/8023cb16-92c8-4b6e-8fe9-8c584ffa3a21/.system_generated/logs/transcript.jsonl` (`cc-search-chats extract 8023cb16-92c8-4b6e-8fe9-8c584ffa3a21 --provider antigravity --json` after index) | Verbatim human rulings recorded in `docs/implementation-plans/2026-12-03-global-instructions-redesign/worklog.md` |
| Post-UAT generalised remediation rulings (upstream integrity over compensatory deliverable/commit scar tissue while allowing diagnostics in chat and worklogs; pre-mutation confirmation gate & live-process verification; Codex `<!-- AGENTS.md -->` overlay split after `<multi_agent_mode>` + `project_doc_fallback_filenames` `"CLAUDE.md"`; retirement of all-caps status tags and restoration of standalone question context; continuous on-disk `todo` + `worklog` binding and push/pop tangent tracking without note-proposal friction) | Conversation `8023cb16-92c8-4b6e-8fe9-8c584ffa3a21` (2026-12-08 to 2026-12-10 +11:00) and `ADR 2026-12-10-bbs-live-worklog-needs-no-approval` | Live transcript `/home/brian/.gemini/antigravity-cli/brain/8023cb16-92c8-4b6e-8fe9-8c584ffa3a21/.system_generated/logs/transcript.jsonl` and `docs/architecture/decisions/2026-12-10-bbs-live-worklog-needs-no-approval.md` | Human messages `"generalise please."`, `"not just zotero. Come on."`, `"1 yes. (it's fine if these things go into logs, but not the document itself, or a pre-revision commit or something) 2 yes 3 yes"`, `"::Sigh:: well, we ... uh lobotomised it with all caps?"`, `"please fix"`, `"yep, it can absolutely maintain its own todo and worklog"`, and `"yeah, these seem reasonable."` recorded verbatim in `worklog.md` and `ADR 2026-12-10-bbs-live-worklog-needs-no-approval` |

## Universe of discourse

### Actors & harnesses
- **Brian (human):** Author, researcher, and operator across Claude Code, Codex, and Antigravity CLI.
- **Claude Code (`claude-fable-5-2` / `claude-opus-5-5`):** Loads `~/.claude/CLAUDE.md` (and `~/.claude/rules/`), plus `denubis-hook-quiet-agents`, `denubis-hook-question-zone`, `denubis-hook-instruction-budget`, and `approver`.
- **Codex (`codex-cli 0.172.0`, `gpt-6.2-astra` / `gpt-6.2-sol`):** Loads `~/.codex/config.toml` (`developer_instructions` in `role: "developer"`, additive to `model.base_instructions`) and one global doc (`~/.codex/AGENTS.override.md` else `~/.codex/AGENTS.md` in `role: "user"`). Has no `@import` directive and no `quiet-agents` mod.
- **Antigravity CLI (`agy 1.5.22`, `Gemini 4 Neon` / `Hydrogen`):** Loads `~/.gemini/GEMINI.md` into `<RULE[user_global]>` (top precedence), cumulatively with workspace `GEMINI.md`/`AGENTS.md`, capped at 24,000 bytes/file and 20,000-token `defaultRulesBudget`.

### External boundaries & explicit exclusions
- **In scope:** Tracked source files (`shared-core.md` + `claude.md` / `codex.md` / `gemini.md` overlays), compiler + aggressive budget checker + install script in `brian-ed3d-plugins`, tests, updating `instruction-budget.py` to also inspect Codex `developer_instructions`, and one bounded dual-critique pass by Astra and Fable followed by one iteration pass.
- **Out of scope (deferred follow-on work):**
  - Adding mechanical deny rules (`systemd-run`, `systemctl --user`, `~/.local/bin`, `~/.local/opt`, `ssh`/`sudo`/`rclone`) to `approver` and `~/.gemini/antigravity-cli/settings.json` (tracked separately; prose cannot close capability holes).
  - Propagating the 2026-11-14 1-round review cap and draft-first design rules into `denubis-plan-and-execute` skills (`coding-verify`, `design-write`, `executing-an-implementation-plan`, `impl-plan-write`) — once done, the temporary 2-line override in `shared-core.md` is deleted.
  - Modifying `~/.claude-sync` mechanics (after installation, Brian runs `claude-sync` separately as usual).

## Current state

- **Live files on disk:**
  - `~/.claude/CLAUDE.md`: 175 lines / 15,368 B (drifted 1 edit ahead of `~/.claude-sync` HEAD `efd87ae`).
  - `~/.codex/AGENTS.md`: 197 lines / 17,056 B (drifted 1 edit ahead of `efd87ae`; still contains withdrawn Terra pre-ask check at lines 173–175 and brevity pressure at lines 166–168).
  - `~/.codex/config.toml`: does not use `developer_instructions` for the Shared Core; `denubis-hook-carry-on` is runtime-disabled via `PLUGINDATA/.../disabled` (2026-11-30).
  - `~/.gemini/GEMINI.md`: 18 lines / 2,471 B (only 3 memories + a redundant 13-line inline `<!-- context7 -->` block).
- **Native import probe results (`2026-12-03`):** Codex `0.172.0` (`codex debug prompt-input`) does not expand `@file` or `@include`; Claude Code (`@path`) and Antigravity (`@[label](path)`) use mutually incompatible import syntaxes.
- **Local budget hook (`plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py`):** Checks Claude and Codex `AGENTS.md` against 200 lines / 32,768 B combined, but does not inspect Codex `config.toml` `developer_instructions` or Antigravity `GEMINI.md`.

## Goals and non-goals

### Goals
1. **One canonical Shared Core (`<= 80` lines)** embodying:
   - **6 sharp entry-gate skill triggers at the very top** (academic writing, literature/Zotero/lit-scout, peer review, functionally decomposable tasks [owner session only; workers follow brief], project notes, authorised commits).
   - **Operating loop:** Recursive *Think, Plan, Do, Evaluate* across sub-goals; functional decomposition + on-disk working-ledger binding (`todo` + `worklog`, never substituting ephemeral harness checklist widgets) + push/pop tangent tracking (record tangents in `todo` alongside the paused parent step before switching, log outcomes in `worklog`, and re-read `todo` on completion to resume the parent goal); readback with an explicit pause-at-readback and pre-mutation confirmation gate (zero deliverable or project file mutations when the human asks what is proposed, signals uncertainty, or leaves in-place-versus-draft disposition unconfirmed); upstream-integrity stop/repair boundary; one pointed, critical, specific question at a time carrying enough context and consequences to stand on its own without coined labels; trivial-change boundary.
   - **External touchstones, verification & anti-epicycles:** Validation anchored outside model prose in external touchstones (keeping verified observations, unverified inferences, and genuine blockers distinct in plain prose without all-caps status tags, plus *absence of evidence is not evidence of absence* with exit-`0` scope/failure check and live running-and-delivering verification for background processes, monitors, and workers); stop or repair semantic owner on upstream or contract defects; no epicycles (`ADR-0073` synthetic fixtures verify causal explanations and repairs, never establish a new requirement; uncontracted, zero-occurrence cases log once as known gaps; fix proven flaws at their semantic owner); 1-round review cap & draft-first design rule.
   - **Decisions, state & no scar tissue:** Living code, docs, manuscripts, and instructions state current verified truth with no historical or compensatory scar tissue (diagnostics and blockers belong in chat, worklogs, or archives, never inside deliverables or pre-revision commits); one owner per kind of state (`docs/decisions/` with verbatim human quotes + exact message resolvers, `todo`, `worklog`, and the project notes directory + `project_open-questions.md` lifecycle, with active task `todo` and `worklog` files exempt from the note-maintenance proposal gate under `ADR 2026-12-10-bbs-live-worklog-needs-no-approval`); swearing/frustration as retrieval signal.
   - **Scope, completion & workspace containment:** Full approved brief is mandatory scope; continue-vs-pause boundary; 3-failure stop; **Workspace Containment** (dependencies/launchers/builds pinned inside the repo; explicit approval before mutating machine-global state such as user services, `~/.local/bin`, `~/.local/opt`, global `PATH`, or stacked wrapper scripts; normal population of configured package/model caches without redirecting or inventing cache paths); commit/push/merge/branch authority with plan-checkpoint carve-out; explicit standing worker-brief rules.
   - **Unowned cross-project hygiene:** Project-native test runner check, expensive tests once, behavioural tests, no type suppression / empty catch, structured anti-wall-of-text replies, Australian English, `bash` tools / `fish` user commands.
2. **Three thin, model-grained overlays** (`<= 40` lines each so every compiled target stays `<= 120` lines and `<= 12 KB`):
   - **Codex (`Astra-6.2` / `Sol`):** Shared Core injected into `~/.codex/config.toml` `developer_instructions` (`role: "developer"`), with `project_doc_fallback_filenames` ensuring `"CLAUDE.md"` loads in repositories without an `AGENTS.md`, while the Codex overlay splits via `<!-- AGENTS.md -->` into `~/.codex/AGENTS.md` (injected *after* `<multi_agent_mode>`, preserving delegation and immediate thread-resume reload); zero brevity pressure (countering 22.28% Blocker Deception); explicit Scope Integrity + pre-mutation gate + plain-prose full evidence reporting (no all-caps status-code footers); native question-tool preference with standalone context and consequences; remove withdrawn Terra pre-ask check (including from `scanning-project-notes`); keep Codex-only worker-lifecycle hygiene & anti-experimental-memory guardrail; `gpt-6.2-sol` at `xhigh` default unless the human specifies another effort or model.
   - **Claude (`Fable 5.2` / `Opus 5.5`):** XML-bounded overlay blocks (`<supervision_and_workers>`, `<strict_boundaries>` stating boundary rationale over Shared Core §5, `<interaction_and_pacing>`); outcome + rationale over blanket all-caps/bans; brief plan + progress updates on long thinking runs; Fable/Astra supervision & Opus/Sol defaults + human-naming gate; `ask` tool fallback pointer; `claude-sync` pointer.
   - **Antigravity (`Gemini 4 Neon` / `Hydrogen`):** Clean connected positive prose; full Shared Core + minimal 1-bullet `/swarm` `gemini-4-hydrogen-xhigh` worker pin (`~8.5 KB` compiled, well under `120` lines / `12 KB`); remove redundant 13-line inline `<!-- context7 -->` block.
3. **Deterministic compiler + aggressive budget checker** in `brian-ed3d-plugins`, tested and idempotent.
4. **One bounded dual critique pass** from Astra and Fable against the Shared Core and all three overlays, followed by one iteration pass on Brian's rulings.

### Non-goals
- Do not add per-prompt `UserPromptSubmit` reminder hooks (`ADR 0051`).
- Do not replace Codex's `model.base_instructions` via `model_instructions_file` (degrades performance per OpenAI docs); use additive `developer_instructions` only.
- Do not silently overwrite `~/.claude/CLAUDE.md`, `~/.codex/config.toml`, `~/.codex/AGENTS.md`, or `~/.gemini/GEMINI.md` without an explicit `--install` step and backup/diff preview.

## Design

### Directory layout in `brian-ed3d-plugins`

```text
instructions/
├── shared-core.md          # <= 80 lines; provider-neutral core invariants
├── overlays/
│   ├── claude.md           # Fable 5.2 / Opus 5.5 shim (XML gates, supervision, claude-sync)
│   ├── codex.md            # Astra-6.2 / Sol shim (Scope Integrity, end-of-turn state, lifecycle)
│   └── gemini.md           # Gemini 4 Neon / Hydrogen shim (positive framing, /swarm Hydrogen pin)
└── build_instructions.py   # Compiler, budget enforcer, diff preview, and opt-in installer
```

### Compilation & delivery contracts

| Target harness | Compiled outputs | Delivery role | Hard budget enforced by compiler |
|---|---|---|---|
| **Claude Code** | `~/.claude/CLAUDE.md` | User memory (startup) | `<= 120` lines, `<= 12,288` bytes |
| **Codex** | `~/.codex/config.toml` (`developer_instructions` + `project_doc_fallback_filenames` containing `"CLAUDE.md"`, preserving all other keys/comments via `tomlkit`) + `~/.codex/AGENTS.md` (Codex overlay split via `<!-- AGENTS.md -->` so it lands after `<multi_agent_mode>`) | `developer_instructions` = `role: "developer"` (additive); `AGENTS.md` = `role: "user"` (post-`<multi_agent_mode>`) | Combined `developer_instructions` + `AGENTS.md`: `<= 120` lines, `<= 12,288` bytes |
| **Antigravity CLI** | `~/.gemini/GEMINI.md` | `<RULE[user_global]>` (top precedence) | `<= 120` lines, `<= 12,288` bytes (well under 24 KB/file & 20k-token budget) |

### Compiler CLI contract (`instructions/build_instructions.py`)
- `--check`: Compiles in memory, validates all hard budgets (`shared-core.md <= 80` lines; each compiled target `<= 120` lines and `<= 12,288` bytes; no banned stale patterns such as withdrawn Terra pre-ask check or `<!-- context7 -->` inline duplication), and exits non-zero on any breach.
- `--out <dir>`: Writes compiled artifacts (`CLAUDE.md`, `codex-developer-instructions.md`, `AGENTS.md`, `GEMINI.md`) to `<dir>` for inspection and dual critique without touching `$HOME`.
- `--diff`: Compares compiled outputs against live `~/.claude/CLAUDE.md`, `~/.codex/config.toml` (`developer_instructions` and `project_doc_fallback_filenames`) + `~/.codex/AGENTS.md`, and `~/.gemini/GEMINI.md`.
- `--install`: Writes live targets atomically (backing up any modified `~/.codex/config.toml` and Markdown targets first), ensuring `project_doc_fallback_filenames` includes `"CLAUDE.md"` while never modifying unrelated `config.toml` keys (profiles, MCP servers, plugins, history retention).

### `instruction-budget.py` alignment
- Update `plugins/denubis-hook-instruction-budget/hooks/instruction-budget.py` so Codex budget measurement parses `developer_instructions` from `~/.codex/config.toml` and includes its lines/bytes alongside `AGENTS.md` + project docs.

### Dual critique contract (bounded)
- **Inputs to both Astra and Fable:** Compiled outputs from `--out` (`shared-core.md` + `CLAUDE.md` + Codex `developer_instructions`/`AGENTS.md` + `GEMINI.md`), plus `docs/review-rubrics/instruction-control.md` and Paper B §5.2 criteria.
- **Critique rules:** One independent fresh critique from Astra and one from Fable; report only demonstrated present flaws (contradictions, vague triggers, missing failure boundaries, model-grain clashes, budget breaches) — zero speculative edge cases.
- **Human gate:** Present both critiques side-by-side to Brian; apply one iteration pass on accepted rulings; stop (no second full review round unless Brian explicitly requests one).

## Failure and recovery

| Failure mode | Observable signal | Safe recovery |
|---|---|---|
| Core or overlay grows past budget | `build_instructions.py --check` exits non-zero naming exact file, line count, and byte count | Trim prose or offload procedure to a skill/hook before install |
| `config.toml` update corrupts TOML or drops keys | Pre-write TOML parse check + round-trip key-preservation test fails before atomic rename | Original `config.toml` untouched; backup retained |
| Codex ignores or mis-parses `developer_instructions` | Live probe with `codex debug prompt-input` shows missing or mangled `generic.developer_instructions` | Adjust TOML escaping/format and re-probe before installing |
| Antigravity silently demotes `GEMINI.md` to pointer | Exceeds 24 KB/file or 20k-token aggregate budget | Enforced `<= 12 KB` / `<= 120` lines cap keeps massive margin |
| Live drift between source and `$HOME` | `build_instructions.py --diff` exits non-zero showing exact drift | Re-run `--install` (and `claude-sync` when Brian chooses) |

## Decisions

1. **Compiled source + overlays over native imports (Option 2):** Native imports fail across harnesses (Codex `0.172.0` has none; Claude `@path` and Antigravity `@[label](path)` are incompatible). Compiling from `instructions/` eliminates drift and enforces hard budgets automatically. *Invalidation:* If Codex adds native `@` imports matching Claude/Antigravity syntax.
2. **Codex `developer_instructions` (`role: "developer"`) for core rules:** Live `codex debug prompt-input` proved `AGENTS.md` sits in weaker `role: "user"`, while `config.toml`'s `developer_instructions` injects additively in `role: "developer"` without replacing `model.base_instructions`. *Invalidation:* If a future Codex release removes or deprecates `developer_instructions`.
3. **Aggressive hard caps (`<= 80` core / `<= 120` total / `<= 12 KB`):** Prevents the zero-headroom collapse of Nov 8–18 (148→175L in 9 days), leaves `>= 80` lines for project files under the 200-line combined alarm, and keeps Antigravity's `GEMINI.md` compact (`~8.5 KB`) well inside its 24 KB/file and 20k-token budget.
4. **Top-of-file 6-line entry-gate router instead of nagging hooks or 9-row mid-file table:** Honours `ADR 0051` (0/12 reminder hook invocations) while placing Brian's 6 actual top-level doors (including `academic-writing`, `denubis-academic` siblings, and peer review) at the high-attention start of the prompt.
5. **Source in `brian-ed3d-plugins`:** Keeps global instructions versioned and tested beside the skills, `instruction-budget` hook, and `install_antigravity_plugins.sh`.

## Acceptance criteria

- **AC1 (Budget enforcement):** `build_instructions.py --check` passes on the authored `shared-core.md` (`<= 80` lines) and all three compiled targets (`<= 120` lines, `<= 12,288` bytes each), and exits non-zero when a test fixture exceeds any cap by 1 line or 1 byte.
- **AC2 (Codex `developer_instructions` live verification):** Probing a temp `CODEX_HOME` with `codex debug prompt-input` shows the compiled Shared Core inside `role: "developer"` (`generic.developer_instructions`) while preserving `model.base_instructions` and all unrelated `config.toml` keys verbatim.
- **AC3 (No withdrawn/contradictory rules):** Compiled Codex output contains zero synchronous Terra pre-ask instructions (`ADR 2026-11-24`) and zero brevity-pressure commands; compiled Antigravity output contains zero inline `<!-- context7 -->` step blocks; all three include Workspace Containment, No Epicycles (binding own safeguards), Think → Plan → Do → Evaluate, and the 6-item entry-gate skill router.
- **AC4 (`instruction-budget.py` parity):** `instruction-budget.py` unit tests confirm Codex `developer_instructions` lines/bytes are counted in the combined Codex budget check alongside `AGENTS.md` and project docs.
- **AC5 (Bounded dual critique):** One fresh critique from Astra and one from Fable are recorded against the compiled Shared Core and all three overlays; Brian's rulings are applied in one iteration pass; all checks re-pass.
- **AC6 (Safe idempotent install & diff):** `--diff` accurately detects drift (exits non-zero when live differs, zero when synced); `--install` writes atomically without clobbering unrelated `config.toml` settings.

## Implementation phases

1. **Phase 1 — Compiler, budget checker & `instruction-budget.py` support:**
   - Build `instructions/build_instructions.py` (`--check`, `--out`, `--diff`, `--install`) with tests (including `codex debug prompt-input` probe and TOML key-preservation tests) and extend `instruction-budget.py` to count Codex `developer_instructions`.
   - *Owns:* AC1, AC2, AC4, AC6. *Usable state:* Working, tested compiler & budget gate.
2. **Phase 2 — Author `shared-core.md` and the three overlays (`claude.md`, `codex.md`, `gemini.md`):**
   - Draft all four source files cleanly against the settled inventory, Sage guide, Paper B §5.2, and model-grain findings; verify via `--check` and `--out`.
   - *Owns:* AC1, AC3. *Usable state:* Budget-clean compiled candidates ready for critique.
3. **Phase 3 — Bounded dual critique (Astra + Fable) & single iteration pass:**
   - Run one fresh critique from Astra and one from Fable against `--out` (Shared Core + all three overlays); present findings to Brian; apply accepted edits in one pass and re-run `--check`.
   - *Owns:* AC5. *Usable state:* Critiqued, human-accepted instruction set.
4. **Phase 4 — Human UAT & opt-in live install:**
   - Show `--diff` against live `$HOME` targets; upon Brian's explicit approval, run `--install`, verify live `codex debug prompt-input` and `agy`/`claude` startup, and confirm clean `git status` before handoff.
   - *Owns:* AC6 + human UAT.

## Verification and human judgment

- **Deterministic automation proves:** Line/byte caps (AC1), TOML round-trip preservation & `codex debug prompt-input` `role: "developer"` injection (AC2), absence of retired/contradictory strings (AC3), `instruction-budget.py` accounting (AC4), and `--diff`/`--install` idempotency (AC6).
- **Reserved for human judgment (UAT):** Whether the drafted Shared Core and overlays match Brian's voice and friction boundaries; adjudicating Astra's and Fable's critique findings; and observing in real sessions whether skills fire, Astra stops smug premature exits, and Claude stops hyper-literal narrow scoping.
