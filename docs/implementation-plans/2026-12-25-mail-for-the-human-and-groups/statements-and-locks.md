# Statements and locks of phases 3 and 4

Part of [the plan](plan.md). It continues phase 2's
[schema-and-queries.md](../2026-12-24-mail-between-sessions/schema-and-queries.md), whose order of locks holds:
`participants`, then rows of `mail_messages` and `mail_deliveries` for one message after another.
`mail_list_members` comes last, as `end` takes it already. When a piece has joined, its rows below move into that file.

## New and changed statements

| Statement | Piece | What it does | Index |
|---|---|---|---|
| `_MEMBERS`, `_LISTS` | 13 | The members of one list, and all lists | None needed: the table is small |
| `_LOCK_LISTS`, `_REMOVE_MEMBERS`, `_ADD_MEMBERS` | 13 | Change one list. `_LOCK_LISTS` is `LOCK TABLE {s}.mail_list_members IN SHARE ROW EXCLUSIVE MODE` | `mail_list_members_pkey` |

## Transactions

| Method of `MailStore` | Statements, in one transaction for each method |
|---|---|
| `send`, to a group | As in phase 2. `lock_addresses` takes the sender and all recipients in the order of their addresses. After `stored` and the check of the sender, whoever has ended, has no known conversation or is on a review is left out |
| `lists` | Reads only, no lock |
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
| Group send, and a session starts meanwhile | It gets nothing: it was not running when the message was sent |
