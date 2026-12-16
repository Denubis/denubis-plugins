# Outcome 7: a question waiting while a phone is attached is stated once in the conversation

Part of [the plan](index.md). Release 4, `denubis-hook-question-zone` 0.4.0.

Worktree: `/home/brian/people/Brian/brian-ed3d-plugins/.worktrees/question-zone-phone-repair`,
branch `question-zone-phone-repair`, cut from `main` at the start of the plan. It runs
alongside outcomes 1–6. The only files its release shares with theirs are `CHANGELOG.md`
and `.claude-plugin/marketplace.json`. The coordinating session writes those, one release
at a time (index, Shared files).

**Goal:** While the host reports an attached `mobile` surface, `denubis-hook-question-zone`
tells the session, once per question, to state the first waiting question's open decision
in the conversation. When that question leaves the queue and another becomes first while
the phone is still attached, the new first question is noted in its turn. The session's
standing rule carries the matching exception wherever the rule is stated. With no
`mobile` surface attached, the plugin adds nothing to the conversation that 0.3.0 would
not. Attach and detach events, and the surfaces read at each trigger, go to the plugin's
debug log.

**Authority.** `LOG` is the planning transcript named in the index (Scope).
- Brian approved this repair: "Yes. Add the small phone repair. Plan looks fine".
  Resolver: `sed -n '687p' "$LOG"`, the `user` record of 2026-12-11T05:41:36.913Z. The
  repair he approved is the one the planning session described just before it, at
  line 674: when a question is waiting and the app reports a phone connected, the plugin
  tells the session to state that one question in the conversation, once, with no pane.
- Brian, answering the statement at line 641 that the host's hooks "can tell a plugin
  that a phone is attached and was asked to draw; they cannot confirm the phone actually
  showed anything": "Ask to draw is fine." Resolver: `sed -n '654p' "$LOG"`, the `user`
  record of 2026-12-11T05:39:54.309Z. The plan reads this as: the host's own report of an
  attached `mobile` surface is a sufficient trigger, and no proof that the phone displayed
  anything is required beyond Brian's own check.
- Line 598 excluded a pane on the phone and a diagnostics-only outcome; the index's Scope
  cites it.

**Depends on:** nothing in outcomes 1–6.

**Owns:** AC-15. This outcome is design section 9: the plugin "tells the session to state
the first waiting question's decision in chat once", with the section's silence-rule
exception and its question-zone ADR amendment. The plugin opens no pane.

**The host declarations this outcome reads.** They are in
`plugins/denubis-hook-compact-nag/.claude-plugin/types/claude-code/index.d.ts`, written by
Claude Code 2.1.321. That file exists in the main checkout's working tree only. Claude
Code writes `.claude-plugin/types/` when it loads a plugin folder with `--plugin-dir`, and
keeps it out of Git (question-zone README `:503-507`; `git status --ignored` lists it as
ignored). A new worktree has none until the host writes one, so line references below
are to the main checkout's copy. The installed host is 2.1.341. Step 2 reads the
declarations it writes into this worktree, and stops if they differ at the points relied
on (index, Conditional stops).

*How AC-15's "only a phone attached" is read.* In a Remote Control session the terminal
that runs the session stays in the surface list: the host declares `surfaces()` as
returning "`terminal` under the REPL first, then the remote ones in the order they
attached" (`index.d.ts:2962-2963`). The plan reads AC-15 as the phone being the only
remote surface, with Brian away from the terminal.

## Files and consumers

**`plugins/denubis-hook-question-zone/hooks/register.tsx`** (1,028 lines):
- *Which surface counts.* A surface counts as a phone when its name is `mobile`, the
  host's own `RenderSurface` name. The host's declaration of `session.attach` gives
  `on("session.attach", { surface: "mobile" }, …)` as its example (`index.d.ts:4674`).
  The plugin declares no list of surfaces "without the band"; the repository's
  `CLAUDE.md` forbids redeclaring a host value set.
- *Which question, and when.* The plugin names only the first question in `waiting`, and
  only once it is ready to be put to the person: at once for a go-ahead, and otherwise
  once its search has ended without taking it out of the queue (nothing found, or a
  failed search, which leaves a warning). It checks whether to send a note at each of
  these events:
  - a question joins `waiting`, in `settleCheck`'s clear-verdict path (`:480-501`, the
    queue update at `:489-491`);
  - a question's search ends, in `settleSearch`;
  - a `session.attach` event whose `surface` is `mobile`;
  - a question leaves the queue by any route: withdrawal (`:902-922`), the search finding
    the person's answer, or the person taking or answering it.

  At each, it reads `$.session.surfaces()`. It sends the note when the list includes
  `mobile`, the first waiting question is ready, and that question has not been named in
  an earlier note.
- *Once per question.* The questions already named are kept in a second stored atom with
  its own shape tag, beside the queue atom (`:16-19`). The queue's own shape,
  `question-queue-2`, does not change. A changed tag would read an existing queue as empty
  (`:14-15`), so the waiting questions an upgrade from 0.3.0 finds are kept. Questions
  are matched by their text, as withdrawal matches them. At each check, marks for
  questions no longer in the queue are dropped.
- *The note's door.* The note goes through the plugin's existing `note()` (`:467-474`), a
  `$.session.append` of a row the model reads. When no turn is running, the existing wake
  path (`maybeWake`, `:416`) starts one with `$.prompt.submit`, so the statement does not
  wait for the person to type. `WAKE_TEXT` (`:403`) is reworded to cover this note as well
  as the existing ones, and still carries no question text.
  - Both doors are already permitted for this plugin.
    `tests/test_instruction_delivery.py:442-443` lists `(QUESTION_ZONE, "prompt.compose")`
    and `(QUESTION_ZONE, APPEND_DOOR)`, where `APPEND_DOOR` is `"session.append"` (`:247`).
    The wake's `$.prompt.submit` call is the one the plugin already makes.
  - No pane is opened, and no delivery allowance is added.
- *Timing.* The note waits only for its own question's search. The wake that follows it
  uses the existing wait rule: while other reads or searches are pending it waits, at most
  `WAKE_WAIT_CAP_MS` (`:402`, five minutes). Whether this delay is acceptable is part of
  the timeliness judgment below.
- *The note's content.* It names the question and its context, and says that a phone is
  attached. It tells the session to state in chat, once and in plain words, the question
  and what its answer will change, provided the standing rule's list of questions still
  shows it when the session replies, and that the question stays in the queue.
  - That list is `ruleText` (`:102-116`), composed from the stored queue for every request
    at `prompt.compose` (`:975-980`). Every route that removes a question removes it from
    the queue, so a question removed between the note and the reply is no longer listed.
  - No later note cancels a note.
- *The silence rule.* `RULE` (`:86-100`) gains the matching exception beside the existing
  one at `:90`: when a note from this plugin says a phone is attached and names a waiting
  question that the list below still shows, the session states that question's open
  decision in chat once. The `ask` tool's result string (`:896`) carries the same
  exception. This is design section 9's third bullet, adapted to the note.
- *Debug lines.* These go through `$.ui.log(text, { to: 'debug' })`, as the file already
  does at `:450`, `:454` and `:463`:
  - each attach and detach, with its surface and client id;
  - the surfaces read at each check;
  - each phone note sent, naming its question.

  They stay in the release, so that Brian's phone check can be read afterwards.

**`plugins/denubis-hook-question-zone/tests/question-zone.test.tsx`** (1,585 lines, 50
`test(` call sites). Host calls are stubbed the way the suite already stubs them, for
example `on('agent.list', () => ({ value: … }))` at `:300`.
- *What the kit can raise.* Confirmed from the 2.1.321 declarations named above:
  - the kit's `Engine` exposes `session.attach` and `session.detach` as calls a test makes
    (`:5057-5058`);
  - `session.surfaces` is a hookable event (`:7388`) whose result is
    `readonly RenderSurface[]` (`:7722`), so a test answers it with `{ value: [...] }`, as
    `agent.list` (`:7756`) is answered at test `:300`;
  - `$.ui.mount` accepts `mobile` as a surface (`:17544-17549`).
- *Not confirmed:* whether the kit's engine keeps a roster that `session.attach` updates
  for `surfaces()`. The tests stub `session.surfaces` in every case, and assume nothing
  about a roster.
- *What each case observes.* The rows appended through `session.append`, the
  `prompt.submit` calls recorded, and every `$.ui.open` and `$.ui.mount` call recorded, so
  "no pane opens" is a recorded absence of those calls.
- *Cases, each red against 0.3.0 first unless marked:*
  - with `surfaces()` giving `['terminal', 'mobile']`, a go-ahead question that clears its
    check produces exactly one appended row naming it. With no turn running, one
    `prompt.submit` call follows. No `$.ui.open` or `$.ui.mount` call is recorded;
  - with a phone attached, a question whose search is still running gets no row. It gets
    one row once the search ends without finding an answer, and none if the search finds
    the answer and removes it;
  - a question waiting with `['terminal']`, then a `mobile` attach, produces one row
    naming it;
  - with two questions waiting, a `mobile` attach produces one row naming only the first.
    Withdrawing the first while the phone is attached produces one row naming the second;
  - a question withdrawn before its note is sent is never named;
  - a second attach, a detach and re-attach, or a later question joining behind the first,
    never names an already-named question again and never names a question that is not
    first;
  - a queue stored by 0.3.0 under `question-queue-2`, seeded before the plugin loads, is
    read with its waiting questions intact, and its first question is noted on a `mobile`
    attach;
  - **AC-15's failure check, a regression control.** With `['terminal']`, or
    `['terminal', 'desktop']`, a question that clears its check and a `desktop` attach
    append no row, record no `prompt.submit` beyond what 0.3.0 records, and record no
    `$.ui.open` or `$.ui.mount` call. It passes against 0.3.0. Its red is shown against a
    deliberately broken build that treats any attached surface as a phone, then restored;
  - attach, detach and each check's surfaces are logged to the debug destination only.

**`plugins/denubis-hook-question-zone/README.md`:**
- the standing-rule paragraph (`:222-231`) states the phone exception beside the existing
  one;
- a short section says what the plugin does when a phone is attached, and where its debug
  lines go.

**`plugins/denubis-hook-question-zone/.claude-plugin/plugin.json` and
`.codex-plugin/plugin.json`:** version 0.3.0 becomes 0.4.0 in both.
`tests/test_codex_marketplace.py:85-92` requires the two version fields to be equal.

**The question-zone ADR**,
`docs/architecture/decisions/2026-11-08-bbs-questions-go-in-question-zone.md`.
- *What changes.* Its silence rule (`:125-127`) and its existing exception (`:140-146`)
  gain the phone exception.
- *The form.* Its Status line (`:3-11`) already records two later amendments, each as a
  separate dated record that amends it, with a back-reference in the Status line. The
  amendment follows that form: a new record named `YYYY-MM-DD-bbs-<slug>.md`, and one
  sentence added to the Status line.
- *Its authority.* The record cites line 687, with its resolver, in Brian's words.
- *Approval.* The implementer drafts the record and the Status sentence. The coordinating
  session puts the wording to Brian. Once he approves it, the implementer writes both on
  the task branch, before the checker pass on the release's metadata and the combined
  checks. If he declines to amend the ADR at all, release 4 stops for his ruling (index,
  Conditional stops).

**Not edited: the plugin's Codex hook modules** (`hooks/codex-question-zone.py`,
`hooks/question_zone_codex/`). Their lint findings are not owed:
- the 2026-12-11 lint report gives them six unresolved imports and `checker.py`'s `collect`
  at complexity 27;
- design section 10 owes those findings only if this work edits those modules, and the
  Codex adapter adds no prompt band or standing instruction (README `:407-409`);
- the repository's lint report runs Python tools only, ruff, ty, complexipy and vulture
  (`scripts/lint.sh:6-7`), and none of this outcome's touched files is Python.

**First real consumers:**
- the model in a Claude Code session to which Brian is attached from his phone through
  Remote Control;
- the session's standing rule, composed at `prompt.compose`.

## Work

1. **Baseline, in the worktree.**
   - Run `claude plugin test plugins/denubis-hook-question-zone`.
   - Run
     `uv run --frozen pytest -q tests/test_instruction_delivery.py tests/test_codex_marketplace.py tests/test_marketplace_sync.py`.
   - Record both, with `claude --version`.
2. **The installed host's declarations.** Load the worktree's plugin folder once with
   `claude --plugin-dir /home/brian/people/Brian/brian-ed3d-plugins/.worktrees/question-zone-phone-repair/plugins/denubis-hook-question-zone`
   in a tmux pane, and exit.
   - Read the declarations the host writes under that folder's `.claude-plugin/types/`.
     Compare them with the 2.1.321 file at `session.attach`, `session.surfaces`, the
     surface name `mobile` and `$.ui.mount`.
   - Record the comparison. Also record whether the 2.1.341 declarations say the question
     band is raised on every surface; the plan relies on neither answer.
   - If they differ at any of the four points, stop and ask Brian before writing tests.
3. **Failing kit tests first.** Record each red output against 0.3.0, and the failure
   check's red against the broken build. Then implement the checks, the stored mark, the
   note, the wake wording and the debug lines.
4. **The rule.** Write the exception into `RULE`, the `ask` result string and the README.
5. **Terminal run, by the implementer.**
   - In a tmux pane, start the session as in step 2.
   - *Unverified:* whether the `--plugin-dir` copy replaces the installed 0.3.0 copy or
     runs beside it. If two bands, two sets of hooks or a duplicate `ask` tool appear,
     stop and record it before involving Brian.
   - Establish where `{ to: 'debug' }` lines land on this host, using a line the build is
     known to write.
   - Queue one question through `ask`. Record that no phone note is sent, nothing about the
     question is added to chat, and the debug log shows the surfaces read as `terminal`
     only.
6. **The ADR amendment draft.** Draft the record and the Status sentence, and send them
   to the coordinating session.
7. **Checker pass**, by the checker named in the index's execution table, over the code,
   tests, README and manifests.

Release 4 then follows the index's release sequence:
- the coordinating session puts the ADR wording to Brian, and once he approves it, this
  outcome's implementer writes the record and the Status sentence on the task branch;
- the coordinating session brings the branch up to date with `main` and writes the
  release's `CHANGELOG.md` and `.claude-plugin/marketplace.json` entries;
- the checker reads the ADR edit and that diff;
- the combined checks run;
- then Brian's phone check runs on that tree:

8. **Brian's phone check: AC-15, live.**
   - The coordinating session starts the session in a tmux pane, loaded as in step 2.
   - Brian connects his phone to it through Remote Control, then leaves the terminal.
   - Two paths are exercised:
     - a question queued from the terminal before the phone attaches (attach trigger);
     - a question queued while the phone is attached (entry trigger).
   - Brian records whether each question appeared in the conversation on his phone without
     his asking, and whether it appeared once.
   - The coordinating session collects the debug lines covering both paths, and records
     Claude Code's version on the terminal and the phone app's version.
   - **Stop condition.** The plan assumes that the app reports a Remote Control phone as
     an attached `mobile` surface. If the debug log shows no `mobile` attach or surface,
     the outcome stops for Brian's ruling. It makes no release, and the coordinating
     session records the observations in the worklog.
   - A fix after the phone check goes back through the checker pass, the combined checks
     and the phone check.

## Verification

- **Kit tests.**
  - Run: `claude plugin test plugins/denubis-hook-question-zone`.
  - Positive signal: every case passes, the new ones included. The count exceeds the
    baseline by the new cases.
  - Failure signal: any failure; a new case with no recorded red output against 0.3.0,
    except the failure check; or a failure check with no recorded red output against the
    broken build.
- **Delivery doors and manifests.**
  - Run: `uv run --frozen pytest -q tests/test_instruction_delivery.py tests/test_codex_marketplace.py`.
  - Positive signal: both pass. The instruction-delivery test finds no door without an
    allowance, and the two version fields are equal.
  - Failure signal: any failure.
- **Plugin manifest.**
  - Run: `claude plugin validate plugins/denubis-hook-question-zone`.
  - Positive signal: exit 0.
  - Failure signal: non-zero.
- **The rule in every place it is stated.**
  - Run: no command. The checker reads `RULE`, the `ask` result string and the README
    against the note the code sends.
  - Positive signal: all three state the same exception.
  - Failure signal: one of them lacks it, or states it differently.
- **Terminal run.**
  - Run: step 5.
  - Positive signal: one band and one `ask` tool; the debug lines appear; no phone note,
    and nothing about the question in chat.
  - Failure signal: a duplicate, a missing debug line, or a phone note or chat line with
    only the terminal attached.
- **Phone check, AC-15 live.**
  - Run: step 8.
  - Positive signal: the debug log shows a `mobile` attach and one phone note per
    question. Brian sees each question stated once on his phone without asking.
  - Failure signal: no statement, a repeated statement, or one that needed his asking. No
    `mobile` surface in the log triggers the stop condition instead.

## Finished-work implication

The design reserves this judgment for Brian: whether a question arriving on the phone is
timely and not intrusive. He makes it in the same sitting as the phone check, once that
check has passed, on the tree that will be handed over for merge.

**Falsifier:** the statement came too late to be useful, or it intruded on what he was
doing on the phone.
