"""What becomes of a message: rows of the record as the reply that shows them.

`mail` and `mail show` both ask `state`, so that they cannot say two things of one
message. It sees only the deliveries that the caller may see: a session that has read
its copy of a group message is done with it, and its sender is not.
"""

from __future__ import annotations

from collections import Counter
from itertools import groupby
from operator import itemgetter
from typing import TYPE_CHECKING, Any

from denubis_supervision.mail_store import closing
from denubis_supervision.mail_text import HUMAN

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type Rows = Sequence[Mapping[str, Any]]
type People = Mapping[str, Mapping[str, Any]]

# Of a group message that closed in several ways, the first of these is said.
_CLOSINGS = ("withdrawn", "answered", "read", "ended")


def state(deliveries: Rows) -> str:
    """Say how a message stands, from its deliveries, each with its message's fields."""
    still_open = [row for row in deliveries if row["closed_at"] is None]
    if not still_open:
        closings = {closing(row) for row in deliveries}
        return next(said for said in _CLOSINGS if said in closings)
    asks = still_open[0]["wants_answer"]
    if any(row["read_at"] is None for row in still_open):
        return "unread question" if asks else "unread"
    return "unanswered question"


def entries(rows: Rows, people: People, reader: str) -> list[dict[str, Any]]:
    """Make one entry of each message, whose rows stand together."""
    messages = groupby(rows, key=itemgetter("message_id"))
    return [_entry(list(found), people, reader) for _message_id, found in messages]


def _entry(rows: Rows, people: People, reader: str) -> dict[str, Any]:
    message = rows[0]
    entry = {
        "message_id": message["message_id"],
        "sent_at": message["sent_at"],
        "subject": message["subject"],
        "state": state(rows),
        "from": sender(message, people),
        "to": _recipients(rows, people, reader),
    }
    if all(row["closed_at"] is not None for row in rows):
        entry["closed_at"] = max(row["closed_at"] for row in rows)
    return entry


def _recipients(rows: Rows, people: People, reader: str) -> dict[str, Any]:
    name = group(rows[0])
    if name is None:
        return _recipient(rows[0], people)
    if reader not in {HUMAN.address, rows[0]["sender_address"]}:
        # Its one delivery says nothing of how many there are.
        return {"group": name}
    recipients = [_recipient(row, people) for row in rows]
    unread = [
        row for row in rows if row["closed_at"] is None and row["read_at"] is None
    ]
    return {
        "group": name,
        "recipients": len(rows),
        "unread": len(unread),
        "doing": dict(Counter(row["doing"] for row in recipients if "doing" in row)),
    }


def deliveries(rows: Rows, people: People) -> list[dict[str, Any]]:
    """Show each recipient of one message, with the times of its delivery."""
    return [
        _recipient(row, people)
        | {
            "told_at": row["announced_at"],
            "read_at": row["read_at"],
            "closed_at": row["closed_at"],
            "close_reason": closing(row),
        }
        for row in rows
    ]


def group(message: Mapping[str, Any]) -> str | None:
    """Name the group that a message went to, as its sender would write it."""
    if message["audience"] == "one":
        return None
    if message["audience_name"] is None:
        return message["audience"]
    return f"{message['audience']}:{message['audience_name']}"


def sender(message: Mapping[str, Any], people: People) -> dict[str, Any]:
    return _without_doing(people[message["sender_address"]])


def _recipient(row: Mapping[str, Any], people: People) -> dict[str, Any]:
    person = people[row["recipient_address"]]
    return dict(person) if row["closed_at"] is None else _without_doing(person)


def _without_doing(person: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in person.items() if key != "doing"}


def awaited(rows: Rows) -> list[str]:
    """Return the sessions that open mail waits for, each once."""
    waits = {row["recipient_address"] for row in rows if row["closed_at"] is None}
    return sorted(waits - {HUMAN.address})
