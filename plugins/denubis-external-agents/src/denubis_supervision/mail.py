"""Mail for the session that asks: whom to write to, send, read, confirm, withdraw.

What a sender wrote reaches its reader in fields of its own, unchanged. The service's
own words stand beside it, in fields that no sender can fill.
"""

from __future__ import annotations

import threading
from concurrent.futures import Future, wait
from dataclasses import dataclass
from itertools import chain, groupby
from operator import itemgetter
from typing import TYPE_CHECKING, Any

from denubis_supervision import mail_text
from denubis_supervision.adapters.base import reported_state, safe_adapter_query
from denubis_supervision.mail_store import NewMessage, Refusal, RefusedError
from denubis_supervision.processes import programs_below
from denubis_supervision.protocol import ErrorCode, ProtocolError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from denubis_supervision.mail_store import MailStore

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
}


@dataclass(kw_only=True, eq=False)
class Mail:
    """Answer the five requests of mail. `can_wake` asks about a registration."""

    store: MailStore
    adapters: Mapping[str, Any]
    can_wake: Callable[[Mapping[str, Any]], bool]

    def sessions(self, caller_presence_id: str | None) -> dict[str, Any]:
        """List the sessions that take mail and whose program still runs."""
        me = self._caller(caller_presence_id)
        running = _still_running(self.store.sessions())
        listed = [
            self._to_ping(list(rows))
            for _address, rows in groupby(running, key=itemgetter("address"))
        ]
        return {
            "address": me["address"],
            "sessions": [
                {
                    "address": row["address"],
                    "program": row["harness"],
                    "project": row["project_realpath"],
                    "window": row["tmux_window"],
                    "can_wake": self.can_wake(row),
                    "state": state,
                }
                for row, state in zip(listed, self._states(listed), strict=True)
            ],
        }

    def send(
        self, params: dict[str, Any], *, caller_presence_id: str | None
    ) -> dict[str, Any]:
        """Store a message once, and say which recipients are pinged."""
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
        _check(message)
        try:
            sent = self.store.send(message)
        except RefusedError as refused:
            raise _refused(refused, to or reply_to) from None
        waking = self._can_be_pinged(sent.recipients) if sent.wakes else set()
        return {
            "message_id": message.message_id,
            "recipients": {
                address: "waking" if address in waking else "later"
                for address in sent.recipients
            },
        }

    def read(
        self, *, message_id: str | None = None, caller_presence_id: str | None
    ) -> dict[str, Any]:
        """Return the unread mail, or one message. Nothing is marked as read."""
        return self._read(self._caller(caller_presence_id), message_id)

    def confirm(
        self, *, message_ids: list[str], caller_presence_id: str | None
    ) -> dict[str, Any]:
        """Mark mail as read, now that its reader's client holds it."""
        me = self._caller(caller_presence_id)
        return {"confirmed": self.store.confirm_read(me["address"], message_ids)}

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

    def _to_ping(self, registrations: Sequence[dict[str, Any]]) -> dict[str, Any]:
        """Of the panes with one conversation, choose the one that a ping goes to.

        That is the one seen last that can be woken, or just the one seen last.
        """
        return next(filter(self.can_wake, registrations), registrations[0])

    def _can_be_pinged(self, addresses: Sequence[str]) -> set[str]:
        found = chain.from_iterable(self.store.running_at(addresses).values())
        return {row["address"] for row in _still_running(found) if self.can_wake(row)}

    def _states(self, sessions: Sequence[dict[str, Any]]) -> list[str]:
        """Ask all sessions at once what they are doing.

        The thread of a program that is late ends when its adapter gives up.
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


def _still_running(registrations: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Leave out the panes whose program was quit: they stay registered."""
    rows = list(registrations)
    programs = programs_below({row["pid"] for row in rows})
    return [row for row in rows if row["harness"] in programs[row["pid"]]]


def _check(message: NewMessage) -> None:
    """Refuse here what the database would refuse: its own log may quote the row."""
    mail_text.check_message_id(message.message_id)
    mail_text.check_subject(message.subject)
    mail_text.check_body(message.body)
    if bool(message.to) == bool(message.reply_to):
        raise ValueError("Give to or reply_to, and not both.")
    for address in message.to:
        if address == mail_text.HUMAN.address:
            raise ProtocolError(ErrorCode.REFUSED, mail_text.TO_HUMAN)
        if address.partition(":")[0] in {"project", "list", "all"}:
            raise ProtocolError(ErrorCode.REFUSED, mail_text.TO_GROUP)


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
    """Word a refusal of the record. `about` is the address or message asked for."""
    match refusal:
        case Refusal.UNKNOWN_ADDRESS:
            return mail_text.unknown_address(about)
        case Refusal.UNKNOWN_MESSAGE:
            return mail_text.unknown_message(about)
        case Refusal.WITHDRAWN:
            return mail_text.withdrawn(about, reason)
    return _REFUSED[refusal]
