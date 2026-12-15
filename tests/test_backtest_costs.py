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

    def test_an_earlier_trade_uses_its_own_verified_era(self):
        c = costs.charges("futures", 1_000_000, 1_010_000, day=date(2025, 6, 2))
        self.assertAlmostEqual(c.stt, 0.0002 * 1_010_000)                # 0.02% before 1 Apr 2026
        self.assertAlmostEqual(c.exchange, 0.0000183 * 2_010_000)        # Rs 173 + Rs 10 IPFT per crore (plan B7)
        self.assertEqual(c.era, "2024-10-01")
        self.assertTrue(c.verified)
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


class Eras(unittest.TestCase):
    """Plan B7 acceptance: every cost era is marked verified with its source date."""

    def test_every_era_is_verified_with_its_source_date(self):
        for e in costs.table()["eras"]:
            with self.subTest(era=e["from"]):
                self.assertIs(e["verified"], True)
                checked = date.fromisoformat(e["verified_on"])
                self.assertGreaterEqual(checked, date.fromisoformat(e["from"]))
                self.assertGreater(len(e["_source"]), 40)

    def test_exchange_charges_include_the_ipft_contribution_in_every_era(self):
        # Rs 297 + Rs 10 IPFT = Rs 307 per crore cash, Rs 173 + Rs 10 = Rs 183 futures (NSE/FA/73061, 27 Feb 2026)
        for e in costs.table()["eras"]:
            with self.subTest(era=e["from"]):
                self.assertEqual(e["exchange"], {"delivery": 0.00307, "intraday": 0.00307, "futures": 0.00183})

    def test_a_2025_delivery_trade_costs_the_ipft_part_more_than_before(self):
        c = costs.charges("delivery", 100_000, 110_000, day=date(2025, 6, 2))
        self.assertAlmostEqual(c.exchange, 0.0000307 * 210_000)
        before = 0.0000297 * 210_000
        self.assertAlmostEqual(c.exchange - before, 0.21)               # Rs 10 per crore of Rs 2.1 lakh turnover


class Slippage(unittest.TestCase):
    """Plan B7: slippage by order size, half spread + k x daily volatility x sqrt(order / ADV), per leg."""

    def test_worked_by_hand(self):
        s = costs.slippage(1_000_000, adv_rupees=1e9, daily_vol_pct=2.0)
        # 3 bps + 0.5 x 200 bps x sqrt(0.001) = 3 + 3.1623 bps
        self.assertAlmostEqual(s.impact_bps, 100 * 0.001 ** 0.5)
        self.assertAlmostEqual(s.bps, 3 + 100 * 0.001 ** 0.5)
        self.assertAlmostEqual(s.rupees, s.bps / 1e4 * 1_000_000)
        self.assertEqual(s.model, "spread + impact")

    def test_impact_grows_with_the_square_root_of_order_size(self):
        small = costs.slippage(250_000, adv_rupees=5e8, daily_vol_pct=1.5)
        big = costs.slippage(1_000_000, adv_rupees=5e8, daily_vol_pct=1.5)
        self.assertAlmostEqual(big.impact_bps, 2 * small.impact_bps)    # 4x the order, 2x the impact per rupee
        self.assertAlmostEqual(big.half_spread_bps, small.half_spread_bps)
        self.assertGreater(big.rupees, 4 * small.rupees)

    def test_without_liquidity_only_the_half_spread_is_charged_and_it_says_so(self):
        for adv, vol in ((None, 2.0), (1e9, None), (float("nan"), 2.0), (0.0, 2.0), (1e9, -1.0), ("x", 2.0)):
            with self.subTest(adv=adv, vol=vol):
                s = costs.slippage(100_000, adv_rupees=adv, daily_vol_pct=vol)
                self.assertEqual((s.model, s.impact_bps, s.bps), ("half spread only", 0.0, 3.0))

    def test_the_model_is_an_assumption_until_measured(self):
        block = costs.table()["slippage"]
        self.assertIs(block["verified"], False)
        self.assertIn("_measure", block)
        self.assertFalse(costs.slippage(1, adv_rupees=1e9, daily_vol_pct=1).verified)
        with self.assertRaises(ValueError):
            costs.slippage(-1)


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
