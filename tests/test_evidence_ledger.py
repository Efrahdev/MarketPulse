"""Evidence ledger (tracker 26): exact statistics, outcome arithmetic, honest counting and the ledger's rules.

Synthetic data only (backtest/synthetic.py); no backtest on real data is run anywhere in this file.
"""
import math
import re
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse import stats  # noqa: E402
from market_pulse.backtest import evidence as ev, synthetic  # noqa: E402

FAST = {**ev.settings(), "permutations": 300, "bootstrap": 500}
NOW = datetime(2026, 12, 15, 9, 0)


def beta_cdf_oracle(x, a, b, steps=200_000):
    """Midpoint-rule integral of the Beta density: slow and independent of the continued fraction."""
    u = (np.arange(steps) + 0.5) / steps
    log_pdf = (a - 1) * np.log(u) + (b - 1) * np.log1p(-u) - (math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b))
    pdf = np.exp(log_pdf)
    return float(pdf[u <= x].sum() / steps)


class Stats(unittest.TestCase):
    def test_beta_cdf_closed_forms(self):
        for x in (0.1, 0.37, 0.9):
            self.assertAlmostEqual(stats.beta_cdf(x, 1, 1), x, places=12)
        # I_0.4(2, 3) = sum_{j=2..4} C(4, j) 0.4^j 0.6^(4-j) = 0.3456 + 0.1536 + 0.0256
        self.assertAlmostEqual(stats.beta_cdf(0.4, 2, 3), 0.5248, places=12)

    def test_beta_cdf_matches_numerical_integral(self):
        for x, a, b in ((0.2, 3.5, 7.5), (0.6, 12.5, 8.5), (0.3, 1.5, 20.5)):
            self.assertAlmostEqual(stats.beta_cdf(x, a, b), beta_cdf_oracle(x, a, b), places=4)
        # Jeffreys prior itself, Beta(1/2, 1/2): the arcsine law, 2/pi * asin(sqrt(x))
        for x in (0.01, 0.3, 0.77):
            self.assertAlmostEqual(stats.beta_cdf(x, 0.5, 0.5), 2 / math.pi * math.asin(math.sqrt(x)), places=10)

    def test_ppf_inverts_cdf(self):
        for q, a, b in ((0.05, 3.5, 7.5), (0.5, 1, 1), (0.95, 30.5, 2.5)):
            self.assertAlmostEqual(stats.beta_cdf(stats.beta_ppf(q, a, b), a, b), q, places=9)

    def test_jeffreys_interval(self):
        lo, hi = stats.jeffreys_interval(0, 10, 0.90)
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, stats.beta_ppf(0.95, 0.5, 10.5), places=12)
        lo, hi = stats.jeffreys_interval(10, 10)
        self.assertEqual(hi, 1.0)
        lo, hi = stats.jeffreys_interval(18, 30)
        self.assertLess(lo, 0.6)
        self.assertGreater(hi, 0.6)
        self.assertTrue(0 < lo < hi < 1)
        # more cases, same rate: a narrower interval
        lo2, hi2 = stats.jeffreys_interval(180, 300)
        self.assertLess(hi2 - lo2, hi - lo)
        with self.assertRaises(ValueError):
            stats.jeffreys_interval(11, 10)

    def test_spearman_with_ties_matches_slow_average_ranks(self):
        rng = np.random.default_rng(3)
        a = rng.integers(0, 6, 40).astype(float)
        b = a + rng.normal(0, 2, 40)
        b[[3, 7]] = np.nan

        def avg_rank(v):
            return np.array([np.sum(v < x) + (np.sum(v == x) - 1) / 2 for x in v])

        ok = ~np.isnan(b)
        want = np.corrcoef(avg_rank(a[ok]), avg_rank(b[ok]))[0, 1]
        self.assertAlmostEqual(stats.spearman(a, b), want, places=12)
        self.assertTrue(math.isnan(stats.spearman([1, 2, 3], [3, 2, 1])))  # fewer than 5 pairs

    def test_bootstrap_ci(self):
        self.assertIsNone(stats.bootstrap_mean_ci([1.0, 2.0]))
        lo, hi = stats.bootstrap_mean_ci(np.arange(100.0))
        self.assertLess(lo, 49.5)
        self.assertGreater(hi, 49.5)


class Outcomes(unittest.TestCase):
    close = np.array([[100.0, 50.0, 10.0],
                      [110.0, 50.0, 10.0],
                      [121.0, 55.0, 12.0],
                      [121.0, 60.5, np.nan]])
    open_ = np.array([[100.0, 50.0, 10.0],
                      [105.0, 52.0, 10.0],
                      [120.0, 54.0, 11.0],
                      [122.0, 60.0, 12.0]])
    members = np.array([[True, True, False],
                        [True, True, True],
                        [True, True, True],
                        [True, True, True]])

    def test_close_to_close_against_same_day_members(self):
        f = ev.forward_excess(self.close, self.members, 1)
        # t=0: stock 0 +10%, stock 1 0%, stock 2 not a member; market = 5%
        self.assertAlmostEqual(f[0, 0], math.log(1.10) - math.log(1.05), places=12)
        self.assertAlmostEqual(f[0, 1], math.log(1.00) - math.log(1.05), places=12)
        self.assertTrue(np.isnan(f[0, 2]))
        # t=2: stock 2 has no price at t=3: lost, and left out of the market too
        self.assertTrue(np.isnan(f[2, 2]))
        self.assertAlmostEqual(f[2, 0], math.log(1.0) - math.log(1.05), places=12)
        self.assertTrue(np.all(np.isnan(f[3])))           # window past the data

    def test_entry_at_next_open(self):
        f = ev.forward_excess(self.close, self.members, 2, self.open_)
        # t=0: entry open[1], exit close[2]: stock 0 121/105, stock 1 55/52
        r0, r1 = 121 / 105 - 1, 55 / 52 - 1
        m = (r0 + r1) / 2
        self.assertAlmostEqual(f[0, 0], math.log1p(r0) - math.log1p(m), places=12)
        self.assertAlmostEqual(f[0, 1], math.log1p(r1) - math.log1p(m), places=12)
        self.assertTrue(np.all(np.isnan(f[2:])))

    def test_independent_dates_never_overlap(self):
        p = synthetic.panel(T=120, N=30, seed=4)
        fwd = ev.forward_excess(p.close, p.members, 7, p.open)
        d = ev.independent_dates(np.where(p.members, p.score, np.nan), fwd, 7)
        self.assertTrue(all(b - a >= 7 for a, b in zip(d, d[1:])))
        self.assertGreaterEqual(len(d), (120 - 8) // 7)

    def test_deoverlap_and_clusters(self):
        e = np.zeros((12, 3), dtype=bool)
        e[[0, 2, 5, 9], 0] = True       # stock 0: 2 is inside 0's window (h=3), 5 and 9 count
        e[[1, 6], 1] = True
        self.assertEqual(ev.deoverlap(e, 3), [(0, 0), (1, 1), (5, 0), (6, 1), (9, 0)])
        self.assertEqual(ev.clusters([0, 1, 5, 6, 9], 3), [0, 0, 1, 1, 2])


class Detection(unittest.TestCase):
    """The ledger finds a planted edge, gets its sign right and reports nothing in noise."""

    def run_rank(self, edge, h, seed=1, T=300, N=100):
        p = synthetic.panel(T=T, N=N, edge=edge, seed=seed)
        hyp = ev.Hypothesis("planted", "rank", (h,))
        return ev.test(hyp, close=p.close, open_=p.open, members=p.members, score=p.score, cfg=FAST)[0]

    def run_event(self, edge, h, side=1, seed=1):
        p = synthetic.panel(T=300, N=100, edge=edge, seed=seed)
        hyp = ev.Hypothesis("planted events", "event", (h,), side=side)
        return ev.test(hyp, close=p.close, open_=p.open, members=p.members, events=p.score > 1.8, cfg=FAST)[0]

    def test_rank_edge_found_with_its_sign(self):
        r = self.run_rank(0.1, 1)
        self.assertEqual(ev.grade(r, 1, FAST), "evidence for")
        self.assertGreater(r["interval"][0], 0)
        self.assertGreater(r["top_minus_bottom_pct"], 0)
        self.assertGreater(r["first_half"], 0)
        self.assertGreater(r["second_half"], 0)
        self.assertEqual(ev.grade(self.run_rank(-0.1, 1), 1, FAST), "evidence against")

    def test_rank_noise_is_no_evidence(self):
        for seed in (2, 3, 4):
            self.assertEqual(ev.grade(self.run_rank(0.0, 5, seed=seed), 1, FAST), "no evidence")

    def test_rank_counts_only_independent_dates(self):
        r = self.run_rank(0.0, 10)
        self.assertLessEqual(r["independent"], 300 // 10)

    def test_few_dates_is_too_few_cases(self):
        r = self.run_rank(0.1, 20, T=200)
        self.assertLess(r["independent"], 30)
        self.assertEqual(ev.grade(r, 1, FAST), "too few cases")

    def test_event_edge_found(self):
        r = self.run_event(0.1, 1)
        self.assertEqual(ev.grade(r, 1, FAST), "evidence for")
        self.assertGreater(r["hit_rate"], 0.5)
        lo, hi = r["hit_interval"]
        self.assertTrue(0 < lo < r["hit_rate"] < hi < 1)
        self.assertGreaterEqual(r["lost"], 0)

    def test_event_side_short(self):
        self.assertEqual(ev.grade(self.run_event(0.1, 1, side=-1), 1, FAST), "evidence against")

    def test_event_noise_is_no_evidence(self):
        self.assertEqual(ev.grade(self.run_event(0.0, 5, seed=5), 1, FAST), "no evidence")

    def test_event_clusters_are_the_independent_count(self):
        r = self.run_event(0.0, 5)
        self.assertLessEqual(r["independent"], 300 // 5 + 1)
        self.assertGreater(r["cases"], r["independent"])

    def test_noise_false_positive_rate_is_near_alpha(self):
        hits = 0
        for seed in range(30):
            p = synthetic.panel(T=200, N=60, edge=0.0, seed=200 + seed)
            fwd = ev.forward_excess(p.close, p.members, 5, p.open)
            hits += ev.rank_test(np.where(p.members, p.score, np.nan), fwd, 5, cfg=FAST)["p_value"] < 0.05
        self.assertLessEqual(hits, 5)       # expect about 1.5 of 30

    def test_costs_reported_beside_gross(self):
        p = synthetic.panel(T=200, N=60, edge=0.1, seed=1)
        fwd = ev.forward_excess(p.close, p.members, 1, p.open)
        r = ev.event_test(p.score > 1.8, fwd, 1, members=p.members, cost_pct=0.2, cfg=FAST)
        self.assertAlmostEqual(r["estimate_after_costs"], r["estimate"] - 0.002, places=12)


class Grades(unittest.TestCase):
    base = {"independent": 40, "estimate": 0.01, "interval": (0.002, 0.02), "p_value": 0.01}

    def test_bonferroni_over_trials(self):
        self.assertEqual(ev.grade(self.base, 1, FAST), "evidence for")
        self.assertEqual(ev.grade(self.base, 10, FAST), "no evidence")      # 0.01 > 0.05 / 10

    def test_interval_covering_zero(self):
        self.assertEqual(ev.grade({**self.base, "interval": (-0.001, 0.02)}, 1, FAST), "no evidence")

    def test_minimum_independent_cases(self):
        self.assertEqual(ev.grade({**self.base, "independent": 29}, 1, FAST), "too few cases")
        self.assertEqual(ev.settings()["min_independent"], 30)


class LedgerRules(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.ledger = ev.Ledger(Path(self.dir.name) / "ledger.duckdb", FAST)
        self.hyp = ev.Hypothesis("near 52-week high", "rank", (5, 20), rationale="George and Hwang 2004")
        self.result = {"horizon": 5, "independent": 40, "cases": 4000, "estimate": 0.03,
                       "interval": (0.01, 0.05), "p_value": 0.001}

    def tearDown(self):
        self.dir.cleanup()

    def test_register_once_and_refuse_a_changed_definition(self):
        fp = self.ledger.register(self.hyp, NOW)
        self.assertEqual(self.ledger.register(self.hyp, NOW), fp)
        changed = ev.Hypothesis("near 52-week high", "rank", (5, 20, 60), rationale="George and Hwang 2004")
        with self.assertRaises(ValueError):
            self.ledger.register(changed, NOW)

    def test_record_needs_registration(self):
        with self.assertRaises(ValueError):
            self.ledger.record(self.hyp, self.result, data_source="synthetic", now=NOW)

    def test_real_data_refused_until_a_vendor_is_chosen(self):
        self.ledger.register(self.hyp, NOW)
        self.assertFalse(ev.settings()["real_data_enabled"])
        with self.assertRaises(ev.RealDataRefused):
            self.ledger.record(self.hyp, self.result, data_source="vendor", now=NOW)
        self.assertEqual(self.ledger.rows(), [])

    def test_trials_grow_and_raise_the_bar(self):
        self.ledger.register(self.hyp, NOW)
        grades = [self.ledger.record(self.hyp, {**self.result, "p_value": 0.004}, data_source="synthetic",
                                     now=NOW, first=date(2026, 1, 1), last=date(2026, 12, 1))["grade"]
                  for _ in range(15)]
        self.assertEqual(grades[0], "evidence for")              # 0.004 < 0.05 / 1
        self.assertEqual(grades[-1], "no evidence")              # 0.004 > 0.05 / 15
        rows = self.ledger.rows()
        self.assertEqual([r["trials"] for r in rows], list(range(1, 16)))
        self.assertEqual(self.ledger.trials("synthetic"), 15)
        self.assertEqual(self.ledger.trials("vendor"), 0)         # synthetic runs never raise the real bar

    def test_ledger_is_insert_only_and_separate_from_the_live_database(self):
        src = (ROOT / "src" / "market_pulse" / "backtest" / "evidence.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\b(UPDATE|DELETE|DROP|TRUNCATE)\b", src))
        self.assertNotIn("market_pulse.duckdb", src)
        self.assertEqual(ev.LEDGER.parent.name, "research")


class Isolation(unittest.TestCase):
    def test_live_app_imports_nothing_from_backtest(self):
        pkg = ROOT / "src" / "market_pulse"
        offenders = []
        for f in pkg.rglob("*.py"):
            if "backtest" in f.relative_to(pkg).parts:
                continue
            text = f.read_text(encoding="utf-8")
            if re.search(r"^\s*(from\s+market_pulse\.backtest|from\s+\.+backtest|import\s+market_pulse\.backtest)",
                         text, re.M):
                offenders.append(str(f.relative_to(pkg)))
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
