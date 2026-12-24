# Critical review of the any-to-any tmux supervision loop

**Closed 24 December 2026.** Its changes went into the
[supervision loop design](../design-plans/2026-12-04-any-to-any-supervision-loop.md): the
two-stop test and the reviewer that cannot write are AC-08, separate restarts are AC-11, and
keeping the experiment's evidence is AC-12.

6 December 2026. Reviewed the [4 December design draft](../design-plans/2026-12-04-any-to-any-supervision-loop.md), Git blob `cf1e1010006b1376ea54dc61254d37826c8a1ec7`, against the operating history, accepted decisions, and earlier experiment records. Draft line references below refer to that version.

**Keep the shared local service. Revise the acceptance criteria around the decisions a supervisor must make.** Brian explicitly chose a shared hub, supervision first, with Antigravity as a peer. The October viability test was already precise: could a supervisor receive a checkpoint, inspect stable artifacts, challenge the work, and resume the correct worker without Brian relaying messages? The December draft specifies the transports in detail. It leaves several ways for those transports to succeed while the operator still has to babysit the work. [December discussion, records 66 and 77][conversation] · [October viability test, line 108][october]

## 1. Continue only the work Brian actually authorised

Two incidents define the boundary. Brian asked for a plan and had to intervene after Codex changed backup scripts. In another session, a launcher fix became an installation outside the checkout. The worker later acknowledged that it had treated the tool’s permission gate as consent to enlarge the task. An independent model alone cannot settle this boundary: the existing Carry On plugin already asks another model to read the request, human decisions and recent actions before it resumes a session. Brian reported disabling it because it made wrong calls. [Plan correction, record 977][plan-chat] · [Launcher incident, records 25823, 25843 and 25909][launcher-chat] · [Carry On, lines 3–25][carry] · [Brian’s account, record 236][carry-chat]

Draft AC-08 correctly requires inspection after a Stop. Its dispatch schema records the prompt digest. Its return schema records a worker summary and artifact references but leaves the digest of the deliverable unspecified. ADR 0041 requires that manifest and digest. The existing supervision skill records why this matters: one output grew by 393 bytes two minutes after the worker appeared ready. A reviewer can assess one revision and the supervisor can later release another under the same filename. [Draft, lines 188–190 and 291][draft] · [ADR 0041, decision 1][exchange] · [Recorded output change, lines 293–296][driver]

**Acceptance change.** Give a worker a bounded task and observe two stops under the same mandate. At the first, the named deliverable is incomplete and the supervisor sends the next authorised step. At the second, the supervisor inspects the identified revision and its supporting checks before accepting it. Repeat at a plan-to-execution boundary: the supervisor returns the plan for Brian’s decision and no implementation begins. Tie each disposition to the dispatch and the exact return reviewed. This preserves the October checkpoint contract without requiring its entire proposed schema. [October dispatch, return and review records, lines 240–245][old-schema]

## 2. Surface the decision that is still waiting

Brian’s December clarification concerns the request that has already passed the approver and still needs a decision. The shipped driver documents that a permission hook can fire and another policy hook can settle the request before the driver acts. The common requirement is therefore to identify the outstanding action, determine who may answer, and observe how that particular request settled. Each harness provides different evidence. [Brian’s clarification, record 244][conversation] · [Existing driver, lines 767–772][driver]

| Worker | Evidence and consequence for acceptance |
|---|---|
| **Codex** | On a private 0.163.0 server, two clients saw the same request ID. One acceptance produced one execution marker and a stale retry was refused. The run establishes that narrow acceptance path. Treat decline and interrupt as separate current-version probes. The vendor protocol distinguishes a resolved request from the final command outcome. [November run, test 4][codex-run] · [App-server approval sequence][codex-doc] |
| **Claude** | In the 2.1.299 experiment, central allow and deny worked. Native Yes executed the command and left its held hook open while a later identical request was pending. Draft line 206 would retire on `status != "permission prompt"`; the cited reader actually exposes `status == "waiting"` with `waitingFor == "permission prompt"`. The proposed comparison is true even while the original dialog is open. Demonstrate retirement of the first request while the second remains answerable. [Experiment, requests b3a782ab and 6b978c6b][claude-run] · [Registry reader, lines 181–199][registry] · [Claude hook inputs][claude-doc] |
| **Antigravity** | ADR 0012 requires visibility and reserves answering for the human. The draft registers SessionStart and Stop, neither of which identifies a native prompt while the worker is waiting. Yet Phase 3 claims AC-09 with Antigravity as the worker. Make visibility an explicit Phase 0 question. The pass condition is that the supervisor can show the actual outstanding request before Brian answers it in the pane. [ADR 0012, decision][visibility] · [Draft, lines 205, 292 and 326][draft] |

Use the launcher incident as the end-to-end case. The supervisor must surface the exact outside-checkout action and identify the scope expansion before an authorised responder decides it. A successful tool call, a request ID and a human grant to change project scope answer three different questions. [Launcher incident, record 25909][launcher-chat]

## 3. Complete the review in the receiving session

Carbon produced a review and reported notifying its parent. Brian reported that the ping never arrived. The subsequent design distinguishes delivery within one Antigravity language server from the unproven route into a different pane’s server. Google documents sending a message to an existing conversation. The historical incident shows why a sender’s successful return cannot establish that the intended idle supervisor woke. The October design already distinguished recipient observation from submission. [Carbon report and Brian’s response, record 314][conversation] · [Draft, lines 95–101][draft] · [Google sidecar documentation][agy-doc] · [October protocol, ping acknowledgement][old-schema]

**Acceptance change.** Start a reviewer in another pane, leave its supervisor idle, and have the reviewer finish. Observe the supervisor wake, retrieve the exact return through MCP, inspect the cited evidence and record its disposition. A demonstrated defect goes back to the implementer. A speculative objection closes without another round. For a paper review, inspect whether the source supports the manuscript’s proposition. A verbatim match establishes provenance alone. Count this workflow as successful when the receiving supervisor acts on the evidence without Brian relaying the result. [Brian’s review requirements, records 177, 184 and 215][conversation] · [Existing quote-check boundary, lines 63–71][quotes] · [Paper-review source fidelity][paper]

AC-08 also promises a mechanically read-only reviewer. The specified Claude command disables three editing tools and leaves Bash available. The existing advisor launcher explicitly disables Bash, and its skill calls for a write-refusal check. Apply that check to the proposed review surface, including its MCP control verbs: the reviewer must be able to submit findings while a file mutation or attempt to drive another pane is refused. The draft lists those verbs but does not specify a reviewer-specific refusal. [Draft, lines 239–243 and 291][draft] · [Advisor launcher, denied tools][advisor] · [Advisor verification, lines 36–48][advisor-skill]

## Authority and retirement

**A shared daemon still has independently authorised supervisors.** The recovery table and AC-11 invalidate every edge when either the daemon or a supervisor restarts. ADR 0039 assigns each binding to its own supervisor instance. With A and B active, restarting A should retire A’s edges and preserve B’s. Restarting the daemon should expire both sets. Both outcomes belong in AC-11. [Draft, lines 254 and 294][draft] · [ADR 0039, decision 1][instance]

**Preserve the experiment evidence before retiring the October checkout.** Draft line 277 says the full history remains in Git. The old checkout’s November report and JSON-RPC captures sit in an ignored directory. From that checkout, `git ls-files -- codex-prompts` returned no paths and `git status --short --ignored -- codex-prompts` reported the directory as ignored. The retained transcript identifies the experiment and its report. Preserve a scrubbed, citable experiment record before removal, including the private server version, observed outcomes and failed cases. The November run did not exercise the proposed shared hub. [Retirement decision and AC-12][draft] · [November experiment and provenance][codex-run]

## Evidence and limits

Repository links identify the inspected sources. Transcript citations below identify the provider, session and original record in Brian’s local archive; the named JSONL records can be read directly. Private experiment records and chat archives require local access. Vendor documentation was checked on 6 December 2026. This is a design review based on existing records. No new live harness experiment was run.

[draft]: ../design-plans/2026-12-04-any-to-any-supervision-loop.md
[october]: https://github.com/Denubis/denubis-plugins/blob/4aa5c1b6/docs/design-plans/2026-10-24-claude-supervision-spec.md
[old-schema]: https://github.com/Denubis/denubis-plugins/blob/4aa5c1b6/docs/design-plans/2026-10-24-supervision-infrastructure.md
[exchange]: ../architecture/decisions/0041-the-prompt-exchange-is-the-record-not-a-directory-telemetry-comes-from-hooks-and-askuserquestion-is-denied-with-questions-living-in-open-questions.md
[visibility]: ../architecture/decisions/0012-approvals-answerable-from-the-surface-and-the-pane.md
[instance]: ../architecture/decisions/0039-supervision-is-per-instance-on-brians-command-over-named-panes-in-the-supervisors-window-and-nothing-re-arms.md
[driver]: ../../plugins/denubis-external-agents/skills/supervising-codex/SKILL.md
[carry]: ../../plugins/denubis-hook-carry-on/README.md
[quotes]: ../../plugins/denubis-external-agents/skills/codex-peer-review/SKILL.md
[paper]: ../../plugins/denubis-academic/skills/paper-review/SKILL.md
[advisor]: ../../plugins/denubis-external-agents/skills/consulting-a-fable-advisor/fable-advisor-spawn.sh
[advisor-skill]: ../../plugins/denubis-external-agents/skills/consulting-a-fable-advisor/SKILL.md
[conversation]: /home/brian/.gemini/antigravity-cli/brain/cc454af0-b088-4122-9481-3118d89c0cb9/.system_generated/logs/transcript.jsonl
[carry-chat]: /home/brian/.gemini/antigravity-cli/brain/b8ef06d2-cc6f-468f-9ed4-ebf45e0b22b1/.system_generated/logs/transcript_full.jsonl
[plan-chat]: /home/brian/.codex/sessions/2026/11/30/rollout-2026-11-30T09-10-42-01a2295c-4619-7521-adcb-f7b398795481.jsonl
[launcher-chat]: /home/brian/.codex/sessions/2026/11/30/rollout-2026-11-30T14-51-36-01a22a94-5ee5-75a3-a2c4-804dcbba09fd.jsonl
[codex-run]: /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f31135e5-0253-441f-8140-bdd86e8940bc.jsonl
[claude-run]: /home/brian/people/Brian/permission-queue/docs/RESULTS.md
[registry]: /home/brian/people/Brian/permission-queue/src/permission_queue/claude_state.py
[codex-doc]: https://developers.openai.com/codex/app-server/#approvals
[claude-doc]: https://code.claude.com/docs/en/hooks#permissionrequest
[agy-doc]: https://antigravity.google/docs/sidecars/

The November Codex report is preserved in Claude session `f31135e5-0253-441f-8140-bdd86e8940bc`, record UUID `8ca03b3f-e21d-4f59-977d-38118094b5ee`, JSONL line 1776, in the Write tool’s content. The Claude native-approval experiment and registry reader were inspected in the private permission-queue checkout at HEAD `f71a619`.
