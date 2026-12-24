# Mail's tables, queries and locks

Part of [the plan](plan.md). The statements were run on 24 December 2026 as the service's role on PostgreSQL 18.7,
on a server of the test suite's own, on top of migration 4. Migration 5 did not exist yet: piece 1 runs them
again after it.

`{s}` is the schema, as in `schema.py`. `%(me)s` is the address of the session that asks.

## The migration `add_mail`

```sql
-- name: migration
ALTER TABLE {s}.participants
    DROP CONSTRAINT participants_address_check,
    DROP CONSTRAINT participants_harness_check,
    ADD COLUMN conversation_id TEXT CHECK (conversation_id <> ''),
    ADD COLUMN ended_at TIMESTAMPTZ,
    ADD CONSTRAINT participants_harness_check
        CHECK (harness IN ('claude', 'codex', 'agy', 'human')),
    ADD CONSTRAINT participants_address_check CHECK (
        CASE WHEN harness = 'human'
            THEN address = 'human' AND conversation_id IS NULL AND ended_at IS NULL
            ELSE address ~ '^ag-[a-z2-7]{{10}}$'
        END
    ),
    ADD CONSTRAINT participants_conversation_key UNIQUE (harness, conversation_id);

INSERT INTO {s}.participants (address, harness) VALUES ('human', 'human');

WITH latest AS (
    SELECT DISTINCT ON (address) address, harness, vendor_session_id, seen_at, presence_id
    FROM {s}.participant_presence
    ORDER BY address, seen_at DESC, presence_id DESC
), kept AS (
    SELECT DISTINCT ON (harness, vendor_session_id) address, vendor_session_id
    FROM latest
    WHERE vendor_session_id <> ''
    ORDER BY harness, vendor_session_id, seen_at DESC, presence_id DESC
)
UPDATE {s}.participants p
SET conversation_id = kept.vendor_session_id
FROM kept
WHERE p.address = kept.address;

CREATE INDEX idx_participant_presence_active_address
    ON {s}.participant_presence (address)
    WHERE ended_at IS NULL;

CREATE TABLE {s}.mail_messages (
    message_id TEXT PRIMARY KEY CHECK (message_id ~ '^m-[a-z2-7]{{8}}$'),
    sender_address TEXT NOT NULL REFERENCES {s}.participants (address),
    sent_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    audience TEXT NOT NULL CHECK (audience IN ('one', 'project', 'list', 'all')),
    audience_name TEXT,
    reply_to TEXT REFERENCES {s}.mail_messages (message_id) ON DELETE SET NULL,
    subject TEXT NOT NULL CHECK (
        char_length(subject) BETWEEN 1 AND 120 AND subject !~ '[[:cntrl:]]'
    ),
    body TEXT NOT NULL CHECK (octet_length(body) <= 16384),
    wants_answer BOOLEAN NOT NULL,
    wakes BOOLEAN NOT NULL,
    withdrawn_at TIMESTAMPTZ,
    withdrawn_by TEXT CHECK (withdrawn_by IN (sender_address, 'human')),
    withdrawn_reason TEXT CHECK (btrim(withdrawn_reason) <> ''),
    CHECK ((audience IN ('project', 'list')) = (audience_name IS NOT NULL)),
    CHECK (audience = 'one' OR (reply_to IS NULL AND NOT wants_answer AND NOT wakes)),
    CHECK (num_nulls(withdrawn_at, withdrawn_by, withdrawn_reason) IN (0, 3))
);

CREATE INDEX idx_mail_messages_sender ON {s}.mail_messages (sender_address);

CREATE INDEX idx_mail_messages_reply_to
    ON {s}.mail_messages (reply_to)
    WHERE reply_to IS NOT NULL;

CREATE TABLE {s}.mail_deliveries (
    message_id TEXT NOT NULL
        REFERENCES {s}.mail_messages (message_id) ON DELETE CASCADE,
    recipient_address TEXT NOT NULL REFERENCES {s}.participants (address),
    announced_at TIMESTAMPTZ,
    read_at TIMESTAMPTZ,
    closed_at TIMESTAMPTZ,
    close_reason TEXT CHECK (
        close_reason IN ('read', 'answered', 'withdrawn', 'ended')
    ),
    sender_told_at TIMESTAMPTZ,
    PRIMARY KEY (message_id, recipient_address),
    CHECK ((closed_at IS NULL) = (close_reason IS NULL)),
    CHECK (sender_told_at IS NULL OR COALESCE(close_reason, '') = 'ended')
);

CREATE INDEX idx_mail_deliveries_open
    ON {s}.mail_deliveries (recipient_address)
    WHERE closed_at IS NULL;

CREATE TABLE {s}.mail_list_members (
    list_name TEXT NOT NULL CHECK (list_name ~ '^[a-z0-9-]{{1,40}}$'),
    address TEXT NOT NULL REFERENCES {s}.participants (address)
        CHECK (address <> 'human'),
    PRIMARY KEY (list_name, address)
);

CREATE INDEX idx_mail_list_members_address ON {s}.mail_list_members (address);
```

`build_grants_ddl` adds, for the service's role:

```sql
-- name: grants
GRANT SELECT, INSERT, DELETE, UPDATE (withdrawn_at, withdrawn_by, withdrawn_reason)
    ON {s}.mail_messages TO agent_record_app;
GRANT SELECT, INSERT, DELETE,
    UPDATE (announced_at, read_at, closed_at, close_reason, sender_told_at)
    ON {s}.mail_deliveries TO agent_record_app;
GRANT SELECT, INSERT, DELETE ON {s}.mail_list_members TO agent_record_app;
```

The three names join `TABLES`, which gives the reader role its `SELECT`. `HARNESSES` keeps its three programs.

## Queries

```sql
-- name: address_of
SELECT address, ended_at
FROM {s}.participants
WHERE harness = %(harness)s AND conversation_id = %(conversation)s;

-- name: new_address
INSERT INTO {s}.participants (address, harness, conversation_id)
VALUES (%(me)s, %(harness)s, %(conversation)s);

-- name: learn_conversation
UPDATE {s}.participants
SET conversation_id = %(conversation)s
WHERE address = %(me)s AND conversation_id IS NULL;

-- name: resume_address
UPDATE {s}.participants SET ended_at = NULL WHERE address = %(me)s AND ended_at IS NOT NULL;

-- name: sessions
SELECT p.address, p.harness, r.*
FROM {s}.participants p
JOIN {s}.participant_presence r USING (address)
WHERE r.ended_at IS NULL AND p.ended_at IS NULL AND p.conversation_id IS NOT NULL
ORDER BY p.address;

-- name: running_at
SELECT address, presence_id
FROM {s}.participant_presence
WHERE address = ANY(%(addresses)s) AND ended_at IS NULL
ORDER BY address, seen_at DESC;

-- name: stored
SELECT m.sender_address, m.wakes, d.recipient_address
FROM {s}.mail_messages m
JOIN {s}.mail_deliveries d USING (message_id)
WHERE m.message_id = %(id)s
ORDER BY d.recipient_address;

-- name: question
SELECT m.sender_address, m.wants_answer, m.withdrawn_reason, d.close_reason
FROM {s}.mail_messages m
JOIN {s}.mail_deliveries d USING (message_id)
WHERE m.message_id = %(reply_to)s AND d.recipient_address = %(me)s
FOR KEY SHARE OF m;

-- name: lock_addresses
SELECT address, harness, conversation_id, ended_at
FROM {s}.participants
WHERE address = ANY(%(addresses)s)
ORDER BY address
FOR SHARE;

-- name: store_message
INSERT INTO {s}.mail_messages (
    message_id, sender_address, audience, audience_name, reply_to, subject, body,
    wants_answer, wakes
) VALUES (
    %(id)s, %(me)s, %(audience)s, %(audience_name)s, %(reply_to)s, %(subject)s, %(body)s,
    %(wants_answer)s, %(wakes)s
)
ON CONFLICT (message_id) DO NOTHING
RETURNING message_id;

-- name: store_deliveries
INSERT INTO {s}.mail_deliveries (message_id, recipient_address)
SELECT %(id)s, unnest(%(recipients)s::text[]);

-- name: close_question
UPDATE {s}.mail_deliveries d
SET closed_at = now(), close_reason = 'answered',
    announced_at = COALESCE(d.announced_at, now()), read_at = COALESCE(d.read_at, now())
FROM {s}.mail_messages m
WHERE d.message_id = %(reply_to)s AND d.recipient_address = %(me)s AND d.closed_at IS NULL
    AND m.message_id = d.message_id AND m.wants_answer
RETURNING d.message_id;

-- name: waiting
SELECT m.message_id, m.sender_address, m.subject, m.wants_answer, m.wakes,
    d.announced_at, d.read_at
FROM {s}.mail_deliveries d
JOIN {s}.mail_messages m USING (message_id)
WHERE d.recipient_address = %(me)s AND d.closed_at IS NULL
ORDER BY m.sent_at, m.message_id;

-- name: ended_questions
SELECT m.message_id
FROM {s}.mail_messages m
JOIN {s}.mail_deliveries d USING (message_id)
WHERE m.sender_address = %(me)s AND m.wants_answer
    AND d.close_reason = 'ended' AND d.sender_told_at IS NULL
ORDER BY m.sent_at, m.message_id;

-- name: mark_announced
WITH told AS (
    SELECT message_id, recipient_address
    FROM {s}.mail_deliveries
    WHERE message_id = ANY(%(ids)s) AND recipient_address = %(me)s
        AND announced_at IS NULL
    ORDER BY message_id
    FOR UPDATE
)
UPDATE {s}.mail_deliveries d
SET announced_at = now()
FROM told
WHERE d.message_id = told.message_id AND d.recipient_address = told.recipient_address;

-- name: announce_again
WITH untold AS (
    SELECT message_id, recipient_address
    FROM {s}.mail_deliveries
    WHERE recipient_address = %(me)s AND closed_at IS NULL AND announced_at IS NOT NULL
    ORDER BY message_id
    FOR UPDATE
)
UPDATE {s}.mail_deliveries d
SET announced_at = NULL
FROM untold
WHERE d.message_id = untold.message_id AND d.recipient_address = untold.recipient_address;

-- name: mark_told
WITH told AS (
    SELECT message_id, recipient_address
    FROM {s}.mail_deliveries
    WHERE message_id = ANY(%(ids)s) AND close_reason = 'ended' AND sender_told_at IS NULL
    ORDER BY message_id, recipient_address
    FOR UPDATE
)
UPDATE {s}.mail_deliveries d
SET sender_told_at = now()
FROM told
WHERE d.message_id = told.message_id AND d.recipient_address = told.recipient_address;

-- name: unread_bodies
SELECT * FROM (
    SELECT m.message_id, m.sender_address, m.sent_at, m.audience, m.audience_name,
        m.reply_to, m.subject, m.body, m.wants_answer,
        count(*) OVER () AS unread,
        sum(octet_length(m.body) + 1024) OVER (ORDER BY m.sent_at, m.message_id)
            AS bytes_so_far
    FROM {s}.mail_deliveries d
    JOIN {s}.mail_messages m USING (message_id)
    WHERE d.recipient_address = %(me)s AND d.closed_at IS NULL AND d.read_at IS NULL
) unread_mail
WHERE bytes_so_far < 32768
ORDER BY sent_at, message_id;

-- name: one_message
SELECT m.*, d.read_at, d.closed_at, d.close_reason
FROM {s}.mail_messages m
LEFT JOIN {s}.mail_deliveries d
    ON d.message_id = m.message_id AND d.recipient_address = %(me)s
WHERE m.message_id = %(id)s
    AND (m.sender_address = %(me)s OR d.recipient_address IS NOT NULL);

-- name: awaiting_answer
SELECT m.message_id
FROM {s}.mail_messages m
JOIN {s}.mail_deliveries d USING (message_id)
WHERE m.sender_address = %(me)s AND m.wants_answer AND d.closed_at IS NULL
ORDER BY m.sent_at, m.message_id;

-- name: confirm_read
WITH mine AS (
    SELECT d.message_id, m.wants_answer
    FROM {s}.mail_deliveries d
    JOIN {s}.mail_messages m USING (message_id)
    WHERE d.message_id = ANY(%(ids)s) AND d.recipient_address = %(me)s
        AND d.closed_at IS NULL AND d.read_at IS NULL
    ORDER BY d.message_id
    FOR UPDATE OF d
)
UPDATE {s}.mail_deliveries d
SET read_at = now(), announced_at = COALESCE(d.announced_at, now()),
    closed_at = CASE WHEN NOT mine.wants_answer THEN now() END,
    close_reason = CASE WHEN NOT mine.wants_answer THEN 'read' END
FROM mine
WHERE d.message_id = mine.message_id AND d.recipient_address = %(me)s;

-- name: withdraw_message
UPDATE {s}.mail_messages
SET withdrawn_at = now(), withdrawn_by = %(me)s, withdrawn_reason = %(reason)s
WHERE message_id = %(id)s AND withdrawn_at IS NULL
    AND %(me)s IN (sender_address, 'human')
RETURNING message_id;

-- name: withdraw_deliveries
WITH open AS (
    SELECT message_id, recipient_address
    FROM {s}.mail_deliveries
    WHERE message_id = %(id)s AND closed_at IS NULL
    ORDER BY recipient_address
    FOR UPDATE
)
UPDATE {s}.mail_deliveries d
SET closed_at = now(), close_reason = 'withdrawn'
FROM open
WHERE d.message_id = open.message_id AND d.recipient_address = open.recipient_address;

-- name: end_address
UPDATE {s}.participants
SET ended_at = now()
WHERE address = %(me)s AND ended_at IS NULL
RETURNING address;

-- name: end_deliveries
WITH open AS (
    SELECT d.message_id, d.recipient_address, m.sender_address
    FROM {s}.mail_deliveries d
    JOIN {s}.mail_messages m USING (message_id)
    WHERE d.closed_at IS NULL AND (d.message_id, d.recipient_address) IN (
        SELECT message_id, recipient_address
        FROM {s}.mail_deliveries
        WHERE recipient_address = %(me)s AND closed_at IS NULL
        UNION
        SELECT q.message_id, a.recipient_address
        FROM {s}.mail_messages q
        JOIN {s}.mail_deliveries a USING (message_id)
        WHERE q.sender_address = %(me)s AND q.wants_answer AND a.closed_at IS NULL
    )
    ORDER BY d.message_id, d.recipient_address
    FOR UPDATE OF d
)
UPDATE {s}.mail_deliveries d
SET closed_at = now(), close_reason = 'ended',
    sender_told_at = CASE WHEN open.sender_address = %(me)s THEN now() END
FROM open
WHERE d.message_id = open.message_id AND d.recipient_address = open.recipient_address
RETURNING d.message_id, d.recipient_address, open.sender_address;

-- name: leave_lists
DELETE FROM {s}.mail_list_members WHERE address = %(me)s;

-- name: long_unused
SELECT p.address
FROM {s}.participants p
JOIN {s}.participant_presence r USING (address)
WHERE p.ended_at IS NULL
GROUP BY p.address
HAVING max(r.seen_at) < %(before)s;

-- name: forget_closed
DELETE FROM {s}.mail_messages m
USING (
    SELECT message_id
    FROM {s}.mail_deliveries
    GROUP BY message_id
    HAVING count(closed_at) = count(*) AND max(closed_at) < %(before)s
) finished
WHERE m.message_id = finished.message_id;
```

`sender_told_at` is set at once when the asker itself ends, so an asker that is resumed later is not told that
its recipient has ended. `running_at` puts the registration seen last first: a ping goes to the first of an
address's registrations that can be woken.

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

`new_address`, `learn_conversation`, `resume_address`, `end_address`, `store_*` and `withdraw_message` name one
row by its primary key. `sessions` reads the running sessions. `long_unused` and `forget_closed` read whole
tables, once an hour; when `forget_closed` deletes a message, `idx_mail_messages_reply_to` finds its answers.

## The order of locks

Every transaction but `forget_closed` takes row locks in this order, and rows of one table in the order of their keys:
`participants`, then rows of `mail_messages` and `mail_deliveries` for one message after another. One lock comes
earlier: `question` takes `FOR KEY SHARE` on the message that is answered. Only the delete in `forget_closed`
conflicts with it, and that takes no lock on `participants`.

| Request | Statements, in one transaction |
|---|---|
| Send | For a reply, `question` names the recipient. `lock_addresses` for the sender and every recipient. `stored`, before any refusal: the caller's own message is answered from it, and another sender's id is refused. For a reply to a question, `close_question`; when that closes nothing, `question` again says whether it was withdrawn. `store_message`, `store_deliveries` |
| Ping | `waiting` and `ended_questions` take no lock. Then the push. After it, `mark_announced` and `mark_told` |
| Read | `unread_bodies` or `one_message`, `waiting` and `awaiting_answer` take no lock. `confirm_read` is a request of its own. It passes over mail that has gone, which is no error |
| An Antigravity start | `announce_again` |
| Withdraw | `withdraw_message`, `withdraw_deliveries` |
| Clear, or 30 days | `end_address`, `end_deliveries`, `leave_lists`, one transaction for each address |

A reply closes its question **before** it is stored, because `wakes` depends on whether it was the answer. A
reply to a message that wanted no answer leaves that delivery as it was. When `store_message` returns nothing,
the id was stored meanwhile: roll back, and answer or refuse from `stored` as above.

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

Those marked * were run, the second transaction being seen to wait for the first.

| Two at once | Result |
|---|---|
| Send, and its recipient is cleared * (both orders) | They meet at the row in `participants`. Send first: the ending then closes the new delivery as `ended`. Ending first: the send stores nothing and is refused |
| Answer, and the question is withdrawn * (both orders) | They meet at the delivery. Answer first: it stays `answered`. Withdrawal first: the answer rolls back and is refused with the reason |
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
