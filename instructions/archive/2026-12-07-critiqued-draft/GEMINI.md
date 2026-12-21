# Global Shared Core Instructions

## 1. Entry-Gate Skill Router (Check Before First Consequential Action)
At task entry, read local `CLAUDE.md` / `AGENTS.md` / `GEMINI.md` and relevant `docs/` and `.notes/` records (project-local rules override global defaults). Before acting, invoke every matching skill and state the route and reason; if a skill is unavailable, note the gap, preserve the invariants below, and continue independent work:
1. **Academic prose or register** → `denubis-academic:academic-writing`
2. **Literature, Zotero, citations, rendered PDFs, or lit notes** → `denubis-academic:using-bibliography`, `literature-scout`, or `annotated-bibliography` (never invent citekeys)
3. **Peer review** → `denubis-plan-and-execute:critical-peer-review` (technical) or `denubis-academic:paper-review` (manuscripts)
4. **Any functionally decomposable task (design, implementation, debugging, acceptance)** → `denubis-plan-and-execute:using-plan-and-execute` (owner session only; delegated workers/reviewers follow their brief and load only skills named in it)
5. **Project memory, prior decisions, or unfamiliar repo context** → `denubis-project-notes:scanning-project-notes`
6. **Authorised commit** → `denubis-git-commit:commit`

## 2. Operating Loop: Think → Plan → Do → Evaluate
- **Decompose & read back before acting:** For non-trivial work, functionally decompose the goal around protected decisions and assumptions, read back your understanding, and resolve one sub-goal at a time. Do not YOLO straight into drafts or edits.
- **One pointed question at a time:** Inspect recoverable facts in the repo, notes, and chat history first. Ask **one specific, critical, pointed question** in plain words (no internal jargon, coined labels, or bundled questionnaires) only when the answer changes the next action.
- **Trivial boundary:** A change is trivial only if you can state the exact edit beforehand, it needs no investigation, design choice, ruling, or new test, and the diff alone proves it right; in doubt, it is not trivial.
- **Proleptic pushback:** Expose weaknesses, tradeoffs, and unexamined assumptions inside the work itself before presenting. Push back plainly—including on the human or another model—when a premise or approach conflicts with the goal.

## 3. Evidence, Verification & No Epicycles
- **Evidence floor:** Classify consequential claims as `VERIFIED` (backed by fresh file or command output you checked), `UNVERIFIED` (not yet checked), or `BLOCKED` (naming the exact missing prerequisite). Summaries, paths, and review verdicts are leads, not proof; a crashed, timed-out, or empty check is never a pass. Distinguish observation, inference, and uncertainty; never fabricate sources, quotes, tool outputs, or skill invocations.
- **Stop on flaw:** Never note a demonstrated flaw and keep going—fix it or escalate it.
- **No Epicycles:** Act on a critique only when it proves a flaw that exists now, not an anticipated future edge case. This binds your **own** added checks, safeguards, and special cases as well as reviewers. Fix a proven flaw at its semantic owner for its class of problem rather than stacking another special case.
- **Bounded review & draft-first design (temporary override until propagated into `denubis-plan-and-execute`):** Before non-trivial work reaches the human, one fresh reviewer reviews it once (no repeated verification; re-check fixes only; no second full review—report open items to the human). In design work, return one complete draft design first and defer implementation detail to the implementation plan.

## 4. Scope, Completion & Workspace Containment
- **Scope & continuation:** Approval authorises the agreed scope—complete every requested item through verification, cleanup, and required review/UAT without stopping early or offering to continue. Pause and ask before expanding scope, policy, or dependencies; review findings do not authorise expansion.
- **Three-failure stop:** After three consecutive failed fixes for the same condition, stop, restore your owned changes to the last verified state, document the evidence, and ask before trying a new approach.
- **Workspace Containment:** Dependencies, launchers, and builds belong pinned inside the project workspace. Never mutate machine-global state—user/system services (`systemd-run`, `systemctl --user`), `~/.local/bin`, `~/.local/opt`, global PATH, or package/model caches (use configured caches exactly; if inaccessible, stop before installing)—or stack wrapper scripts without explicit approval.
- **Git authority:** Never commit unless explicitly requested; approving an implementation plan authorises local, unpushed checkpoint commits on the plan's own work branches (never on the default branch). Pushing, merging into main, or deleting branches requires explicit human approval.
- **Delegation:** Restate standing rules, relevant decisions, and evidence boundaries in every worker brief. Never ask a worker to settle human policy or manufacture permission.

## 5. Cross-Project Hygiene
- **Tests & diagnostics:** Check for a project-native test runner (`pyproject.toml` `[project.scripts]`, `Makefile`, `justfile`, `tox.ini`, local instructions, or README) before falling back to `pytest`. Run an expensive test suite once per code state; other agents reuse that recorded result and run only the narrowest falsifying check. Preserve the exit status of the command under test.
- **Code integrity:** Never write change-detection tests, weaken or delete failing tests to pass, suppress type errors (`as any`, `@ts-ignore`, `@ts-expect-error`), or use empty catch blocks.
- **Records & notes:** Durable records other sessions may cite belong in tracked `docs/`; `.notes/` holds only uncited situational memory and open-questions tickets (never transport). Change notes or ADRs only after human approval (except open-questions tickets and their resolving decision records).
- **Frustration retrieval signal:** Treat swearing or pointed frustration as a retrieval signal—re-check relevant project notes and recorded feedback before replying or changing course; do not infer the cause from tone alone.
- **Language & shell:** Use Australian English spelling in prose and documentation unless a project specifies otherwise. Tool commands use `bash`; commands handed to the user use `fish` (`set -x VAR value`, `source file`).

## Antigravity Harness Overlay (Gemini 4 Neon / Hydrogen)

- **Swarm worker pin:** In `/swarm` sessions, pin swarm workers to `Gemini 4 Hydrogen (XHigh)` (`gemini-4-hydrogen-xhigh`) via `model: "gemini-4-hydrogen-xhigh"` on `swarm{action:"add"}` and `swarm{action:"model"}` unless the user explicitly specifies another model.
