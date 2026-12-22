import unittest
from datetime import date

from tests.feed import reports
from tides.rollup import readings_per_day


class RollupTests(unittest.TestCase):
    def test_every_report_is_counted_on_its_sydney_day(self) -> None:
        self.assertEqual(
            readings_per_day(reports()),
            {
                date(2026, 10, 3): 1440,
                date(2026, 10, 4): 1440,
                date(2026, 10, 5): 1440,
            },
        )
