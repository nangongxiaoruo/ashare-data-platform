import unittest

from src.incremental_update import merge_rows


class TestIncrementalMerge(unittest.TestCase):
    def test_same_date_is_replaced_and_new_date_is_added(self):
        old = [{"date": "2026-12-01", "close": "10"}, {"date": "2026-12-02", "close": "11"}]
        incoming = [{"date": "2026-12-02", "close": "12"}, {"date": "2026-12-03", "close": "13"}]
        merged, added = merge_rows(old, incoming)
        self.assertEqual(added, 1)
        self.assertEqual([r["date"] for r in merged], ["2026-12-01", "2026-12-02", "2026-12-03"])
        self.assertEqual(merged[1]["close"], "12")
