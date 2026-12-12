"""Step 22: weighted participation (frozen 50:50 recipe on the Phase 4D kernel) and industry clusters."""
import dataclasses
import math
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_rulebook_structure import make, random_bars  # noqa: E402
from market_pulse.intelligence.participation import Status  # noqa: E402
from market_pulse.rulebook.lenses import participation as P  # noqa: E402


def data(T=120, N=4, seed=1):
    o, h, l, c, v, pc = random_bars(T, N, seed)
    rng = np.random.default_rng(seed)
    d = v * rng.uniform(0.2, 0.8, v.shape)
    p = make(o, h, l, c, v, prev=pc)
    p.raw["delivery_qty"] = d
    oi = 1e6 * np.exp(np.cumsum(rng.normal(0, 0.03, (T, N)), axis=0))
    return p, oi


def pct20(x, rows, t):
    """Oracle: mid-rank of x[t] among x at the 20 previous rows in `rows`."""
    prior = [r for r in rows if r < t][-20:]
    if len(prior) < 20:
        return np.full(x.shape[1], np.nan)
    v = x[prior]
    return 100 * ((v < x[t]).sum(0) + 0.5 * (v == x[t]).sum(0)) / 20


class Recipe(unittest.TestCase):
    def test_matches_an_independent_oracle(self):
        p, oi = data()
        ex = (p.sessions[30], p.sessions[60], p.sessions[90])
        m = P.measure(p, oi, ex)
        D = p.raw["delivery_qty"]
        F = D / p.raw["volume"]
        dF = np.full_like(F, np.nan)
        dF[1:] = 100 * (F[1:] - F[:-1])
        dO = np.full_like(oi, np.nan)
        dO[1:] = oi[1:] - oi[:-1]
        prop = np.full_like(oi, np.nan)
        prop[1:] = dO[1:] / oi[:-1]
        T = p.T
        opp_oi = [t for t in range(1, T) if p.sessions[t - 1] not in ex]
        for t in (40, 75, 119):
            sd = 0.5 * pct20(D, range(T), t) + 0.5 * pct20(dF, range(1, T), t)
            np.testing.assert_allclose(m.delivery_only[t], sd)
            soi = 0.5 * pct20(dO, opp_oi, t) + 0.5 * pct20(prop, opp_oi, t)
            np.testing.assert_allclose(m.oi_only[t], soi)
            np.testing.assert_allclose(m.combined[t], 0.5 * soi + 0.5 * sd)

    def test_session_after_expiry_is_structural_not_missing(self):
        p, oi = data()
        ex = (p.sessions[60],)
        m = P.measure(p, oi, ex)
        self.assertTrue(np.isnan(m.oi_only[61]).all())
        self.assertTrue((m.oi_status[61] == Status.STRUCTURAL).all())
        self.assertTrue(np.isfinite(m.oi_only[62]).all())          # one structural row does not break history

    def test_corporate_action_resets_units(self):
        p, oi = data()
        f = np.ones((p.T, p.N))
        f[50, 2] = 0.5
        p2 = dataclasses.replace(p, factor=f)
        m = P.measure(p2, oi, ())
        self.assertTrue(np.isnan(m.delivery_only[50:70, 2]).all())
        self.assertEqual(m.delivery_status[55, 2], Status.UNIT_RESET)
        self.assertTrue(np.isfinite(m.delivery_only[75, 2]))
        self.assertTrue(np.isfinite(m.delivery_only[55, 1]))

    def test_both_components_required(self):
        p, oi = data()
        p.raw["delivery_qty"][80, 0] = p.raw["volume"][80, 0] * 1.1   # delivery above volume: not qualified
        m = P.measure(p, oi, ())
        self.assertTrue(np.isnan(m.delivery_only[80, 0]))
        self.assertTrue(np.isnan(m.combined[80, 0]))
        self.assertTrue(np.isfinite(m.oi_only[80, 0]))

    def test_without_futures_only_delivery(self):
        p, _ = data()
        m = P.measure(p)
        self.assertTrue(np.isnan(m.oi_only).all() and np.isnan(m.combined).all())
        self.assertTrue(np.isfinite(m.delivery_only[100]).all())


class Ranking(unittest.TestCase):
    def test_rank_within_the_day(self):
        r = P.rank_today([10, 30, 30, np.nan, 5], [True, True, True, True, False])
        np.testing.assert_allclose(r, [100 / 6, 400 / 6, 400 / 6, np.nan, np.nan])

    def test_reconcile(self):
        p, oi = data()
        m = P.measure(p, oi, ())
        d, s = p.sessions[100], p.symbol[100, 1]
        good = {(d, s): {"combined": float(m.combined[100, 1]), "delivery_only": float(m.delivery_only[100, 1])}}
        self.assertTrue(P.reconcile(m, p, good)["identical"])
        bad = {(d, s): {"combined": float(m.combined[100, 1]) + 1}}
        out = P.reconcile(m, p, bad)
        self.assertEqual(out["mismatches"], 1)
        self.assertFalse(out["identical"])


class Clusters(unittest.TestCase):
    def test_one_industry_fact(self):
        T, N = 1, 8
        flag = np.array([[1, 1, 1, 0, 0, 0, 0, np.nan]])
        ind = np.array([["bank", "bank", "bank", "bank", "it", "it", "it", "it"]], dtype=object)
        c = P.clusters(flag, ind)
        rate = 3 / 7
        self.assertEqual(c.showing[0, 0], 3)
        self.assertEqual(c.known[0, 0], 4)
        self.assertAlmostEqual(c.tail_p[0, 0], 4 * rate ** 3 * (1 - rate) + rate ** 4)
        self.assertEqual(c.tail_p[0, 4], 1.0)
        self.assertEqual(c.known[0, 7], 3)                 # the unknown member still carries its industry's fact
        np.testing.assert_array_equal(c.share[0, :4], 0.75)

    def test_small_industries_are_unknown(self):
        flag = np.array([[1, 1, 0, 0, 0]], float)
        ind = np.array([["a", "a", "b", "b", "b"]], dtype=object)
        c = P.clusters(flag, ind)
        self.assertTrue(np.isnan(c.tail_p[0, :2]).all())
        self.assertTrue(np.isfinite(c.tail_p[0, 2:]).all())

    def test_binomial_tail(self):
        self.assertAlmostEqual(P.binomial_tail(2, 3, 0.5), 0.5)
        self.assertEqual(P.binomial_tail(0, 5, 0.3), 1.0)


class LookAhead(unittest.TestCase):
    def test_rows_after_t_do_not_change_t(self):
        p, oi = data(T=150)
        ex = (p.sessions[40], p.sessions[80], p.sessions[120])
        base = P.measure(p, oi, ex)
        for t in (70, 110, 140):
            q = dataclasses.replace(p, raw={k: v.copy() for k, v in p.raw.items()})
            q.raw["delivery_qty"][t + 1:] *= 0.3
            q.raw["volume"][t + 1:] *= 2
            o2 = oi.copy()
            o2[t + 1:] *= 5
            out = P.measure(q, o2, ex)
            for name in ("oi_only", "delivery_only", "combined"):
                np.testing.assert_array_equal(getattr(out, name)[:t + 1], getattr(base, name)[:t + 1], err_msg=name)


if __name__ == "__main__":
    unittest.main()
