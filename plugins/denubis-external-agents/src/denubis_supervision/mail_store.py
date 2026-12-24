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
    from collections.abc import Collection, Mapping, Sequence
    from datetime import datetime

    from denubis_supervision.store_postgres import PostgresStore, Run

# A conversation on a review has no mail, in whichever pane it runs.
_ON_REVIEW = """
SELECT r.address
FROM {s}.supervision_edges e
JOIN {s}.participant_presence r ON r.presence_id = e.supervisee_presence_id
WHERE e.mandate = 'review' AND e.retired_at IS NULL AND r.ended_at IS NULL
"""

_SESSIONS = """
SELECT r.*
FROM {s}.participants p
JOIN {s}.participant_presence r USING (address)
WHERE r.ended_at IS NULL AND p.ended_at IS NULL AND p.conversation_id IS NOT NULL
ORDER BY p.address, r.seen_at DESC
"""

_SESSION = """
SELECT r.*
FROM {s}.participant_presence r
JOIN {s}.participants p USING (address)
WHERE r.presence_id = %(presence)s AND r.ended_at IS NULL
    AND p.ended_at IS NULL AND p.conversation_id IS NOT NULL
"""

_RUNNING_AT = """
SELECT *
FROM {s}.participant_presence
WHERE address = ANY(%(addresses)s) AND ended_at IS NULL
ORDER BY address, seen_at DESC
"""

_STORED = """
SELECT m.sender_address, m.wakes, d.recipient_address, d.close_reason, d.read_at
FROM {s}.mail_messages m
JOIN {s}.mail_deliveries d USING (message_id)
WHERE m.message_id = %(id)s
ORDER BY d.recipient_address
"""

# The lock keeps `forget_closed` from deleting the message before its reply is stored.
_QUESTION = """
SELECT m.sender_address, m.wants_answer, m.withdrawn_reason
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

# The folder is that of the latest registration, a closed one too. There is none when
# the session has begun another conversation since.
_PEOPLE = """
SELECT p.address, p.harness,
    (SELECT r.project_realpath
        FROM {s}.participant_presence r
        WHERE r.address = p.address
        ORDER BY r.seen_at DESC
        LIMIT 1) AS project
FROM {s}.participants p
WHERE p.address = ANY(%(addresses)s)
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

# A client names these questions, so each must be the caller's own.
_MARK_TOLD = """
WITH told AS (
    SELECT d.message_id, d.recipient_address
    FROM {s}.mail_deliveries d
    JOIN {s}.mail_messages m USING (message_id)
    WHERE d.message_id = ANY(%(ids)s) AND m.sender_address = %(me)s
        AND d.close_reason = 'ended' AND d.sender_told_at IS NULL
    ORDER BY d.message_id, d.recipient_address
    FOR UPDATE OF d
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
    AND (%(me)s IN ('human', m.sender_address) OR d.recipient_address IS NOT NULL)
"""

# Otherwise each statement would see what was committed before it, so that an answer
# could stand beside its question as unanswered.
_ONE_MOMENT = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"

# The sender and the human see every delivery of a message, and a recipient its own. A
# message is open for each as long as one of those is.
_OVERVIEW = """
SELECT m.message_id, m.sender_address, m.sent_at, m.audience, m.audience_name,
    m.subject, m.wants_answer, d.recipient_address, d.read_at, d.closed_at,
    d.close_reason
FROM {s}.mail_messages m
JOIN {s}.mail_deliveries d USING (message_id)
WHERE (%(me)s = 'human' OR %(me)s IN (m.sender_address, d.recipient_address))
    AND (%(closed_too)s OR d.closed_at IS NULL
        OR (%(me)s IN ('human', m.sender_address) AND m.message_id IN (
            SELECT message_id FROM {s}.mail_deliveries WHERE closed_at IS NULL)))
ORDER BY m.sent_at, m.message_id, d.recipient_address
"""

_DELIVERIES = """
SELECT m.*, d.recipient_address, d.announced_at, d.read_at, d.closed_at, d.close_reason
FROM {s}.mail_messages m
JOIN {s}.mail_deliveries d USING (message_id)
WHERE m.message_id = %(id)s
    AND %(me)s IN ('human', m.sender_address, d.recipient_address)
ORDER BY d.recipient_address
"""

# The replies to a group message are between their writers and its sender.
_ANSWERS = """
SELECT a.message_id
FROM {s}.mail_messages a
JOIN {s}.mail_messages m ON m.message_id = a.reply_to
WHERE a.reply_to = %(id)s
    AND %(me)s IN ('human', a.sender_address, m.sender_address)
ORDER BY a.sent_at, a.message_id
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

_LISTS = """
SELECT list_name, address FROM {s}.mail_list_members ORDER BY list_name, address
"""

_MEMBERS = """
SELECT address FROM {s}.mail_list_members
WHERE list_name = %(name)s
ORDER BY address
"""

# Members that do not exist yet cannot be locked, and the service may not lock the
# others. Reading goes on meanwhile.
_LOCK_LISTS = "LOCK TABLE {s}.mail_list_members IN SHARE ROW EXCLUSIVE MODE"

_REMOVE_MEMBERS = """
DELETE FROM {s}.mail_list_members
WHERE list_name = %(name)s AND address = ANY(%(addresses)s)
"""

_ADD_MEMBERS = """
INSERT INTO {s}.mail_list_members (list_name, address)
SELECT %(name)s, address FROM unnest(%(addresses)s::text[]) address
ORDER BY address
ON CONFLICT DO NOTHING
"""

# Of the panes with one conversation, some may have quit. The one seen last is noted
# all the same, so that the order in which they were seen stays as it was.
_NOTE_RUNNING = """
WITH latest AS (
    SELECT DISTINCT ON (address) presence_id
    FROM {s}.participant_presence
    WHERE address = ANY(%(addresses)s) AND ended_at IS NULL
    ORDER BY address, seen_at DESC, presence_id DESC
)
UPDATE {s}.participant_presence r
SET seen_at = greatest(r.seen_at, %(now)s)
FROM latest
WHERE r.presence_id = latest.presence_id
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


_BOTH_ENDS = ("sender_address", "recipient_address")


class Refusal(StrEnum):
    NO_SENDER = "no_sender"
    RECIPIENT_ENDED = "recipient_ended"
    UNKNOWN_ADDRESS = "unknown_address"
    ON_REVIEW = "on_review"
    UNKNOWN_MESSAGE = "unknown_message"
    WITHDRAWN = "withdrawn"
    ID_IN_USE = "id_in_use"
    HUMAN_ASKED = "human_asked"
    UNKNOWN_LIST = "unknown_list"


class RefusedError(Exception):
    """Nothing was stored. `reason` is why a question was withdrawn.

    `about` is the recipient that takes no mail.
    """

    def __init__(
        self, refusal: Refusal, reason: str | None = None, about: str | None = None
    ) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal
        self.reason = reason
        self.about = about


class _StoredMeanwhileError(Exception):
    """Another transaction stored this message id first."""


@dataclass(frozen=True, kw_only=True)
class NewMessage:
    """A message to send, to one or more addresses or as a reply.

    A group leaves out whoever takes no mail when it is stored, and one address
    that takes none is refused.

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
class Overview:
    """Deliveries with their message's fields, and who the people in them are."""

    rows: list[dict[str, Any]] = field(repr=False)
    # The program and the last known folder of each address.
    people: dict[str, dict[str, Any]]
    # The replies to the one message that was asked for.
    answers: list[str] = field(default_factory=list)
    # The questions of the address that asks, of which it has yet to be told.
    ended_questions: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Inbox:
    messages: list[dict[str, Any]] = field(repr=False)
    left: int
    to_answer: list[str]
    awaiting_answer: list[str]


class MailStore:
    def __init__(self, record: PostgresStore) -> None:
        self._transaction = record.transaction

    def sessions(self) -> list[dict[str, Any]]:
        """Return the live registrations of every address that can take mail."""
        with self._transaction() as run:
            reviewing = _reviewing(run)
            return [row for row in run(_SESSIONS) if row["address"] not in reviewing]

    def session(
        self, presence_id: str, *, deadline: float | None = None
    ) -> dict[str, Any] | None:
        """Return a live registration, if its address can send and take mail.

        The human has none, and is given by address. Raise RefusedError when the
        conversation of a session is on a review.
        """
        if presence_id == HUMAN.address:
            return {"address": HUMAN.address, "harness": HUMAN.harness}
        with self._transaction(deadline) as run:
            found = run(_SESSION, presence=presence_id)
            if found and found[0]["address"] in _reviewing(run):
                raise RefusedError(Refusal.ON_REVIEW)
        return found[0] if found else None

    def running_at(self, addresses: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
        """Return each running address's registrations, the one seen last first."""
        found = defaultdict(list)
        with self._transaction() as run:
            for row in run(_RUNNING_AT, addresses=list(addresses)):
                found[row["address"]].append(row)
        return dict(found)

    def send(self, message: NewMessage) -> Sent:
        """Store a message once, however often it is sent. Raise RefusedError."""
        try:
            with self._transaction() as run:
                return _send(run, message)
        except _StoredMeanwhileError:
            return self.send(message)

    def lists(self) -> dict[str, list[str]]:
        """Return the members of every list."""
        found = defaultdict(list)
        with self._transaction() as run:
            for row in run(_LISTS):
                found[row["list_name"]].append(row["address"])
        return dict(found)

    def change_list(
        self, name: str, add: Collection[str], remove: Collection[str]
    ) -> dict[str, dict[str, Any]]:
        """Change a list, whole or not at all, and return who is on it then.

        A list exists while it has a member. Raise RefusedError when it does not
        exist and nobody is added, or for one to add that takes no mail.
        """
        with self._transaction() as run:
            locked = run(_LOCK_ADDRESSES, addresses=list(add))
            _check_recipients(run, locked, sorted(add))
            run(_LOCK_LISTS)
            if not add and not run(_MEMBERS, name=name):
                raise RefusedError(Refusal.UNKNOWN_LIST)
            run(_REMOVE_MEMBERS, name=name, addresses=list(remove))
            run(_ADD_MEMBERS, name=name, addresses=list(add))
            members = run(_MEMBERS, name=name)
            people = _people(run, members, "address")
            return {row["address"]: people[row["address"]] for row in members}

    def untold(self, address: str, *, deadline: float | None = None) -> Untold:
        """Return what this address may have to be told, oldest first."""
        with self._transaction(deadline) as run:
            mail = run(_WAITING, me=address)
            senders = _people(run, mail, "sender_address")
            for row in mail:
                sender = senders[row["sender_address"]]
                row["sender_harness"] = sender["harness"]
                row["sender_project"] = sender["project"]
            return Untold(mail, _ids(run(_ENDED_QUESTIONS, me=address)))

    def mark_told(
        self, address: str, told: Untold, *, deadline: float | None = None
    ) -> None:
        """Record that the address has been told of exactly this."""
        with self._transaction(deadline) as run:
            run(_MARK_ANNOUNCED, me=address, ids=_ids(told.mail))
            run(_MARK_TOLD, me=address, ids=told.ended_questions)

    def announce_again(self, address: str, *, deadline: float | None = None) -> None:
        """Have open mail told once more, to a session whose context lost it."""
        with self._transaction(deadline) as run:
            run(_ANNOUNCE_AGAIN, me=address)

    def read(self, address: str, message_id: str | None = None) -> Inbox:
        """Return unread mail in full, oldest first, or one message sent or received.

        The human may read any message by its id. One read holds under 32 KiB. This
        marks nothing: see `confirm_read`.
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

    def overview(self, address: str, *, closed_too: bool = False) -> Overview:
        """Return the mail this address sent or got, the human's being all there is."""
        with self._transaction() as run:
            run(_ONE_MOMENT)
            rows = run(_OVERVIEW, me=address, closed_too=closed_too)
            ended = _ids(run(_ENDED_QUESTIONS, me=address))
            people = _people(run, rows, *_BOTH_ENDS)
            return Overview(rows, people, ended_questions=ended)

    def deliveries(self, address: str, message_id: str) -> Overview:
        """Return one message, what became of it, and the ids of its answers."""
        with self._transaction() as run:
            run(_ONE_MOMENT)
            rows = run(_DELIVERIES, me=address, id=message_id)
            if not rows:
                raise RefusedError(Refusal.UNKNOWN_MESSAGE)
            answers = _ids(run(_ANSWERS, me=address, id=message_id))
            return Overview(rows, _people(run, rows, *_BOTH_ENDS), answers)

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

    def note_running(self, addresses: Collection[str], now: datetime) -> None:
        """Record that a program runs the conversation of each address."""
        with self._transaction() as run:
            run(_NOTE_RUNNING, addresses=list(addresses), now=now)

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


def _people(
    run: Run, rows: list[dict[str, Any]], *named: str
) -> dict[str, dict[str, Any]]:
    """Return the program and folder of the addresses in these columns."""
    addresses = {row[column] for row in rows for column in named}
    if not addresses:
        return {}
    return {row["address"]: row for row in run(_PEOPLE, addresses=list(addresses))}


def _reviewing(run: Run) -> set[str]:
    """Return the addresses that neither send nor get mail, being on a review."""
    return {row["address"] for row in run(_ON_REVIEW)}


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
    if message.sender not in _takes_mail(locked):
        raise RefusedError(Refusal.NO_SENDER)
    recipients = _who_gets_it(run, locked, message.audience, recipients)
    if message.wants_answer and HUMAN.address in recipients:
        raise RefusedError(Refusal.HUMAN_ASKED)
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


def _takes_mail(locked: list[dict[str, Any]]) -> set[str]:
    """Return those with a conversation that has not ended, and the human."""
    return {HUMAN.address} | {
        row["address"]
        for row in locked
        if row["conversation_id"] is not None and row["ended_at"] is None
    }


def _who_gets_it(
    run: Run, locked: list[dict[str, Any]], audience: str, recipients: list[str]
) -> list[str]:
    """Refuse one address that takes no mail, and leave such ones out of a group."""
    if audience == "one":
        _check_recipients(run, locked, recipients)
        return recipients
    able = _takes_mail(locked) - _reviewing(run)
    return [address for address in recipients if address in able]


def _check_recipients(
    run: Run, locked: list[dict[str, Any]], recipients: list[str]
) -> None:
    """Refuse a recipient that takes no mail."""
    ended = {row["address"] for row in locked if row["ended_at"] is not None}
    takes_mail, reviewing = _takes_mail(locked), _reviewing(run)
    for address in recipients:
        if address in ended:
            raise RefusedError(Refusal.RECIPIENT_ENDED, about=address)
        if address not in takes_mail:
            raise RefusedError(Refusal.UNKNOWN_ADDRESS, about=address)
        if address in reviewing:
            raise RefusedError(Refusal.ON_REVIEW, about=address)


def _closings(run: Run, address: str, message_id: str) -> dict[str, str | None]:
    """Return how each delivery closed, to the sender of the message or the human."""
    stored = run(_STORED, id=message_id)
    owners = {row["sender_address"] for row in stored} | {HUMAN.address}
    if not stored or address not in owners:
        raise RefusedError(Refusal.UNKNOWN_MESSAGE)
    return {row["recipient_address"]: closing(row) for row in stored}


def closing(row: Mapping[str, Any]) -> str | None:
    """Say `read` of a withdrawn question that was read: it may be acted on."""
    if row["close_reason"] == "withdrawn" and row["read_at"] is not None:
        return "read"
    return row["close_reason"]


def _answer(run: Run, message: NewMessage) -> bool:
    """Close the question that this message replies to, and say whether it was open."""
    if run(_CLOSE_QUESTION, reply_to=message.reply_to, me=message.sender):
        return True
    [question] = run(_QUESTION, reply_to=message.reply_to, me=message.sender)
    if question["wants_answer"] and question["withdrawn_reason"] is not None:
        raise RefusedError(Refusal.WITHDRAWN, question["withdrawn_reason"])
    return False
