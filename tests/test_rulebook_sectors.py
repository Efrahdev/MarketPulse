"""Step 10: sector quadrants and breadth."""
import sys
import unittest
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from rulebook_fixtures import factor_market, synthetic_panel, weekdays  # noqa: E402
from market_pulse.rulebook import kernels  # noqa: E402
from market_pulse.rulebook.lenses import sectors  # noqa: E402


class Quadrant(unittest.TestCase):
    def test_four_quadrants_and_unknown(self):
        q = sectors.quadrant(np.array([0.1, 0.1, -0.1, 0.0, np.nan]), np.array([0.2, -0.2, 0.2, 0.0, 0.1]))
        self.assertEqual(list(q), ["Leading", "Improving", "Weakening", "Lagging", "unknown"])


class OnKernels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        close, tax = factor_market(150, seed=9)
        cls.panel = synthetic_panel(weekdays(date(2024, 1, 1), 150), tuple(tax), close)
        cls.tax = tax
        cls.k = kernels.run(cls.panel, kernels.assumed_reference(cls.panel, members=tax, classification=tax))
        cls.s = sectors.measure(cls.k)

    def test_sector_return_is_equal_weight_of_prior_eligible_members(self):
        t, g = 100, 0
        cols = [j for j, s in enumerate(self.panel.ids) if s.startswith("S0")]
        e = self.k.relative["eligible"]
        members = [j for j in cols if e[t - 1, j]]
        self.assertAlmostEqual(self.s.daily[t, g], np.mean(self.panel.ret[t, members]), places=12)

    def test_h20_is_the_sum_of_twenty_relative_logs(self):
        t, g = 120, 1
        m = self.k.relative["tracked_market_return"]
        rl = np.log1p(self.s.daily[t - 19:t + 1, g]) - np.log1p(m[t - 19:t + 1])
        self.assertAlmostEqual(self.s.h20[t, g], rl.sum(), places=12)
        self.assertEqual(self.s.quadrant[t, g], sectors.quadrant(self.s.h20[t:t + 1, g], self.s.h60[t:t + 1, g])[0])

    def test_breadth_is_share_of_eligible_members_beating_the_market(self):
        t, g = 120, 2
        h = self.k.relative["tracked_market_horizon_log"][20][t]
        cols = [j for j, s in enumerate(self.panel.ids) if s.startswith("S2") and self.k.relative["eligible"][t, j]]
        self.assertAlmostEqual(self.s.breadth[t, g], np.mean(h[cols] > 0), places=12)
        name, quad, b = self.s.for_stock(t, cols[0])
        self.assertEqual(name, "Sector 2")

    def test_warmup_is_unknown(self):
        self.assertTrue((self.s.quadrant[:60] == "unknown").all())


if __name__ == "__main__":
    unittest.main()
