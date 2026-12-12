"""Step 17: delivery lenses. Hand toy, smearing, split basis, look-ahead, deal days, free float, timing."""
import dataclasses
import sys
import unittest
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from rulebook_fixtures import synthetic_panel, weekdays  # noqa: E402
from market_pulse.rulebook.lenses import delivery as D  # noqa: E402


def panel(V, Dq, factor=None):
    V, Dq = np.asarray(V, float), np.asarray(Dq, float)
    T, N = V.shape
    p = synthetic_panel(weekdays(date(2024, 1, 1), T), tuple(f"S{j}" for j in range(N)), np.full((T, N), 100.0))
    raw = dict(p.raw, volume=V, delivery_qty=Dq)
    return dataclasses.replace(p, raw=raw, factor=np.ones((T, N)) if factor is None else np.asarray(factor, float))


def random_flow(T=200, N=3, seed=1):
    rng = np.random.default_rng(seed)
    V = np.exp(rng.normal(13, 0.5, (T, N)))
    Dq = V * np.clip(np.exp(rng.normal(-0.8, 0.3, (T, N))), 0.01, 1.0)
    return V, Dq


class Toy(unittest.TestCase):
    def test_hand_case_window_3(self):
        V = np.array([[2.0], [4.0], [8.0], [16.0]])
        Dq = np.array([[1.0], [2.0], [4.0], [10.0]])
        p = panel(V, Dq)
        q = D.qualified(Dq, V)
        dh = D.expected_delivery(Dq, V, q, p.factor, window=3)
        self.assertTrue(np.isnan(dh[:3, 0]).all())
        self.assertAlmostEqual(dh[3, 0], 8.0)                  # ln D = ln V - ln 2 exactly, smearing factor 1
        m = D.measure(p, fit_window=3, sum_window=1)
        self.assertAlmostEqual(m.excess_sum[3, 0], 2.0)         # max(10 - 8, 0)
        self.assertAlmostEqual(m.surprise[3, 0], np.log(10 / 8))

    def test_smearing_matches_an_explicit_fit(self):
        V, Dq = random_flow()
        p = panel(V, Dq)
        dh = D.expected_delivery(Dq, V, D.qualified(Dq, V), p.factor)
        t, j = 150, 1
        x, y = np.log(V[t - 60:t, j]), np.log(Dq[t - 60:t, j])
        A = np.column_stack([np.ones(60), x])
        coef = np.linalg.lstsq(A, y, rcond=None)[0]
        smear = np.exp(y - A @ coef).mean()
        self.assertAlmostEqual(dh[t, j], np.exp(coef[0] + coef[1] * np.log(V[t, j])) * smear, places=6)
        self.assertGreater(smear, 1.0)                          # Jensen: the naive back-transform is too low


class Basis(unittest.TestCase):
    def test_a_split_restates_quantities_without_breaking_the_fit(self):
        V, Dq = random_flow(T=160, N=1)
        s = 100
        V2, D2 = V.copy(), Dq.copy()
        V2[s:] *= 2
        D2[s:] *= 2
        f = np.ones_like(V)
        f[s] = 0.5
        a = D.measure(panel(V, Dq))
        b = D.measure(panel(V2, D2, f))
        np.testing.assert_allclose(b.expected[:s], a.expected[:s], rtol=1e-12)
        np.testing.assert_allclose(b.expected[s:], 2 * a.expected[s:], rtol=1e-10)
        np.testing.assert_allclose(b.ed20_fallback, a.ed20_fallback, rtol=1e-10, equal_nan=True)
        np.testing.assert_allclose(b.vs_own_normal, a.vs_own_normal, atol=1e-10, equal_nan=True)


class LookAhead(unittest.TestCase):
    def test_rows_after_t_do_not_change_t(self):
        V, Dq = random_flow(T=180)
        base = D.measure(panel(V, Dq))
        rng = np.random.default_rng(9)
        for t in (90, 130, 170):
            V2, D2 = V.copy(), Dq.copy()
            V2[t + 1:] = rng.permutation(V2[t + 1:]) * 3
            D2[t + 1:] = rng.permutation(D2[t + 1:]) * 0.5
            f = np.ones_like(V)
            f[t + 1:] = 0.5
            out = D.measure(panel(V2, D2, f))
            for name in ("expected", "excess_sum", "ed20_fallback", "vs_own_normal", "volume_z"):
                np.testing.assert_array_equal(getattr(out, name)[:t + 1], getattr(base, name)[:t + 1])


class Rules(unittest.TestCase):
    def test_deal_day_is_not_qualified_and_is_flagged(self):
        V, Dq = random_flow(T=120, N=1)
        deals = np.zeros_like(V, bool)
        deals[100, 0] = True
        m = D.measure(panel(V, Dq), deal_day=deals)
        self.assertTrue(np.isnan(m.surprise[100, 0]))
        self.assertTrue(m.contamination[100, 0])
        self.assertTrue(np.isfinite(m.surprise[101, 0]))

    def test_ed20_is_unknown_without_free_float_and_divides_by_it_when_known(self):
        V, Dq = random_flow(T=120, N=1)
        p = panel(V, Dq)
        m = D.measure(p)
        self.assertTrue(np.isnan(m.ed20).all())
        self.assertEqual(m.ed20_reason[110, 0], "no point-in-time free float")
        ff = np.full_like(V, 1e7)
        m2 = D.measure(p, free_float=ff)
        self.assertAlmostEqual(m2.ed20[110, 0], m.excess_sum[110, 0] / 1e7)
        self.assertTrue(np.isnan(m2.ed20[60, 0]))               # fewer than 20 sessions with D_hat

    def test_short_selling_is_read_the_next_evening(self):
        V, Dq = random_flow(T=10, N=1)
        ss = np.full_like(V, np.nan)
        ss[4, 0] = 1000.0
        m = D.measure(panel(V, Dq), short_sold=ss)
        self.assertTrue(np.isnan(m.short_sold_share[4, 0]))
        self.assertAlmostEqual(m.short_sold_share[5, 0], 1000.0 / V[4, 0])

    def test_volume_spike_without_delivery_is_flagged(self):
        V, Dq = random_flow(T=120, N=1)
        V[110, 0] *= 20
        Dq[110, 0] = Dq[109, 0]
        m = D.measure(panel(V, Dq))
        self.assertEqual(m.volume_without_delivery[110, 0], 1.0)
        self.assertEqual(np.nansum(m.volume_without_delivery[:110]), 0.0)

    def test_delivery_pct_is_never_above_one_on_clean_rows(self):
        V, Dq = random_flow()
        m = D.measure(panel(V, Dq))
        self.assertTrue((m.pct[np.isfinite(m.pct)] <= 1).all())


if __name__ == "__main__":
    unittest.main()


class SignedAndCalibrated(unittest.TestCase):
    """Fix 3 (outside review): signed sum, percentiles, persistence, concentration, cap at volume, median baseline."""

    def test_signed_sum_persistence_and_concentration_by_hand(self):
        V, Dq = random_flow(T=400, N=2)
        d = D.measure(panel(V, Dq))
        t, j = 300, 1
        res = Dq[:, j] - d.expected[:, j]
        rows = np.flatnonzero(np.isfinite(d.surprise[:t + 1, j]))[-20:]
        self.assertAlmostEqual(d.signed_sum[t, j], res[rows].sum(), places=4)
        self.assertEqual(d.persistence[t, j], (res[rows] > 0).sum())
        pos = np.maximum(res[rows], 0)
        self.assertAlmostEqual(d.concentration[t, j], pos.max() / pos.sum())
        self.assertAlmostEqual(d.excess_sum[t, j], pos.sum(), places=4)
        # on noise around the expected level the positive part keeps growing; the signed sum does not
        ok = np.isfinite(d.signed_sum) & np.isfinite(d.excess_sum)
        self.assertTrue((d.excess_sum[ok] >= d.signed_sum[ok] - 1e-6).all())
        self.assertLess(abs(np.nanmedian(d.signed_sum[ok] / d.excess_sum[ok])), 0.5)

    def test_percentiles_against_own_history(self):
        V, Dq = random_flow(T=400, N=1)
        d = D.measure(panel(V, Dq))
        t = 380
        past = d.ed20_fallback[t - 250:t, 0]
        if np.isfinite(past).all() and np.isfinite(d.ed20_fallback[t, 0]):
            cur = d.ed20_fallback[t, 0]
            want = 100 * ((past < cur).sum() + 0.5 * (past == cur).sum()) / 250
            self.assertAlmostEqual(d.ed20_fallback_pct[t, 0], want)
        else:
            self.fail("fixture should give a full history")
        self.assertTrue(np.isnan(d.ed20_pct).all())         # no free float: ED20 and its percentile unknown

    def test_expected_delivery_never_exceeds_volume(self):
        rng = np.random.default_rng(4)
        T = 200
        V = np.exp(rng.normal(13, 1.2, (T, 1)))
        Dq = np.minimum(V, np.exp(5.8) * np.sqrt(V) * np.exp(rng.normal(0, 0.1, (T, 1))))   # elasticity 1/2
        d = D.measure(panel(V, Dq))
        ok = np.isfinite(d.expected)
        self.assertTrue((d.expected[ok] <= V[ok] + 1e-9).all())
        self.assertTrue(d.capped.any())

    def test_median_baseline(self):
        V, _ = random_flow(T=150, N=1)
        Dq = 0.4 * V
        d = D.measure(panel(V, Dq))
        ok = np.isfinite(d.expected_median)
        self.assertTrue(ok[61:].all() and not ok[:60].any())
        np.testing.assert_allclose(d.expected_median[ok], 0.4 * V[ok])
        np.testing.assert_allclose(d.surprise_median[ok], 0.0, atol=1e-12)
        self.assertTrue((d.ed20_fallback_median[np.isfinite(d.ed20_fallback_median)] < 1e-9).all())
