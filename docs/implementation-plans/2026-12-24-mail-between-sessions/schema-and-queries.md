# Mail's locks and indexes

Part of [the plan](plan.md). The tables are the migration `add_mail` in
[`schema.py`](../../../plugins/denubis-external-agents/src/denubis_supervision/schema.py), beside the privileges
of the service's role. The statements are the constants of
[`mail_store.py`](../../../plugins/denubis-external-agents/src/denubis_supervision/mail_store.py) and
[`postgres_addresses.py`](../../../plugins/denubis-external-agents/src/denubis_supervision/postgres_addresses.py),
and this file uses their names: `question` is `_QUESTION`. `tests/test_mail_store.py` and
`tests/test_mail_addresses.py` run them as the service's role, `tests/test_mail_overview.py` those of `mail` and
`mail show`, and `tests/test_mail_groups.py` those of lists.

## Which index serves which statement

`overview` gives messages with their deliveries and without the body: for `human` all, for a session its own; open ones,
or closed ones too. The sender and the human get every delivery of a message that is open for anybody, because
`unread by 1 of 3` needs both numbers. A session that received it gets its own delivery only, which also says whether
the message is open for it. `deliveries` and `answers` follow the same rule for one message, and `deliveries` gives that
message whole: with 2,000 recipients and a body of 16 KiB, `mail show` took 0.05 to 0.07 s in the service.

`one_message` gives a session the messages that it sent or received, and `human` any message.

`unread_bodies` counts 1 KiB for each message besides its body: subject, names, times and standing text. So at
most 31 messages come in one read, and one message always fits.

| Statement | Index, as `EXPLAIN` chose it with 20,000 messages and 2,000 addresses |
|---|---|
| `address_of` | `participants_conversation_key` |
| `lock_addresses` | `participants_pkey` |
| `running_at` | `idx_participant_presence_active_pane`, which holds only the running sessions |
| `stored`, `question`, `one_message`, `confirm_read` | `mail_messages_pkey`, `mail_deliveries_pkey` |
| `waiting` | `idx_mail_deliveries_open`, `mail_messages_pkey` |
| `people` | `participants_pkey`, and `idx_participant_presence_address` for the latest registration of each address |
| `overview` | `idx_mail_deliveries_open` for the open ones. It also reads both tables once |
| `deliveries` | `mail_deliveries_pkey`, `mail_messages_pkey` |
| `answers` | `idx_mail_messages_reply_to`, `mail_messages_pkey` |
| `unread_bodies` | `idx_mail_deliveries_open`, `mail_messages_pkey` |
| `ended_questions`, `awaiting_answer` | `idx_mail_messages_sender`, `mail_deliveries_pkey`. For a sender of 2,000 messages it reads all deliveries instead, in 2 ms |
| `close_question` | `idx_mail_deliveries_open`, `mail_messages_pkey` |
| `announce_again` | `idx_mail_deliveries_open`, `mail_deliveries_pkey` |
| `mark_announced`, `withdraw_deliveries` | `mail_deliveries_pkey` |
| `mark_told` | `mail_deliveries_pkey`, `mail_messages_pkey` |
| `end_deliveries` | `idx_mail_deliveries_open`, `idx_mail_messages_sender`, both primary keys |
| `leave_lists` | `idx_mail_list_members_address` |
| `remove_members`, `add_members` | `mail_list_members_pkey` |
| `note_running` | `idx_participant_presence_active_pane`, which holds only the running sessions |

`create`, `name_conversation`, `resume_address`, `end_address`, `store_*`, `withdraw_message` and `session` name
their row by address, message id or registration. `sessions` reads the running sessions, and `on_review` the links
that are not retired. `note_running` also reads the whole table of registrations to update them: of 11,000 it took
2 ms for 20 addresses and 22 ms for 2,000. `long_unused` and `forget_closed` read whole tables. All three run once
an hour. When `forget_closed` deletes a message, `idx_mail_messages_reply_to` finds its answers. `lists` and `members`
read the table of the lists, which is small.

With those 20,000 messages, 40 of them open, `overview` took 6 to 8 ms for the open mail of the human or of a session,
and 10 to 44 ms for all of it. That is enough for a command that a person types, so there is no index for it.

## The order of locks

Every transaction but `forget_closed` and `note_running` takes row locks in this order, and rows of one table in the
order of their keys: `participants`, then rows of `mail_messages` and `mail_deliveries` for one message after another.
`mail_list_members` comes last. One lock comes earlier: `question` takes `FOR KEY SHARE` on the message that is
answered. Only the delete in `forget_closed` conflicts with it, and that takes no lock on `participants`.

That delete also takes the deliveries of each message, by their foreign key and in no fixed order. So it can meet a
`mark_told` for two or more questions that ended over seven days ago the other way round. PostgreSQL then ends one of
the two: the clean-up runs again an hour later, or the asker, who may be the human, may be told once more. Nothing is
lost.

`note_running` locks many rows of `participant_presence`, and no others, in no fixed order. Nothing can meet it the
other way round. Every other transaction of the service updates at most one row of that table: `create_presence` the
open one of its pane, `update_presence` and `end_review_presence` the one that they name. The locks of foreign keys on
those rows let a change of `seen_at` through. One thread of the service runs the clean-up, so `note_running` does not
meet itself.

| Method of `MailStore` | Statements, in one transaction for each method |
|---|---|
| `send` | For a reply, `question` names the recipient. `lock_addresses` for the sender and every recipient. `stored`, before any refusal: the caller's own message is answered from it, and another sender's id is refused. `on_review` finds the recipients on a read-only review, and takes no lock; `session` and `sessions` use it too. One address that takes no mail is refused, and a group leaves such addresses out. With no recipient it stops here and stores nothing. For a reply, `close_question`; when that closes nothing, `question` again says whether it was withdrawn. `store_message`, `store_deliveries` |
| `untold`, then the push or the hook's answer, then `mark_told` | `waiting`, `people` for its senders, and `ended_questions` take no lock. After the push or the answer, `mark_announced` and `mark_told`, which marks only questions that this address asked |
| `read`, then `confirm_read` | `unread_bodies` or `one_message`, `waiting` and `awaiting_answer` take no lock. `confirm_read` passes over mail that has gone, which is no error. For the human, `untold` before the answer and `mark_told` after `confirm_read`: two transactions, because together they would not take the messages in one order |
| `overview` | `one_moment`, `overview`, `ended_questions`, `people`. No lock |
| `deliveries` | `one_moment`, `deliveries`, which refuses an unknown message and one of two others, `answers`, `people`. No lock |
| `announce_again`, at a start, and at a stop that shows a missed start | `announce_again` |
| `withdraw` | `stored`, which refuses an unknown message and another sender's. `withdraw_message`, `withdraw_deliveries`. `stored` again, for the answer |
| `lists` | `lists`. No lock |
| `change_list` | `lock_addresses` and `on_review` for the addresses to add, each of which is refused as `send` refuses one. `lock_lists`. With nothing to add `members`: when there is none, the name is unknown and is refused. `remove_members`, `add_members`. `members` and `people`, for the answer |
| `note_running`, before `long_unused` | `note_running` |
| `end`, at a clear or after 30 days | `end_address`, `end_deliveries`, `leave_lists`, one transaction for each address |

`one_moment` gives all statements of a look the record as it was at the first of them (`REPEATABLE READ, READ ONLY`,
which takes no lock and never has to be tried again). By default each statement sees what was committed before it, so
an answer that came between two of them would stand beside its question as unanswered.

A reply closes its question **before** it is stored, because `wakes` depends on whether it was the answer. A
reply to a message that wanted no answer leaves that delivery as it was. When `store_message` returns nothing,
the id was stored meanwhile: roll back and begin again, and `stored` then answers or refuses.

A sender takes mail itself, or it is refused: one rule serves sender and recipient. The question of an address that
has ended, or whose conversation is not known, would stay open for good, because nobody could answer it.

A registration locks one row of `participants` at a time, in a transaction that takes no other lock, and none when
its conversation has an address that has not ended. The registration's own row, written afterwards, takes the
lock of its foreign key on the address, which `FOR SHARE` lets through. So mail never waits for a registration's
row, and most registrations do not wait for mail. One that gives an address its conversation, takes back an ended
one or ends one waits for a send that has locked the same row. The service's registration lock then keeps every
other registration waiting behind it.

A send holds its locks from `lock_addresses` to its commit, for its own few statements. With 2,000 addresses, 6,000
registrations and 20,000 messages that is about 2 ms for one recipient, 3 ms for 20 and 27 ms for all 2,000, with
38 ms the longest seen. The commit's flush to disk comes on top, as below.

A group is chosen before its send begins: no lock is held while Git or `/proc` is asked.

`lock_lists` locks the whole table (`SHARE ROW EXCLUSIVE`). The service's role has no `UPDATE` on `mail_list_members`, so
`FOR UPDATE` is refused, and members that do not exist yet cannot be locked. Its `DELETE` is enough for the table lock.
Without it, two changes of a new list, "add A, take out B" and "add B, take out A", left both A and B, which neither order
gives. Reading and sending do not wait for the lock. Another change does, and so does the `leave_lists` of every
ending, for the few statements of one change.

`FOR SHARE` is needed because the lock that a foreign key takes would let `ended_at` change. No database lock
is held while a program is called.

In memory, the one lock of a registration's receiver in `WakeDelivery` covers push, stop and start. The
service's registration lock covers `address_of` up to the row it leads to, so two registrations of one
conversation cannot both make an address. Without that lock the key `participants_conversation_key` decides: the
second `name_conversation` waits, is refused, and finds the address of the first. The clean-up holds that lock
from `long_unused` to the last address it ends, so no conversation is resumed in between. With 2,000 addresses,
6,000 registrations and 20,000 messages a registration then waits about 4 ms when none has run out, 12 ms when
20 have, 350 ms when all have. The test server does not flush to disk; on this machine's disk a flush adds about
0.5 ms for each address ended.

## What can happen at the same time

`tests/test_mail_store.py`, and for groups and lists `tests/test_mail_groups.py`, runs those marked *, and sees the
second transaction wait for the first, except where the table says that it does not wait.

| Two at once | Result |
|---|---|
| Send, and its recipient is cleared * (both orders) | They meet at the row in `participants`. Send first: the ending then closes the new delivery as `ended`. Ending first: the send stores nothing and is refused |
| Answer, and the question is withdrawn * (both orders) | They meet at the delivery. Answer first: it stays `answered`. Withdrawal first: the answer rolls back and is refused with the reason |
| Send, and its sender withdraws it before the commit * | The withdrawal does not wait. It is refused as one of an unknown message, and the message stays open |
| Withdrawal, and `forget_closed` deletes the message * (deletion first) | They meet at the row in `mail_messages`. The withdrawal is refused as one of an unknown message |
| Two answers * | The first closes the question and wakes. The second is an ordinary reply and does not |
| Two tries of one send * | One message is stored. Both answers name the same message and recipients; `waking` or `later` says how it stands at that moment |
| A second try, and the recipient is cleared after the first * | The second try finds its message and is not refused |
| Two senders with one id * | The first is stored. The second is refused and learns nothing of the first |
| Reply, and `forget_closed` deletes the message answered * (both orders) | They meet at the row in `mail_messages`. Reply first: it is stored, and the deletion then empties its `reply_to`. Deletion first: the reply is refused as one to an unknown message |
| Group send, and one recipient is cleared * (both orders) | They meet at the row in `participants`. Send first: that delivery closes as `ended`. Ending first: the recipient is left out, and the others get the message |
| Two group sends to the same sessions * | Both take shared locks, so neither waits |
| Group send, and a member of the list is added or removed * | Neither waits. The message goes to the members that were read, and the sender's answer says how many |
| Group send, and a session starts meanwhile | It gets nothing: it was not running when the message was sent |
| A list gets a member, and that member is cleared * (both orders) | They meet at the row in `participants`. Change first: the ending then removes the member. Ending first: the change is refused |
| A list is changed, and an address that the change does not add is cleared * (both orders) | They meet at the table. The change holds no row in `participants` that the ending wants, so neither waits for the other in turn. Both hold |
| Two changes of lists, of a new one too * | The second waits at the table until the first has committed, and then works on what it left |
| Two registrations of one conversation *, in `tests/test_mail_addresses.py` | They meet at the key. Both get the address that the first made |
| Send, and a registration at its recipient's address, in the same file | The registration does not wait when that address is open and its conversation's *. When it names, takes back or ends the address, it waits for the send's commit |
| The clean-up ends an address, and its conversation is resumed *, in `tests/test_mail_retention.py` | The registration waits for the service's registration lock, and then takes the address back. The mail that closed stays closed |
| Push to one of two panes with a conversation, and the other becomes the one to be told | Each registration has its own receiver, so both may be told once. Nothing is lost |
| Push, and a stop or start of the same session | A stop does not wait for the receiver's lock, and says nothing. The push says what waited when it was made. It starts a turn, whose stop tells the rest, quiet mail too. A start waits as long as its hook does. Nobody can say whether the text of the push reached the conversation before or after it began again, so it counts as not told, and the session may hear it twice |
| A stop's or start's answer with mail is on its way, and more mail comes | The queue leaves mail alone until the answer is written or lost, and then looks again |
| Push, and the message is read or withdrawn | One needless ping at worst |
| Mail arrives while a ping is on its way | The ping marks only the ids it counted. The send asks for another look after its commit |

**Why no announcement is lost.** `announced_at` is written only after the program, or the hook's connection,
has taken the text. A failure before that leaves the row as it was. Whoever adds a row asks for a look after
the commit, and the service looks at every session when it starts. What no push can take is found by the next
stop or start.
