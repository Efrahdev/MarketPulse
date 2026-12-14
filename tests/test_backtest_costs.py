"""Tracker item 21: one Zerodha cost function and the tax rules live in the backtest module; the app deducts no costs."""
from __future__ import annotations

import json
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.backtest import costs  # noqa: E402

DAY = date(2026, 12, 1)


class Charges(unittest.TestCase):
    def test_delivery_round_trip_worked_by_hand(self):
        c = costs.charges("delivery", 100_000, 110_000, day=DAY)
        # STT 0.1% both sides, NSE 0.00307%, SEBI Rs10/crore, stamp 0.015% on the buy, GST 18% of the rest, DP 15.34
        self.assertEqual(c.brokerage, 0)
        self.assertAlmostEqual(c.stt, 210.0)
        self.assertAlmostEqual(c.exchange, 6.447)
        self.assertAlmostEqual(c.sebi, 0.21)
        self.assertAlmostEqual(c.stamp, 15.0)
        self.assertAlmostEqual(c.gst, 0.18 * (6.447 + 0.21))
        self.assertAlmostEqual(c.dp, 15.34)
        self.assertAlmostEqual(c.total, 210 + 6.447 + 0.21 + 15 + 0.18 * 6.657 + 15.34)
        self.assertTrue(c.verified)

    def test_futures_round_trip_uses_the_2026_stt(self):
        c = costs.charges("futures", 1_000_000, 1_010_000, day=DAY)
        self.assertAlmostEqual(c.brokerage, 40.0)                 # Rs 20 cap on each order
        self.assertAlmostEqual(c.stt, 0.0005 * 1_010_000)          # 0.05% on the sell side from 1 Apr 2026
        self.assertAlmostEqual(c.exchange, 0.0000183 * 2_010_000)
        self.assertAlmostEqual(c.stamp, 0.00002 * 1_000_000)
        self.assertAlmostEqual(c.gst, 0.18 * (40 + 0.0000183 * 2_010_000 + 2.01))
        self.assertEqual(c.dp, 0)

    def test_an_earlier_trade_uses_its_own_era_and_says_it_is_unverified(self):
        c = costs.charges("futures", 1_000_000, 1_010_000, day=date(2025, 6, 2))
        self.assertAlmostEqual(c.stt, 0.0002 * 1_010_000)
        self.assertEqual(c.era, "2024-10-01")
        self.assertFalse(c.verified)
        with self.assertRaises(ValueError):
            costs.charges("futures", 1, 1, day=date(2024, 9, 30))

    def test_small_intraday_orders_pay_the_percentage_not_the_cap(self):
        c = costs.charges("intraday", 20_000, 20_100, day=DAY)
        self.assertAlmostEqual(c.brokerage, 0.0003 * 20_000 + 0.0003 * 20_100)
        self.assertAlmostEqual(c.stt, 0.00025 * 20_100)

    def test_a_short_round_trip_sells_first(self):
        c = costs.round_trip("futures", 1000, 990, 500, day=DAY, long=False)
        self.assertAlmostEqual(c.stt, 0.0005 * 1000 * 500)         # STT on the sell, which was the entry
        self.assertAlmostEqual(c.stamp, 0.00002 * 990 * 500)

    def test_bad_inputs_are_refused(self):
        with self.assertRaises(ValueError):
            costs.charges("options", 1, 1, day=DAY)
        with self.assertRaises(ValueError):
            costs.charges("delivery", -1, 1, day=DAY)


class Tax(unittest.TestCase):
    def test_capital_gains_and_business_income(self):
        t = costs.tax_on_year(stcg=100_000, ltcg=200_000)
        self.assertAlmostEqual(t["stcg_tax"], 20_000 * 1.04)
        self.assertAlmostEqual(t["ltcg_tax"], 75_000 * 0.125 * 1.04)
        self.assertAlmostEqual(costs.tax_on_year(business=100_000, slab_pct=30)["business_tax"], 31_200)
        self.assertEqual(costs.tax_on_year(stcg=-5_000)["total"], 0)
        with self.assertRaises(ValueError):
            costs.tax_on_year(business=1)

    def test_long_term_means_sold_after_the_first_anniversary(self):
        self.assertFalse(costs.is_long_term(date(2025, 1, 10), date(2026, 1, 10)))
        self.assertTrue(costs.is_long_term(date(2025, 1, 10), date(2026, 1, 11)))
        self.assertFalse(costs.is_long_term(date(2024, 2, 29), date(2025, 3, 1)))
        self.assertTrue(costs.is_long_term(date(2024, 2, 29), date(2025, 3, 2)))


class TheAppDeductsNothing(unittest.TestCase):
    def test_no_cost_setting_or_deduction_outside_the_backtest_module(self):
        strategy = json.loads((ROOT / "config/nse_strategy.json").read_text(encoding="utf-8"))
        self.assertNotIn("costs_pct_roundtrip", strategy["odds"])
        model = json.loads((ROOT / "config/rotation_model.json").read_text(encoding="utf-8"))
        self.assertNotIn("round_trip_cost_pct", model["research"])
        src = ROOT / "src" / "market_pulse"
        for f in src.rglob("*.py"):
            if "backtest" in f.parts:
                continue
            text = f.read_text(encoding="utf-8")
            for word in ("costs_pct_roundtrip", "round_trip_cost_pct", "net_of_cost", "market_pulse.backtest"):
                self.assertNotIn(word, text, f"{f.relative_to(ROOT)} mentions {word}")


if __name__ == "__main__":
    unittest.main()
