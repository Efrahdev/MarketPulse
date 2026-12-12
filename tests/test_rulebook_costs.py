"""Step 13: Zerodha delivery charges, paper fills, locked opens, post-tax line."""
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.rulebook.live import costs as C  # noqa: E402

D = date(2026, 12, 1)


class Charges(unittest.TestCase):
    def test_round_trip_on_one_lakh_is_about_point_two_four_percent(self):
        buy, sell = C.charges("buy", 100_000, D), C.charges("sell", 100_000, D)
        self.assertAlmostEqual(buy.stt, 100.0)
        self.assertAlmostEqual(buy.stamp, 15.0)
        self.assertAlmostEqual(buy.transaction, 3.07)
        self.assertAlmostEqual(buy.gst, 0.18 * (3.07 + 0.1 + 0.0001), places=6)
        self.assertEqual(sell.stamp, 0.0)
        self.assertEqual(sell.dp, 15.34)
        total = buy.total + sell.total
        self.assertAlmostEqual(total / 100_000, 0.00238, places=5)

    def test_dated_transaction_rate_and_one_dp_per_day(self):
        self.assertAlmostEqual(C.charges("buy", 1e5, date(2024, 9, 30)).transaction, 3.22)
        self.assertEqual(C.charges("sell", 1e5, D, dp_already_charged=True).dp, 0.0)


class Fills(unittest.TestCase):
    def test_slippage(self):
        self.assertAlmostEqual(C.fill_price("buy", 100.0), 100.05)
        self.assertAlmostEqual(C.fill_price("sell", 100.0), 99.95)

    def test_locked_upper_band_with_band_known(self):
        self.assertEqual(C.locked("buy", 105.0, 105.0, 101.0, 100.0, band_pct=5), (True, False))
        self.assertEqual(C.locked("buy", 103.0, 105.0, 101.0, 100.0, band_pct=5), (False, False))
        self.assertEqual(C.locked("sell", 95.0, 96.0, 95.0, 100.0, band_pct=5), (True, False))

    def test_proxy_without_band(self):
        self.assertEqual(C.locked("buy", 110.0, 110.0, 110.0, 100.0), (True, True))
        self.assertEqual(C.locked("buy", 110.0, 111.0, 109.0, 100.0), (False, True))
        self.assertEqual(C.locked("sell", 90.0, 90.0, 90.0, 100.0), (True, True))
        self.assertEqual(C.locked("buy", float("nan"), 1, 1, 1), (True, False))


class Tax(unittest.TestCase):
    def test_losses_offset_within_a_financial_year(self):
        t = C.post_tax([(date(2025, 5, 1), 10_000), (date(2025, 6, 1), -4_000), (date(2026, 4, 2), -1_000)])
        self.assertAlmostEqual(t[2025], 0.20 * 6_000)
        self.assertEqual(t[2026], 0.0)
        self.assertAlmostEqual(C.post_tax([(date(2023, 5, 1), 1000)])[2023], 150.0)


if __name__ == "__main__":
    unittest.main()
