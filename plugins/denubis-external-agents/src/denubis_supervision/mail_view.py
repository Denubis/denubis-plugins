"""Mail as text for the human in a terminal. Only this module makes lines.

What a sender wrote cannot move the cursor, hide text or look like the service's own
words: characters that could are shown by their number, and every line of a body
begins with `|`. A command is never broken, so that it can be copied.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.mail_text import HUMAN

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

NARROWEST = 20
# The width of an address and a program with the two spaces behind each.
_BEFORE_FACTS = 23
READ = "supervision-ctl mail read"
_SEND = 'supervision-ctl mail send {} --subject "..." --body "..."'
# Control and format characters, half of a surrogate pair, and the two separators.
_UNSEEN = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
# These two join letters and pictures, and neither hides nor moves anything.
_JOINERS = "\u200c\u200d"
_LAST_OF_FOUR_DIGITS = 0xFFFF
_DOING = {
    "idle": ["idle"],
    "running": ["working"],
    "waiting": ["waiting for the human"],
}


def shown(
    command: str,
    asked: Mapping[str, Any],
    reply: Mapping[str, Any],
    *,
    width: int,
    now: datetime,
) -> str:
    """Show the reply to a command of mail. `asked` holds the command's parameters."""
    width = max(width, NARROWEST)
    match command:
        case "mail sessions":
            blocks = _sessions(reply, width)
        case "mail send":
            blocks = [_sent(reply, width, wants_answer=bool(asked["wants_answer"]))]
        case "mail read":
            blocks = _read(reply, width, now, by_id=asked["message_id"] is not None)
        case "mail withdraw":
            blocks = [_withdrawn(reply, width)]
        case _:
            raise ValueError(f"there is no text for {command}")
    return "\n\n".join("\n".join(lines) for lines in blocks)


def refusal(message: str, *, width: int) -> str:
    return "\n".join(_fold(_visible(message), max(width, NARROWEST)))


def _sessions(reply: Mapping[str, Any], width: int) -> list[list[str]]:
    if not reply["sessions"]:
        return [["No session that takes mail is running."]]
    lines = []
    for row in reply["sessions"]:
        doing = [*_DOING.get(row["state"], [])]
        if not row["can_wake"]:
            doing.append("cannot be woken")
        lines += _session(row, doing, width)
        if "title" in row:
            lines.append(_cut(" " * _BEFORE_FACTS, row["title"], width))
    write = _SEND.format("--to ADDRESS")
    return [lines, ["Write with:", f"  {write}"]]


def _session(
    row: Mapping[str, Any], doing: Sequence[str], width: int, *, first: str = ""
) -> list[str]:
    """Name a session, and say where it is and what it is doing."""
    facts = [_visible(row[key]) for key in ("window",) if key in row]
    if "project" in row:
        facts.insert(0, _visible(Path(row["project"]).name or row["project"]))
    who = f"{first}{row['address']}  {row['program']:<6}  "
    return _hanging(who, ", ".join([*facts, *doing]), width)


def _sent(reply: Mapping[str, Any], width: int, *, wants_answer: bool) -> list[str]:
    [(address, how)] = reply["recipients"].items()
    told = "being told now" if how == "waking" else "told when it next stops or starts"
    lines = _fold(f"Sent {reply['message_id']}. {address} is {told}.", width)
    if wants_answer:
        lines += _command("See its answer with:", READ, width)
    return lines


def _read(
    reply: Mapping[str, Any], width: int, now: datetime, *, by_id: bool
) -> list[list[str]]:
    messages = reply["messages"]
    blocks = [] if by_id else [_fold(_count(len(messages)), width)]
    for message in messages:
        blocks += _message(message, width, now)
    if messages and not by_id:
        which = messages[0]["message_id"] if len(messages) == 1 else "MESSAGE_ID"
        reply_to = _SEND.format(f"--reply-to {which}")
        blocks.append(["Reply with:", f"  {reply_to}"])
    if left := reply["left"]:
        what = "it" if left == 1 else "them"
        words = f"{left} more unread. Read {what} with:"
        blocks.append(_command(words, READ, width))
    return blocks


def _count(replies: int) -> str:
    match replies:
        case 0:
            return "No replies for you."
        case 1:
            return "1 reply for you."
    return f"{replies} replies for you."


def _message(message: Mapping[str, Any], width: int, now: datetime) -> list[list[str]]:
    """Show a message in two blocks: what the service says of it, and its body."""
    withdrawn = message.get("withdrawn")
    first = f"{message['message_id']}  {_moment(message['sent_at'], now)}"
    if withdrawn is not None:
        first += ", withdrawn"
    facts = [
        *_fold(first, width),
        *_labelled("Subject", message["subject"], width),
        *_labelled("From", _name(message["from"]), width),
    ]
    if "reply_to" in message:
        facts += _labelled("Answers", message["reply_to"], width)
    if withdrawn is not None:
        facts += _labelled("Reason", withdrawn, width)
    body = _body(message["body"], width)
    return [facts, body] if body else [facts]


def _withdrawn(reply: Mapping[str, Any], width: int) -> list[str]:
    message = reply["message"]
    closed: dict[str, list[str]] = {}
    for address, reason in reply["recipients"].items():
        closed.setdefault(reason, []).append(address)
    said = [f"Withdrawn: {message['message_id']}."]
    said += [
        f"Already {reason} by {_which(closed[reason])}."
        for reason in ("read", "answered")
        if reason in closed
    ]
    if "ended" in closed:
        said.append(f"The conversation of {_which(closed['ended'])} had ended.")
    if message["from"] != HUMAN.address:
        said.append(f"Its sender is not told: {message['from']}.")
    return _fold(" ".join(said), width)


def _which(addresses: Sequence[str]) -> str:
    return addresses[0] if len(addresses) == 1 else str(len(addresses))


def _name(address: str) -> str:
    return "you" if address == HUMAN.address else address


def _moment(written: str, now: datetime) -> str:
    """Say when, in local time, with the day if that was not today."""
    then, here = datetime.fromisoformat(written).astimezone(), now.astimezone()
    if then.date() == here.date():
        return f"{then:%H:%M}"
    year = "" if then.year == here.year else f" {then.year}"
    return f"{then.day} {then:%b}{year} {then:%H:%M}"


def _command(words: str, command: str, width: int) -> list[str]:
    """Put a command behind its words, or whole on a line of its own."""
    line = f"{words} {command}"
    return [line] if len(line) <= width else [*_fold(words, width), f"  {command}"]


def _labelled(label: str, text: str, width: int) -> list[str]:
    return _hanging(f"{label:<9}", _visible(text), width)


def _hanging(first: str, text: str, width: int) -> list[str]:
    lines = _fold(text, max(width - len(first), NARROWEST // 2))
    return [
        (first if number == 0 else " " * len(first)) + line
        for number, line in enumerate(lines)
    ]


def _cut(first: str, text: str, width: int) -> str:
    """Put what fits of a text on one line, and say if that is not all."""
    text, left = _visible(text), max(width - len(first), NARROWEST // 2)
    if (fits := _fitting(text, left)) < len(text):
        fits = _fitting(text, left - 1)
        return f"{first}{text[:fits].rstrip(' ')}\u2026"
    return first + text


def _body(text: str, width: int) -> list[str]:
    text = text.rstrip("\r\n")
    written = re.split(r"\r\n|\n", text) if text else []
    return [
        f"| {part}".rstrip()
        for line in written
        for part in _fold(_visible(line), width - 2)
    ]


def _visible(text: str) -> str:
    """Show by its number each character that is not seen, or that moves others."""
    return "".join(map(_visible_character, text.expandtabs(4)))


def _visible_character(char: str) -> str:
    if unicodedata.category(char) not in _UNSEEN or char in _JOINERS:
        return char
    number = ord(char)
    if number <= _LAST_OF_FOUR_DIGITS:
        return f"\\u{number:04x}"
    return f"\\U{number:08x}"


def _fold(text: str, width: int) -> list[str]:
    """Break a line where it is full, at a space if one word does not fill it."""
    lines = []
    while (fits := _fitting(text, width)) < len(text):
        space = text.rfind(" ", 0, fits + 1)
        cut = space if text[: max(space, 0)].strip() else fits
        lines.append(text[:cut].rstrip(" "))
        text = text[cut:].lstrip(" ")
    return [*lines, text]


def _fitting(text: str, width: int) -> int:
    """Return how many characters fit, and at least one."""
    columns = 0
    for number, char in enumerate(text):
        columns += _columns(char)
        if columns > width and number:
            return number
    return len(text)


def _columns(char: str) -> int:
    if char in _JOINERS or unicodedata.category(char) in {"Mn", "Me"}:
        return 0
    return 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1
