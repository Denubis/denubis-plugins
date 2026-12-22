"""Sydney calendar days for gauge readings, which arrive in UTC."""

from zoneinfo import ZoneInfo

SYDNEY = ZoneInfo("Australia/Sydney")


def sydney_day(reported_at):
    return reported_at.astimezone(SYDNEY).date()
