"""Mail for the session that asks, and the pings that tell a session of its mail.

What a sender wrote reaches its reader in fields of its own, unchanged. The service's
own words stand beside it, in fields that no sender can fill.
"""

from __future__ import annotations

import threading
from concurrent.futures import Future, wait
from dataclasses import dataclass, field, replace
from itertools import chain, groupby
from operator import itemgetter
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from denubis_supervision import mail_groups, mail_overview, mail_text
from denubis_supervision.adapters.base import reported_state, safe_adapter_query
from denubis_supervision.delivery import Telling
from denubis_supervision.mail_store import NewMessage, Refusal, RefusedError, Untold
from denubis_supervision.processes import still_running
from denubis_supervision.protocol import ErrorCode, ProtocolError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from denubis_supervision.mail_store import MailStore
    from denubis_supervision.tmux import PanePlace

STATES = frozenset({"running", "idle", "waiting"})
ANSWER_SECONDS = 2.0
# Antigravity's answer holds no state, and each question starts a process of its own
# without a time limit.
_SAY_THEIR_STATE = frozenset({"claude", "codex"})
_REFUSED = {
    Refusal.NO_SENDER: mail_text.NO_ADDRESS,
    Refusal.RECIPIENT_ENDED: mail_text.ENDED,
    Refusal.ON_REVIEW: mail_text.ON_REVIEW,
    Refusal.ID_IN_USE: mail_text.ID_IN_USE,
    Refusal.HUMAN_ASKED: mail_text.HUMAN_ASKED,
}


@dataclass(frozen=True)
class _Ping:
    """What one registration is to be told, as the record held it a moment ago."""

    session: dict[str, Any]
    # Exactly what the text counts and names, and so what is marked.
    told: Untold
    # The message to name. None has the open mail counted, as a reminder does.
    first: dict[str, Any] | None = field(repr=False)

    @property
    def key(self) -> str:
        if self.first is not None:
            return self.first["message_id"]
        if self.told.mail:
            return self.told.mail[0]["message_id"]
        return self.told.ended_questions[0]

    @property
    def text(self) -> str:
        lines = [mail_text.no_answer(asked) for asked in self.told.ended_questions]
        if self.told.mail:
            lines.insert(0, self._of_mail())
        return "\n".join(lines)

    def _of_mail(self) -> str:
        reader, unread = self.session["harness"], len(_unread(self.told.mail))
        if self.first is not None:
            return mail_text.new_mail(unread, _notice(self.first), reader=reader)
        unanswered = len(self.told.mail) - unread
        return mail_text.waiting_mail(unread, unanswered, reader=reader) or ""

    @property
    def telling(self) -> Telling:
        return Telling(self.text, self.text, self)


@dataclass(kw_only=True, eq=False)
class MailSource:
    """Tell a session of its mail, and that no answer will come to a question.

    At a stop it hears of quiet mail too. That turn's own stop then has nothing to tell,
    since what was told is marked: so neither one session nor two go round in circles.

    Mail belongs to an address and a push goes to a pane, so of the panes that have
    one conversation open only one is told. `can_wake` asks about a registration, and
    `notify` has its receiver look for what waits, or every receiver for None.
    """

    store: MailStore
    adapters: Mapping[str, Any]
    can_wake: Callable[[Mapping[str, Any]], bool]
    notify: Callable[[str | None], None]
    read_errors: tuple[type[Exception], ...]

    def panes(self, registrations: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """Of the panes with one conversation, choose the one that a ping goes to.

        That is the one seen last that can be woken, or just the one seen last.
        """
        by_address = groupby(still_running(registrations), key=itemgetter("address"))
        same = [list(rows) for _address, rows in by_address]
        return [next(filter(self.can_wake, rows), rows[0]) for rows in same]

    def ping(self, addresses: Sequence[str]) -> set[str]:
        """Have these told of what waits. Return the ones that a ping can reach.

        What there is to tell is stored already, so whoever stored it gets no error
        from here. If the look for a pane fails, every session is looked at later.
        """
        try:
            reached = self._reached(addresses)
        except self.read_errors:
            self.notify(None)
            return set()
        for pane in reached.values():
            self.notify(pane["presence_id"])
        return set(reached)

    def waiting(self, owner: str) -> dict[str, _Ping]:
        ping = self._mine(owner)
        return {} if ping is None else {ping.key: ping}

    def outstanding(self, owner: str) -> set[str]:
        ping = self._look(owner)
        return set() if ping is None else {ping.key}

    def prepare(self, owner: str, item: _Ping) -> Telling | Literal["skip"]:
        """Word what waits now: `item` may have been read, or more have come."""
        del item
        ping = self._mine(owner)
        return "skip" if ping is None else ping.telling

    def push(self, presence: dict[str, Any], telling: Telling) -> Any:
        """Push to the conversation whose mail this is, whatever its pane shows now."""
        del presence
        session = telling.told.session
        adapter = self.adapters[session["harness"]]
        # Only Codex has `wake_alone`: one of its servers can hold two conversations.
        wake = getattr(adapter, "wake_alone", adapter.wake)
        return wake(session, pointer=telling.text)

    def taken(self, owner: str, told: _Ping, deadline: float | None) -> None:
        del owner
        self.store.mark_told(told.session["address"], told.told, deadline=deadline)

    def at_stop(self, owner: str, deadline: float) -> tuple[str, Telling] | None:
        ping = self._look(owner, quiet=True, deadline=deadline)
        return None if ping is None else (ping.key, ping.telling)

    def at_start(self, owner: str, deadline: float) -> tuple[str, Telling] | None:
        """Count the open mail. The next stop tells of questions that have ended."""
        found = self._open(owner, deadline)
        if found is None or not found[1].mail:
            return None
        session, untold = found
        ping = _Ping(session, Untold(untold.mail, []), None)
        return ping.key, ping.telling

    def tell_again(self, owner: str, deadline: float | None) -> None:
        if session := self._session(owner, deadline):
            self.store.announce_again(session["address"], deadline=deadline)

    def _look(
        self, owner: str, *, quiet: bool = False, deadline: float | None = None
    ) -> _Ping | None:
        """Return what there is to tell. A push leaves `quiet` mail for something else.

        A message that was read and not announced is a question whose text the session
        may have lost. It has no news to name, so the open mail is counted.
        """
        found = self._open(owner, deadline)
        if found is None:
            return None
        session, untold = found
        untold_mail = [row for row in untold.mail if row["announced_at"] is None]
        new = _unread(untold_mail)
        told = untold_mail if quiet else [row for row in new if row["wakes"]]
        if not untold.ended_questions and not told:
            return None
        if len(new) < len(untold_mail):
            return _Ping(session, untold, None)
        unread = _unread(untold.mail) if new else []
        return _Ping(
            session, Untold(unread, untold.ended_questions), new[0] if new else None
        )

    def _open(
        self, owner: str, deadline: float | None
    ) -> tuple[dict[str, Any], Untold] | None:
        session = self._session(owner, deadline)
        if session is None:
            return None
        return session, self.store.untold(session["address"], deadline=deadline)

    def _session(self, owner: str, deadline: float | None) -> dict[str, Any] | None:
        try:
            return self.store.session(owner, deadline=deadline)
        except RefusedError:
            return None

    def _mine(self, owner: str) -> _Ping | None:
        """Look, and leave it to the pane that is told for this address."""
        ping = self._look(owner)
        if ping is None:
            return None
        pane = self._reached([ping.session["address"]]).get(ping.session["address"])
        if pane is None:
            return None
        if pane["presence_id"] != owner:
            self.notify(pane["presence_id"])
            return None
        return ping

    def _reached(self, addresses: Sequence[str]) -> dict[str, dict[str, Any]]:
        found = chain.from_iterable(self.store.running_at(addresses).values())
        return {row["address"]: row for row in self.panes(found) if self.can_wake(row)}


def _unread(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if row["read_at"] is None]


def _open_for(address: str, rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the deliveries to this address that are open."""
    return [
        row
        for row in rows
        if row["recipient_address"] == address and row["closed_at"] is None
    ]


def _notice(row: Mapping[str, Any]) -> mail_text.Notice:
    project = row["sender_project"]
    sender = mail_text.Sender(
        row["sender_address"],
        row["sender_harness"],
        None if project is None else Path(project).name,
    )
    return mail_text.Notice(
        row["message_id"], sender, row["subject"], row["wants_answer"]
    )


@dataclass(kw_only=True, eq=False)
class Mail:
    """Answer the requests of mail."""

    store: MailStore
    adapters: Mapping[str, Any]
    source: MailSource
    # Where the panes are, by the PID of their tmux server and their id.
    places: Callable[[], Mapping[tuple[int, str], PanePlace]]

    def sessions(self, caller_presence_id: str | None) -> dict[str, Any]:
        """List the sessions that take mail and whose program still runs."""
        me = self._caller(caller_presence_id)
        listed = self._running()
        places = self.places()
        return {
            "address": me["address"],
            "sessions": [
                {
                    "address": row["address"],
                    "program": row["harness"],
                    "project": row["project_realpath"],
                    **_seen(row, places),
                    "can_wake": self.source.can_wake(row),
                    "state": state,
                }
                for row, state in zip(listed, self._states(listed), strict=True)
            ],
            "lists": self.store.lists(),
        }

    def _running(self) -> list[dict[str, Any]]:
        """Return each session that takes mail, once, in the pane a ping goes to."""
        return self.source.panes(self.store.sessions())

    def send(
        self, params: dict[str, Any], *, caller_presence_id: str | None
    ) -> dict[str, Any]:
        """Store a message once, and say which recipients are pinged.

        To a group nobody is, and how many get it is said in place of who.
        """
        me = self._caller(caller_presence_id)
        to, reply_to = params.get("to"), params.get("reply_to")
        message = NewMessage(
            message_id=params["message_id"],
            sender=me["address"],
            to=() if to is None else (to,),
            reply_to=reply_to,
            subject=params["subject"],
            body=params["body"],
            wants_answer=params.get("wants_answer") or False,
            wakes=params.get("wake"),
        )
        asked = _check(message)
        if asked is not None:
            return self._send_to_group(message, asked, me)
        try:
            sent = self.store.send(message)
        except RefusedError as refused:
            raise _refused(refused, to or reply_to) from None
        waking = self.source.ping(sent.recipients) if sent.wakes else set()
        return {
            "message_id": message.message_id,
            "recipients": {
                address: "waking" if address in waking else "later"
                for address in sent.recipients
            },
        }

    def _send_to_group(
        self, message: NewMessage, asked: tuple[str, str], me: Mapping[str, Any]
    ) -> dict[str, Any]:
        lists = self.store.lists() if asked[0] == "list" else {}
        group = mail_groups.find(asked, me, self._running(), lists)
        message = replace(
            message,
            to=group.sessions,
            audience=group.audience,
            audience_name=group.name,
        )
        try:
            recipients = self.store.send(message).recipients
        except RefusedError as refused:
            raise _refused(refused, None) from None
        if not recipients:
            if group.audience == "list" and not group.members:
                raise _refused(RefusedError(Refusal.UNKNOWN_LIST), group.name)
            raise ProtocolError(ErrorCode.REFUSED, mail_text.NOBODY)
        reply: dict[str, Any] = {"message_id": message.message_id}
        reply["recipients"] = {"later": len(recipients)}
        got_it = {*recipients, me["address"]}
        if missed := [each for each in group.members if each not in got_it]:
            reply["not_sent_to"] = missed
        return reply

    def change_list(
        self,
        *,
        name: str,
        add: list[str] | None = None,
        remove: list[str] | None = None,
        caller_presence_id: str | None,
    ) -> dict[str, Any]:
        """Change a list, if there is something to change, and show its members."""
        self._caller(caller_presence_id)
        mail_text.check_list_name(name)
        adding = set(add or ())
        if mail_text.HUMAN.address in adding:
            text = mail_text.list_unchanged(mail_text.HUMAN.address, mail_text.TO_HUMAN)
            raise ProtocolError(ErrorCode.REFUSED, text)
        try:
            found = self.store.change_list(name, adding, remove or ())
        except RefusedError as refused:
            if refused.about is None:
                raise _refused(refused, name) from None
            why = refusal_text(refused.refusal, refused.about, "")
            text = mail_text.list_unchanged(refused.about, why)
            raise ProtocolError(ErrorCode.REFUSED, text) from None
        people = self._people(found, list(found))
        return {"name": name, "members": [people[address] for address in found]}

    def read(
        self, *, message_id: str | None = None, caller_presence_id: str | None
    ) -> dict[str, Any]:
        """Return the unread mail, or one message. Nothing is marked as read.

        A session is told by a ping that a question will get no answer. No ping goes
        to the human, so they are told here.
        """
        me = self._caller(caller_presence_id)
        found = self._read(me, message_id)
        if message_id is None and me["address"] == mail_text.HUMAN.address:
            found["no_answer"] = self.store.untold(me["address"]).ended_questions
        return found

    def confirm(
        self,
        *,
        message_ids: list[str],
        no_answer: list[str] | None = None,
        caller_presence_id: str | None,
    ) -> dict[str, Any]:
        """Mark what the caller's client now holds: mail, and what gets no answer."""
        me = self._caller(caller_presence_id)
        confirmed = self.store.confirm_read(me["address"], message_ids)
        if no_answer:
            self.store.mark_told(me["address"], Untold([], no_answer))
        return {"confirmed": confirmed}

    def overview(
        self, *, closed_too: bool = False, caller_presence_id: str | None
    ) -> dict[str, Any]:
        """List the open mail that the caller may see, oldest first, and mark nothing.

        The human is also told how much of it waits for them. Mail goes on changing
        while the programs are asked what they do, so what is counted is the list.
        """
        address = self._caller(caller_presence_id)["address"]
        found = self.store.overview(address, closed_too=closed_too)
        people = self._people(found.people, mail_overview.awaited(found.rows))
        listed = mail_overview.entries(found.rows, people, address)
        reply: dict[str, Any] = {"messages": listed}
        if address == mail_text.HUMAN.address:
            reply["replies"] = len(_unread(_open_for(address, found.rows)))
            reply["no_answer"] = len(found.ended_questions)
        return reply

    def show(
        self, *, message_id: str, caller_presence_id: str | None
    ) -> dict[str, Any]:
        """Show one message with what became of it, and mark nothing."""
        me = self._caller(caller_presence_id)
        try:
            found = self.store.deliveries(me["address"], message_id)
        except RefusedError as refused:
            raise _refused(refused, message_id) from None
        mine = _open_for(me["address"], found.rows)
        to_answer = [row["message_id"] for row in mine if row["wants_answer"]]
        people = self._people(found.people, mail_overview.awaited(found.rows))
        shown = {
            "message": _shown(found.rows[0], to_answer, reader=me["harness"]),
            "state": mail_overview.state(found.rows),
            "from": mail_overview.sender(found.rows[0], people),
            "to": mail_overview.deliveries(found.rows, people),
        }
        if group := mail_overview.group(found.rows[0]):
            shown["group"] = group
        if found.answers:
            shown["answers"] = found.answers
        return shown

    def withdraw(
        self, *, message_id: str, reason: str, caller_presence_id: str | None
    ) -> dict[str, Any]:
        """Close a message that this session sent, wherever it is still open."""
        me = self._caller(caller_presence_id)
        mail_text.check_reason(reason)
        try:
            closed = self.store.withdraw(me["address"], message_id, reason)
        except RefusedError as refused:
            raise _refused(refused, message_id) from None
        [message] = self._read(me, message_id)["messages"]
        return {"message": message, "recipients": closed}

    def _caller(self, presence_id: str | None) -> dict[str, Any]:
        """Return the caller's registration, or refuse one that nobody can write to."""
        try:
            found = self.store.session(presence_id) if presence_id is not None else None
        except RefusedError as refused:
            raise _refused(refused, None) from None
        if found is None:
            raise ProtocolError(ErrorCode.REFUSED, mail_text.NO_ADDRESS)
        return found

    def _read(self, me: Mapping[str, Any], message_id: str | None) -> dict[str, Any]:
        inbox = self.store.read(me["address"], message_id)
        if message_id is not None and not inbox.messages:
            raise _refused(RefusedError(Refusal.UNKNOWN_MESSAGE), message_id)
        found = {
            "messages": [
                _shown(row, inbox.to_answer, reader=me["harness"])
                for row in inbox.messages
            ],
            "left": inbox.left,
            "to_answer": inbox.to_answer,
            "awaiting_answer": inbox.awaiting_answer,
        }
        if inbox.left:
            found["more"] = mail_text.more_unread(inbox.left, reader=me["harness"])
        return found

    def _people(
        self, known_people: Mapping[str, Mapping[str, Any]], ask: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        """Say who and where each is, and what those are doing that are to be asked.

        Each of those is asked once, in the pane that a ping would go to.
        """
        registered = self.store.running_at(sorted(known_people))
        running = {
            row["address"]: row
            for row in self.source.panes(chain.from_iterable(registered.values()))
        }
        places = self.places() if running else {}
        people = {}
        for address, known in known_people.items():
            people[address] = {"address": address, "program": known["harness"]}
            if known["project"] is not None:
                people[address]["project"] = known["project"]
            seen = _seen(running[address], places) if address in running else {}
            if "window" in seen:
                people[address]["window"] = seen["window"]
        asked = [running[address] for address in ask if address in running]
        doing = dict.fromkeys(ask, "not_running")
        for row, state in zip(asked, self._states(asked), strict=True):
            doing[row["address"]] = state
        for address, state in doing.items():
            if state != "unknown":
                people[address]["doing"] = state
        return people

    def _states(self, sessions: Sequence[dict[str, Any]]) -> list[str]:
        """Ask all sessions at once what they are doing, for `ANSWER_SECONDS` in all.

        However many there are, that is the longest that this takes. The thread of a
        program that is late ends when its adapter gives up.
        """
        answers: dict[str, Future[str | None]] = {}
        for session in sessions:
            if session["harness"] in _SAY_THEIR_STATE:
                answers[session["presence_id"]] = answer = Future()
                threading.Thread(
                    target=self._ask, args=(session, answer), daemon=True
                ).start()
        in_time, _late = wait(answers.values(), timeout=ANSWER_SECONDS)
        said = {
            presence: answer.result()
            for presence, answer in answers.items()
            if answer in in_time
        }
        found = [said.get(session["presence_id"]) for session in sessions]
        return [state if state in STATES else "unknown" for state in found]

    def _ask(self, session: dict[str, Any], answer: Future[str | None]) -> None:
        adapter = self.adapters.get(session["harness"])
        check = getattr(adapter, "check_presence", None)
        _ok, said, _error = safe_adapter_query(check, session)
        answer.set_result(reported_state(said))


def _seen(
    pane: Mapping[str, Any], places: Mapping[tuple[int, str], PanePlace]
) -> dict[str, str]:
    """Say by which window and title a person knows a session, where tmux says so."""
    place = places.get((pane["tmux_server_pid"], pane["tmux_pane"]))
    if place is None:
        return {}
    title = mail_text.title_line(place.title)
    return {"window": place.window} | ({"title": title} if title else {})


def _check(message: NewMessage) -> tuple[str, str] | None:
    """Refuse here what the database would refuse: its own log may quote the row.

    Return the kind and name of the group that a message is addressed to, if any.
    """
    mail_text.check_message_id(message.message_id)
    mail_text.check_subject(message.subject)
    mail_text.check_body(message.body)
    if bool(message.to) == bool(message.reply_to):
        raise ValueError("Give to or reply_to, and not both.")
    if not message.to:
        return None
    [to] = message.to
    if to == mail_text.HUMAN.address:
        raise ProtocolError(ErrorCode.REFUSED, mail_text.TO_HUMAN)
    group = mail_groups.asked_for(to)
    if group is not None and (message.wakes or message.wants_answer):
        raise ProtocolError(ErrorCode.REFUSED, mail_text.PLAIN_GROUP)
    return group


def _shown(
    row: Mapping[str, Any], to_answer: Sequence[str], *, reader: str
) -> dict[str, Any]:
    """Show a message, with what the service has to say beside it."""
    message_id = row["message_id"]
    shown = {
        "message_id": message_id,
        "from": row["sender_address"],
        "sent_at": row["sent_at"],
        "standing": mail_text.standing(row["sender_address"]),
        "subject": row["subject"],
        "body": row["body"],
    }
    if group := mail_overview.group(row):
        # Others have it too, and its reader may write to them all.
        shown["to"] = group
    if row["reply_to"] is not None:
        shown["reply_to"] = row["reply_to"]
    if message_id in to_answer:
        shown["how_to_answer"] = mail_text.how_to_answer(message_id, reader=reader)
    if row.get("withdrawn_reason") is not None:
        shown["withdrawn"] = row["withdrawn_reason"]
    return shown


def _refused(refused: RefusedError, about: str | None) -> ProtocolError:
    text = refusal_text(refused.refusal, about or "", refused.reason or "")
    return ProtocolError(ErrorCode.REFUSED, text)


def refusal_text(refusal: Refusal, about: str, reason: str) -> str:
    """Word a refusal of the record. `about` is what was asked for."""
    match refusal:
        case Refusal.UNKNOWN_ADDRESS:
            return mail_text.unknown_address(about)
        case Refusal.UNKNOWN_LIST:
            return mail_text.unknown_list(about)
        case Refusal.UNKNOWN_MESSAGE:
            return mail_text.unknown_message(about)
        case Refusal.WITHDRAWN:
            return mail_text.withdrawn(about, reason)
    return _REFUSED[refusal]
