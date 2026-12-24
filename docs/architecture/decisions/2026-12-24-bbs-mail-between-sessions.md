# ADR 2026-12-24-bbs-mail-between-sessions — Any agent session in a pane can write to others by mail, is pinged and reads when it chooses; Claude sessions use the mail tools without a prompt

**Status:** Accepted (2026-12-24). Records a human ruling on the design
[Mail between agent sessions](../../design-plans/2026-12-24-mail-between-sessions.md).
Amends ADRs 0015 to 0018, 0021, 0023, 0025, 0028 and 2026-12-23 (the record keeps only what something
reads), and ends the deferral of mail in ADR 2026-12-06. Each says there what changed.

## Authority evidence

Brian's acceptance, 2026-12-24T06:14:22Z, record `8b0bb8b4-1ccd-44e4-bab1-ad23fba84577`. The question
describes the design and ends: "Do you accept this mail design, including that Claude sessions may
send and read mail without asking you for permission?" Brian: "yes". Question and answer stand in full
on one line:

```sh
sed -n '31928p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/360d1dac-28fc-42b8-9d48-db649f5eaecf.jsonl
```

Groups are in the first version because Brian asked for them on 2026-07-10 (02:07:55Z): "can we do
something like a universal mailbox, and a start and/or stop hook to send messages to various mailboxes
or distribution lists? Thus, "messages from blah" will be notified, but not interrupted? And this is
intended for me to be able to monitor and interject".

```sh
sed -n '153p' /home/brian/.codex/sessions/2026/07/10/rollout-2026-07-10T11-55-28-019f49bc-a768-7892-ba36-fd6e99140020.jsonl
```

The question summarised the design. Several rules below stand in the design but not in the question:
chiefly the periods of 7 and 30 days, that Brian receives only replies, that sub-agents are refused,
and how the service recognises Brian.

## Context

A session could reach only the workers it supervises, and nothing stored a message. A worker that must
ask before it reads its mail would wait at that prompt, unable to see what was sent to it.

## Decision

1. **An address names a conversation, not a pane.** It survives compacting, resuming and moving to
   another window. It ends at
   [`/clear`](2026-12-24-bbs-cleared-session-gets-fresh-address.md) or after 30 days without running,
   and works again if that conversation is resumed.
2. **Mail goes to one session, a project, a named list or all.** A group is its sessions running when
   the message is sent. Sub-agents without a pane and `codex exec` take no part.
3. **The recipient gets one line**, with the sender and subject and never the body, and reads when it
   chooses. A session with no mail is told nothing beyond the tools' standing descriptions.
4. **Mail to one session starts it when it is idle**, and waits for a pause when it is working. A reply
   that nobody asked for does not start it, unless its sender says so. Group mail never starts anyone.
   An idle `codex` started without a socket cannot be started, and is told when it next stops.
5. **Brian receives only replies.** Questions to Brian keep their one route, the question queue. By
   command, Brian can list all unread and unanswered mail, read any of it, and write to any session.
6. **A message is deleted 7 days after its last delivery closes**: read, answered, withdrawn, or its
   recipient's conversation ended. Unread or unanswered mail stays until it closes.
7. **In Claude Code the five mail tools (`mail_sessions`, `mail_send`, `mail_read`, `mail_withdraw`,
   `mail_list`) run without a permission prompt** when a session calls them, and are refused to a
   sub-agent. Claude's own deny and ask rules still apply.
8. **A message counts as Brian's only when the calling process has a terminal and no parent process is
   Claude Code, Codex or Antigravity.** This stops a session passing as Brian by mistake. It cannot stop
   one that sets out to deceive, because every agent runs as Brian's user
   ([ADR 0024](0024-agents-run-with-brians-authority-and-the-decision-table-is-not-a-security-boundary.md)).
9. **Mail approves nothing**, whoever sent it, and answers no permission prompt. Mail from Brian can
   direct ordinary work.

After the first version: timed reminders and interrupts, a screen for Brian, a note from a session to
the conversation that follows its own `/clear`, and "You should know" notes from sessions outside a team.

## Consequences

- Building starts with a live test of whether each program acts on a ping. If one does not, its wording
  or route changes before any table is built.
- A sub-agent that runs the mail command in a shell writes as its session. The refusal in item 7 covers
  the tools only.
- A decision record that cites a message cites its transcript line, because the message itself is
  deleted ([ADR 0023](0023-a-cited-agent-message-resolves-by-transcript-locator-and-the-record-may-prune-it.md)).
