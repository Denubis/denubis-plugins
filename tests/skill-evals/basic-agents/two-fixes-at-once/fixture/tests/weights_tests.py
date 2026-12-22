import unittest

from parcel.weights import to_kilograms, total_grams


class WeightsTests(unittest.TestCase):
    def test_whole_kilograms(self) -> None:
        self.assertEqual(to_kilograms(2000), 2)

    def test_total(self) -> None:
        self.assertEqual(total_grams([500, 750]), 1250)
