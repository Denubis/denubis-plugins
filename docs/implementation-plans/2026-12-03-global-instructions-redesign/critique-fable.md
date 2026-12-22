Ten demonstrated findings, strongest first. Line numbers are for the source files of the draft whose compiled files are in `instructions/archive/2026-12-07-critiqued-draft/`; Shared Core lines carry the same numbers in every compiled output, and overlay lines sit 37 lower there (e.g. `codex.md:5` is `instructions/archive/2026-12-07-critiqued-draft/codex-developer-instructions.md:42`).

## 1. No continue-versus-pause boundary after readback

- **Where:** `instructions/shared-core.md:13` and `:25`; `instructions/overlays/codex.md:5`.
- **Quotes:**
  - `:13` "read back your understanding, and resolve one sub-goal at a time. Do not YOLO straight into drafts or edits."
  - `:25` "complete every requested item through verification, cleanup, and required review/UAT without stopping early or offering to continue."
  - `codex.md:5` "Carry out every reversible step already authorised (file reads, diagnostics, edits, focused tests, cleanup) through verification before yielding."
- **Scenario:** An open-ended request such as "fix the launcher". The model reads back, and no text says whether readback waits for the human. Line 25 and `codex.md:5` (which lists "edits" as already authorised) push straight into editing; line 13 reads as a gate.
- **Consequence:** Both recorded Astra failures stay open: planning straight into unapproved edits (ledger `:127`) and the premature stop (ledger `:80`). The "Think → Plan → Do → Evaluate" heading defines no stage transitions.
- **Violates:** Design `:63` "clear continue-vs-pause boundary"; inventory row 8 "reconcile into one crisp boundary"; rubric `:19` "Each rule changes an identifiable action."

## 2. Workspace Containment contradicts itself on caches

- **Where:** `instructions/shared-core.md:27`.
- **Quote:** "Dependencies, launchers, and builds belong pinned inside the project workspace. Never mutate machine-global state—… or package/model caches (use configured caches exactly; if inaccessible, stop before installing)—or stack wrapper scripts without explicit approval."
- **Scenario:** A plain `uv sync` writes to the configured cache outside the workspace. The sentence lists caches as state never to mutate, while its parenthetical says to use them. "Dependencies … belong … inside the project workspace" also invites moving the cache into the repo.
- **Consequence:** A literal reader either asks approval before every install or relocates the cache, which is the 2026-06-25 failure. The ruling's phrase "never redirect or invent a cache location" (ledger `:26`) is gone. It is also unclear whether "without explicit approval" governs the whole ban or only wrapper scripts.
- **Violates:** Ledger `:26`; rubric `:103` "No procedure silently … relocates caches".

## 3. `VERIFIED` has two meanings in the Codex output, and "non-trivial turn" is undefined

- **Where:** `instructions/shared-core.md:19`; `instructions/overlays/codex.md:6-7` and `:19`.
- **Quotes:**
  - `:19` "`VERIFIED` (backed by fresh file or command output you checked)"
  - `codex.md:6-7` "End every non-trivial turn with one explicit status line… `VERIFIED` — all requested items complete"
  - `codex.md:19` "Handle duplicate reports silently"
- **Scenario A:** Astra checks one claim by command output while items remain. The core definition licenses `VERIFIED`; the overlay reserves it for "all requested items complete".
- **Scenario B:** A duplicate-report turn must be both silent and end with a status line. The core defines "trivial" only for changes (`:15`), not turns.
- **Consequence:** The status line meant to counter blocker deception can truthfully read `VERIFIED` on unfinished work.
- **Violates:** Design `:66` (end-of-turn status container); rubric `:64` "Completion claims point to fresh observable evidence."

## 4. Codex overlay lets decisions live in the project notes directory

- **Where:** `instructions/overlays/codex.md:20` against `instructions/shared-core.md:34`.
- **Quotes:**
  - `codex.md:20` "Store project decisions and notes in repository `docs/` or [the project notes directory]"
  - `:34` "Durable records other sessions may cite belong in tracked `docs/`; [the project notes directory] holds only uncited situational memory and open-questions tickets (never transport)."
- **Scenario:** Astra records a decision. The overlay allows either directory; the core allows only `docs/`.
- **Consequence:** Citable decisions land in the project notes directory, which the core says is "never transport".
- **Violates:** The core's own line 34; inventory row 16.

## 5. Router triggers 4 and 5 are not observable, and 2 has no selector

- **Where:** `instructions/shared-core.md:8`, `:9`, `:6`.
- **Quotes:**
  - `:8` "**Any functionally decomposable task (design, implementation, debugging, acceptance)**"
  - `:9` "**Project memory, prior decisions, or unfamiliar repo context**"
  - `:6` "`denubis-academic:using-bibliography`, `literature-scout`, or `annotated-bibliography`"
- **Scenario (item 4):** "This is a single step, not decomposable" is the same escape as "not substantive software work". "Any" also sweeps in a one-line fix, while line 13 says "For non-trivial work".
- **Scenario (item 5):** Whether prior decisions exist is only known after the scan the trigger gates.
- **Scenario (item 2):** Three skills joined by "or" with no condition for choosing, and two lack the `denubis-academic:` prefix. Item 3 does give selectors.
- **Consequence:** The skill-bypass problem the redesign targets (ledger `:108`; 0 of 12 invocations at `:37`) keeps its rationalisation route.
- **Violates:** Inventory `:91` (vague triggers) and `:116` "sharp observable triggers".
- **Caveat:** Brian settled the phrase "tasks that can be functionally decomposed" (inventory `:97`). Item 4 is therefore a conflict between that wording and the stated goal, for Brian to rule on.

## 6. "Empty check is never a pass" bans legitimate absence checks

- **Where:** `instructions/shared-core.md:19`.
- **Quote:** "a crashed, timed-out, or empty check is never a pass"
- **Scenario:** This design's own AC3 ("zero synchronous Terra pre-ask instructions") and Phase 4's "clean `git status`" both pass on empty output.
- **Consequence:** Read literally, those can never be reported `VERIFIED`. The compression changed "could not read what it was meant to check" into "empty".
- **Violates:** Rubric `:116` "Empty-result gates have a positive control and a stated coverage boundary", which permits them under conditions.

## 7. Model-grain goals are not delivered because the core dominates each output

- **Where:** `instructions/archive/2026-12-07-critiqued-draft/GEMINI.md:1-36`; `instructions/overlays/claude.md:15`; `instructions/shared-core.md:33`.
- **Quotes:**
  - `:33` "Never write change-detection tests, weaken or delete failing tests to pass, suppress type errors (`as any`, `@ts-ignore`, `@ts-expect-error`), or use empty catch blocks."
  - `claude.md:15` "`<settings_sync>`"
- **Scenario (Gemini):** 36 of the 40 compiled lines are the core verbatim. A search finds 13 "never"/"do not" occurrences on 11 lines of the core; line 25's is descriptive, leaving 12 prohibitions. The overlay is one line about `/swarm`.
- **Scenario (Claude):** XML wraps supervision, pacing and a sync pointer. The strict gates (git authority, containment, code integrity) stay as unbounded markdown "Never" bullets with no rationale.
- **Consequence:** Neon gets the dense negative checklist the inventory says backfires (`:44`). Fable gets the unscoped `Never` rules left open since 2026-11-14 (ledger `:106`).
- **Violates:** Design `:68` "Positive framing (no long "don't" stacks…); one-screen footprint" and `:67` "XML-bounded strict gates; outcome + rationale over blanket all-caps/bans".

## 8. "Restate standing rules" has no referent

- **Where:** `instructions/shared-core.md:29`.
- **Quote:** "Restate standing rules, relevant decisions, and evidence boundaries in every worker brief."
- **Scenario:** The live global lists the five rules to restate; the core lists none. A supervisor cannot tell which of 36 lines to copy into a brief.
- **Consequence:** Briefs either omit them or bloat.
- **Violates:** Rubric `:19-20` "A reminder with no distinct boundary or consumer is removed rather than restated."

## 9. "Routine broad execution" is an undefined effort switch

- **Where:** `instructions/overlays/codex.md:15`.
- **Quote:** "Default to `gpt-6.2-sol` at `xhigh` (use `medium` for routine broad execution)"
- **Scenario:** Any implementation dispatch can be called routine or not, so the effort level is arbitrary.
- **Consequence:** The standing "sol xhigh" default (ledger `:64`) can be silently downgraded.
- **Violates:** The vague-trigger criterion in the brief. Design `:66` authorises `medium` routing but gives no condition.

## 10. Budget: the line caps do not bind; bytes do

- **Where:** `docs/implementation-plans/2026-12-03-global-instructions-redesign/worklog.md:37-39`.
- **Quote:** "`shared-core.md`: `36/80` lines (`6,398` bytes)" and "`codex` (combined): `57/120` lines (`9,022 / 12,288` bytes".
- **Scenario:** The core averages about 178 bytes per line, so an 80-line core at this density is about 14.2 KB, over the 12,288-byte cap by itself. Codex sits at 48% of lines but 73% of bytes.
- **Consequence:** Real Codex headroom is about 3.3 KB, roughly nine average bullets. The line counts overstate it, and long single-line bullets (line 19 packs four rules) hide the density.
- **Violates:** Design `:127`, whose purpose is to prevent "zero-headroom collapse".
- **Caveat:** These figures are from the worklog. That worklog also records `GEMINI.md` at 43 lines, but the compiled file has 40, so its numbers are stale for at least that target.

## Not checked

- I could not run `--check` or measure bytes myself (no shell in this session).
- I did not read Paper B; it was not in your list.
- I did not open `astra.md` or the existing `fable.md`, to keep this critique independent.
- I did not confirm whether the `denubis-…:` skill names in the router resolve in Antigravity; one search found nothing either way.
- Nothing was written. The brief asks for the critique as `fable.md` in the gitignored scratch directory, which this read-only pass leaves untouched.
