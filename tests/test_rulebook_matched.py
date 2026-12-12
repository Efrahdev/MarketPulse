"""Step 24: matched comparisons. Controls on the same date, sector, liquidity and volatility tercile and lane;
outcomes from the next open; block bootstrap over dates; Benjamini-Hochberg across the report."""
import sys
import unittest
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_rulebook_replay import market, prepared  # noqa: E402
from market_pulse.rulebook.challengers import matched as M  # noqa: E402


def strata_of(T, N, sector="S", liq=0, vol=0, lane="L"):
    return M.Strata(np.full((T, N), sector, dtype=object), np.full((T, N), liq), np.full((T, N), vol),
                    np.full((T, N), lane, dtype=object))


class Outcomes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p, cls.tax = market(seed=5)

    def test_next_open_to_open_less_round_trip(self):
        p, h = self.p, 5
        y = M.outcomes(p, h)
        op = p.raw["open"]
        t, j = 30, 7
        want = np.log(op[t + 1 + h, j] / op[t + 1, j]) + M.round_trip_log_cost(p.sessions[t])
        self.assertAlmostEqual(y[t, j], want, places=12)
        self.assertTrue(np.isnan(y[p.T - h - 1:]).all())
        self.assertTrue(np.isfinite(y[:p.T - h - 1]).all())
        self.assertLess(M.round_trip_log_cost(date(2025, 1, 1)), 0)

    def test_signal_day_and_later_rows_do_not_leak(self):
        p, h = self.p, 10
        base = M.outcomes(p, h)
        t = 40
        saved = p.raw["open"].copy()
        try:
            p.raw["open"][t] *= 1.37                       # the signal day's own open is not part of the trade
            p.raw["open"][t + h + 2:] *= 0.5               # nor is anything after the exit open
            y = M.outcomes(p, h)
        finally:
            p.raw["open"][:] = saved
        self.assertTrue(np.allclose(y[t], base[t], equal_nan=True))

    def test_split_does_not_move_returns(self):
        p0, _ = market(seed=5)
        p1, _ = market(seed=5, split=(3, 60))
        y0, y1 = M.outcomes(p0, 20), M.outcomes(p1, 20)
        self.assertTrue(np.allclose(y0[:, 3], y1[:, 3], equal_nan=True, atol=1e-9))


class Strata(unittest.TestCase):
    def test_terciles(self):
        x = np.array([[1, 2, 3, 4, 5, 6, np.nan, 9.0]])
        within = np.array([[1, 1, 1, 1, 1, 1, 1, 0]], bool)
        self.assertEqual(M.terciles(x, within).tolist(), [[0, 0, 1, 1, 2, 2, -1, -1]])
        self.assertTrue((M.terciles(np.array([[1.0, 2.0]]), np.ones((1, 2), bool)) == -1).all())

    def test_strata_from_inputs(self):
        p, tax = market(seed=4, T=120)
        st = M.strata(prepared(p, tax))
        t = 100
        self.assertEqual(st.sector.shape, (p.T, p.N))
        self.assertTrue(set(np.unique(st.volatility[t])) <= {-1, 0, 1, 2})
        self.assertTrue((st.volatility[t] >= 0).any())


class Pairs(unittest.TestCase):
    def test_controls_share_every_key(self):
        T, N = 1, 8
        st = strata_of(T, N)
        st.sector[0, 4:] = "B"
        st.volatility[0, 6] = 2
        flag = np.array([[1, 0, 0, np.nan, 1, 0, 0, 0]])
        y = np.array([[0.10, 0.02, 0.04, 5.0, 0.30, 0.10, 0.90, 0.20]])
        by_date, flagged, matched, controls = M.pair_effects(flag, y, st)
        # stock 0 vs 1, 2 (stock 3's flag is unknown); stock 4 vs 5, 7 (6 sits in another volatility tercile)
        self.assertEqual((flagged, matched, controls), (2, 2, 4))
        self.assertTrue(np.allclose(sorted(by_date[0]), sorted([0.10 - 0.03, 0.30 - 0.15])))

    def test_no_control_means_no_pair(self):
        st = strata_of(1, 3)
        st.lane[0, 1:] = "other"
        by_date, flagged, matched, _ = M.pair_effects(np.array([[1.0, 0, 0]]), np.array([[0.1, 0.2, 0.3]]), st)
        self.assertEqual((flagged, matched, by_date), (1, 0, {}))

    def test_unknown_strata_are_left_out(self):
        st = strata_of(1, 3)
        st.liquidity[0, 0] = -1
        _, flagged, _, _ = M.pair_effects(np.array([[1.0, 0, 0]]), np.zeros((1, 3)), st)
        self.assertEqual(flagged, 0)


    def test_keys_choose_the_controls(self):
        st = strata_of(1, 4)
        st.lane[0] = np.array(["A", "B", "A", "B"], dtype=object)
        st.resilience = np.full((1, 4), "positive", dtype=object)
        flag, y = np.array([[1.0, 0, 0, 0]]), np.array([[0.4, 0.1, 0.2, 0.3]])
        on_lane = M.pair_effects(flag, y, st)[0][0]
        on_res = M.pair_effects(flag, y, st, ("sector", "liquidity", "volatility", "resilience"))[0][0]
        self.assertAlmostEqual(on_lane[0], 0.2)
        self.assertAlmostEqual(on_res[0], 0.2)


class Inference(unittest.TestCase):
    def test_bootstrap_se_close_to_iid_formula(self):
        rng = np.random.default_rng(1)
        x = rng.normal(0, 1, 600)
        se = np.std(M.block_bootstrap(x, 1, 3000, 7), ddof=1)
        self.assertAlmostEqual(se, 1 / np.sqrt(600), delta=0.15 / np.sqrt(600))

    def test_blocks_widen_the_se_of_overlapping_windows(self):
        rng = np.random.default_rng(2)
        e = rng.normal(0, 1, 820)
        x = np.convolve(e, np.ones(20), "valid")           # 20-session overlapping sums, as an h=20 outcome
        iid = np.std(M.block_bootstrap(x, 1, 2000, 3), ddof=1)
        blk = np.std(M.block_bootstrap(x, 20, 2000, 3), ddof=1)
        self.assertGreater(blk, 2.5 * iid)

    def test_fixed_seed_reproduces(self):
        x = np.random.default_rng(3).normal(size=200)
        self.assertTrue(np.array_equal(M.block_bootstrap(x, 5, 100, 9), M.block_bootstrap(x, 5, 100, 9)))

    def test_benjamini_hochberg(self):
        # sorted 0.01, 0.03, 0.04, 0.20 scale to 0.04, 0.06, 0.0533, 0.20; the step-up minimum gives
        # 0.04, 0.0533, 0.0533, 0.20 back in the original order
        got = M.benjamini_hochberg([0.01, 0.04, 0.03, 0.20, np.nan])
        self.assertTrue(np.allclose(got[:4], [0.04, 0.16 / 3, 0.16 / 3, 0.20]))
        self.assertTrue(np.isnan(got[4]))


class Planted(unittest.TestCase):
    """A known effect is found with the right size; a coin-flip flag is not."""

    @classmethod
    def setUpClass(cls):
        cls.p, _ = market(seed=7, T=300)

    def run_with(self, effect, seed):
        p = self.p
        rng = np.random.default_rng(seed)
        h = 5
        st = strata_of(p.T, p.N)
        st.sector[:, p.N // 2:] = "B"
        flag = (rng.random((p.T, p.N)) < 0.2).astype(float)
        y = M.outcomes(p, h) + effect * flag
        return M.compare("x", flag, p, st, h, draws=800, y=y)

    def test_planted_effect(self):
        r = self.run_with(0.01, 11)
        self.assertAlmostEqual(r.estimate, 0.01, delta=3 * r.se)
        self.assertLess(r.p, 0.01)
        self.assertGreater(r.effective_dates, 10)
        self.assertFalse(r.underpowered)
        self.assertLessEqual(r.ci_low, r.estimate)
        self.assertGreaterEqual(r.ci_high, r.estimate)

    def test_null_flag_is_not_significant_after_adjustment(self):
        ps = [self.run_with(0.0, s).p for s in range(8)]
        self.assertTrue((M.benjamini_hochberg(ps) > 0.05).all())


class Report(unittest.TestCase):
    def test_report_on_prepared_market(self):
        p, tax = market(seed=3, T=200)
        inp = prepared(p, tax)
        st = M.strata(inp)
        state = inp.lead.state
        lead = np.where(state == "positive", 1.0, np.where(state == "not_positive", 0.0, np.nan))
        rng = np.random.default_rng(5)
        flags = {"coin": (rng.random((p.T, p.N)) < 0.3).astype(float), "lead": lead}
        rows = M.report(flags, p, st, horizons=(5, 20), draws=300)
        self.assertEqual(len(rows), 4)
        coin = [r for r in rows if r.lens == "coin"]
        self.assertTrue(all(r.pairs_matched > 0 for r in coin))
        self.assertTrue(all(np.isnan(r.p_adjusted) or r.p_adjusted >= r.p for r in rows))


class LensFlags(unittest.TestCase):
    def test_every_logged_lens_reports(self):
        from test_rulebook_challengers import build
        p, tax, inp, x = build()
        flags = M.lens_flags(inp, x)
        self.assertIn("accumulation_joint_state", flags)
        member = np.asarray(inp.uni.member, bool)
        for k, f in flags.items():
            self.assertTrue(np.isnan(f[~member]).all(), k)
            self.assertTrue(set(np.unique(f[np.isfinite(f)])) <= {0.0, 1.0}, k)
        both = flags["leader_and_resilient"]
        ok = np.isfinite(both)
        self.assertTrue((both[ok] <= flags["leadership_positive"][ok]).all())
        rows = M.report(flags, p, M.strata(inp), horizons=(5,), draws=200)
        self.assertEqual(len(rows), len(flags))
        # a lens that sets a matching key (the lane, the sector) is matched on the keys that remain
        self.assertTrue(all(r.pairs_matched > 0 for r in rows), [(r.lens, r.keys) for r in rows])
        lead = next(r for r in rows if r.lens == "leadership_positive")
        self.assertNotIn("lane", lead.keys)
        self.assertTrue(all(r.effective_dates <= r.dates for r in rows if np.isfinite(r.effective_dates)))
        self.assertEqual(len(M.as_rows(rows)), len(flags))


if __name__ == "__main__":
    unittest.main()
