"""Step 6: L+ (frozen H20 candidate rule) and the logged H60 label."""
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from rulebook_fixtures import factor_market, synthetic_panel, weekdays  # noqa: E402
from market_pulse.rulebook import kernels  # noqa: E402
from market_pulse.rulebook.lenses import leadership_h60  # noqa: E402
from market_pulse.rulebook.live import leadership as L  # noqa: E402


def fake_run(score, pct, n, daily, a, u, eligible, h=20):
    """A KernelRun stand-in holding only what leadership.measure reads (one row, k cells)."""
    arr = lambda x: np.array([x], dtype=float)  # noqa: E731
    rk = SimpleNamespace(score=arr(score), percentile=arr(pct), population=np.array([n]),
                         scale=arr(daily) * np.sqrt(h))
    rel = {"absolute_horizon_log": {h: arr(a)}, "peer": SimpleNamespace(horizon_log={h: arr(u)}),
           "eligible": np.array([eligible], dtype=bool)}
    return SimpleNamespace(relative=rel, ranking={"rankings": {"peer": {h: rk}}})


class Gates(unittest.TestCase):
    def cells(self, **over):
        base = dict(score=[2.0], pct=[100.0], n=[6], daily=[0.01], a=[0.05], u=[0.03], eligible=[True])
        base.update({k: [v] if not isinstance(v, list) else v for k, v in over.items()})
        return L.measure(fake_run(**base))

    def test_top_rank_with_positive_logs_qualifies(self):
        self.assertEqual(self.cells().state[0, 0], L.POSITIVE)

    def test_exactly_twenty_bp_qualifies_and_a_tiny_scale_is_unknown(self):
        self.assertEqual(self.cells(daily=0.002).state[0, 0], L.POSITIVE)
        out = self.cells(daily=0.00001, score=3016.41)
        self.assertEqual(out.state[0, 0], L.UNKNOWN)
        self.assertEqual(out.reason[0, 0], "daily scale below 20 bp")
        self.assertTrue(out.descriptive_leader[0, 0])          # descriptive, but not reliable

    def test_the_boundary_is_exact_with_no_rounding_allowance(self):
        # UP-1R9 boundary: the next double below 0.002 is below 20 bp; the old 1e-12 allowance let it in.
        run = fake_run([2.0], [100.0], [6], [0.002], [0.05], [0.03], [True])
        run.ranking["rankings"]["peer"][20].scale = np.array([np.nextafter(0.002, 0) * np.sqrt(20)])
        daily = run.ranking["rankings"]["peer"][20].scale / np.sqrt(20)
        out = L.measure(run)
        self.assertEqual(out.state[0, 0], L.POSITIVE if daily[0] >= 0.002 else L.UNKNOWN)
        self.assertLess(np.nextafter(0.002, 0), 0.002)
        for k in range(1, 4001):                                # the gate is exactly the literal expression
            sc = np.array([k * 1e-6 * np.sqrt(20)])
            run.ranking["rankings"]["peer"][20].scale = sc
            want = L.POSITIVE if (sc / np.sqrt(20))[0] >= 0.002 else L.UNKNOWN
            self.assertEqual(L.measure(run).state[0, 0], want, k)

    def test_rank_eighty_is_inclusive_and_seventy_nine_is_known_not_positive(self):
        self.assertEqual(self.cells(pct=80.0).state[0, 0], L.POSITIVE)
        out = self.cells(pct=79.9)
        self.assertEqual(out.state[0, 0], L.NOT_POSITIVE)
        self.assertEqual(out.reason[0, 0], "rank below 80")

    def test_each_log_must_be_positive(self):
        self.assertEqual(self.cells(a=0.0).reason[0, 0], "absolute log not positive")
        self.assertEqual(self.cells(u=-0.01).reason[0, 0], "peer-relative log not positive")

    def test_invalid_inputs_are_unknown_never_not_a_leader(self):
        self.assertEqual(self.cells(score=np.nan).state[0, 0], L.UNKNOWN)
        self.assertEqual(self.cells(pct=np.nan, n=4).reason[0, 0], "peer cohort has fewer than 5 finite scores")
        self.assertEqual(self.cells(u=np.nan).state[0, 0], L.UNKNOWN)

    def test_not_eligible_today(self):
        out = self.cells(eligible=False)
        self.assertEqual(out.state[0, 0], L.INELIGIBLE)

    def test_gold_ranks_of_five_distinct_scores(self):
        from market_pulse.intelligence import stock_ranking
        pct, n = stock_ranking.percentiles(np.array([[1.0, 2, 3, 4, 5]]), np.array([["c"] * 5]))
        np.testing.assert_array_equal(pct[0], [0, 25, 50, 75, 100])


class OnKernels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        close, tax = factor_market(260, seed=11)
        days = weekdays(date(2024, 1, 1), 260)
        cls.panel = synthetic_panel(days, tuple(tax), close)
        cls.tax = tax
        cls.out = kernels.run(cls.panel, kernels.assumed_reference(cls.panel, members=tax, classification=tax))

    def test_some_leaders_and_unknown_during_warmup(self):
        h20 = L.measure(self.out)
        self.assertTrue((h20.state[-40:] == L.POSITIVE).any())
        self.assertTrue((h20.state[-40:] == L.NOT_POSITIVE).any())
        self.assertFalse(np.isin(h20.state[:80], (L.POSITIVE, L.NOT_POSITIVE)).any())  # 60 + 20 warm-up

    def test_positive_cells_satisfy_every_gate(self):
        h20 = L.measure(self.out)
        pos = h20.state == L.POSITIVE
        self.assertTrue((h20.percentile[pos] >= 80).all())
        self.assertTrue((h20.absolute_log[pos] > 0).all() and (h20.peer_log[pos] > 0).all())
        self.assertTrue((h20.daily_scale[pos] >= 0.002).all())

    def test_h60_maturity_labels(self):
        h20, h60 = L.measure(self.out), leadership_h60.measure(self.out)
        m = leadership_h60.maturity(h20, h60)
        pos = h20.state == L.POSITIVE
        self.assertTrue(np.isin(m[pos], ("new", "established", "unknown")).all())
        self.assertTrue((m[~pos] == None).all())  # noqa: E711

    def test_later_rows_never_change_earlier_states(self):
        t = 230
        p = synthetic_panel(list(self.panel.sessions[:t + 1]), self.panel.ids, self.panel.raw["close"][:t + 1])
        short = L.measure(kernels.run(p, kernels.assumed_reference(p, members=self.tax, classification=self.tax)))
        np.testing.assert_array_equal(short.state, L.measure(self.out).state[:t + 1])


if __name__ == "__main__":
    unittest.main()
