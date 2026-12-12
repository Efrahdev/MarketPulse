"""Step 11: R6 caps and the R9 drawdown ladder, against the rulebook's own worked numbers."""
import math
import sys
import unittest
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from rulebook_fixtures import weekdays  # noqa: E402
from market_pulse.rulebook.live import exposure as X  # noqa: E402


class Crash(unittest.TestCase):
    def test_rulebook_examples(self):
        self.assertAlmostEqual(X.crash_cap(1.0, 0.0)[0], 0.60)
        self.assertAlmostEqual(X.crash_cap(1.2, 0.0)[0], 0.50)
        self.assertAlmostEqual(X.crash_cap(X.book_beta([1, 1], [0.5, 0.7]), 0.0)[0], 0.75)
        self.assertAlmostEqual(X.crash_cap(0.8, 0.019)[0], 0.75)
        self.assertEqual(X.crash_cap(0.8, 0.02), (0.60, "2% or more below peak"))

    def test_book_beta_is_value_weighted_and_unknown_falls_back(self):
        self.assertAlmostEqual(X.book_beta([3, 1], [1.2, 0.8]), 1.1)
        self.assertIsNone(X.book_beta([1, 1], [1.0, np.nan]))
        self.assertEqual(X.crash_cap(None, 0.0), (0.60, "book beta unknown"))


class StressDayBeta(unittest.TestCase):
    """Review 2, P1.3: logged beside the H40 beta. A stock that falls twice as hard on the index's bad days has a
    stress-day beta of 2 even when its everyday beta is 1."""

    def test_slope_on_down_days_only(self):
        rng = np.random.default_rng(1)
        m = rng.normal(0, 0.012, 250)
        y = np.where(m < -0.01, 2.0 * m, m) + rng.normal(0, 1e-4, 250)
        b, days = X.stress_day_beta(y, m)
        self.assertEqual(days, int((m < -0.01).sum()))
        self.assertAlmostEqual(b[0], 2.0, places=2)

    def test_too_few_down_days_is_unknown(self):
        m = np.r_[np.full(10, -0.02), np.full(240, 0.001)]
        b, days = X.stress_day_beta(np.c_[m, m], m)
        self.assertEqual(days, 10)
        self.assertTrue(np.isnan(b).all())


class Vol(unittest.TestCase):
    def test_rulebook_table_for_fifteen_stocks(self):
        for sigma, cap in ((0.16, 0.75), (0.20, 0.60), (0.25, 0.48), (0.30, 0.40)):
            self.assertAlmostEqual(X.vol_cap([sigma] * 15)[0], cap, delta=0.006)

    def test_unknown_volatility_counts_at_the_book_maximum(self):
        cap, why = X.vol_cap([0.2, 0.3, np.nan])
        self.assertAlmostEqual(cap, 0.08 / (np.mean([0.2, 0.3, 0.3]) * math.sqrt(0.4 + 0.6 / 3)))
        self.assertIn("1 counted at the book maximum", why)

    def test_yearly_vol_and_sessions_per_year(self):
        days = weekdays(date(2024, 1, 1), 300)
        spy = X.sessions_per_year(days, 299)
        self.assertEqual(spy, sum(1 for d in days if (days[299] - d).days < 365))
        r = np.random.default_rng(1).normal(0, 0.01, 60)
        self.assertAlmostEqual(X.yearly_vol(r, 250), np.std(r, ddof=1) * math.sqrt(250))
        self.assertTrue(math.isnan(X.yearly_vol(r[:59], 250)))


class Ladder(unittest.TestCase):
    def test_steps_down_at_each_line_and_flags_failure(self):
        lad = X.Ladder()
        caps = []
        for row, eq in enumerate([100, 97, 95.9, 94, 92, 89.9]):
            lad.step(row, eq)
            caps.append(lad.cap())
        self.assertEqual(caps, [1.0, 1.0, 0.45, 0.30, 0.0, 0.0])
        self.assertTrue(lad.review_needed and lad.failed)

    def test_steps_up_only_after_half_recovery_and_ten_sessions(self):
        lad = X.Ladder()
        lad.step(0, 100)
        lad.step(1, 95)          # 5% down: 45%
        lad.step(2, 94)          # trough 94 (6% would be 94: 30%)
        self.assertEqual(lad.cap(), 0.30)
        for row in range(3, 12):
            lad.step(row, 97.5)  # half the fall (94 -> 100) recovered, but under 10 sessions
        self.assertEqual(lad.cap(), 0.30)
        lad.step(12, 97.5)       # 10 sessions after the step on row 2
        self.assertEqual(lad.cap(), 0.45)
        lad.step(13, 99)
        self.assertEqual(lad.cap(), 0.45)   # needs 10 more sessions for the next step

    def test_cannot_step_up_while_still_beyond_the_line(self):
        lad = X.Ladder()
        lad.step(0, 100)
        lad.step(1, 94)          # 6%: 30%
        for row in range(2, 30):
            lad.step(row, 94.0)
        self.assertEqual(lad.cap(), 0.30)

    def test_restart_at_thirty_percent_after_a_written_review(self):
        lad = X.Ladder()
        lad.step(0, 100)
        lad.step(1, 91)
        self.assertEqual(lad.cap(), 0.0)
        lad.step(2, 93)
        self.assertEqual(lad.cap(), 0.0)
        lad.step(3, 93, review_written=True)
        self.assertEqual(lad.cap(), 0.30)


class Allowed(unittest.TestCase):
    def test_smallest_cap_binds(self):
        lad = X.Ladder()
        lad.step(0, 100)
        a = X.allowed(values=[1] * 15, betas=[1.0] * 15, vols=[0.16] * 15, drawdown=0.0, stress_state="calm",
                      ladder=lad)
        self.assertEqual(a.binding, "crash")
        self.assertAlmostEqual(a.exposure, 0.60)
        a = X.allowed(values=[1] * 15, betas=[1.0] * 15, vols=[0.16] * 15, drawdown=0.0, stress_state="unknown",
                      ladder=lad)
        self.assertEqual((a.binding, a.exposure), ("stress", 0.30))


if __name__ == "__main__":
    unittest.main()


class CovarianceRisk(unittest.TestCase):
    """Fix 7 (outside review): the book's volatility from actual co-movement, logged beside R6's assumption."""

    @staticmethod
    def returns_with(cov, seed=0):
        """60 rows whose sample covariance is exactly `cov`."""
        n = cov.shape[0]
        z = np.random.default_rng(seed).normal(size=(60, n))
        z -= z.mean(axis=0)
        z = z @ np.linalg.inv(np.linalg.cholesky(np.cov(z, rowvar=False, ddof=1))).T
        return z @ np.linalg.cholesky(cov).T

    def test_equals_the_assumed_model_when_its_assumptions_hold(self):
        n, daily = 15, 0.30 / np.sqrt(250)
        cov = daily ** 2 * (0.4 * np.ones((n, n)) + 0.6 * np.eye(n))
        r = X.covariance_risk([60_000.0] * n, 1_000_000.0, self.returns_with(cov), 250, vols=[0.30] * n)
        self.assertAlmostEqual(r["sigma_covariance"], r["sigma_assumed"], places=10)
        self.assertAlmostEqual(r["sigma_covariance"], 0.9 * 0.30 * np.sqrt(0.4 + 0.6 / 15), places=10)
        self.assertAlmostEqual(r["average_correlation"], 0.4, places=10)
        self.assertAlmostEqual(r["exposure_for_target"], 0.08 / (0.30 * np.sqrt(0.4 + 0.6 / 15)), places=8)

    def test_higher_correlation_gives_more_risk_than_assumed(self):
        n, daily = 10, 0.25 / np.sqrt(250)
        cov = daily ** 2 * (0.8 * np.ones((n, n)) + 0.2 * np.eye(n))
        r = X.covariance_risk([50_000.0] * n, 1_000_000.0, self.returns_with(cov, 1), 250, vols=[0.25] * n)
        self.assertGreater(r["sigma_covariance"], r["sigma_assumed"])

    def test_unknown_without_a_full_window(self):
        R = np.full((60, 2), 0.01)
        R[5, 1] = np.nan
        r = X.covariance_risk([1.0, 1.0], 10.0, R, 250)
        self.assertIsNone(r["sigma_covariance"])
        self.assertIn("complete 60-session", r["reason"])
