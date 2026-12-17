# ADR 2026-12-17-bbs-one-approve-per-permission-request — A permission request reaches the supervisor whole and is answered with one `approve`

**Status:** Accepted (2026-12-17). Records human rulings. Supersedes G8, AC-10 and the
"fixed pointer, then `inspect`" loop of
`docs/design-plans/2026-12-04-any-to-any-supervision-loop.md` for permission requests.

## Authority evidence

Brian's words, with times in UTC.

- 2026-12-08T22:01:37Z: "part of this is minimising round trips and token spend on stuff
  that can be done by python". 2026-12-08T22:08:58Z: "and that trivial ask loop is *one*
  exchange, not multiple, right?"
- 2026-12-12T02:58:18Z: "All of this should be part of the single "hey, this is a
  permission ask" request.."
- 2026-12-16T20:24:47Z: "Why does the response not come with all necessary information so
  an inspect is not necessary?"
- 2026-12-16T20:49:39Z, on a reminder for an unanswered request: "just one ping since
  there's also  me just going to bed and the supervisor may be blocked, but... sure, one
  ping?"
- 2026-12-16T22:37:16Z: "and why the fuck are TWO commands being sent every time for an
  approve request? Why is there always an inspect and an approve? This is unacceptable!"

```sh
sed -n '1047p;1060p' /home/brian/.gemini/antigravity-cli/brain/72fff05e-8764-479c-9c7b-8914ecefcdaa/.system_generated/logs/transcript.jsonl
sed -n '7758p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/19e62921-7dd3-47df-9510-833b0c04d1ad.jsonl
sed -n '2104p;2724p;4873p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl
```

## Context

The design read "one exchange" as one supervisor turn and sent only ids, so that a
worker's text could not pose as instructions. Every approval then took two commands.

## Decision

1. A permission wake carries the whole request, the grant and the exact ids. The
   supervisor makes one `approve` and no other supervision command.
2. `approve`'s result lists the supervisor's other waiting requests in the same form.
3. Worker text travels as one escaped, delimited JSON value and cannot imitate wake
   metadata. Other wake kinds still carry ids only.
4. `inspect` is needed only where the wake says the request was cut or an edit's content
   is unavailable.
5. A Claude request that outlives its hold gets one reminder, never a second.

## Consequences

Acceptance needs a live supervisor answering a real request with one `approve`. Any other
supervision command between the wake and the answer is a failure.
