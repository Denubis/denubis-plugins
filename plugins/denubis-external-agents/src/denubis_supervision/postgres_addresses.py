"""The addresses of sessions in the PostgreSQL record.

Mail locks the same rows. `docs/implementation-plans/2026-12-24-mail-between-sessions/
schema-and-queries.md` gives the order of locks and the index of each statement.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

    from denubis_supervision.store_postgres import Run

_CREATE = """
INSERT INTO {s}.participants (address, harness) VALUES (%(me)s, %(harness)s)
"""

_ADDRESS_OF = """
SELECT address, ended_at
FROM {s}.participants
WHERE harness = %(harness)s AND conversation_id = %(conversation)s
"""

_RESUME_ADDRESS = """
UPDATE {s}.participants SET ended_at = NULL
WHERE address = %(me)s AND ended_at IS NOT NULL
"""

_NAME_CONVERSATION = """
INSERT INTO {s}.participants AS p (address, harness, conversation_id)
VALUES (%(me)s, %(harness)s, %(conversation)s)
ON CONFLICT (address) DO UPDATE
    SET conversation_id = EXCLUDED.conversation_id, ended_at = NULL
    WHERE p.conversation_id IS NULL
RETURNING address
"""

END_ADDRESS = """
UPDATE {s}.participants
SET ended_at = now()
WHERE address = %(me)s AND ended_at IS NULL
RETURNING address
"""


@dataclass(frozen=True)
class PostgresAddresses:
    """`Addresses` in PostgreSQL. `taken` is its error for a second row with one key."""

    transaction: Callable[[], AbstractContextManager[Run]]
    taken: type[Exception]

    def create(self, address: str, harness: str) -> None:
        with self.transaction() as run:
            run(_CREATE, me=address, harness=harness)

    def of_conversation(self, harness: str, conversation: str, spare: str) -> str:
        try:
            with self.transaction() as run:
                found = run(_ADDRESS_OF, harness=harness, conversation=conversation)
                if not found:
                    [row] = run(
                        _NAME_CONVERSATION,
                        me=spare,
                        harness=harness,
                        conversation=conversation,
                    )
                    return row["address"]
                if found[0]["ended_at"] is not None:
                    run(_RESUME_ADDRESS, me=found[0]["address"])
                return found[0]["address"]
        except self.taken:
            # Another registration gave this conversation its address meanwhile.
            return self.of_conversation(harness, conversation, spare)

    def end(self, address: str) -> None:
        with self.transaction() as run:
            run(END_ADDRESS, me=address)

    def has_ended(self, harness: str, conversation: str) -> bool:
        with self.transaction() as run:
            found = run(_ADDRESS_OF, harness=harness, conversation=conversation)
        return bool(found) and found[0]["ended_at"] is not None
