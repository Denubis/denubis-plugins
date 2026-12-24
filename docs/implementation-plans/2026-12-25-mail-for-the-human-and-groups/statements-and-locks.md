# Statements and locks of phases 3 and 4

Part of [the plan](plan.md). It continues phase 2's
[schema-and-queries.md](../2026-12-24-mail-between-sessions/schema-and-queries.md), whose order of locks holds:
`participants`, then rows of `mail_messages` and `mail_deliveries` for one message after another.
`mail_list_members` comes last, as `end` takes it already. When a piece has joined, its rows below move into that file.

## New and changed statements

| Statement | Piece | What it does | Index |
|---|---|---|---|
| `_ONE_MESSAGE` | 11 | Also returns any message when `me` is `human` | As now |
| `_OVERVIEW` | 12 | Messages with their deliveries, without the body; for `human` all, for a session its own; open ones, or closed ones too. For a recipient its own delivery says whether it is open, for the sender and `human` any | None: it reads both tables |
| `_DELIVERIES` | 12 | The deliveries of one message, and the ids of its answers | `mail_deliveries_pkey`, `idx_mail_messages_reply_to` |
| `_WAITING`, `_ENDED_QUESTIONS` | 12 | Unchanged, now also run for `human`: the replies not yet read, and the questions that will get no answer and of which they were not told | As now |
| `_MARK_TOLD` | 12 | Gets the condition that `me` sent the message, because a request can now reach it | As now |
| `_MEMBERS`, `_LISTS` | 13 | The members of one list, and all lists | None needed: the table is small |
| `_LOCK_LISTS`, `_REMOVE_MEMBERS`, `_ADD_MEMBERS` | 13 | Change one list. `_LOCK_LISTS` is `LOCK TABLE {s}.mail_list_members IN SHARE ROW EXCLUSIVE MODE` | `mail_list_members_pkey` |

`_OVERVIEW` was tried on the tests' PostgreSQL with 20,000 messages, 40 of them open, and 2,000 addresses:

```sql
SELECT m.message_id, m.sender_address, m.sent_at, m.audience, m.audience_name,
    m.subject, m.wants_answer, d.recipient_address, d.read_at, d.closed_at, d.close_reason
FROM {s}.mail_messages m
JOIN {s}.mail_deliveries d USING (message_id)
WHERE (%(me)s = 'human' OR %(me)s IN (m.sender_address, d.recipient_address))
    AND (%(closed_too)s OR d.closed_at IS NULL
        OR (%(me)s IN ('human', m.sender_address) AND m.message_id IN (
            SELECT message_id FROM {s}.mail_deliveries WHERE closed_at IS NULL)))
ORDER BY m.sent_at, m.message_id, d.recipient_address
```

A session's open mail took about 8 ms, the human's 6 ms, and all 20,000 messages 44 ms. PostgreSQL finds the open ones
with `idx_mail_deliveries_open` and reads both tables once. That is enough for a command that a person types, so there
is no new index. The sender and the human get all deliveries of an open message, closed ones too: `unread by 1 of 3`
needs both numbers. A session that received it gets its own.

## Transactions

| Method of `MailStore` | Statements, in one transaction for each method |
|---|---|
| `send`, to a group | As in phase 2. `lock_addresses` takes the sender and all recipients in the order of their addresses. After `stored` and the check of the sender, whoever has ended, has no known conversation or is on a review is left out |
| `overview`, `deliveries`, `lists` | Reads only, no lock |
| `confirm_read`, then `mark_told` | Two transactions, because together they would not take the messages in one order |
| `change_list` | `lock_addresses` for the addresses to add, then the checks of `send` for recipients. `lock_lists`. `members`: with none and nothing to add, the name is unknown and is refused. Remove, then add in the order of the addresses, with `ON CONFLICT DO NOTHING`. `members`, for the answer |

**Why the whole table is locked.** The service's role has no `UPDATE` on `mail_list_members`, so `FOR UPDATE` is refused,
and members that do not exist yet cannot be locked. Its `DELETE` is enough for the table lock. Without a lock, two
changes of a new list, "add A, take out B" and "add B, take out A", left both A and B, which neither order gives.
Reading and sending do not wait for the lock. Another change does, and so does the `leave_lists` of every ending, for the
few statements of one change. All this was tried as the service's role.

The members of a list and the running sessions are read before `send` begins. No lock is held while Git or `/proc` is
asked.

## What can happen at the same time

`tests/test_mail_groups.py` runs those marked * against each other.

| Two at once | Result |
|---|---|
| Group send, and one recipient is cleared * (both orders) | They meet at the row in `participants`. Send first: that delivery closes as `ended`. Ending first: the recipient is left out, and the others get the message |
| Two group sends to the same sessions * | Both take shared locks, so neither waits |
| Group send, and a member is added or removed | The message goes to the members that were read. The sender's answer says how many |
| A list gets a member, and that member is cleared * (both orders) | They meet at the row in `participants`. Change first: the ending then removes the member. Ending first: the change is refused |
| A list is changed, and an address that the change does not add is cleared * (both orders) | They meet at the table. The change holds no row in `participants` that the ending wants, so neither waits for the other in turn. Both hold |
| Two changes of lists, of a new one too * | The second waits at the table until the first has committed, and then works on what it left |
| The human's confirmation, and `forget_closed` | As phase 2's file says for `mark_told`: with two or more ended questions over 7 days old they can meet the other way round. PostgreSQL ends one of the two. The clean-up runs again an hour later, or the human may be told once more. Nothing is lost |
| Group send, and a session starts meanwhile | It gets nothing: it was not running when the message was sent |
