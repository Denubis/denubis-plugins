"""Mail in the PostgreSQL record: what the tables refuse, and what happens at once."""

from __future__ import annotations

import importlib
import itertools
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, LiteralString

import pytest
from denubis_supervision import schema
from denubis_supervision.mail_store import (
    MailStore,
    NewMessage,
    Refusal,
    RefusedError,
    Sent,
)
from denubis_supervision.store_postgres import PostgresStore
from supervision_postgres import dsn, new_schema

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from concurrent.futures import Future

pytestmark = pytest.mark.live

A, B, C = "ag-aaaaaaaaaa", "ag-bbbbbbbbbb", "ag-cccccccccc"
QUESTION, REPLY, SECOND = "m-aaaaaaa2", "m-aaaaaaa3", "m-aaaaaaa4"
SECRET = "the words of a message"
_panes = itertools.count(1)


@dataclass
class Record:
    """One test's record. Its rows are read and set back as their owner."""

    schema: str

    def connect(self) -> Any:
        psycopg: Any = importlib.import_module("psycopg")
        rows: Any = importlib.import_module("psycopg.rows")
        return psycopg.connect(dsn(schema.ROLE_OWNER), row_factory=rows.dict_row)

    def rows(self, statement: LiteralString, **values: object) -> list[dict[str, Any]]:
        sql: Any = importlib.import_module("psycopg.sql")
        with self.connect() as conn:
            query = sql.SQL(statement).format(s=sql.Identifier(self.schema))
            cursor = conn.execute(query, values)
            return cursor.fetchall() if cursor.description else []

    def insert(self, table: str, row: dict[str, Any]) -> None:
        sql: Any = importlib.import_module("psycopg.sql")
        query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(self.schema, table),
            sql.SQL(", ").join(map(sql.Identifier, row)),
            sql.SQL(", ").join(map(sql.Placeholder, row)),
        )
        with self.connect() as conn:
            conn.execute(query, row)

    def migrate(self) -> list[int]:
        owner = dsn(schema.ROLE_OWNER)
        return schema.apply_migrations(owner, schema=self.schema, apply_grants=True)

    def store(self, store: type[PostgresStore] = PostgresStore) -> PostgresStore:
        return store(dsn(schema.ROLE_APP), schema_name=self.schema)

    def mail(self, store: type[PostgresStore] = PostgresStore) -> MailStore:
        return MailStore(self.store(store))

    def add_address(self, address: str, conversation: str | None = None) -> None:
        addresses = self.store().addresses
        if conversation is None:
            addresses.create(address, "claude")
        else:
            addresses.of_conversation("claude", conversation, address)

    def register(
        self,
        address: str,
        conversation: str | None,
        *,
        age: timedelta = timedelta(0),
        ended: bool = False,
    ) -> str:
        """Add a registration of this age, in a pane of its own."""
        presence = str(uuid.uuid7())
        self.rows(
            "INSERT INTO {s}.participant_presence (presence_id, address, harness, "
            "vendor_session_id, project_realpath, tmux_server_pid, tmux_window, "
            "tmux_pane, pid, endpoint_kind, seen_at, ended_at) VALUES (%(id)s, "
            "%(address)s, 'claude', %(conversation)s, '/p', 1, '@1', %(pane)s, 1, "
            "'none', now() - %(age)s, CASE WHEN %(ended)s THEN now() END)",
            id=presence,
            address=address,
            conversation=conversation,
            pane=f"%{next(_panes)}",
            age=age,
            ended=ended,
        )
        return presence

    def delivery(self, message_id: str, recipient: str = B) -> dict[str, Any]:
        [row] = self.rows(
            "SELECT * FROM {s}.mail_deliveries "
            "WHERE message_id = %(id)s AND recipient_address = %(to)s",
            id=message_id,
            to=recipient,
        )
        return row

    def closed_days_ago(self, message_id: str, days: int) -> None:
        self.rows(
            "UPDATE {s}.mail_deliveries SET close_reason = 'read', "
            "closed_at = now() - %(age)s WHERE message_id = %(id)s",
            id=message_id,
            age=timedelta(days=days),
        )

    def message_ids(self) -> list[str]:
        rows = self.rows("SELECT message_id FROM {s}.mail_messages ORDER BY 1")
        return [row["message_id"] for row in rows]


@pytest.fixture
def record() -> Record:
    """A record of three sessions, each with a conversation that is running."""
    record = Record(new_schema())
    record.migrate()
    for address in (A, B, C):
        record.add_address(address, f"conversation of {address}")
        record.register(address, f"conversation of {address}")
    return record


@pytest.fixture
def mail(record: Record) -> MailStore:
    return record.mail()


def message(message_id: str = QUESTION, sender: str = A, **fields: Any) -> NewMessage:
    """Return a question from A to B, but for the fields given."""
    given: dict[str, Any] = {"subject": "s", "body": "b"}
    if "reply_to" not in fields:
        given |= {"to": (B,), "wants_answer": True}
    return NewMessage(message_id=message_id, sender=sender, **given | fields)


def reply(message_id: str = REPLY, to: str = QUESTION, **fields: Any) -> NewMessage:
    return message(message_id, B, reply_to=to, **fields)


def refusal(mail: MailStore, new: NewMessage) -> Refusal:
    with pytest.raises(RefusedError) as refused:
        mail.send(new)
    return refused.value.refusal


# ---- the migration ----


def test_the_migration_gives_each_conversation_to_its_newest_address(monkeypatch):
    record = Record(new_schema())
    with monkeypatch.context() as patch:
        patch.setattr(schema, "MIGRATIONS", schema.MIGRATIONS[:2])
        assert record.migrate() == [4, 5]
    moved, unknown, changed = "ag-dddddddddd", "ag-eeeeeeeeee", "ag-ffffffffff"
    for address in (A, moved, unknown, changed, B):
        record.rows(
            "INSERT INTO {s}.participants VALUES (%(address)s, 'claude')",
            address=address,
        )
    hour = timedelta(hours=1)
    # The session moved to another window, got the address A there, and quit.
    left = record.register(moved, "shared", age=2 * hour)
    record.register(A, "shared", age=hour, ended=True)
    unnamed = record.register(unknown, None)
    record.register(B, "")
    # The pane's conversation was replaced, and its address was kept.
    replaced = record.register(changed, "first", age=2 * hour, ended=True)
    record.register(changed, "last", age=hour)

    assert record.migrate() == [6]

    rows = record.rows("SELECT * FROM {s}.participants")
    assert {row["address"]: row["conversation_id"] for row in rows} == {
        A: "shared",
        moved: None,
        unknown: None,
        B: None,
        changed: "last",
        "human": None,
    }
    assert all(row["ended_at"] is None for row in rows)
    # An open registration has its conversation's address. No other is touched.
    held = record.rows("SELECT presence_id, address FROM {s}.participant_presence")
    addresses = {str(row["presence_id"]): row["address"] for row in held}
    assert addresses[left] == A
    assert (addresses[unnamed], addresses[replaced]) == (unknown, changed)


# ---- what the tables refuse ----

MESSAGE = {
    "message_id": QUESTION,
    "sender_address": A,
    "audience": "one",
    "audience_name": None,
    "reply_to": None,
    "subject": "s" * 120,
    "body": "é" * 8192,
    "wants_answer": True,
    "wakes": True,
    "withdrawn_at": None,
    "withdrawn_by": None,
    "withdrawn_reason": None,
}
GROUP = {"audience": "all", "wants_answer": False, "wakes": False}
WITHDRAWN = {
    "withdrawn_at": "2026-12-24T00:00:00Z",
    "withdrawn_by": A,
    "withdrawn_reason": "wrong branch",
}


@pytest.mark.parametrize(
    "change",
    [
        {},
        GROUP,
        GROUP | {"audience": "list", "audience_name": "team"},
        WITHDRAWN,
        WITHDRAWN | {"withdrawn_by": "human"},
        {"sender_address": "human"},
    ],
)
def test_the_table_takes_a_message(record, change):
    record.insert("mail_messages", MESSAGE | change)
    assert record.message_ids() == [QUESTION]


@pytest.mark.parametrize(
    ("change", "rule"),
    [
        ({"message_id": "m-AAAAAAA2"}, "message_id_check"),
        ({"sender_address": "ag-zzzzzzzzzz"}, "sender_address_fkey"),
        ({"audience": "some"}, "audience_check"),
        (GROUP | {"audience": "project"}, "group_name"),
        (GROUP | {"audience_name": "team"}, "group_name"),
        (GROUP | {"wants_answer": True}, "plain_group"),
        (GROUP | {"wakes": True}, "plain_group"),
        (GROUP | {"reply_to": QUESTION}, "plain_group"),
        ({"reply_to": SECOND}, "reply_to_fkey"),
        ({"subject": ""}, "subject_check"),
        ({"subject": "s" * 121}, "subject_check"),
        ({"subject": "two\nlines"}, "subject_check"),
        ({"body": "é" * 8192 + "x"}, "body_check"),
        (WITHDRAWN | {"withdrawn_by": B}, "withdrawn_by_check"),
        (WITHDRAWN | {"withdrawn_reason": " "}, "withdrawn_reason_check"),
        (WITHDRAWN | {"withdrawn_by": None}, "whole_withdrawal"),
        (WITHDRAWN | {"withdrawn_at": None}, "whole_withdrawal"),
        (WITHDRAWN | {"withdrawn_reason": None}, "whole_withdrawal"),
    ],
)
def test_the_table_refuses_a_message(record, change, rule):
    errors = importlib.import_module("psycopg.errors")
    with pytest.raises(errors.IntegrityError) as refused:
        record.insert("mail_messages", MESSAGE | change)
    assert refused.value.diag.constraint_name == f"mail_messages_{rule}"


CLOSED = {"closed_at": "2026-12-24T00:00:00Z", "close_reason": "read"}
TOLD = {"sender_told_at": "2026-12-24T00:00:00Z"}


@pytest.mark.parametrize(
    ("change", "rule"),
    [
        ({"recipient_address": "ag-zzzzzzzzzz"}, "recipient_address_fkey"),
        ({"message_id": SECOND}, "message_id_fkey"),
        (CLOSED | {"close_reason": "lost"}, "close_reason_check"),
        (CLOSED | {"closed_at": None}, "closed_with_reason"),
        (CLOSED | {"close_reason": None}, "closed_with_reason"),
        (CLOSED | TOLD, "told_of_ending"),
        (TOLD, "told_of_ending"),
    ],
)
def test_the_table_refuses_a_delivery(record, change, rule):
    errors = importlib.import_module("psycopg.errors")
    record.insert("mail_messages", MESSAGE)
    row = {"message_id": QUESTION, "recipient_address": B}
    record.insert("mail_deliveries", row | CLOSED | TOLD | {"close_reason": "ended"})
    row["recipient_address"] = C
    with pytest.raises(errors.IntegrityError) as refused:
        record.insert("mail_deliveries", row | change)
    assert refused.value.diag.constraint_name == f"mail_deliveries_{rule}"


@pytest.mark.parametrize(
    ("statement", "rule"),
    [
        (
            "INSERT INTO {s}.participants VALUES ('ag-dddddddddd', 'human')",
            "participants_address_check",
        ),
        (
            "INSERT INTO {s}.participants VALUES ('person', 'claude')",
            "participants_address_check",
        ),
        (
            "INSERT INTO {s}.participants VALUES ('ag-dddddddddd', 'other')",
            "participants_harness_check",
        ),
        (
            "UPDATE {s}.participants SET ended_at = now() WHERE address = 'human'",
            "participants_address_check",
        ),
        (
            "UPDATE {s}.participants SET conversation_id = 'x' WHERE address = 'human'",
            "participants_address_check",
        ),
        (
            "UPDATE {s}.participants SET conversation_id = '' "
            "WHERE address = 'ag-aaaaaaaaaa'",
            "participants_conversation_id_check",
        ),
        (
            "UPDATE {s}.participants SET conversation_id = 'one' "
            "WHERE address <> 'human'",
            "participants_conversation_key",
        ),
        (
            "UPDATE {s}.participant_presence SET address = 'human', harness = 'human'",
            "participant_presence_harness_check",
        ),
        (
            "INSERT INTO {s}.mail_list_members VALUES ('team', 'human')",
            "mail_list_members_address_check",
        ),
        (
            "INSERT INTO {s}.mail_list_members VALUES ('Team', 'ag-aaaaaaaaaa')",
            "mail_list_members_list_name_check",
        ),
    ],
)
def test_the_tables_of_addresses_refuse(record, statement, rule):
    errors = importlib.import_module("psycopg.errors")
    with pytest.raises(errors.IntegrityError) as refused:
        record.rows(statement)
    assert refused.value.diag.constraint_name == rule


def test_an_error_undoes_all_and_quotes_nothing(record, mail):
    errors = importlib.import_module("psycopg.errors")
    mail.send(message())
    with pytest.raises(errors.CheckViolation) as refused:
        mail.send(reply(subject=f"{SECRET}\n", body=SECRET))
    assert record.delivery(QUESTION)["closed_at"] is None
    assert "mail_messages_subject_check" in str(refused.value)
    assert SECRET not in str(refused.value)
    assert refused.value.__cause__ is None and refused.value.__suppress_context__
    assert SECRET not in repr(message(subject=SECRET, body=SECRET))


# ---- addresses ----


def test_sessions_are_the_running_ones_whose_conversation_is_known(record, mail):
    record.register(B, "again")
    record.add_address("ag-dddddddddd")
    record.register("ag-dddddddddd", None)
    record.add_address("ag-eeeeeeeeee", "quit")
    record.register("ag-eeeeeeeeee", "quit", ended=True)
    mail.end(C)
    assert [row["address"] for row in mail.sessions()] == [A, B, B]


def test_the_registration_seen_last_comes_first(record, mail):
    [[first]] = mail.running_at([A]).values()
    older = record.register(A, "x", age=timedelta(minutes=9))
    newer = record.register(A, "x", age=-timedelta(minutes=1))
    record.register(A, "x", age=-timedelta(minutes=2), ended=True)
    found = mail.running_at([A, "ag-zzzzzzzzzz"])
    assert found.keys() == {A}
    assert [row["presence_id"] for row in found[A]] == [
        newer,
        first["presence_id"],
        older,
    ]


def test_long_unused_addresses_are_those_no_registration_was_seen_for(record, mail):
    ago = timedelta(days=31)
    record.add_address("ag-dddddddddd", "old")
    record.register("ag-dddddddddd", "old", age=ago, ended=True)
    # A session that never named its conversation leaves an address behind too.
    record.add_address("ag-eeeeeeeeee")
    record.register("ag-eeeeeeeeee", None, age=ago)
    record.register(A, "x", age=ago, ended=True)
    before = datetime.now(UTC) - timedelta(days=30)
    assert sorted(mail.long_unused(before)) == ["ag-dddddddddd", "ag-eeeeeeeeee"]
    mail.end("ag-dddddddddd")
    assert mail.long_unused(before) == ["ag-eeeeeeeeee"]


# ---- send, read, answer ----


def test_a_question_is_told_read_and_answered(record, mail):
    assert mail.send(message()) == Sent([B], wakes=True)
    untold = mail.untold(B)
    [waiting] = untold.mail
    assert (waiting["message_id"], waiting["wakes"]) == (QUESTION, True)
    assert waiting["announced_at"] is None
    mail.mark_told(B, untold)
    assert mail.untold(B).mail[0]["announced_at"] is not None

    inbox = mail.read(B)
    assert [row["body"] for row in inbox.messages] == ["b"]
    assert (inbox.left, inbox.to_answer) == (0, [QUESTION])
    assert mail.read(A).awaiting_answer == [QUESTION]
    assert mail.confirm_read(B, [QUESTION]) == 1
    assert mail.confirm_read(B, [QUESTION]) == 0
    assert mail.read(B).messages == []
    assert mail.read(B).to_answer == [QUESTION]

    assert mail.send(reply()) == Sent([A], wakes=True)
    assert record.delivery(QUESTION)["close_reason"] == "answered"
    assert mail.read(B).to_answer == mail.read(A).awaiting_answer == []
    assert mail.confirm_read(A, [REPLY]) == 1
    assert record.delivery(REPLY, A)["close_reason"] == "read"


def test_a_second_answer_is_an_ordinary_reply(mail):
    mail.send(message())
    assert mail.send(reply()).wakes
    assert not mail.send(reply(SECOND)).wakes


@pytest.mark.parametrize("wakes", [True, False])
def test_the_sender_may_say_whether_a_message_wakes(mail, wakes):
    assert mail.send(message(wakes=wakes)).wakes is wakes
    assert mail.send(reply(wakes=wakes)).wakes is wakes
    assert mail.send(reply(SECOND, wakes=wakes)).wakes is wakes


def test_an_answer_marks_its_question_as_read(record, mail):
    mail.send(message())
    mail.send(reply())
    question = record.delivery(QUESTION)
    assert question["read_at"] is not None and question["announced_at"] is not None


@pytest.mark.parametrize("withdrawn", [False, True])
def test_a_reply_to_ordinary_mail_closes_nothing(record, mail, withdrawn):
    mail.send(message(wants_answer=False))
    if withdrawn:
        mail.withdraw(A, QUESTION, "r")
    before = record.delivery(QUESTION)
    assert mail.send(reply()) == Sent([A], wakes=False)
    assert record.delivery(QUESTION) == before


def test_a_message_to_a_list_is_quiet(record, mail):
    team = message(to=(C, B), audience="list", audience_name="team", wants_answer=False)
    assert mail.send(team) == Sent([B, C], wakes=False)
    mail.confirm_read(C, [QUESTION])
    assert record.delivery(QUESTION, C)["close_reason"] == "read"
    assert record.delivery(QUESTION, B)["close_reason"] is None


@pytest.mark.parametrize("wakes", [None, True])
def test_a_message_to_nobody_stores_nothing(record, mail, wakes):
    for _ in range(2):
        assert mail.send(message(to=(), wakes=wakes)) == Sent([], wakes=False)
    assert record.message_ids() == []


def test_a_second_try_finds_its_message_after_the_group_emptied(mail):
    group: dict[str, Any] = {"audience": "all", "wants_answer": False}
    sent = mail.send(message(to=(B, C), **group))
    assert mail.send(message(to=(), **group)) == sent == Sent([B, C], wakes=False)


def test_the_human_may_be_answered(mail):
    mail.send(message(sender="human"))
    assert mail.send(reply()) == Sent(["human"], wakes=True)


def test_a_send_that_cannot_arrive_stores_nothing(record, mail):
    record.add_address("ag-dddddddddd")
    for new, expected in (
        (message(to=("ag-dddddddddd",)), Refusal.UNKNOWN_ADDRESS),
        (message(to=("ag-zzzzzzzzzz",)), Refusal.UNKNOWN_ADDRESS),
        (reply(to=QUESTION), Refusal.UNKNOWN_MESSAGE),
        (message(sender="ag-zzzzzzzzzz"), Refusal.NO_SENDER),
        # Nobody could answer it: its address takes no mail either.
        (message(sender="ag-dddddddddd"), Refusal.NO_SENDER),
    ):
        assert refusal(mail, new) is expected
    mail.send(message(SECOND, to=(C,)))
    # B did not receive that message, so it cannot answer it.
    assert refusal(mail, reply(to=SECOND)) is Refusal.UNKNOWN_MESSAGE
    mail.end(B)
    assert refusal(mail, message()) is Refusal.RECIPIENT_ENDED
    # Its question would stay open for a session that is no longer there to be told.
    assert refusal(mail, message(sender=B, to=(A,))) is Refusal.NO_SENDER
    assert record.message_ids() == [SECOND]


@pytest.mark.parametrize("answer", [False, True])
def test_a_second_try_finds_its_message_after_the_recipient_ended(record, mail, answer):
    mail.send(message())
    new = reply() if answer else message(REPLY, B, to=(A,))
    sent = mail.send(new)
    mail.end(A)
    assert mail.send(new) == sent == Sent([A], wakes=True)
    assert record.message_ids() == [QUESTION, REPLY]


def test_an_id_of_another_sender_is_refused(record, mail):
    mail.send(message())
    assert refusal(mail, message(sender=C)) is Refusal.ID_IN_USE
    assert record.message_ids() == [QUESTION]


def test_a_message_is_read_by_id_only_by_its_sender_and_recipient(mail):
    mail.send(message())
    mail.send(message(SECOND))
    inbox = mail.read(B, QUESTION)
    assert ([row["body"] for row in inbox.messages], inbox.left) == (["b"], 1)
    [own] = mail.read(A, QUESTION).messages
    assert own["read_at"] is None
    assert mail.read(C, QUESTION).messages == []


@pytest.mark.parametrize(
    ("body", "count", "sizes"),
    [("x" * 16384, 3, [1, 1, 1]), ("", 70, [31, 31, 8])],
)
def test_one_read_holds_32_kib(mail, body, count, sizes):
    letters = "abcdefghijklmnopqrstuvwxyz"
    names = [f"m-aaaaaa{a}{b}" for a in letters for b in letters][:count]
    for name in names:
        mail.send(message(name, body=body))
    read, seen = [], []
    while messages := (inbox := mail.read(B)).messages:
        got = [row["message_id"] for row in messages]
        seen += got
        read.append(len(got))
        assert inbox.left == count - len(seen)
        mail.confirm_read(B, got)
    assert (read, seen) == (sizes, names)


def test_only_what_was_told_is_marked(mail):
    mail.send(message())
    untold = mail.untold(B)
    mail.send(message(SECOND))
    mail.mark_told(B, untold)
    announced = {r["message_id"]: r["announced_at"] for r in mail.untold(B).mail}
    assert announced[QUESTION] is not None and announced[SECOND] is None


def test_each_statement_gets_the_time_that_is_left_when_it_begins(record):
    left = "SELECT setting::int FROM pg_settings WHERE name = 'statement_timeout'"
    with record.store().transaction(time.monotonic() + 60) as run:
        [first] = run(left)
        run("SELECT pg_sleep(0.05)")
        [second] = run(left)
    assert 0 < second["setting"] <= first["setting"] - 50 < 60_000


def test_open_mail_is_told_again_and_stays_read(mail):
    mail.send(message())
    mail.send(message(SECOND, wants_answer=False))
    mail.confirm_read(B, [QUESTION, SECOND])
    mail.announce_again(B)
    [row] = mail.untold(B).mail
    assert row["message_id"] == QUESTION
    assert row["announced_at"] is None and row["read_at"] is not None


# ---- withdraw, end, forget ----


def test_the_withdrawal_of_a_question_says_who_had_read_it(record, mail):
    mail.send(message())
    mail.confirm_read(B, [QUESTION])
    for _ in range(2):
        assert mail.withdraw(A, QUESTION, "r") == {B: "read"}
    assert record.delivery(QUESTION)["close_reason"] == "withdrawn"


def test_a_withdrawal_closes_what_is_open(record, mail):
    mail.send(message())
    mail.send(
        message(
            SECOND,
            to=(B, C),
            audience="list",
            audience_name="team",
            wants_answer=False,
        )
    )
    mail.confirm_read(C, [SECOND])
    with pytest.raises(RefusedError, match=Refusal.UNKNOWN_MESSAGE):
        mail.withdraw(B, QUESTION, "not mine")
    assert mail.withdraw(A, QUESTION, "wrong branch") == {B: "withdrawn"}
    assert mail.withdraw("human", SECOND, "r") == {B: "withdrawn", C: "read"}
    assert mail.withdraw(A, QUESTION, "again") == {B: "withdrawn"}

    assert mail.untold(B).mail == mail.read(B).messages == []
    [shown] = mail.read(B, QUESTION).messages
    assert shown["withdrawn_reason"] == "wrong branch"
    with pytest.raises(RefusedError) as refused:
        mail.send(reply())
    assert refused.value.refusal is Refusal.WITHDRAWN
    assert refused.value.reason == "wrong branch"
    assert REPLY not in record.message_ids()


def test_waiting_mail_names_the_senders_latest_registration(record, mail):
    old, new = timedelta(days=2), timedelta(minutes=-1)
    for age, folder in ((new, "/latest"), (old, "/earlier")):
        presence = record.register(A, f"conversation of {A}", age=age, ended=True)
        record.rows(
            "UPDATE {s}.participant_presence SET project_realpath = %(folder)s "
            "WHERE presence_id = %(id)s",
            folder=folder,
            id=presence,
        )
    mail.send(message())
    [waiting] = mail.untold(B).mail
    assert waiting["sender_harness"] == "claude"
    assert waiting["sender_project"] == "/latest"


def test_an_ended_address_takes_its_mail_with_it(record, mail):
    mail.send(message())
    mail.confirm_read(B, [QUESTION])
    mail.send(message(REPLY, B, to=(A,)))
    mail.confirm_read(A, [REPLY])
    mail.send(message(SECOND, B, to=(A,), wants_answer=False))
    mail.send(message("m-aaaaaaa5", C, wants_answer=False))
    record.insert("mail_list_members", {"list_name": "team", "address": B})
    record.insert("mail_list_members", {"list_name": "team", "address": C})

    # C only told B something, so C is not told of the ending.
    assert mail.end(B) == [A]
    assert mail.end(B) == []

    untold = mail.untold(A)
    assert [row["message_id"] for row in untold.mail] == [SECOND]
    assert untold.ended_questions == [QUESTION]
    mail.mark_told(A, untold)
    assert mail.untold(A).ended_questions == []
    assert record.delivery(REPLY, A)["close_reason"] == "ended"
    assert record.delivery("m-aaaaaaa5")["close_reason"] == "ended"
    assert mail.untold(C).ended_questions == []
    members = record.rows("SELECT address FROM {s}.mail_list_members")
    assert members == [{"address": C}]

    record.add_address("ag-dddddddddd", f"conversation of {B}")
    assert mail.untold(B).mail == mail.untold(B).ended_questions == []
    assert mail.send(message("m-aaaaaaa6")).recipients == [B]


def test_only_mail_closed_long_enough_is_forgotten(record, mail):
    for name in (QUESTION, REPLY, SECOND):
        mail.send(message(name))
    team = message(
        "m-aaaaaaa5",
        to=(B, C),
        audience="list",
        audience_name="team",
        wants_answer=False,
    )
    mail.send(team)
    record.closed_days_ago(QUESTION, 8)
    record.closed_days_ago(REPLY, 6)
    # One of two recipients read this long ago, and the other never did.
    record.rows(
        "UPDATE {s}.mail_deliveries SET close_reason = 'read', "
        "closed_at = now() - interval '8 days' "
        "WHERE message_id = 'm-aaaaaaa5' AND recipient_address = %(b)s",
        b=B,
    )
    assert mail.forget_closed(datetime.now(UTC) - timedelta(days=7)) == 1
    assert record.message_ids() == [REPLY, SECOND, "m-aaaaaaa5"]
    assert mail.confirm_read(B, [QUESTION]) == 0


# ---- two at once ----


class Pause:
    """Holds the first transaction that reaches its end until it is let go."""

    def __init__(self) -> None:
        self.reached = threading.Event()
        self.go = threading.Event()

    def store(self) -> type[PostgresStore]:
        pause = self

        class HeldStore(PostgresStore):
            @contextmanager
            def transaction(self) -> Generator[Any]:
                with super().transaction() as run:
                    yield run
                    pause.reached.set()
                    assert pause.go.wait(30)

        return HeldStore


@contextmanager
def let_go_after(pause: Pause) -> Generator[ThreadPoolExecutor]:
    """Run threads, and leave none waiting when the test fails."""
    with ThreadPoolExecutor() as pool:
        try:
            yield pool
        finally:
            pause.go.set()


def wait_until_blocked(
    record: Record, work: Future[Any], *, transactions: int = 1
) -> None:
    """Return once PostgreSQL has this many transactions waiting for a lock."""
    deadline = time.monotonic() + 30
    waiting = (
        "SELECT pid FROM pg_stat_activity WHERE cardinality(pg_blocking_pids(pid)) > 0"
    )
    while len(record.rows(waiting)) < transactions:
        assert not work.done(), f"the second did not wait: {work}"
        assert time.monotonic() < deadline
        time.sleep(0.01)


def at_once[First, Second](
    record: Record,
    first: Callable[[MailStore], First],
    second: Callable[[MailStore], Second],
) -> tuple[First, Second]:
    """Start the second while the first has done its work and not yet committed."""
    pause = Pause()
    with let_go_after(pause) as pool:
        one = pool.submit(first, record.mail(pause.store()))
        assert pause.reached.wait(30), one
        two = pool.submit(second, record.mail())
        wait_until_blocked(record, two)
        pause.go.set()
        return one.result(30), two.result(30)


def test_a_send_and_then_the_ending_of_its_recipient(record):
    sent, askers = at_once(record, lambda m: m.send(message()), lambda m: m.end(B))
    assert (sent.recipients, askers) == ([B], [A])
    assert record.delivery(QUESTION)["close_reason"] == "ended"


def test_the_ending_of_a_recipient_and_then_a_send(record):
    _, refused = at_once(record, lambda m: m.end(B), lambda m: refusal(m, message()))
    assert refused is Refusal.RECIPIENT_ENDED
    assert record.message_ids() == []


def test_an_answer_and_then_the_withdrawal_of_its_question(record, mail):
    mail.send(message())
    sent, closed = at_once(
        record, lambda m: m.send(reply()), lambda m: m.withdraw(A, QUESTION, "r")
    )
    assert (sent.wakes, closed) == (True, {B: "answered"})


def test_the_withdrawal_of_a_question_and_then_its_answer(record, mail):
    mail.send(message())
    closed, refused = at_once(
        record, lambda m: m.withdraw(A, QUESTION, "r"), lambda m: refusal(m, reply())
    )
    assert (closed, refused) == ({B: "withdrawn"}, Refusal.WITHDRAWN)
    assert record.message_ids() == [QUESTION]


def test_a_withdrawal_overtakes_the_send_of_its_message(record):
    """The send commits after the first statement of the withdrawal."""
    pause = Pause()
    with let_go_after(pause) as pool:
        sending = pool.submit(record.mail(pause.store()).send, message())
        assert pause.reached.wait(30), sending

        class OvertakenStore(PostgresStore):
            @contextmanager
            def transaction(self) -> Generator[Any]:
                with super().transaction() as run:

                    def overtaken(statement: LiteralString, **values: object) -> Any:
                        rows = run(statement, **values)
                        pause.go.set()
                        sending.result(30)
                        return rows

                    yield overtaken

        with pytest.raises(RefusedError, match=Refusal.UNKNOWN_MESSAGE):
            record.mail(OvertakenStore).withdraw(A, QUESTION, "r")
    assert record.delivery(QUESTION)["closed_at"] is None
    assert record.mail().withdraw(A, QUESTION, "r") == {B: "withdrawn"}


def test_two_answers_wake_once(record, mail):
    mail.send(message())
    first, second = at_once(
        record, lambda m: m.send(reply()), lambda m: m.send(reply(SECOND))
    )
    assert (first.wakes, second.wakes) == (True, False)


@pytest.mark.parametrize("answer", [False, True])
def test_two_tries_of_one_send_store_one_message(record, mail, answer):
    mail.send(message(SECOND))
    new = reply(to=SECOND) if answer else message(REPLY, B, to=(A,))
    first, second = at_once(record, lambda m: m.send(new), lambda m: m.send(new))
    assert first == second == Sent([A], wakes=True)
    assert record.message_ids() == [REPLY, SECOND]


def test_a_second_try_waits_for_the_ending_and_finds_its_message(record, mail):
    sent = mail.send(message())
    _, again = at_once(record, lambda m: m.end(B), lambda m: m.send(message()))
    assert again == sent


def test_two_senders_with_one_id(record):
    first, second = at_once(
        record,
        lambda m: m.send(message()),
        lambda m: refusal(m, message(sender=C, to=(A,))),
    )
    assert (first.recipients, second) == ([B], Refusal.ID_IN_USE)
    assert record.message_ids() == [QUESTION]


def old_mail(record: Record) -> datetime:
    """Store mail that was closed long enough ago to be forgotten."""
    record.mail().send(message(wants_answer=False))
    record.closed_days_ago(QUESTION, 8)
    return datetime.now(UTC) - timedelta(days=7)


def test_a_reply_and_then_the_forgetting_of_what_it_answers(record):
    before = old_mail(record)
    _, forgotten = at_once(
        record, lambda m: m.send(reply()), lambda m: m.forget_closed(before)
    )
    assert forgotten == 1
    assert record.rows("SELECT message_id, reply_to FROM {s}.mail_messages") == [
        {"message_id": REPLY, "reply_to": None}
    ]


def test_the_forgetting_of_a_message_and_then_a_reply_to_it(record):
    before = old_mail(record)
    forgotten, refused = at_once(
        record, lambda m: m.forget_closed(before), lambda m: refusal(m, reply())
    )
    assert (forgotten, refused) == (1, Refusal.UNKNOWN_MESSAGE)
    assert record.message_ids() == []


def test_the_forgetting_of_a_message_and_then_its_withdrawal(record):
    before = old_mail(record)

    def withdraw(mail: MailStore) -> None:
        with pytest.raises(RefusedError, match=Refusal.UNKNOWN_MESSAGE):
            mail.withdraw(A, QUESTION, "r")

    forgotten, _ = at_once(record, lambda m: m.forget_closed(before), withdraw)
    assert forgotten == 1


def test_a_message_is_not_forgotten_while_its_reply_is_on_the_way(record):
    """The reply has found its message, and waits for its recipient's address."""
    before = old_mail(record)
    with ThreadPoolExecutor() as pool, record.connect() as other:
        other.execute(
            f"SELECT 1 FROM {record.schema}.participants WHERE address = %s FOR UPDATE",
            (A,),
        )
        replying = pool.submit(record.mail().send, reply())
        wait_until_blocked(record, replying)
        forgetting = pool.submit(record.mail().forget_closed, before)
        wait_until_blocked(record, forgetting, transactions=2)
        other.rollback()
        assert replying.result(30) == Sent([A], wakes=False)
        assert forgetting.result(30) == 1
