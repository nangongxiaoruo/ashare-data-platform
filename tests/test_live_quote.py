"""最新日线的来源回退与价格口径。"""
import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from src.live_quote import latest_quote


class TestLatestQuote(unittest.TestCase):
    def test_primary_price_change_and_date(self):
        rows = [
            ["2026-12-03", "10", "10", "10", "10", "100", "100000", "0"],
            ["2026-12-04", "11", "11", "11", "11", "120", "132000", "0"],
        ]
        now = datetime(2026, 12, 4, 15, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
        with patch("src.live_quote.fetch_kline", return_value=("平安银行", rows, b"")) as primary:
            out = latest_quote("000001", now=now, fetcher=object())
        self.assertEqual(primary.call_args.args[1], "0.000001")
        self.assertEqual(out["source"], "东方财富")
        self.assertEqual(out["date"], "2026-12-04")
        self.assertEqual(out["change_pct"], 10.0)

    def test_fallback(self):
        rows = [["2026-12-04", "11", "11", "11", "11", "120", "132000", "0"]]
        now = datetime(2026, 12, 4, tzinfo=ZoneInfo("Asia/Shanghai"))
        with patch("src.live_quote.fetch_kline", side_effect=RuntimeError("主源限流")):
            with patch("src.live_quote.fetch_kline_tx", return_value=("", rows, b"")):
                out = latest_quote("600519", now=now, fetcher=object())
        self.assertEqual(out["source"], "腾讯财经")
        self.assertIsNone(out["change_pct"])


if __name__ == "__main__":
    unittest.main()
