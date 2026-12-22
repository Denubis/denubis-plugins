"""Count the readings behind each Sydney calendar day."""

from collections import Counter

from tides.load import load
from tides.local_time import sydney_day


def readings_per_day(reports):
    return dict(Counter(sydney_day(reading.reported_at) for reading in load(reports)))
