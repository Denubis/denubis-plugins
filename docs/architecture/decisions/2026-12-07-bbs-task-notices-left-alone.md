# ADR 2026-12-07-bbs-task-notices-left-alone — quiet-agents leaves every background task's notice alone: no framing context beside it, and never a drop

**Status:** Accepted (2026-12-07). Records a human ruling on monitor and shell-task
notices, and the assistant's interim decision, neither ruled nor approved by the person,
to leave a background agent's completion notice alone too. Applied in `denubis-hook-quiet-agents` 0.1.6. It
amends ADR 2026-12-07-bbs-repeated-task-notices-pass: that record's exemption of task
notices from the repeat rule becomes a special case of this one, and its framing of them
ends. ADR 2026-12-07-bbs-no-stop-prompt-for-ended-agents still holds for the framing that
remains. The person approved releasing 0.1.6 with that interim decision put to them
("yes", line 2038 of the transcript below, record `d6e531cc-af96-4862-bac5-e10afd563dbb`,
05:12:41.261Z). That approves the release; how a background agent's completion should be
handled is still not ruled.

## Authority evidence

Claude Code session `f123b768-548d-4d79-bb62-69648bff76cf`, transcript
`/home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f123b768-548d-4d79-bb62-69648bff76cf.jsonl`.
Times are UTC on 2026-12-07.

- Line 1054, human, record `afe5e544-d5e1-486f-b153-68738ade3971` (02:47:40.270Z). The
  record opens with the question the assistant asked through the question zone, quoted
  with `>`, and then the person's answer. The context, then the question:

  > A study of your past sessions found that your quiet-agents plugin attaches its "this turn was started by an agent notification… stop the agent if its task is complete" note to every background-task notice, and that about 94% of those notices were not about agents at all: 74% were monitor events and about 20% were shell commands finishing. Only 127 of 5,539 concerned agents. The same over-broad matching is why the plugin dropped real monitor events today. This is the first decision for the redesign: if the plugin should concern itself only with agents, it stops touching monitor and shell notices entirely (no note, no dropping), and the rest of the redesign covers just agent and teammate notices. If it should keep handling monitors and shell tasks, the redesign has to define separate, correct behaviour for each kind.
  >
  > Should the quiet-agents plugin leave monitor and shell-task notices completely alone and act only on notices about agents and teammates?

  The answer, verbatim: "... yes, I don't think I ever authorised monitor and
  shell-task?"

Exact raw resolver:

```sh
sed -n '1054p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/f123b768-548d-4d79-bb62-69648bff76cf.jsonl
```

The person's ruling: the plugin leaves monitor and shell-task notices completely alone,
with no note and no dropping. The answer does not speak to a background agent's
completion notice. Leaving that notice alone as well is the assistant's decision, for the
reasons under "Context"; it is not the person's.

## Context

Since 0.1.0 the plugin's `prompt.submit` hook treated every prompt of origin
`task-notification` as an agent notice. It attached the framing context
(`NOTICE_CONTEXT`), which in 0.1.5 reads: "This turn was started by an agent
notification, not by the human. … If the agent reports its task complete and you have no
further work for it, stop it with TaskStop in this turn, unless it has already ended …".
Before 0.1.5 it ended "stop it with TaskStop in this turn.", with no exception for an
agent that has already ended. 0.1.5's form has not been seen live. Until 0.1.5 the hook
also dropped such a notice when it repeated the last one; 0.1.5 ended that drop for task
notices (ADR 2026-12-07-bbs-repeated-task-notices-pass) and kept the framing.

What the plugin can see. Claude Code 2.1.327's declarations (the installed build is
2.1.332, whose declarations were not checked) document `PromptOrigin` kind
`task-notification` as "A background task's notification, dequeued when the session went
idle or delivered into a running turn (`turnId` set)", with no further field.
`PromptSubmitInput` carries `text`, `command`, `isMeta`, `attachments`, `context`,
`turnId`, `wait` and `origin`: nothing names the task, its kind or an agent. The task a
notification reports on is documented only on the rendered row (`UserMessage.task`),
which `prompt.submit` does not carry. So no documented field tells a monitor's event or a
shell task's end from a background agent's completion.

What the notice's text shows, observed and not documented. Its `<summary>` line names its
kind:

- `Agent "Fix quiet-agents repeat-drop" finished`, with `<status>completed</status>`: line
  382 of the transcript under "Authority evidence" (2026-12-07T00:49:19.779Z).
- `Agent "Draft HREA form answers" was stopped by Claude`, with `<status>killed</status>`:
  line 1356 of the 2026-11-22 transcript cited below.
- `Monitor event: "codex prompt 05 scaling bottleneck audit"`: line 841 of
  `/home/brian/.claude/projects/-home-brian-people-Brian-PromptGrimoireTool/ddf16193-94d2-4f84-a9d3-8054bcfadc87.jsonl`
  (2026-12-06T23:59:39.356Z).

The origin also carries a `producer` field the declarations do not document. It read
`session-task` on lines 382 and 1356 alike, the finished agent and the stopped one, so it
does not tell the kinds apart.

A study of the owner's transcripts, a worker's report not independently checked except
where noted, counted 5,539 framing contexts from 2026-11-03 to 2026-12-07T01:40Z, before
0.1.5 was committed (04:00:46Z): 4,082 (74%)
beside Monitor events, about 1,200 beside shell-task notices, and 127 beside agent notices
(92 finished, 19 waiting, 16 stopped). 1,531 (28%) were attached to a notice that arrived
inside a running turn, 119 of them in a turn the person's own prompt had started, where
"This turn was started by an agent notification" is false. After the 92 agent-finished
notices it found 40 TaskStop attempts: 22 refused ("is not running"), 18 answered "No task
found", none succeeded.

One mid-turn case was checked against the transcript. Claude Code session
`a9b781dc-fcd5-4100-af68-68ce82e1b3fe`, transcript
`/home/brian/.claude/projects/-home-brian-people-Jodie-2026-AILOC-Validation-JT-EM-BBS/a9b781dc-fcd5-4100-af68-68ce82e1b3fe.jsonl`,
2026-11-22 UTC:

- Line 1343 (23:38:24.810Z): the person's prompt, origin `human`.
- Line 1356 (23:38:26.652Z): a queued notification, origin `task-notification`.
- Line 1358 (23:38:28.237Z): the `prompt.submit` hook's added context, `NOTICE_CONTEXT`
  in its form before 0.1.5, inside the turn the person's prompt started.

```sh
sed -n '1343p;1356p;1358p' /home/brian/.claude/projects/-home-brian-people-Jodie-2026-AILOC-Validation-JT-EM-BBS/a9b781dc-fcd5-4100-af68-68ce82e1b3fe.jsonl
```

## Decision

1. A prompt of origin `task-notification` passes as it came. The plugin adds no framing
   context beside it and never drops it. For a monitor's event and a shell task's end this
   is the person's ruling.
2. For a background agent's completion notice it is the assistant's decision: an interim
   narrowing the person has not approved. The question the person answered offered that
   the plugin "act only on notices about agents and teammates", and its context that the
   redesign "covers just agent and teammate notices"; 0.1.6 instead stops framing a
   background agent's finished notice as well. The notice arrives with the same origin as
   a monitor's or a shell task's, and no documented field tells the kinds apart (build
   2.1.327). Its text names its kind in a `<summary>` line, as observed above, but that
   framing is undocumented, and this release does not key on it. Whether the plugin
   should, and how it should then handle a background agent's completion notice, is left
   to the redesign and the person. Before 0.1.5 the framing such a notice got asked for a
   TaskStop with no exception for an agent that had ended: by the study's count (not
   rechecked) none of the 40 attempts after an agent-finished notice succeeded, and in the
   case ADR 2026-12-07-bbs-no-stop-prompt-for-ended-agents records, the model's TaskStop
   followed that framing and failed.
3. Another session's message (`peer-send-message`) and a notice queued `isMeta` with no
   stamp (`unclassified`) are unchanged: framed, and dropped when they repeat the last one
   under their key.
4. The line naming agents that went idle and the end-of-turn reminder still ride beside
   whatever prompt enters next, a task notice included, as in 0.1.5. Which prompts carry
   them is not changed by this record.

## Consequences

- Applied in `plugins/denubis-hook-quiet-agents/hooks/register.tsx`: `isAgentNotice` no
  longer matches `task-notification`, and the separate exemption from the repeat rule is
  gone, since the rule no longer sees such a notice.
- ADR 2026-12-07-bbs-repeated-task-notices-pass: a task notice is still never dropped,
  now under this record, which is not marked "for now". Its sentence that such a notice
  "passes with the same framing context (`NOTICE_CONTEXT`) as any other agent notice" no
  longer holds, and of what it names as remaining against a notice that adds nothing,
  only the system prompt's hygiene section is left.
- ADR 2026-12-07-bbs-no-stop-prompt-for-ended-agents: its item 3, the framing context's
  exception for an agent that has already ended, still describes the context beside the
  two kinds above. The live case it cites, a background agent's completion notice framed
  with the form before 0.1.5 and then a failed TaskStop, can no longer arise from that
  context.
- The plugin's text can still appear beside a task notice, through item 4: the idle line,
  and the reminder, which says to stop each named agent with TaskStop.
- The stored record of the last notice per key keeps its shape tag `fnv1a32-first-line-1`;
  an entry an earlier version stored under `task-notification:54808168` stays in it,
  unread.
- Established by the plugin's tests. Not yet observed live.
