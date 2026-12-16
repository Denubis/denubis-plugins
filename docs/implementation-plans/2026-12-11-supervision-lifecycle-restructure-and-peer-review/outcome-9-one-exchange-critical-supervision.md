# Outcome 9: a supervisor decides a request from its wake, and judges the work before accepting it

Part of [the plan](index.md). Release 0.27.0. Worktree:
`.worktrees/supervision-helper-approvals` on `supervision-critical-engagement`.

**Goal:** A permission wake carries everything needed to decide and to make the one
`approve` call. The supervising skill requires a supervisor to judge the work against the
goal, the records and the code's quality, as well as to answer prompts.

**Authority.**
- "part of this is minimising round trips and token spend on stuff that can be done by
  python" and "and that trivial ask loop is *one* exchange, not multiple, right?":
  `sed -n '1047p;1060p' /home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl`.
- "All of this should be part of the single "hey, this is a permission ask" request":
  `sed -n '7758p' "$LOG"`, 2026-12-12T02:58:18.399Z.
- "Why does the response not come with all necessary information so an inspect is not
  necessary?" and "Supervision is not rubber stamping apprvoals. It is to make sure the
  goal is being worked on, the todo and worklog is being maintained properly, and that
  focus is maintained on achieving the goal with good code quality and refactors are done
  properly before acceptance.":
  `sed -n '2104p;2301p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl`.

These supersede AC-10 of `docs/design-plans/2026-12-04-any-to-any-supervision-loop.md`
for permission requests only. Its protection against worker text posing as instructions
is kept by requirement 2.

## Requirements

1. For Codex (worker and helper threads), Claude and Antigravity workers, on every
   delivery route (push to each supervisor harness, Stop-hook delivery, `wait --once`),
   a `permission_request` wake carries:
   - the tool name, the command or tool input, `cwd` and target paths;
   - the worker's stated reason, the approver's reason where one is already stored, and
     lineage for a helper;
   - the grant's task statement and expiry;
   - the exact edge, mandate, request and, where needed, vendor request ids.

   When nothing can be approved, it says so and why.
2. Worker-controlled text is one delimited JSON value with control characters and
   newlines escaped. It cannot imitate wake metadata or a second message.
3. A command that fits a limit justified by the adapters' real limits is whole. A longer
   one is cut, says it is cut and by how much, and says to `inspect`.
4. Other wake kinds are unchanged. A worker's final reply never appears in a wake.
5. One wake per request, deduplication, the pending re-check and `approve`'s own checks
   are unchanged. Missing details never delay or lose a wake.
6. Nothing new is stored and there is no migration. The wake shows no more than `inspect`.
7. One formatter, in its own small module, serves the wake and the fields it shares with
   `inspect`. Outcome 8 extends it.
8. The skill, its references and the README describe the one-call loop. The skill's
   acceptance gate, prompt-relevance rule and red flags (coordinator's draft) are kept.
9. A Claude worker's request still unanswered when its 280-second hold ends gets one
   reminder wake, and never a second. It says the hold has ended, so `approve` can no
   longer answer it, and names the pane where the human can. An answered, withdrawn or
   cleared request gets none, and neither does a request whose edge has retired. A
   missed request sat from 22:14 on 2026-12-16 until 07:24. Brian: "just one ping since
   there's also  me just going to bed and the supervisor may be blocked, but... sure, one
   ping?" (`sed -n '2724p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl`).

## Verification

- Failing tests first, in the store-contract, wire-contract and adapter test files, on
  both stores.
- `DENUBIS_LIVE_TESTS=1 PATH="/home/brian/people/Brian/permission-queue/.venv/bin:$PATH" uv run --frozen --all-packages --all-extras pytest -q tests/test_supervision_*.py`:
  exit 0 and no skips. The coordinator runs the live files once, at exit.
- A live supervisor answers one real request from the wake with a single `approve` and no
  `inspect`. Failure signal: any `inspect` between the wake and the answer.
- permission-queue's suite against this tree: all pass.
- The acceptance gate by the coordinator, then one fresh checker.
