"""Track B: the R5 gap-count threshold study (450, 475, 490, 500 of 500)."""
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.rulebook import gap_study as GS  # noqa: E402
from market_pulse.rulebook.live import sizing as SZ  # noqa: E402


class Study(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(5)
        T, N = 560, 6
        cls.idx = rng.normal(0, 0.01, T)
        g = rng.standard_t(4, (T, N)) * 0.03 + cls.idx[:, None] * 0.8
        # stock 2: 30 gaps missing at random (qualifies at 450 and 475, not at 490 or 500)
        g[rng.choice(np.arange(100, T), 30, replace=False), 2] = np.nan
        # stock 3: 40 gaps missing exactly on the market's worst days (missingness hides stress)
        worst = np.argsort(cls.idx[60:])[:40] + 60
        g[worst, 3] = np.nan
        cls.g = g
        cls.rep = GS.study(g, cls.idx, rows=range(SZ.GAP_WINDOW - 1, T, 20))

    def test_eligibility_falls_as_the_threshold_rises(self):
        q = [self.rep["thresholds"][k]["qualified"] for k in GS.THRESHOLDS]
        self.assertEqual(q, sorted(q, reverse=True))
        self.assertGreater(q[0], q[-1])

    def test_the_floor_share_is_reported(self):
        f = self.rep["thresholds"][450]["floor_binds_share"]
        self.assertTrue(0 <= f < 0.5, f)
        calm = GS.study(self.g * 0.2, self.idx, rows=range(SZ.GAP_WINDOW - 1, self.g.shape[0], 20))
        self.assertGreater(calm["thresholds"][450]["floor_binds_share"], 0.9)    # the floor makes the count moot

    def test_the_tail_rests_on_about_five_observations(self):
        sup = self.rep["thresholds"][450]["tail_support"]
        self.assertTrue(4 <= sup["median"] <= 6, sup)

    def test_hidden_risk_is_largest_for_the_lowest_threshold(self):
        t = self.rep["thresholds"]
        self.assertIsNone(t[500]["hidden_risk_loss_drop"])
        drops = [t[k]["hidden_risk_loss_drop"]["median"] for k in (450, 475, 490)]
        self.assertTrue(all(d >= 0 for d in drops))
        self.assertGreaterEqual(drops[0], drops[1])
        self.assertGreaterEqual(drops[1], drops[2])
        self.assertGreater(t[450]["hidden_risk_size_increase"]["median"], 0)

    def test_missingness_on_stress_days_is_detected(self):
        r = self.rep["thresholds"][450]
        self.assertGreater(r["missing_on_stress_share"], 3 * r["missing_on_stress_expected_share"])
        self.assertGreater(r["missing_on_stress_ratio"], 3)

    def test_the_stress_baseline_is_the_window_s_real_share(self):
        """B.2: with tied index returns and missing index days the expected share is not the nominal 5%."""
        T, N = 560, 1
        idx = np.zeros(T)
        idx[::4] = -0.02                           # a quarter of days tie at the worst return: all are stress
        idx[1::10] = np.nan                        # and a tenth of days have no index return
        g = np.full((T, N), 0.01)
        miss = np.arange(100, 140)
        g[miss, 0] = np.nan                        # missing at random with respect to stress
        r = GS.study(g, idx, rows=[T - 1], thresholds=(450,))["thresholds"][450]
        self.assertGreater(r["missing_on_stress_expected_share"], 0.2)    # far above 5%
        self.assertAlmostEqual(r["missing_on_stress_ratio"], 1.0, delta=0.35)
        self.assertEqual(r["missing_unclassified"], int(np.isnan(idx[miss]).sum()))

    def test_the_command_line_studies_every_evening_by_default(self):
        import inspect
        src = inspect.getsource(GS.main)
        self.assertIn('"--step", type=int, default=1', src)

    def test_leave_k_out_shows_dependence_on_single_events(self):
        loo = self.rep["thresholds"][500]["leave_k_out_loss_drop"]
        self.assertGreaterEqual(loo[3]["median"], loo[1]["median"])
        self.assertGreaterEqual(loo[1]["median"], 0)

    def test_the_study_matches_the_live_rule(self):
        """The study's qualification is the live rule's, at each threshold."""
        t, j = SZ.GAP_WINDOW - 1 + 40, 2
        w = self.g[t - SZ.GAP_WINDOW + 1:t + 1, j]
        n = int(np.isfinite(w).sum())
        for k in GS.THRESHOLDS:
            self.assertEqual(SZ.gap_qualification(w, k)[0], n >= k)
            loss, _ = SZ.stressed_loss(w, k)
            if n >= k:
                self.assertAlmostEqual(loss, GS._loss(np.sort(-w[np.isfinite(w)])))


if __name__ == "__main__":
    unittest.main()
