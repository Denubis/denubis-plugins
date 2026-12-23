# Outcome 6: one external peer review skill serves all three harnesses, and the Codex-only script is gone

Part of [the plan](index.md). Release 3. It uses the same worktree as outcome 5.

**Goal:** `external-peer-review` in `denubis-external-agents` takes a target and a focus
note and calls the transport with a review method file: its own by default, or one its
caller names. It presents the verified findings tagged with the reviewer's harness, model
and effort, in the reviewer's voice and separate from the caller's judgment.

The following are removed:
- the `codex-peer-review` skill, its script and its smoke prompt;
- its test file;
- the seed design;
- `--default-model` in `codex_supervisor.py`, provided the caller search in Verification
  finds no caller outside the files this outcome removes.

`paper-review`, `supervising-codex`, the architecture context document and the manifest
descriptions name the new skill.

**Depends on:** outcome 5, checked.

**Owns:** AC-14.

## Files and consumers

**The new skill:**
- Create `plugins/denubis-external-agents/skills/external-peer-review/SKILL.md`.
  - **Inputs:** a target, a one-line focus note, optional include paths, an optional
    reviewer harness, model and effort, and an optional method file. With no method file
    named, it uses its own `review-method.md`.
  - **Daemon check:** it checks the daemon with `ping`. If the daemon does not answer, it
    reports that, points at `supervision-ctl doctor`, and starts no reviewer.
  - **Dry run and confirmation:** it first sends the request with `--dry-run`: the
    target, the focus, the method file and any include paths, without confirmation. The
    dry run stages nothing and returns the manifest, listing any out-of-tree or ignored
    entries as needing confirmation (outcome 5).
    - If none needs confirmation, it proceeds.
    - If any does, it shows the manifest with those entries and asks the person. On their
      confirmation it sends the same request without `--dry-run` and with
      `--include-confirmed`. Without it, it stops and starts no reviewer.
  - **Invocation:** it calls `review-pass` with:
    - `--target`;
    - `--focus`;
    - `--method-file <the method file>`;
    - each include as `--include`, and `--include-confirmed` only after confirmation;
    - `--target-harness`, from the default reviewer rule below unless the caller names
      one.

    It names both routes. One is the MCP tool `supervision_review_pass` with `target`,
    `focus`, `method_path`, `paths`, `include_confirmed` and `dry_run`. The other is
    `uv run --script --python ">=3.14" --no-project <plugin-root>/scripts/supervision_ctl.py review-pass ...`,
    the form `supervising-codex/SKILL.md:61` already uses.
  - **Default reviewers:** a Claude caller gets Codex; a Codex caller gets Claude; an `agy`
    caller gets Codex. One reviewer per invocation.
  - **Presentation:** it presents the verified findings with their claims and quotes and
    the excluded count, under a heading naming the reviewer's harness, model and effort.
    The caller's own assessment goes in a separate section.
  - **Files:** it writes no `.review/` file.
  - **Size:** it stays under 24,000 bytes, the `agy` truncation point recorded in
    `docs/implementation-plans/2026-12-06-any-to-any-supervision-loop/plan.md`.
- Create `plugins/denubis-external-agents/skills/external-peer-review/review-method.md`.
  It moves from `skills/codex-peer-review/review-method.md` (288 lines). Its text says it
  is this skill's method. It drops the claim that it copies a `denubis-plan-and-execute`
  agent file (design Decision 8).
- Create `plugins/denubis-external-agents/skills/external-peer-review/agents/openai.yaml`,
  following `skills/codex-peer-review/agents/openai.yaml`.

**Removals:**
- `plugins/denubis-external-agents/skills/codex-peer-review/`, whose remaining contents
  are `SKILL.md`, `codex-peer-review.sh`, `peer-review-smoke-prompt.md` and
  `agents/openai.yaml`;
- `tests/test_codex_peer_review.bats`;
- `docs/design-plans/2026-12-10-any-to-any-external-peer-review.md`.

**`plugins/denubis-external-agents/scripts/codex_supervisor.py`:**
- Remove `--default-model`, if the caller search finds no other caller. It appears at:
  - the option `:3014`/`:3027`;
  - `report_default_model` `:1465`;
  - the `_report_verb` entry `:2987`;
  - the help text.
- `resolve_default_model`, which it imports from `denubis_supervision/codex_defaults.py`, stays,
  because `--spawn` uses it.
- The script itself stays. Other files name it for its other verbs:
  `skills/supervising-codex/hooks/install-codex-hooks.py:43-49` builds a relay command
  from it, and `skills/supervising-codex/references/codex-operational-notes.md:46-49`
  lists its verbs, without `--default-model`. The flag's only callers on `main` are
  `codex-peer-review.sh:98` and that skill's `SKILL.md:11`, both removed here. The caller
  search in Verification establishes this before removal.
- Fix the six functions over the complexity limit of 15. Each fix keeps behaviour under
  `denubis-plan-and-execute:exec-refactoring-rubric`, with coverage checked first:
  - `_confirm_clear` 17;
  - `held_sessions` 17;
  - `run_slash_command` 18;
  - `select_codex_pane` 18;
  - `_approval_options` 20;
  - `rollout_context` 24.
- The fixes stay inside the file, and so does its copy of the screen classifier.
  [ADR 0040](../../architecture/decisions/0040-the-shared-supervision-library-is-an-installable-package-in-this-plugin-and-the-daemon-lives-in-the-private-repository.md), decision 4, gives the classifier one
  owner, the package, "and no copies". Removing this copy waits for ticket L5e, which asks
  whether a hash-pinned script may import library code its pin does not cover.

**`tests/test_codex_supervisor_default_model.py`:** remove the two `--default-model` verb
tests, `test_default_model_verb_prints_the_slug_alone` (`:162-183`) and
`test_default_model_verb_falls_back_when_no_catalogue_can_be_read` (`:186-203`), and fix
its two ty findings at `:140` and `:156`.

**Repointed consumers:**
- `plugins/denubis-academic/skills/paper-review/SKILL.md:70-77`, which outcome 5 gave the
  new request shape, names `external-peer-review` for the cross-model pass, with the
  facet question as the focus and
  `plugins/denubis-academic/skills/paper-review/references/review-lanes.md` as the method
  file.
  - The design says `paper-review` "passes its own method" but names no file. The plan
    uses `review-lanes.md` because `SKILL.md:55` says the facet questions live there.
- `plugins/denubis-external-agents/skills/supervising-codex/SKILL.md:22`, `:83` and
  `:118` name the new skill for a cross-model pass.
- `plugins/denubis-external-agents/README.md`: the opening summary, which lists
  cross-model peer review.

**Manifest descriptions.** These are the coordinating session's shared files; it writes
them at release time from this outcome's text, and the checker reads that diff (index,
release sequence):
- `plugins/denubis-external-agents/.claude-plugin/plugin.json:3`;
- `plugins/denubis-external-agents/.codex-plugin/plugin.json:23`;
- `.claude-plugin/marketplace.json:208`.

Each says "Run Codex peer reviews" or similar, and becomes a statement of external peer
review across the three harnesses.

**ADR 0027.** `docs/architecture/decisions/0027-the-default-codex-model-is-the-latest-sol-class-release-at-xhigh.md:65-67`
states that `codex_supervisor.py --default-model` and `codex-peer-review.sh` share one
rule in one owner.
- The implementer drafts the amendment: the record's change and its Status sentence. The
  coordinating session puts the wording to Brian before release 3's combined checks.
- Once he approves it, the implementer writes it on the task branch, and the checker
  reads that diff.
- If he declines it, ADR 0027 stays as it is. AC-14 keeps decision records' use of the old
  name.

**Left unchanged:** `.review/.gitignore`. It is a tracked rule that ignores everything
under `.review/` for any review artefact. Its comment names "codex peer-review (and future
proleptic) runs". It is outside AC-14's search scope, so the plan leaves it. That stale
comment is reported to Brian rather than edited.

**First real consumers:**
- Claude, Codex and `agy` sessions invoking the skill;
- `paper-review`;
- `supervising-codex`.

## Work

1. **Before removing anything, run the searches** in Verification on `main`. They must
   list the lines given there; that is the positive control.
2. **Write the skill and move the method file.**
   - Run the skill's daemon-down path against a stopped private daemon. Record that it
     reports the condition and that no reviewer pane or process appears.
   - Run the skill's request sequence with `--dry-run` twice on a scratch target: with
     its own method, and with `paper-review`'s instruction followed as written.
3. **Remove the old skill, test, seed design and flag.**
   - Remove the flag only if step 1's caller search found no caller outside the files
     removed here. Otherwise keep it, and record the caller.
   - Measure coverage of the six complex functions first with
     `COVERAGE_FILE=/tmp/supervision-coverage/.coverage-cs uv run --frozen --all-packages pytest -q --cov=plugins/denubis-external-agents/scripts --cov-branch --cov-report=term-missing tests/test_codex_supervisor*.py`.
   - Add behavioural tests for any uncovered branch, red against a broken implementation.
   - Then refactor.
4. **Repoint the consumers.** Draft the ADR 0027 amendment and send it to the
   coordinating session.
5. **Live check, one per harness.**
   - Use the private daemon and tmux server of the live matrix, with the worktree's code,
     and record each harness's version.
   - The Claude caller loads the plugin with
     `claude --plugin-dir <worktree>/plugins/denubis-external-agents`.
   - **Codex and `agy`.** Whether either can discover and load the unreleased packaged
     skill for one session is an unverified assumption (index). Read each harness's own
     help for a per-session plugin or skill path. If one exists, use it, and record the
     route.
   - **What counts as evidence.** AC-14's evidence for a harness is a session in which the
     harness itself discovered the packaged skill and invoked it by name, shown by the
     harness's own record of the invocation. A session told to read the worktree
     `SKILL.md` by path and follow it is not that evidence. It may be recorded as a
     rehearsal of the request sequence only.
   - If a harness cannot be shown to invoke the packaged skill before release, its AC-14
     evidence is taken after the installed-plugin update at release 3's deployment, on
     Brian's go-ahead, and recorded then.

## Verification

- **AC-14, old name gone.**
  - Run:
    `rg -n -i 'codex[-_ ]peer[-_ ]review|peer-review-smoke' plugins/*/skills plugins/*/.claude-plugin plugins/*/.codex-plugin .claude-plugin/marketplace.json .agents/plugins/marketplace.json plugins/denubis-external-agents/README.md tests`.
  - Positive control: the same command on `main` lists the skill, test and manifest lines,
    recorded in the worklog.
  - Positive signal: no lines on the branch after the coordinator writes the
    descriptions.
  - Failure signal: any line.
- **AC-14, `--default-model`.**
  - Run: `rg -n -e '--default-model' -e 'report_default_model' plugins tests scripts .claude-plugin .agents`.
  - Positive control: on `main` it lists nine lines:
    - `plugins/denubis-external-agents/scripts/codex_supervisor.py:1465`, `:2987`,
      `:3014` and `:3027`;
    - `plugins/denubis-external-agents/skills/codex-peer-review/codex-peer-review.sh:98`;
    - `plugins/denubis-external-agents/skills/codex-peer-review/SKILL.md:11`;
    - `tests/test_codex_supervisor_default_model.py:167`, `:179` and `:199`.
  - The caller search, run before removal, is the same list read without
    `codex_supervisor.py`'s own lines, its own tests, and the removed skill's files.
    Anything left is a caller, and the flag stays.
  - Positive signal: with no caller, no lines on the branch.
  - Failure signal: any line while the flag was removed, or a removal with a caller left.
- **AC-14, live.**
  - Run: the three live caller checks in step 5.
  - Positive signal: each harness's record shows it invoked the packaged skill by name,
    which produced a presented review by the default reviewer harness for that caller,
    tagged with that harness, model and effort. With the daemon stopped, the skill reports
    it and no reviewer starts.
  - Failure signal: no presented review, a same-harness reviewer, a missing tag, a
    reviewer started while the daemon is down, or a session that only followed the file
    by path counted as evidence.
- **Method file for each caller.**
  - Run: step 2's two dry runs.
  - Positive signal: the method entry's SHA-256 equals that of `review-method.md` in the
    first, and of `plugins/denubis-academic/skills/paper-review/references/review-lanes.md`
    in the second.
  - Failure signal: any other method entry, or none.
- **Suites.**
  - Run:
    `uv run --frozen --all-packages pytest -q tests/test_codex_supervisor*.py tests/test_paper_review_skill.py tests/test_skill_reference_integrity.py tests/test_codex_marketplace.py tests/test_antigravity_plugins.py`,
    then `claude plugin validate . --strict`.
  - Positive signal: all pass.
  - Failure signal: any failure.
- **Size and lint.**
  - Run: `wc -c plugins/denubis-external-agents/skills/external-peer-review/SKILL.md`,
    then `scripts/lint.sh <touched files>`.
  - Positive signal: under 24,000 bytes; the lint signals under "Join order and combined
    checks" in the index, including no complexity finding in `codex_supervisor.py`.
  - Failure signal: 24,000 bytes or more, or a lint failure signal.

`tests/test_paper_review_skill.py:62` and `tests/test_skill_reference_integrity.py` carry
existing lint findings. They are owed only if this outcome edits them.

## Finished-work implication

**Release 3's judgment, as set out in the index.** After release 3's combined checks,
Brian invokes `external-peer-review` on a target he chooses, from the release 3
worktree's Claude session loaded with `--plugin-dir`, against the private daemon. He
judges whether the review reads as a separate voice he can weigh. The tags, quote
verification and excluded count are evidenced by AC-11, AC-12 and AC-14, not by this
judgment.

**Falsifier:** he cannot tell which statements are the reviewer's and which are the
calling session's.

**Brian's steps at release 3's deployment, each on his go-ahead** (index, deployment
order, step 9):
- update the installed plugins;
- re-authorise the approver's hash pin for `scripts/codex_supervisor.py`. Today it is
  `4d1970c65de37c2af76b48bd47166d462a92ce2dd9e82f1805f5b3c7662cfe2e` in
  `~/.claude/hooks/approver/rules/trusted_scripts.json:72-81`, and the new hash is
  recorded in the worklog;
- for a harness whose packaged-skill invocation could not be shown before release, the
  AC-14 live check from step 5, run against the installed plugin.
