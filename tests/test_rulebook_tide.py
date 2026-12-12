"""Step 9: the tide (live stress regime, logged breadth, highs and lows, VIX percentile, FII ratio)."""
import sys
import unittest
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse.rulebook.lenses import tide as logged  # noqa: E402
from market_pulse.rulebook.live import tide  # noqa: E402

try:
    import duckdb  # noqa: F401
    from rulebook_fixtures import add_index, fresh_db, weekdays
except ImportError:  # pragma: no cover
    duckdb = None


class Stress(unittest.TestCase):
    def series(self):
        rng = np.random.default_rng(3)
        r = np.concatenate([rng.normal(0.0005, 0.006, 700), rng.normal(-0.004, 0.025, 40)])
        return 1000 * np.exp(np.cumsum(r))

    def test_needs_seven_hundred_complete_sessions(self):
        out = tide.stress_regime(self.series())
        self.assertEqual(out["state"][499], "unknown")       # volatility history incomplete
        self.assertEqual(out["reason"][100], "fewer than 200 complete sessions")
        self.assertIn(out["state"][520], ("calm", "stress"))

    def test_a_falling_volatile_market_is_stressed_and_matches_hand_values(self):
        c = self.series()
        out = tide.stress_regime(c)
        t = 735
        self.assertEqual(out["state"][t], "stress")
        self.assertAlmostEqual(out["sma"][t], c[t - 199:t + 1].mean(), places=9)
        lr = np.diff(np.log(c[t - 20:t + 1]))
        self.assertAlmostEqual(out["vol"][t], np.std(lr, ddof=1), places=12)
        self.assertAlmostEqual(out["threshold"][t], np.quantile(out["vol"][t - 500:t], 0.8), places=12)

    def test_below_average_alone_is_not_stress(self):
        c = self.series()[:700] * 1.0
        c[-1] = c[-2] * 0.97                                  # one sharp fall in a calm market
        out = tide.stress_regime(c)
        self.assertEqual(out["state"][-1], "calm")

    def test_unknown_applies_the_cap(self):
        self.assertEqual(tide.cap("unknown"), (0.30, "stress regime unknown: cap applied"))
        self.assertEqual(tide.cap("calm")[0], 1.0)
        self.assertEqual(tide.cap("stress")[0], 0.30)

    def test_future_closes_change_nothing(self):
        c = self.series()
        a = tide.stress_regime(c)["state"]
        b = tide.stress_regime(c[:720])["state"]
        np.testing.assert_array_equal(a[:720], b)

    @unittest.skipIf(duckdb is None, "duckdb not installed")
    def test_load_index_aligns_to_sessions(self):
        con = fresh_db()
        days = weekdays(date(2025, 1, 1), 3)
        add_index(con, days[0], "Nifty 500", 100.0)
        add_index(con, days[2], "Nifty 500", 102.0)
        np.testing.assert_array_equal(tide.load_index(con, days), [100.0, np.nan, 102.0])


class Logged(unittest.TestCase):
    def test_breadth_counts_only_complete_windows(self):
        c = np.column_stack([np.arange(1, 61.0), np.arange(60, 0, -1.0), np.r_[np.nan * np.ones(20), np.ones(40)]])
        share, n = logged.breadth(c, np.ones(c.shape, bool), 50)
        self.assertEqual(n[-1], 2)
        self.assertEqual(share[-1], 0.5)
        self.assertTrue(np.isnan(share[48]))

    def test_new_highs_minus_lows(self):
        c = np.column_stack([np.arange(1, 251.0), np.arange(250, 0, -1.0), np.full(250, 5.0)])
        net, n = logged.new_highs_lows(c, np.ones(c.shape, bool))
        self.assertEqual(n[-1], 3)
        self.assertEqual(net[-1], 2 - 2)                      # a flat stock counts as both a high and a low

    def test_own_percentile_midranks_ties(self):
        x = np.r_[np.arange(10.0), 4.0]
        self.assertAlmostEqual(logged.own_percentile(x, 10)[-1], 100 * (4 + 0.5) / 10)

    @unittest.skipIf(duckdb is None, "duckdb not installed")
    def test_fii_long_ratio(self):
        con = fresh_db()
        d = date(2025, 1, 2)
        con.execute("INSERT INTO clean.participant_position_1d VALUES (?, 'FII', 'oi', 'future_index', 30, 70)", [d])
        self.assertAlmostEqual(logged.fii_long_ratio(con, [d])[0], 0.3)


if __name__ == "__main__":
    unittest.main()
