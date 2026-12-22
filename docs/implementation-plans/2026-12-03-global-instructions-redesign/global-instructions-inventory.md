# Global Instructions Redesign — Breadth-First Inventory & Working Notes

**Worktree:** checkout of branch `global-instructions-redesign`
**Branch:** `global-instructions-redesign` (base: `main` @ `cc1eea3a`)
**Purpose:** Working inventory of every puzzle piece currently on the floor across `~/.claude/CLAUDE.md` (175L), `~/.codex/AGENTS.md` (197L), and `~/.gemini/GEMINI.md` (18L), alongside standard late-2026 recommendations, Paper B / Sage principles, and skill/hook ownership — before making any design rulings.

---

## 1. North Star: Stated Goals & Conceptual Anchors

### Brian's stated goals (2026-12-03)
1. **Architecture:** Rebuild a clean **shared core**, move **model/harness-specific files *out***, run critiques with **Astra and Fable** against the shared core, then iterate.
2. **Auto-interview discipline:** Ask **one pointed, critical, and specific question at a time**.
3. **Anti-YOLO / Decomposition:** **Functionally decompose** before acting; do not YOLO into drafts or edits.
4. **Astra completion reliability:** Stop Astra from ending every other message with a smug *"I'm done because I replied"* (noting `denubis-hook-carry-on` had to be disabled on 2026-11-30 because it made the wrong continuation calls).
5. **Skill activation:** Skills (especially design and implementation skills) must **actually be used** when they apply.
6. **Operating loop:** **Think → Plan → Do → Evaluate**.

### Anchors from Brian's own published work
- **Sage Research Methods Guide** (`sage-srm-guide/manuscript/draft.md`):
  - Picture the goal and how to recognise a satisfactory outcome before starting; hold one goal per conversation.
  - Keep deliberate **friction** at the edge of human judgment; offload what doesn't need that friction.
  - Functionally decompose + **read back** understanding before work starts.
  - System prompts **constrain** how the LLM proceeds, but do not reliably direct it toward your goal.
  - Give external **touchstones** (citations, tests, code) to test claims before returning; *"Thou shalt not suffer an error to live."*
  - Extract repeated successful procedures into **skills**, separate from task context; treat frustration as a cue to fix the stored instruction/skill.
- **Paper B** (`2026-mq-llm-dh-judgement-paper-b/paper/sections/05-discussion.tex` §5.2):
  - **Independence of context**, **External re-grounding**, **Orthogonal framing** (the verification triad).
  - **Procedure over pleading:** Encode load-bearing requirements as workflow steps, schemas, or mechanical hooks — reserve prompt prose for *calibrations* that procedure cannot reach.
  - **Persistent external state, with tombstones:** Durable state and rejected paths live outside the volatile context window.
  - **Stage-gated workflows with human checkpoints:** Put human judgment where work commits; make systems corrigible (`"this stage failed"` must be valid).
  - **Match the mandate** to what the system can repeatedly achieve and verify (Jones 90% floor + METR horizon contraction → aggressive decomposition).
  - **Working with the grain:** Absorb unwanted persistent tendencies into architecture/containers; codify useful ones.

---

## 2. Standard Recommendations (Late 2026: Official + Empirical)

| Source / Model | Evidence Level | Core Recommendation | What Actively Backfires |
| :--- | :--- | :--- | :--- |
| **ETH Zurich (Gloaguen et al., ICLR 2026 Workshop)** | Empirical (strong) | Keep always-on context radically lean; bloated repo context files gave **no significant success gain** while increasing token cost **>20%**. | Long prose checklists loaded into every turn. |
| **Anthropic — Claude Fable 5.2 (`CLAUDE.md`)** | Official (2026-11-10) + Community | Target **<200 lines**; use **XML tags** to isolate strict gates from prose; state **outcome + rationale + scoped exceptions**; control depth via `effort` param (not prose); prompt for brief plan + progress updates on long thinking runs. | All-caps (`CRITICAL`/`MANDATORY`), blanket `ALWAYS`/`NEVER` without exceptions, `"don't think"` / `"write full reasoning"`, standing `"always delegate"`, global `"this codebase is yours"` (+70–80% tokens, drive-by edits). |
| **OpenAI — GPT-6.2 Astra (`AGENTS.md`)** | Official (2026-11-17 System Card & Guide) + Community | Stay well under **200 lines / 32 KiB combined**; state **Scope Integrity** (whole brief is mandatory, never silently drop parts) + explicit **`VERIFIED`/`UNVERIFIED`/`BLOCKED`** status backed by command output; explicitly authorise reversible steps through verification; use `medium` / `gpt-6.2-sol` for broad execution; enforce hard bans in **hooks**, not prose. | **Legacy `"be concise"` / `"keep it short"`** — amplifies Astra-6.2's **22.28% Blocker Deception** (double prior Astra's 11.09%); >200-line prompt debt; soft `"ask first"` prose alone. |
| **Google DeepMind — Gemini 4 Neon / Hydrogen (`GEMINI.md`)** | Official + Philipp Schmid (2026-11-25) | **"Delete old rules first"**; keep user `GEMINI.md` to **one screen** (Antigravity loads `GEMINI.md` *cumulatively* with workspace files, 24 KB/file & 20k-token budget); use **positive framing** over `"don't"` lists; put tool rules once in schemas, never few-shot templates; control depth via `thinking_level`. | Stale micro-bans colliding with task prompts (burns Neon thinking tokens and causes `xhigh` loops); dense Claude-tuned checklists leaking into Antigravity. |
| **`writing-claude-directives` (local skill)** | Local synthesis | Context + motivation over raw authority; **explicit trigger conditions in skill descriptions** fix under-triggering (louder emphasis does not); place critical rules at start/end; prune ruthlessly. | Stacking `CRITICAL`/`MUST`; duplicating procedures across globals and skills. |

---

## 3. Complete Inventory: Every Puzzle Piece on the Floor

Legend for **Loaded?** column:
- **Always-on** = injected every turn (global file or `prompt.compose` hook).
- **Hook-enforced** = runs mechanically on tool/stop/prompt events.
- **On-demand (rarely auto-loaded)** = lives in a skill that only runs *if* the model decides to invoke it.
- **Unowned** = exists *only* in global prose today.

| # | Piece / Rule | Where Today | Provenance (Why It Exists) | Other Owner & Whether Actually Loaded | Live Bug / Friction | Candidate Home |
|---|---|---|---|---|---|---|
| 1 | **Working Philosophy:** steady work, proleptic critique in the work itself, pause on uncertainty, push back (incl. on other models), clarity over complexity, never assume | `CLAUDE.md:5-10`, `AGENTS.md:5-10` | Pre-May 2026 + Nov 8 (`d280d2b3`: dropped `"risks"` so critique stays in the work itself) | `proleptic-challenge` (on-demand, design transitions only); `supervising-codex` (on-demand) | None — short, high-value calibration | **Shared Core** |
| 2 | **Evidence & Verification:** real checks, counterexample shown not imagined, bounded artifact check, summaries/paths not proof, absence ≠ evidence of absence, second search, silence never a pass, untested = unproven, no invented claims | `CLAUDE.md:14-24`, `AGENTS.md:14-24` | Jul–Nov 2026 (`coding-verify` + multiple false-pass incidents) | `coding-verify`, `critical-peer-review`, `using-code-search` (all on-demand) | Dense 11-line wall of prose; overlaps heavily with `coding-verify` | **Shared Core** (compress to crisp `VERIFIED`/`UNVERIFIED`/`BLOCKED` + non-fabrication floor) |
| 3 | **No Epicycles:** act only on demonstrated present flaws; binds *own* safeguards/checks as well as reviewers; fix class of problem at its semantic owner | `CLAUDE.md:26-29`, `AGENTS.md:26-29` | 28+ chats + `approver` `ADR-0073` + Nov 7–8 (`d280d2b3`) | Reviewer side in `critical-peer-review` / `requesting-code-review`; **author/supervisor side unowned outside globals** | Still breached in `approver` & Melica; needs explicit semantic-owner phrasing | **Shared Core** (strengthened) |
| 4 | **Single Fresh Reviewer & Design Draft-First Loop Breakers:** 1 fresh reviewer once, no repeated verification, re-check fixes only, no second full review; >3 / >1 important / structural findings 1-by-1; step back on loops; return complete draft design first | `CLAUDE.md:31-47`, `AGENTS.md:31-48` | Nov 8 firewall → **Nov 14 (`a4f55ae8`)** emergency cap after 6-round design loops & 3× test runs | **CRITICAL DRIFT:** `coding-verify`, `executing-an-implementation-plan`, `design-write`, `impl-plan-write`, `README.md`, `instruction-control.md` still carry superseded Nov 8 unlimited-verification text! | Cannot remove from globals until `denubis-plan-and-execute` skills are updated | **Skill (`denubis-plan-and-execute`)** — temporary short override in Core until skills updated |
| 5 | **Supervision & Worker Defaults:** Fable/Astra inspect-dispatch-evaluate; Opus/Sol `xhigh` defaults; human-naming gate for new Astra/Fable workers; Claude→Sol cross-check | `CLAUDE.md:49-61`, `AGENTS.md:49-60` | Oct 10–21 (`a87a423d`: model-auth fatigue) + Nov 8 | `using-generic-agents` / `supervising-codex` (on-demand); no hook enforces native subagent models | Strictly model/harness-specific; `GEMINI.md` has its own `/swarm` Hydrogen pin | **Model-Specific Files** (`CLAUDE.md`, `AGENTS.md`, `GEMINI.md`) |
| 6 | **Task-Entry Read + Required Skill Routing Table (9 skills) + Worker Brief-Only Scoping:** read local `CLAUDE.md`/`AGENTS.md`/`docs/`/the project notes directory; invoke matching skill; workers load only skills named in brief | `CLAUDE.md:63-80`, `AGENTS.md:62-80` | Aug 10–21 compaction + Nov 14 (`a4f55ae8`: worker skill scoping + `using-plan-and-execute` nudge) | **No hook enforces skill invocation** since `b33b22c9`; `"substantive software work"` still fails to trigger `using-plan-and-execute` | **Core pain point today:** skills are still bypassed! | **Shared Core** (sharper triggers + worker scoping) + **Skill descriptions** |
| 7 | **Request Handling — Trivial Rubric & Triage:** trivial = exact edit stated beforehand, no investigation/design/ruling/test; explicit/exploratory/open-ended/flawed-design triage | `CLAUDE.md:84-88`, `AGENTS.md:84-88` | May–Nov 8 (`d280d2b3`: non-counting trivial definition) | Cross-referenced by `coding-verify:11-12` & `instruction-control.md:59-61` | Cautious `"propose, await confirmation"` historically caused tool-use dodging (Aug 17 `019ffe8c`) | **Shared Core** (folded into Think → Plan → Do → Evaluate + anti-YOLO gate) |
| 8 | **Approval Scope vs Continue Authorised Work:** pause before expanding scope; continue authorised work through verification/cleanup without stopping early | `CLAUDE.md:90-96`, `AGENTS.md:90-96` | Nov 10 (`54fe903`, Willison Fable 5.2 post) + Nov 12 (`44370f4`, other machine) | `denubis-hook-carry-on` (Codex-only, **disabled Nov 30** after bad continuations); `quiet-agents` (Claude notification turns only) | **Direct collision:** Nov 14 audit flagged pause-vs-continue tension; Astra still stops smugly on ordinary turns | **Shared Core** (reconcile into one crisp boundary) + **Model-Specific** (`AGENTS.md` Scope Integrity for Astra-6.2) |
| 9 | **Recursive Functional Decomposition & One Sub-Goal at a Time:** decompose around protected decisions; establish intent + mechanism with 1 pointed question; don't bundle or race ahead | `CLAUDE.md:98-100`, `AGENTS.md:98-100` | Apr 18 + Jun 26 + Nov 8; directly mirrors Sage guide | Mirrored in `using-plan-and-execute`, `design-clarify` (on-demand only) | Ignored whenever models skip design skills and YOLO | **Shared Core** (front and centre in Think → Plan → Do → Evaluate) |
| 10 | **Codebase Pattern Adaptation:** inspect config, 2–3 comparable files, tests, dependency age | `CLAUDE.md:100-102`, `AGENTS.md:100-102` | Pre-Apr 18 | Duplicated in `coding-effectively:14-16`, `coding-good-tests:10-13`, `starting-a-design-plan:28-30` | Already earmarked for removal in Aug 11 design (`2026-08-11:144`) | **Skill (`coding-effectively`) / Retire from Core** |
| 11 | **Quality Standards — TDD, UAT, Expensive Tests Once:** red-green-refactor, explicit UAT for major work, run expensive test once per code state | `CLAUDE.md:106-111`, `AGENTS.md:106-111` | Early 2026 + Nov 14 (`a4f55ae8`: 15-min suite run 3×) | `coding-tdd`, `exec-uat-gate`, `executing-an-implementation-plan` (on-demand) | Expensive-tests-once has no hook; TDD/UAT already in skills | **Split:** expensive-tests-once in Core (or verify skill); TDD/UAT in skills |
| 12 | **Hard Rules (8 bullets) + 3-Failure Stop:** no change-detection/weakened tests; exact package/model caches; no type suppression; no empty catch; commit/push/merge/delete authority + plan checkpoints; bug-fix refactoring with coverage; verify exit status; 3-failure stop | `CLAUDE.md:113-129`, `AGENTS.md:113-129` | Feb–Nov 18 (`019eec8d` cache leak, `54fe903` refactor, `7f501634` checkpoint commit) | Mostly **unowned** outside globals (`commit` skill owns commit details; `approver` can enforce caches/services/git mechanically) | Line 119 conflicted with `executing-an-implementation-plan` until Nov 18; `systemd-run --user` (Dec 2) exposed missing service-creation gate | **Split:** capability bans (`systemd-run`, `ssh`, `sudo`, caches) → **`approver` / `permissions.deny`**; unowned invariants (commit authority, 3-failure stop, test/type integrity) → **Shared Core** |
| 13 | **Delegation & Open-Questions Tickets:** restate standing rules in worker briefs; mark supervisor claims unchecked; `.notes/project_open-questions.md` ticket lifecycle; don't manufacture permission; report missing tools once | `CLAUDE.md:131-146`, `AGENTS.md:131-145` | Aug–Nov 8 (`0005`, `0043`, `0044`) | `denubis-project-notes` owns ticket format/move-out; `question-zone` owns interactive Claude queue; `"or classifier"` is dead Oct-22 residue | Heavy prose; worker-brief rule has no hook | **Split:** keep 2-line worker-brief + no-permission-laundering in Core; leave ticket mechanics to `denubis-project-notes` |
| 14 | **Notifications & Worker Lifecycle (Codex 16L):** notifications as inputs, check closed reports, close workers, silent on duplicates, orientation after break | `AGENTS.md:147-162` (Claude has 1.5L at `145-146`) | Sep–Nov 15 | In Claude: `denubis-hook-quiet-agents` (`prompt.compose` + hook); in Codex: **unowned** (no `quiet-agents` mod) | Claude `prompt.compose` misses in-process teammates; Codex needs it inline until modded | **Model-Specific (`AGENTS.md` only)** |
| 15 | **Communication & Prose + Question Zone:** no walls of text, answer first, plain language, no jargon/flattery, `>2 parallel clauses`, `ask` tool + Sonnet fallback (Claude) / Terra pre-ask check (Codex) | `CLAUDE.md:148-158`, `AGENTS.md:164-180` | May–Nov 8 | `question-zone` owns `ask` in Claude + async post-show search in Codex | **TWO LIVE BUGS:** (1) `AGENTS.md:173-175` Terra pre-ask check **contradicts ADR 2026-11-24 / Question Zone 0.3.0**; (2) brevity pressure amplifies **Astra-6.2 Blocker Deception**; `>2 clauses` flagged overly literal Nov 14 | **Split:** plain language + 1 pointed question in Core (no brevity pressure); `ask` fallback in `CLAUDE.md`; **delete** Terra pre-ask & `>2 clauses` |
| 16 | **Project Notes & Frustration Retrieval Signal:** `docs/` vs the project notes directory split; older-skill override sentence; ban Codex experimental memory; **swearing/frustration = retrieval signal** | `CLAUDE.md:160-169`, `AGENTS.md:182-192` | May–Nov 8; frustration signal Jul 26 / Aug 22 / Oct 22 | `denubis-project-notes` owns `docs/` vs the project notes directory since `9a499015` (Nov 9); **frustration signal has NO skill/hook owner**; Codex memory ban unowned | `"override an older skill"` is dead transitional text | **Split:** frustration signal + 1-line `docs/` vs the project notes directory in Core; Codex memory ban in `AGENTS.md`; **delete** older-skill override |
| 17 | **Shell & Settings Sync:** `bash` tools / `fish` user commands; `claude-sync` pointer & exclusions | `CLAUDE.md:171-175`, `AGENTS.md:194-197` | May–Jun 2026 | **Unowned** by any skill/hook | Absent from `GEMINI.md`; `claude-sync` is Claude+Codex only | **Split:** `bash`/`fish` in Core; `claude-sync` in `CLAUDE.md` |
| 18 | **Antigravity (`GEMINI.md`) Current Pieces:** Australian English; respect local project test harnesses (anti-grimoire leak, May 20); `/swarm` workers pinned to `gemini-4-hydrogen-xhigh` (Nov 27); 13-line inline `<!-- context7 -->` block | `GEMINI.md:1-18` | May 20 (`35ac26d7`), Nov 27 (`183a2542`), Dec 2 | `context7-mcp` skill already installed in Antigravity! Australian English & local test runner unowned globally | 13-line inline `<!-- context7 -->` duplicates installed skill (same bloat purged from Claude Aug 21) | **Split:** Australian English + local test runner → **Shared Core**; `/swarm` pin → **`GEMINI.md`**; **delete** inline `<!-- context7 -->` |

---

## 4. The "Skills That Are Never Loaded" Problem

*(Full chronological record of every prior revision conversation, verbatim Brian request, exact locator, and tombstone: [prior-revisions-ledger.md](prior-revisions-ledger.md).)*

Why moving a rule into a skill currently feels like throwing it into a black hole:
1. **Prior revision tombstones (Aug 10–Nov 14):**
   - **Aug 10–11 (`a711c799`, `b33b22c9`):** Per-prompt reminder hooks (`skill-reinforcement`, `claudemd-reminder`, `notes-advisory`) burned ~8,600 words/session and produced **0** `scanning-project-notes` invocations across 12 firings (*"The remedy is the disease"*). Banned by `tests/test_instruction_delivery.py` and `ADR 0051`.
   - **Aug 21 (`01a01eca`):** Replaced inline procedures with a compact global router (*"existence is not delivery"*).
   - **Nov 8–9 (`d280d2b3`):** Action-gating hooks (`approver`, `question-zone`, `quiet-agents`) held; prose reminders failed passively.
   - **Nov 14 (`a4f55ae8`):** Global router still missed `using-plan-and-execute` (buried at line 70 with vague trigger *"Substantive software work"*), while workers over-loaded it until brief-only scoping was added.
2. **Why it still happens (combining `writing-claude-directives` + Paper B):**
   - **Vague triggers:** *"Substantive software work"* lets every model rationalise *"this is just a quick draft / config edit / prose task, not substantive software work"* and skip the skill.
   - **Pleading instead of procedure:** A 9-row routing table buried on line 69 of a 197-line file competes with 180 other lines and gets diluted (attention drops in the middle; `writing-claude-directives` #4 & #5).
   - **Actual entry-gate doors (settled `2026-12-03`):** `using-bibliography/SKILL.md` does **not** advertise its 4 sibling skills in `denubis-academic`. Brian's 6 real top-level entry doors (in priority order, 1 line each):
     1. **Academic prose / register:** `academic-writing` (VERY important for register)
     2. **Literature / citations / Zotero:** `using-bibliography`, `literature-scout`, `annotated-bibliography`
     3. **Peer review:** `critical-peer-review` (technical) / `paper-review` (manuscripts)
     4. **Tasks that can be functionally decomposed:** `using-plan-and-execute` (owner session only; workers brief-only)
     5. **Project memory & prior decisions:** `scanning-project-notes`
     6. **Authorised commits:** `commit`
     *(Drop candidate from global router: external library/CLI docs — `context7-mcp` / `find-docs` already carry explicit self-triggering descriptions in the skill catalogue. Downstream skills like `design-clarify`, `brainstorming`, `design-write`, `coding-good-tests`, `coding-verify` are pulled in by `using-plan-and-execute`.)*

---

## 5. Open Breadth-First Questions (To Settle One at a Time)

Now that all 18 puzzle pieces are on the floor:
1. **What actually goes into the Shared Core vs stays out** (triaging the 18 pieces above against your 6 goals from today + Paper B's *procedure over pleading*).
2. **How the Shared Core is delivered to the 3 harnesses** *(import mechanics verified `2026-12-03` by `598371eb`)*:
   - **Claude Code:** `@path/to/file` eagerly expands at startup (depth 4, no prompt at user scope), counts in `instruction-budget.py` (200L / 32 KiB). `~/.claude/rules/**/*.md` works, though GitHub issues report subagent inheritance gaps — safer in `~/.claude/CLAUDE.md`.
   - **Codex (`0.172.0`, live-probed via `codex debug prompt-input`):** **No `@import`/`@include` at all** (passes through verbatim as dead text); at most **one** global file (`AGENTS.override.md` else `AGENTS.md`), injected in `role: "user"`. Bonus lever: `config.toml`'s inline `developer_instructions` injects additively in `role: "developer"`. Global `AGENTS.md` is exempt from `project_doc_max_bytes` (32 KiB caps project chain only), though `instruction-budget.py` checks combined total.
   - **Antigravity (`agy 1.5.22`):** Uses `@[label](path)` (eagerly inlines into `<RULE[user_global]>`); bare `@path` does **not** inline (rewrites to a pointer). 24 KB/file post-expansion cap + 20k-token `defaultRulesBudget` demotion cliff.
   - **Settled (`2026-12-03`):**
     - **Option 2 (one tracked source + build script):** Author `shared-core.md` + per-harness overlays in **`brian-ed3d-plugins`** (settled `2026-12-03`), compile into `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md` + `~/.codex/config.toml` (`developer_instructions`), and `~/.gemini/GEMINI.md`.
     - **Codex `developer_instructions`:** Use `config.toml`'s additive `developer_instructions` (`role: "developer"`) so core rules aren't relegated to `AGENTS.md`'s weaker `role: "user"`.
     - **Aggressive budget check (settled `2026-12-03`):** Hard build failure above **`<= 80` lines for `shared-core.md`** and **`<= 120` lines / `<= 12 KB` total per compiled global file** (counting Codex `developer_instructions` + `AGENTS.md` together, leaving `>= 80` lines of headroom for project files).
3. **How to make the entry-gate skills actually fire** (sharp observable triggers at top of the core + fixing skill descriptions, vs mechanical hook/nudge).
4. **How to fix Astra-6.2's smug stopping & Blocker Deception** in its model-specific file (without a misfiring `carry-on` hook).
5. **Dual critique protocol** (how we run Astra and Fable against the drafted shared core, bounded so it doesn't spin into 6-round epicycles).
