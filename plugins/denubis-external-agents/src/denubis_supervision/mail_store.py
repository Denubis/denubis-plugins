"""Mail in the PostgreSQL record: each method is one transaction that keeps its rules.

`docs/implementation-plans/2026-12-24-mail-between-sessions/schema-and-queries.md`
gives the order of locks, what may happen at the same time, and the index that each
statement uses. The tables are the migration `add_mail` in `schema.py`.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from denubis_supervision.mail_text import HUMAN

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from denubis_supervision.store_postgres import PostgresStore, Run

_ADDRESS_OF = """
SELECT address, ended_at
FROM {s}.participants
WHERE harness = %(harness)s AND conversation_id = %(conversation)s
"""

_NEW_ADDRESS = """
INSERT INTO {s}.participants (address, harness, conversation_id)
VALUES (%(me)s, %(harness)s, %(conversation)s)
"""

_LEARN_CONVERSATION = """
UPDATE {s}.participants
SET conversation_id = %(conversation)s
WHERE address = %(me)s AND conversation_id IS NULL
"""

_RESUME_ADDRESS = """
UPDATE {s}.participants SET ended_at = NULL
WHERE address = %(me)s AND ended_at IS NOT NULL
"""

_SESSIONS = """
SELECT r.*
FROM {s}.participants p
JOIN {s}.participant_presence r USING (address)
WHERE r.ended_at IS NULL AND p.ended_at IS NULL AND p.conversation_id IS NOT NULL
ORDER BY p.address, r.seen_at DESC
"""

_RUNNING_AT = """
SELECT address, presence_id
FROM {s}.participant_presence
WHERE address = ANY(%(addresses)s) AND ended_at IS NULL
ORDER BY address, seen_at DESC
"""

_STORED = """
SELECT m.sender_address, m.wakes, d.recipient_address, d.close_reason
FROM {s}.mail_messages m
JOIN {s}.mail_deliveries d USING (message_id)
WHERE m.message_id = %(id)s
ORDER BY d.recipient_address
"""

# The lock keeps `forget_closed` from deleting the message before its reply is stored.
_QUESTION = """
SELECT m.sender_address, m.wants_answer, m.withdrawn_reason, d.close_reason
FROM {s}.mail_messages m
JOIN {s}.mail_deliveries d USING (message_id)
WHERE m.message_id = %(reply_to)s AND d.recipient_address = %(me)s
FOR KEY SHARE OF m
"""

# The lock that a foreign key takes would let `ended_at` change.
_LOCK_ADDRESSES = """
SELECT address, harness, conversation_id, ended_at
FROM {s}.participants
WHERE address = ANY(%(addresses)s)
ORDER BY address
FOR SHARE
"""

_STORE_MESSAGE = """
INSERT INTO {s}.mail_messages (
    message_id, sender_address, audience, audience_name, reply_to, subject, body,
    wants_answer, wakes
) VALUES (
    %(id)s, %(me)s, %(audience)s, %(audience_name)s, %(reply_to)s, %(subject)s,
    %(body)s, %(wants_answer)s, %(wakes)s
)
ON CONFLICT (message_id) DO NOTHING
RETURNING message_id
"""

_STORE_DELIVERIES = """
INSERT INTO {s}.mail_deliveries (message_id, recipient_address)
SELECT %(id)s, unnest(%(recipients)s::text[])
"""

_CLOSE_QUESTION = """
UPDATE {s}.mail_deliveries d
SET closed_at = now(), close_reason = 'answered',
    announced_at = COALESCE(d.announced_at, now()), read_at = COALESCE(d.read_at, now())
FROM {s}.mail_messages m
WHERE d.message_id = %(reply_to)s AND d.recipient_address = %(me)s
    AND d.closed_at IS NULL AND m.message_id = d.message_id AND m.wants_answer
RETURNING d.message_id
"""

_WAITING = """
SELECT m.message_id, m.sender_address, m.subject, m.wants_answer, m.wakes,
    d.announced_at, d.read_at
FROM {s}.mail_deliveries d
JOIN {s}.mail_messages m USING (message_id)
WHERE d.recipient_address = %(me)s AND d.closed_at IS NULL
ORDER BY m.sent_at, m.message_id
"""

_ENDED_QUESTIONS = """
SELECT m.message_id
FROM {s}.mail_messages m
JOIN {s}.mail_deliveries d USING (message_id)
WHERE m.sender_address = %(me)s AND m.wants_answer
    AND d.close_reason = 'ended' AND d.sender_told_at IS NULL
ORDER BY m.sent_at, m.message_id
"""

_MARK_ANNOUNCED = """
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
WHERE d.message_id = told.message_id AND d.recipient_address = told.recipient_address
"""

_ANNOUNCE_AGAIN = """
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
WHERE d.message_id = untold.message_id
    AND d.recipient_address = untold.recipient_address
"""

_MARK_TOLD = """
WITH told AS (
    SELECT message_id, recipient_address
    FROM {s}.mail_deliveries
    WHERE message_id = ANY(%(ids)s) AND close_reason = 'ended'
        AND sender_told_at IS NULL
    ORDER BY message_id, recipient_address
    FOR UPDATE
)
UPDATE {s}.mail_deliveries d
SET sender_told_at = now()
FROM told
WHERE d.message_id = told.message_id AND d.recipient_address = told.recipient_address
"""

# 1 KiB for each message besides its body covers its subject, names, times and
# standing text.
_UNREAD_BODIES = """
SELECT message_id, sender_address, sent_at, audience, audience_name, reply_to,
    subject, body, wants_answer
FROM (
    SELECT m.*, sum(octet_length(m.body) + 1024)
        OVER (ORDER BY m.sent_at, m.message_id) AS bytes_so_far
    FROM {s}.mail_deliveries d
    JOIN {s}.mail_messages m USING (message_id)
    WHERE d.recipient_address = %(me)s AND d.closed_at IS NULL AND d.read_at IS NULL
) unread_mail
WHERE bytes_so_far < 32768
ORDER BY sent_at, message_id
"""

_ONE_MESSAGE = """
SELECT m.*, d.read_at, d.closed_at, d.close_reason
FROM {s}.mail_messages m
LEFT JOIN {s}.mail_deliveries d
    ON d.message_id = m.message_id AND d.recipient_address = %(me)s
WHERE m.message_id = %(id)s
    AND (m.sender_address = %(me)s OR d.recipient_address IS NOT NULL)
"""

_AWAITING_ANSWER = """
SELECT m.message_id
FROM {s}.mail_messages m
JOIN {s}.mail_deliveries d USING (message_id)
WHERE m.sender_address = %(me)s AND m.wants_answer AND d.closed_at IS NULL
ORDER BY m.sent_at, m.message_id
"""

_CONFIRM_READ = """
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
WHERE d.message_id = mine.message_id AND d.recipient_address = %(me)s
RETURNING d.message_id
"""

_WITHDRAW_MESSAGE = """
UPDATE {s}.mail_messages
SET withdrawn_at = now(), withdrawn_by = %(me)s, withdrawn_reason = %(reason)s
WHERE message_id = %(id)s AND withdrawn_at IS NULL
RETURNING message_id
"""

_WITHDRAW_DELIVERIES = """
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
WHERE d.message_id = open.message_id AND d.recipient_address = open.recipient_address
"""

_END_ADDRESS = """
UPDATE {s}.participants
SET ended_at = now()
WHERE address = %(me)s AND ended_at IS NULL
RETURNING address
"""

# An asker that ends is marked as told, so it is not told when it is resumed later.
_END_DELIVERIES = """
WITH open AS (
    SELECT d.message_id, d.recipient_address, m.sender_address, m.wants_answer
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
RETURNING open.sender_address, open.wants_answer
"""

_LEAVE_LISTS = """
DELETE FROM {s}.mail_list_members WHERE address = %(me)s
"""

_LONG_UNUSED = """
SELECT p.address
FROM {s}.participants p
JOIN {s}.participant_presence r USING (address)
WHERE p.ended_at IS NULL
GROUP BY p.address
HAVING max(r.seen_at) < %(before)s
"""

_FORGET_CLOSED = """
DELETE FROM {s}.mail_messages m
USING (
    SELECT message_id
    FROM {s}.mail_deliveries
    GROUP BY message_id
    HAVING count(closed_at) = count(*) AND max(closed_at) < %(before)s
) finished
WHERE m.message_id = finished.message_id
RETURNING m.message_id
"""


class Refusal(StrEnum):
    NO_SENDER = "no_sender"
    RECIPIENT_ENDED = "recipient_ended"
    UNKNOWN_ADDRESS = "unknown_address"
    UNKNOWN_MESSAGE = "unknown_message"
    WITHDRAWN = "withdrawn"
    ID_IN_USE = "id_in_use"


class RefusedError(Exception):
    """Nothing was stored. `reason` is why a question was withdrawn."""

    def __init__(self, refusal: Refusal, reason: str | None = None) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal
        self.reason = reason


class _StoredMeanwhileError(Exception):
    """Another transaction stored this message id first."""


@dataclass(frozen=True, kw_only=True)
class NewMessage:
    """A message to send, to one or more addresses or as a reply.

    A reply goes to the sender of the message it answers. With `wakes` left out, a
    message to one address wakes, except a reply that answers no open question.
    """

    message_id: str
    sender: str
    to: tuple[str, ...] = ()
    reply_to: str | None = None
    audience: str = "one"
    audience_name: str | None = None
    subject: str = field(repr=False)
    body: str = field(repr=False)
    wants_answer: bool = False
    wakes: bool | None = None


@dataclass(frozen=True)
class Sent:
    recipients: list[str]
    wakes: bool


@dataclass(frozen=True)
class Untold:
    """The open mail of an address, and its questions that nobody will answer."""

    mail: list[dict[str, Any]] = field(repr=False)
    ended_questions: list[str]


@dataclass(frozen=True)
class Inbox:
    messages: list[dict[str, Any]] = field(repr=False)
    left: int
    to_answer: list[str]
    awaiting_answer: list[str]


class MailStore:
    """Mail, and the addresses that it goes to."""

    def __init__(self, record: PostgresStore) -> None:
        self._transaction = record.transaction

    def address_of(self, harness: str, conversation: str) -> dict[str, Any] | None:
        """Return the address of this conversation and when it ended, if it has one."""
        with self._transaction() as run:
            rows = run(_ADDRESS_OF, harness=harness, conversation=conversation)
            return rows[0] if rows else None

    def new_address(
        self, address: str, harness: str, conversation: str | None = None
    ) -> None:
        with self._transaction() as run:
            run(_NEW_ADDRESS, me=address, harness=harness, conversation=conversation)

    def learn_conversation(self, address: str, conversation: str) -> None:
        """Name the conversation of an address that had none."""
        with self._transaction() as run:
            run(_LEARN_CONVERSATION, me=address, conversation=conversation)

    def resume_address(self, address: str) -> None:
        """Let an ended address take mail again. Mail closed meanwhile stays closed."""
        with self._transaction() as run:
            run(_RESUME_ADDRESS, me=address)

    def sessions(self) -> list[dict[str, Any]]:
        """Return the live registrations of every address that can take mail."""
        with self._transaction() as run:
            return run(_SESSIONS)

    def running_at(self, addresses: Sequence[str]) -> dict[str, list[str]]:
        """Return each running address's registrations, the one seen last first."""
        found = defaultdict(list)
        with self._transaction() as run:
            for row in run(_RUNNING_AT, addresses=list(addresses)):
                found[row["address"]].append(row["presence_id"])
        return dict(found)

    def send(self, message: NewMessage) -> Sent:
        """Store a message once, however often it is sent. Raise RefusedError."""
        try:
            with self._transaction() as run:
                return _send(run, message)
        except _StoredMeanwhileError:
            return self.send(message)

    def untold(self, address: str) -> Untold:
        """Return what this address may have to be told, oldest first."""
        with self._transaction() as run:
            return Untold(
                run(_WAITING, me=address), _ids(run(_ENDED_QUESTIONS, me=address))
            )

    def mark_told(self, address: str, told: Untold) -> None:
        """Record that the address has been told of exactly this."""
        with self._transaction() as run:
            run(_MARK_ANNOUNCED, me=address, ids=_ids(told.mail))
            run(_MARK_TOLD, ids=told.ended_questions)

    def announce_again(self, address: str) -> None:
        """Have open mail told once more, to a session whose context lost it."""
        with self._transaction() as run:
            run(_ANNOUNCE_AGAIN, me=address)

    def read(self, address: str, message_id: str | None = None) -> Inbox:
        """Return unread mail in full, oldest first, or one message sent or received.

        One read holds under 32 KiB. This marks nothing: see `confirm_read`.
        """
        with self._transaction() as run:
            if message_id is None:
                messages = run(_UNREAD_BODIES, me=address)
            else:
                messages = run(_ONE_MESSAGE, me=address, id=message_id)
            waiting = run(_WAITING, me=address)
            awaiting = _ids(run(_AWAITING_ANSWER, me=address))
        unread = {row["message_id"] for row in waiting if row["read_at"] is None}
        return Inbox(
            messages,
            left=len(unread.difference(_ids(messages))),
            to_answer=_ids(row for row in waiting if row["wants_answer"]),
            awaiting_answer=awaiting,
        )

    def confirm_read(self, address: str, message_ids: Sequence[str]) -> int:
        """Mark mail as read, now that its reader holds it. Return how much was new."""
        with self._transaction() as run:
            return len(run(_CONFIRM_READ, me=address, ids=list(message_ids)))

    def withdraw(
        self, address: str, message_id: str, reason: str
    ) -> dict[str, str | None]:
        """Return how each recipient's delivery closed. A second try changes nothing."""
        with self._transaction() as run:
            _closings(run, address, message_id)
            if run(_WITHDRAW_MESSAGE, me=address, id=message_id, reason=reason):
                run(_WITHDRAW_DELIVERIES, id=message_id)
            return _closings(run, address, message_id)

    def end(self, address: str) -> list[str]:
        """End an address with its mail. Return who waited for an answer from it."""
        with self._transaction() as run:
            if not run(_END_ADDRESS, me=address):
                return []
            closed = run(_END_DELIVERIES, me=address)
            run(_LEAVE_LISTS, me=address)
        askers = {row["sender_address"] for row in closed if row["wants_answer"]}
        return sorted(askers - {address})

    def long_unused(self, before: datetime) -> list[str]:
        """Return the addresses whose last sign of life came before this moment."""
        with self._transaction() as run:
            return [row["address"] for row in run(_LONG_UNUSED, before=before)]

    def forget_closed(self, before: datetime) -> int:
        """Delete the messages whose last delivery closed before this moment."""
        with self._transaction() as run:
            return len(run(_FORGET_CLOSED, before=before))


def _ids(rows: Any) -> list[str]:
    return [row["message_id"] for row in rows]


def _send(run: Run, message: NewMessage) -> Sent:
    recipients = list(message.to)
    if message.reply_to is not None:
        question = run(_QUESTION, reply_to=message.reply_to, me=message.sender)
        recipients = [row["sender_address"] for row in question]
    locked = run(_LOCK_ADDRESSES, addresses=[message.sender, *recipients])
    # Before any refusal: a second try of a stored message is not refused.
    if stored := run(_STORED, id=message.message_id):
        if stored[0]["sender_address"] != message.sender:
            raise RefusedError(Refusal.ID_IN_USE)
        return Sent([row["recipient_address"] for row in stored], stored[0]["wakes"])
    if message.reply_to is not None and not recipients:
        raise RefusedError(Refusal.UNKNOWN_MESSAGE)
    _check_addresses(locked, message.sender, recipients)
    if not recipients:
        return Sent([], wakes=False)
    # Closed before the reply is stored, because `wakes` depends on it.
    expected = message.reply_to is None or _answer(run, message)
    wakes = message.wakes
    if wakes is None:
        wakes = message.audience == "one" and expected
    if not run(
        _STORE_MESSAGE,
        id=message.message_id,
        me=message.sender,
        audience=message.audience,
        audience_name=message.audience_name,
        reply_to=message.reply_to,
        subject=message.subject,
        body=message.body,
        wants_answer=message.wants_answer,
        wakes=wakes,
    ):
        raise _StoredMeanwhileError
    run(_STORE_DELIVERIES, id=message.message_id, recipients=recipients)
    return Sent(sorted(recipients), wakes)


def _check_addresses(
    locked: list[dict[str, Any]], sender: str, recipients: list[str]
) -> None:
    """Refuse a sender that nobody could answer, and a recipient that takes no mail."""
    ended = {row["address"] for row in locked if row["ended_at"] is not None}
    known = {row["address"] for row in locked if row["conversation_id"] is not None}
    takes_mail = (known | {HUMAN.address}) - ended
    if sender not in takes_mail:
        raise RefusedError(Refusal.NO_SENDER)
    for address in recipients:
        if address in ended:
            raise RefusedError(Refusal.RECIPIENT_ENDED)
        if address not in takes_mail:
            raise RefusedError(Refusal.UNKNOWN_ADDRESS)


def _closings(run: Run, address: str, message_id: str) -> dict[str, str | None]:
    """Return how each delivery closed, to the sender of the message or the human."""
    stored = run(_STORED, id=message_id)
    owners = {row["sender_address"] for row in stored} | {HUMAN.address}
    if not stored or address not in owners:
        raise RefusedError(Refusal.UNKNOWN_MESSAGE)
    return {row["recipient_address"]: row["close_reason"] for row in stored}


def _answer(run: Run, message: NewMessage) -> bool:
    """Close the question that this message replies to, and say whether it was open."""
    if run(_CLOSE_QUESTION, reply_to=message.reply_to, me=message.sender):
        return True
    [question] = run(_QUESTION, reply_to=message.reply_to, me=message.sender)
    if question["wants_answer"] and question["close_reason"] == "withdrawn":
        raise RefusedError(Refusal.WITHDRAWN, question["withdrawn_reason"])
    return False
