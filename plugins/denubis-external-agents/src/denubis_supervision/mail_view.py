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

from denubis_supervision.mail_text import HUMAN, no_answer_comes

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from os import terminal_size

NARROWEST = 20
# The width of an address and a program with the two spaces behind each.
_BEFORE_FACTS = 23
# As many messages as a person may look through, and more than are often open.
MOST_LISTED = 50
READ = "supervision-ctl mail read"
_NOTHING = "No mail for you."
_SEND = 'supervision-ctl mail send {} --subject "..." --body "..."'
# Control and format characters, half of a surrogate pair, and the two separators.
_UNSEEN = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
# These two join letters and pictures, and neither hides nor moves anything.
_JOINERS = "\u200c\u200d"
_LAST_OF_FOUR_DIGITS = 0xFFFF
_DOING = {
    "idle": "idle",
    "running": "working",
    "waiting": "waiting for you",
    "not_running": "not running",
}
_GROUPS = {"project": "project ", "list": "list ", "all": "all sessions"}


def shown(
    command: str,
    asked: Mapping[str, Any],
    reply: Mapping[str, Any],
    *,
    size: terminal_size,
    now: datetime,
) -> str:
    """Show the reply to a command of mail. `asked` holds the command's parameters."""
    width = max(size.columns, NARROWEST)
    match command:
        case "mail":
            blocks = _overview(
                reply, width, size.lines, now, closed_too=bool(asked["closed_too"])
            )
        case "mail show":
            blocks = _opened(reply, width, now)
        case "mail sessions":
            blocks = _sessions(reply, width)
        case "mail send":
            blocks = [_sent(reply, width, wants_answer=bool(asked["wants_answer"]))]
        case "mail read":
            blocks = _read(reply, width, now, by_id=asked["message_id"] is not None)
        case "mail withdraw":
            blocks = [_withdrawn(reply, width)]
        case "mail list":
            blocks = _list(reply, width)
        case _:
            raise ValueError(f"there is no text for {command}")
    return "\n\n".join("\n".join(lines) for lines in blocks)


def refusal(message: str, *, width: int) -> str:
    return "\n".join(_fold(_visible(message), max(width, NARROWEST)))


def _overview(
    reply: Mapping[str, Any],
    width: int,
    height: int,
    now: datetime,
    *,
    closed_too: bool,
) -> list[list[str]]:
    first = _needed(reply["replies"], reply["no_answer"], width)
    messages = reply["messages"]
    closed = [message for message in messages if "closed_at" in message]
    count = _open_and_closed(len(messages) - len(closed), len(closed))
    if not messages:
        nothing = f"{count}."
        if first == [_NOTHING]:
            return [_fold(f"{_NOTHING} {nothing}", width)]
        return [[*first, nothing]]
    count += ", oldest first:" if len(messages) > 1 else ":"
    listed = _worth_listing(messages)
    lines = [line for message in listed for line in _entry(message, width, now)]
    blocks = [[*first, *_fold(count, width)], lines]
    if left := len(messages) - len(listed):
        every = f"supervision-ctl mail{' --all' if closed_too else ''} --json"
        words = f"{left} {'is' if left == 1 else 'are'} not shown. See all with:"
        blocks.append(_command(words, every, width))
    write = _SEND.format("--to ADDRESS")
    blocks.append(
        [
            *_command("Read one: ", "supervision-ctl mail show MESSAGE_ID", width),
            *_command("Write:    ", write, width),
        ]
    )
    # Between two blocks stands an empty line. What the human needs has scrolled away.
    if sum(len(lines) + 1 for lines in blocks) > height:
        blocks.append(first)
    return blocks


def _needed(replies: int, no_answer: int, width: int) -> list[str]:
    """Say in one line, which may be all that is read, what needs the human."""
    questions = f"{no_answer} question{'' if no_answer == 1 else 's'}"
    if replies and no_answer:
        words = f"{_replies(replies)}, and {questions} will get no answer:"
        return _command(words, READ, width)
    if replies:
        what = "it" if replies == 1 else "them"
        return _command(f"{_replies(replies)}. Read {what} with:", READ, width)
    if no_answer:
        return _command(f"{questions} of yours will get no answer. See:", READ, width)
    return [_NOTHING]


def _open_and_closed(still_open: int, closed: int) -> str:
    noun = "message" if still_open == 1 else "messages"
    count = f"{still_open or 'No'} open {noun}"
    return f"{count} and {closed} closed" if closed else count


def _worth_listing(messages: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Choose the open ones, the oldest first, and then the latest of the closed."""
    still_open = [message for message in messages if "closed_at" not in message]
    closed = [message for message in messages if "closed_at" in message]
    room = max(0, MOST_LISTED - len(still_open))
    chosen = still_open[:MOST_LISTED] + closed[max(0, len(closed) - room) :]
    names = {message["message_id"] for message in chosen}
    return [message for message in messages if message["message_id"] in names]


def _entry(message: Mapping[str, Any], width: int, now: datetime) -> list[str]:
    to, by = message["to"], None
    if "group" in to and "closed_at" not in message:
        by = (to["unread"], to["recipients"])
    name = _heading(message, message["state"], by, now)
    if width - len(name) - 2 < NARROWEST:
        first = [*_fold(name, width), _cut("  ", message["subject"], width)]
    else:
        first = [_cut(f"{name}  ", message["subject"], width)]
    if "group" in to:
        recipient = _hanging("  to    ", _group_now(to), width)
    else:
        recipient = _person(to, "  to    ", width)
    return [*first, *_person(message["from"], "  from  ", width), *recipient]


def _heading(
    message: Mapping[str, Any], state: str, by: tuple[int, int] | None, now: datetime
) -> str:
    """Say how a message stands, `by` how many of a group, and how old it is."""
    if by is not None:
        state += f" by {by[0]} of {by[1]}"
    return f"{message['message_id']}  {state}, {_age(message['sent_at'], now)}"


def _group_now(to: Mapping[str, Any]) -> str:
    """Name a group, and count what those are doing that have not read its message."""
    kind, _, name = to["group"].partition(":")
    called = _GROUPS[kind] + _visible(Path(name).name or name)
    counts = [
        f"{to['doing'][key]} {_DOING[key]}" for key in _DOING if key in to["doing"]
    ]
    return f"{called}: {', '.join(counts)}" if counts else called


def _opened(reply: Mapping[str, Any], width: int, now: datetime) -> list[list[str]]:
    """Show a message in full, with what became of it."""
    message, rows = reply["message"], reply["to"]
    still_open = [row for row in rows if row["closed_at"] is None]
    unread = [row for row in still_open if row["read_at"] is None]
    state, by = reply["state"], None
    if "group" in reply and still_open:
        by = (len(unread), len(rows))
    if "withdrawn" in message and state != "withdrawn":
        state += ", then withdrawn"
    facts = [
        *_fold(_heading(message, state, by, now), width),
        *_labelled("Subject", message["subject"], width),
        *_person(reply["from"], "From     ", width),
        *_deliveries(reply, width, now),
    ]
    if "answers" in reply:
        facts += _labelled("Answer", ", ".join(reply["answers"]), width)
    facts += _links(message, width)
    blocks = [facts]
    if body := _body(message["body"], width):
        blocks.append(body)
    if any(row["address"] == HUMAN.address for row in unread):
        read = f"{READ} {message['message_id']}"
        blocks.append(_command("Unread. Mark it as read with:", read, width))
    return blocks


def _deliveries(reply: Mapping[str, Any], width: int, now: datetime) -> list[str]:
    label, below, lines = "To       ", " " * 9, []
    if "group" in reply:
        lines = _hanging(label, _group(reply["group"]), width)
        # The times of each then stand a little further in than the names.
        label, below = below, " " * 11
    for row in reply["to"]:
        lines += _person(row, label, width)
        if times := _times(row, now):
            lines += _hanging(below, times, width)
        label = " " * 9
    return lines


def _group(to: str) -> str:
    """Name a group in full, as it stands in one message."""
    kind, _, name = to.partition(":")
    return _GROUPS[kind] + _visible(name)


def _times(row: Mapping[str, Any], now: datetime) -> str:
    """Say when a recipient was told, and what it did. Nobody tells the human."""
    told, read, closed = row["told_at"], row["read_at"], row["closed_at"]
    said = []
    if row["address"] != HUMAN.address:
        if told is not None:
            said.append(f"told {_moment(told, now)}")
        else:
            said.append("not told yet" if closed is None else "never told")
    if read is not None:
        said.append(f"read {_moment(read, now)}")
    # What was only read closed at that moment, and later only by a withdrawal.
    if closed is not None and (row["close_reason"] != "read" or closed != read):
        how = "withdrawn" if row["close_reason"] == "read" else row["close_reason"]
        said.append(f"{how} {_moment(closed, now)}")
    return ", ".join(said)


def _sessions(reply: Mapping[str, Any], width: int) -> list[list[str]]:
    lines, lists = [], []
    here = {row["address"] for row in reply["sessions"]}
    for name, members in reply["lists"].items():
        said = [
            each if each in here else f"{each} (takes no mail now)" for each in members
        ]
        lists += _hanging(f"  {name}: ", ", ".join(said), width)
    lists = [["Lists, each written to with --to list:NAME", *lists]] if lists else []
    if not here:
        return [["No session that takes mail is running."], *lists]
    for row in reply["sessions"]:
        more = () if row["can_wake"] else ("cannot be woken",)
        lines += _person(row | {"doing": row["state"]}, "", width, *more)
        if "title" in row:
            lines.append(_cut(" " * _BEFORE_FACTS, row["title"], width))
    write = _SEND.format("--to ADDRESS")
    return [lines, *lists, ["Write with:", f"  {write}"]]


def _list(reply: Mapping[str, Any], width: int) -> list[list[str]]:
    name, members = reply["name"], reply["members"]
    if not members:
        return [_fold(f"{name}: no members, so the list is gone.", width)]
    count = f"{len(members)} member{'' if len(members) == 1 else 's'}"
    lines = [line for each in members for line in _person(each, "", width)]
    write = _SEND.format(f"--to list:{name}")
    return [[*_fold(f"{name}: {count}", width), *lines], ["Write with:", f"  {write}"]]


def _person(who: Mapping[str, Any], label: str, width: int, *more: str) -> list[str]:
    """Name a session, and say where it is and what it is doing, or name the human."""
    if who["address"] == HUMAN.address:
        return [f"{label}{_name(who['address'])}"]
    facts = []
    if "project" in who:
        facts.append(_visible(Path(who["project"]).name or who["project"]))
    if "window" in who:
        facts.append(_visible(who["window"]))
    if (doing := who.get("doing")) in _DOING:
        facts.append(_DOING[doing])
    name = f"{label}{who['address']}  {who['program']:<6}"
    if not (facts := [*facts, *more]):
        return [name.rstrip()]
    return _hanging(f"{name}  ", ", ".join(facts), width)


def _sent(reply: Mapping[str, Any], width: int, *, wants_answer: bool) -> list[str]:
    if "later" in reply["recipients"]:
        return _sent_to_group(reply, width)
    [(address, how)] = reply["recipients"].items()
    told = "being told now" if how == "waking" else "told when it next stops or starts"
    lines = _fold(f"Sent {reply['message_id']}. {address} is {told}.", width)
    if wants_answer:
        lines += _command("See its answer with:", READ, width)
    return lines


def _sent_to_group(reply: Mapping[str, Any], width: int) -> list[str]:
    count = reply["recipients"]["later"]
    whom, each = ("1 session", "It") if count == 1 else (f"{count} sessions", "Each")
    told = f"{each} is told when it next stops or starts."
    lines = _fold(f"Sent {reply['message_id']} to {whom}. {told}", width)
    if missed := ", ".join(reply.get("not_sent_to", ())):
        lines += _fold(f"Not sent to {missed}: not running, or on a review.", width)
    return lines


def _read(
    reply: Mapping[str, Any], width: int, now: datetime, *, by_id: bool
) -> list[list[str]]:
    messages = reply["messages"]
    blocks = [] if by_id else [_news(reply, width)]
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


def _news(reply: Mapping[str, Any], width: int) -> list[str]:
    """Count the replies, and name the questions that get none: that is said once."""
    ended = map(no_answer_comes, reply.get("no_answer", ()))
    lines = [line for said in ended for line in _fold(said, width)]
    if lines and not reply["messages"]:
        return lines
    return [*_fold(f"{_replies(len(reply['messages']))}.", width), *lines]


def _replies(count: int) -> str:
    return f"{count or 'No'} {'reply' if count == 1 else 'replies'} for you"


def _message(message: Mapping[str, Any], width: int, now: datetime) -> list[list[str]]:
    """Show a message in two blocks: what the service says of it, and its body."""
    first = f"{message['message_id']}  {_moment(message['sent_at'], now)}"
    if "withdrawn" in message:
        first += ", withdrawn"
    facts = [
        *_fold(first, width),
        *_labelled("Subject", message["subject"], width),
        *_labelled("From", _name(message["from"]), width),
    ]
    if "to" in message:
        facts += _hanging("To       ", _group(message["to"]), width)
    facts += _links(message, width)
    body = _body(message["body"], width)
    return [facts, body] if body else [facts]


def _links(message: Mapping[str, Any], width: int) -> list[str]:
    """Say what a message answers, and why it was withdrawn."""
    lines = []
    if "reply_to" in message:
        lines += _labelled("Answers", message["reply_to"], width)
    if "withdrawn" in message:
        lines += _labelled("Reason", message["withdrawn"], width)
    return lines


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


def _age(written: str, now: datetime) -> str:
    minutes = int((now - datetime.fromisoformat(written)).total_seconds() // 60)
    hours, days = minutes // 60, minutes // (24 * 60)
    if minutes < 1:
        return "just now"
    return f"{days} d" if days else f"{hours} h" if hours else f"{minutes} min"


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
    if len(line) <= width:
        return [line]
    return [*_fold(words.rstrip(), width), f"  {command}"]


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
