"""Load gauge reports, dropping the repeats the radio link sends."""

from datetime import datetime
from typing import NamedTuple


class Reading(NamedTuple):
    gauge: str
    reported_at: datetime
    metres: float


def load(reports):
    seen = set()
    for report in reports:
        gauge, stamp, metres = report.split(",")
        key = (gauge, stamp[:16])
        if key in seen:
            continue
        seen.add(key)
        print(f"loaded gauge={gauge} reported_at={stamp} metres={metres} source=radio")
        yield Reading(gauge, datetime.fromisoformat(stamp), float(metres))
