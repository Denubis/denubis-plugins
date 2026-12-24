# Mail's locks and indexes

Part of [the plan](plan.md). The tables are the migration `add_mail` in
[`schema.py`](../../../plugins/denubis-external-agents/src/denubis_supervision/schema.py), beside the privileges
of the service's role. The statements are the constants of
[`mail_store.py`](../../../plugins/denubis-external-agents/src/denubis_supervision/mail_store.py), and this file
uses their names: `question` is `_QUESTION`. `tests/test_mail_store.py` runs them as the service's role.

## Which index serves which statement

`unread_bodies` counts 1 KiB for each message besides its body: subject, names, times and standing text. So at
most 31 messages come in one read, and one message always fits.

| Statement | Index, as `EXPLAIN` chose it with 20,000 messages and 2,000 addresses |
|---|---|
| `address_of` | `participants_conversation_key` |
| `lock_addresses` | `participants_pkey` |
| `running_at` | `idx_participant_presence_active_address` |
| `stored`, `question`, `one_message`, `confirm_read` | `mail_messages_pkey`, `mail_deliveries_pkey` |
| `waiting`, `unread_bodies` | `idx_mail_deliveries_open`, `mail_messages_pkey` |
| `ended_questions`, `awaiting_answer` | `idx_mail_messages_sender`, `mail_deliveries_pkey` |
| `close_question` | `idx_mail_deliveries_open`, `mail_messages_pkey` |
| `announce_again` | `idx_mail_deliveries_open`, `mail_deliveries_pkey` |
| `mark_announced`, `mark_told`, `withdraw_deliveries` | `mail_deliveries_pkey` |
| `end_deliveries` | `idx_mail_deliveries_open`, `idx_mail_messages_sender`, both primary keys |
| `leave_lists` | `idx_mail_list_members_address` |

`new_address`, `learn_conversation`, `resume_address`, `end_address`, `store_*` and `withdraw_message` name their
row by address or message id. `sessions` reads the running sessions. `long_unused` and `forget_closed` read whole
tables, once an hour; when `forget_closed` deletes a message, `idx_mail_messages_reply_to` finds its answers.

## The order of locks

Every transaction but `forget_closed` takes row locks in this order, and rows of one table in the order of their keys:
`participants`, then rows of `mail_messages` and `mail_deliveries` for one message after another. One lock comes
earlier: `question` takes `FOR KEY SHARE` on the message that is answered. Only the delete in `forget_closed`
conflicts with it, and that takes no lock on `participants`.

That delete also takes the deliveries of each message, by their foreign key and in no fixed order. So it can meet a
`mark_told` for two or more questions that ended over seven days ago the other way round. PostgreSQL then ends one of
the two: the clean-up runs again an hour later, or the asker may be told once more. Nothing is lost.

| Method of `MailStore` | Statements, in one transaction for each method |
|---|---|
| `send` | For a reply, `question` names the recipient. `lock_addresses` for the sender and every recipient. `stored`, before any refusal: the caller's own message is answered from it, and another sender's id is refused. With no recipient it stops here and stores nothing. For a reply, `close_question`; when that closes nothing, `question` again says whether it was withdrawn. `store_message`, `store_deliveries` |
| `untold`, then the push, then `mark_told` | `waiting` and `ended_questions` take no lock. After the push, `mark_announced` and `mark_told` |
| `read`, then `confirm_read` | `unread_bodies` or `one_message`, `waiting` and `awaiting_answer` take no lock. `confirm_read` passes over mail that has gone, which is no error |
| `announce_again`, at an Antigravity start | `announce_again` |
| `withdraw` | `stored`, which refuses an unknown message and another sender's. `withdraw_message`, `withdraw_deliveries`. `stored` again, for the answer |
| `end`, at a clear or after 30 days | `end_address`, `end_deliveries`, `leave_lists`, one transaction for each address |

A reply closes its question **before** it is stored, because `wakes` depends on whether it was the answer. A
reply to a message that wanted no answer leaves that delivery as it was. When `store_message` returns nothing,
the id was stored meanwhile: roll back and begin again, and `stored` then answers or refuses.

A sender takes mail itself, or it is refused: one rule serves sender and recipient. The question of an address that
has ended, or whose conversation is not known, would stay open for good, because nobody could answer it.

`FOR SHARE` is needed because the lock that a foreign key takes would let `ended_at` change. No database lock
is held while a program is called.

In memory, the one lock of a registration's receiver in `WakeDelivery` covers push, stop and start. The
service's registration lock covers `address_of` up to the row it leads to, so two registrations of one
conversation cannot both make an address. The clean-up holds that lock from `long_unused` to the last address
it ends, so no conversation is resumed in between. With 2,000 addresses, 6,000 registrations and 20,000
messages a registration then waits about 4 ms when none has run out, 12 ms when 20 have, 350 ms when all have.
The test server does not flush to disk; on this machine's disk a flush adds about 0.5 ms for each address
ended.

## What can happen at the same time

`tests/test_mail_store.py` runs those marked *, and sees the second transaction wait for the first, except where the
table says that it does not wait.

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
| Two panes with one conversation, each told at the same time | Each registration has its own receiver, so both may be told once. Nothing is lost |
| Push, and a stop or start of the same session | The hook does not wait for the receiver's lock. It says nothing of mail, and the push says it |
| Push, and the message is read or withdrawn | One needless ping at worst |
| Mail arrives while a ping is on its way | The ping marks only the ids it counted. The send asks for another look after its commit |

**Why no announcement is lost.** `announced_at` is written only after the program, or the hook's connection,
has taken the text. A failure before that leaves the row as it was. Whoever adds a row asks for a look after
the commit, and the service looks at every session when it starts. What no push can take is found by the next
stop or start.
