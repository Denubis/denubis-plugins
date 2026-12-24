# ADR 2026-12-24-bbs-cleared-session-gets-fresh-address — A session that is cleared gets a fresh mail address, and mail to the old address does not follow it

**Status:** Accepted (2026-12-24). Records a human ruling. Replaces clause (b) of
[ADR 0019](0019-identity-defaults-subagents-send-as-parent-codex-pane-binds-by-hook-whoami-acknowledges.md),
and the word "clear" in the identity goal of the
[July mail goals](../../design-plans/2026-07-10-local-mail.md).

## Authority evidence

Codex session `01a2a4e9-a124-7c91-91c6-658d1421c0ba`, transcript
`/home/brian/.codex/sessions/2026/12/24/rollout-2026-12-24T08-58-24-01a2a4e9-a124-7c91-91c6-658d1421c0ba.jsonl`.

- Line 206, the question (2026-12-23T22:02:44Z): "Should a session in the same project and pane
  keep its mail address after you type `/clear`? Keeping it lets replies reach the cleared session.
  A fresh address keeps the new conversation separate from earlier correspondence." The choices
  were "Keep the address across /clear" and "Give the cleared session a fresh address".
- Line 252, Brian, message `msg_01a2a4ee-18e9-77d0-a5a8-a4a97414ec13` (2026-12-23T22:03:17Z):
  "Um, ... ok, well, one decision, well discussed and spelled out at a time please. No, it
  shouldn't retain addressa fter clear. a reply without context is kinda pointless"

```sh
sed -n '206p;252p' /home/brian/.codex/sessions/2026/12/24/rollout-2026-12-24T08-58-24-01a2a4e9-a124-7c91-91c6-658d1421c0ba.jsonl
```

This reverses Brian's own earlier answer. On 2026-07-10, asked whether a resumed conversation
should keep its identity and unread queue, they said: "I do `/clear` quite often, so yes a resume,
compact, clear whatever should retrain. Only fresh launch from new should be new."

```sh
sed -n '265p;271p' /home/brian/.codex/sessions/2026/07/10/rollout-2026-07-10T11-55-28-019f49bc-a768-7892-ba36-fd6e99140020.jsonl
```

## Context

An address stands for a conversation that remembers what was said. After `/clear` the pane is the
same but the conversation has gone, so a reply would reach a session that never asked the question.

The supervision service already works this way when a session registers itself. A new session id in
the same pane ends the old registration and creates another with a new address
(`_upsert_observed_presence` and `register_presence` in
`plugins/denubis-external-agents/src/denubis_supervision/sessions.py`).

## Decision

1. A session that is cleared gets a fresh address. The question named no tool, so this holds for
   Claude Code, Codex and Antigravity.
2. A message sent to the old address, a reply included, is not delivered to the cleared session.
3. Compacting and resuming still keep the address. The July answer said so, and this ruling is
   about `/clear` only.

## What this left open

The [mail design](../../design-plans/2026-12-24-mail-between-sessions.md), accepted the same day
([ADR 2026-12-24, mail](2026-12-24-bbs-mail-between-sessions.md)), answers two points that this
ruling did not:

- When a conversation is cleared, its open mail closes. Seven days after a message's last delivery
  closes, the message is deleted. Until then Brian can list and read it.
- Writing to the old address stores nothing and answers that the conversation has ended. The sender
  of a question still open there is told that no answer will come. This is the case that
  [ADR 0015](0015-unacknowledged-mail-climbs-an-escalation-ladder-and-withdrawals-leave-tombstones.md)
  did not consider.

One point stays open until after the first version of mail: whether a session may leave a note for
the conversation that follows its own `/clear`. Brian asked for "messages-to-future self" on
2026-08-09 and said "I'd prefer mail to be the mechanism for resume prompts rather than local disk".
Such a note carries its own context, so the reason given here does not settle it.

```sh
sed -n '1598p;1784p' /home/brian/.codex/sessions/2026/08/09/rollout-2026-08-09T08-59-28-019fe39a-4c80-7fc2-9cdf-65e8ba571bb6.jsonl
```

## Consequences

- Mail needs no way of tying a Codex pane to its earlier address across `/clear`.
- A supervisor's `new` puts a fresh session into a worker's pane and keeps the registration, with
  its address (`Workers.handle_new_session` in
  [workers.py](../../../plugins/denubis-external-agents/src/denubis_supervision/workers.py)).
  That session remembers nothing either, so
  the reason for this ruling applies to it, and the mail design gives it a fresh address too.
- The service looks for an existing registration by tmux window, pane and the pane's own process, as
  well as by session id. A session resumed in another pane, or whose pane moves to another window,
  therefore gets a new address. Mail must find the existing address by the session's own id in both
  cases.
- A cleared Codex session keeps its old registration until its start hook runs.
  [ADR 0007](0007-supervisor-reads-codex-session-files.md) saw no event at the moment of a clear.
  Mail must not be delivered to the abandoned conversation in that gap.
