"""Step 12: R5 sizing, with the rulebook's worked example."""
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.rulebook.live import sizing as S  # noqa: E402


class Loss(unittest.TestCase):
    def test_floor_and_tail(self):
        calm = np.full(500, 0.001)
        self.assertAlmostEqual(S.stressed_loss(calm)[0], 0.083)
        g = np.r_[np.zeros(490), -np.linspace(0.05, 0.20, 10)]
        q = np.quantile(-g, 0.99)
        self.assertAlmostEqual(S.stressed_loss(g)[0], max(0.08, q) + 0.003)

    def test_short_history_is_unknown_and_skipped(self):
        """Build plan 6.3 (review P1.2): under 500 sessions of history the gap risk is unknown, never a floor."""
        loss, how = S.stressed_loss(np.r_[np.zeros(100), -0.12])
        self.assertTrue(np.isnan(loss))
        self.assertIn("101 of 500", how)
        self.assertTrue(np.isnan(S.stressed_loss([])[0]))
        s = S.size(equity=1_000_000, exposure=0.6, start_capital=1_000_000, price=100.0,
                   gaps_window=np.r_[np.full(400, np.nan), np.zeros(100)], median_traded_value=1e9)
        self.assertEqual(s.shares, 0)
        self.assertIn("unknown gap risk", s.skipped)

    def test_sparse_gaps_do_not_qualify_whatever_the_span(self):
        """Review 3, point 5: one known gap 500 sessions back gives a span of 500 but 1 observation: unknown."""
        g = np.full(500, np.nan)
        g[0] = -0.01
        self.assertEqual(S.gap_history(g), 500)
        loss, how = S.stressed_loss(g)
        self.assertTrue(np.isnan(loss))
        self.assertIn("1 observed gaps", how)
        self.assertTrue(np.isnan(S.entry_limit(100.0, g)[0]))
        g = np.zeros(500)
        g[1:1 + 500 - S.MIN_GAP_OBSERVATIONS] = np.nan          # exactly the minimum observed: qualifies
        self.assertTrue(S.gap_qualification(g)[0])
        g[1 + 500 - S.MIN_GAP_OBSERVATIONS] = np.nan            # one fewer: does not
        self.assertFalse(S.gap_qualification(g)[0])
        s = S.size(equity=1_000_000, exposure=0.6, start_capital=1_000_000, price=100.0, gaps_window=g,
                   median_traded_value=1e9)
        self.assertEqual(s.shares, 0)

    def test_a_missing_day_inside_the_window_does_not_shorten_history(self):
        g = np.zeros(500)
        g[200] = np.nan                                   # the session after a halt
        self.assertEqual(S.gap_history(g), 500)
        self.assertAlmostEqual(S.stressed_loss(g)[0], 0.083)

    def test_gap_uses_nse_previous_close(self):
        self.assertAlmostEqual(S.overnight_gaps([95.0], [100.0])[0], -0.05)


class Size(unittest.TestCase):
    def test_rulebook_example(self):
        s = S.size(equity=1_000_000, exposure=0.60, start_capital=1_000_000, price=100.0,
                   gaps_window=np.full(500, 0.0), median_traded_value=1e9)
        self.assertAlmostEqual(s.amounts["sleeve share"], 40_000)
        self.assertAlmostEqual(s.amounts["stressed risk"], 60_240.96, places=2)
        self.assertEqual((s.binding, s.shares, s.amount), ("sleeve share", 400, 40_000.0))

    def test_whole_shares_and_liquidity_cap(self):
        s = S.size(equity=1_000_000, exposure=0.75, start_capital=1_000_000, price=333.0,
                   gaps_window=np.zeros(500), median_traded_value=3_000_000.0)
        self.assertEqual(s.binding, "liquidity cap")
        self.assertEqual(s.shares, 90)

    def test_minimum_size_skips(self):
        s = S.size(equity=1_000_000, exposure=0.30, start_capital=1_000_000, price=7_000.0,
                   gaps_window=np.zeros(500), median_traded_value=1e9)
        self.assertEqual(s.shares, 0)                       # 20,000 sleeve share: 2 shares = 14,000
        self.assertIn("below the minimum of Rs 25,000", s.skipped)

    def test_small_account_minimum_is_two_and_a_half_percent(self):
        s = S.size(equity=400_000, exposure=0.60, start_capital=400_000, price=100.0,
                   gaps_window=np.zeros(500), median_traded_value=1e9)
        self.assertEqual(s.shares, 160)                     # 16,000 >= 10,000 minimum

    def test_minimum_is_the_smaller_of_25000_and_two_and_a_half_percent(self):
        """Rulebook R5 words it "if that is smaller": Rs 4 lakh -> Rs 10,000; Rs 20 lakh -> Rs 25,000."""
        small = S.size(equity=400_000, exposure=0.30, start_capital=400_000, price=100.0,
                       gaps_window=np.zeros(500), median_traded_value=1e9)
        self.assertEqual(small.shares, 0)                   # 400,000 x 30% / 15 = 8,000 < 10,000
        self.assertIn("below the minimum", small.skipped)
        big = S.size(equity=2_000_000, exposure=0.30, start_capital=2_000_000, price=100.0,
                     gaps_window=np.zeros(500), median_traded_value=1e9)
        self.assertIsNone(big.skipped)                      # 40,000 >= 25,000 (2.5% would be 50,000)


if __name__ == "__main__":
    unittest.main()
