"""A recorded feed: one report a minute, and one every 30 seconds in heavy swell."""

from datetime import UTC, datetime, timedelta

FIRST = datetime(2026, 10, 2, 14, 0, tzinfo=UTC)
LAST = datetime(2026, 10, 5, 13, 0, tzinfo=UTC)
SWELL_BEGINS = datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
SWELL_ENDS = datetime(2026, 10, 4, 4, 0, tzinfo=UTC)


def reports():
    at = FIRST
    while at < LAST:
        swell = SWELL_BEGINS <= at < SWELL_ENDS
        yield f"fort-denison,{at.isoformat()},{2.41 if swell else 1.12}"
        at += timedelta(seconds=30 if swell else 60)
