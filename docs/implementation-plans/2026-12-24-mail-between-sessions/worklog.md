# Worklog: mail, phase 2

- 2026-12-24: the SQL of [schema-and-queries.md](schema-and-queries.md) ran on a PostgreSQL 18.7 server of the test suite, on top of migration 4: 36 tests passed.
- 2026-12-24: piece 1. Migration 6 and `MailStore` are in, and `tests/test_mail_store.py` passes on PostgreSQL 18.7. An upgrade now grants the roles the tables that it creates; before, only a new record got grants.
- 2026-12-24: piece 1 after its review. An address without a known conversation cannot send, a message to nobody stores nothing, and a withdrawal that overtakes the send of its message is refused.
