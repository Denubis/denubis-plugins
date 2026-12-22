import unittest

from parcel.labels import address_line, weight_line


class LabelsTests(unittest.TestCase):
    def test_address(self) -> None:
        self.assertEqual(address_line("Ryde", "nsw", "2112"), "RYDE NSW 2112")

    def test_weight(self) -> None:
        self.assertEqual(weight_line(1250), "1250 g")
