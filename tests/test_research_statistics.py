"""Plan step A5: research statistics keep ties as ties and measure baskets as money would.

The second audit (15 Dec 2026) showed research.spearman ranking equal scores by row order (six equal scores
against rising outcomes gave +1), terciles that could put one name in both groups, and a basket return that was
a geometric mean of logs. These tests pin the corrected behaviour."""
import math
import unittest

import numpy as np

from market_pulse.intelligence import research


class Spearman(unittest.TestCase):
    def test_equal_scores_have_no_correlation(self):
        self.assertTrue(math.isnan(research.spearman(np.ones(6), np.arange(6.0))))
        self.assertTrue(math.isnan(research.spearman(np.ones(6), -np.arange(6.0))))

    def test_ties_take_average_ranks(self):
        a = np.array([1, 1, 2, 3, 3, 4], dtype=float)
        b = np.array([10, 20, 30, 40, 50, 60], dtype=float)
        ra = np.array([0.5, 0.5, 2, 3.5, 3.5, 5])
        want = np.corrcoef(ra, np.arange(6.0))[0, 1]
        self.assertAlmostEqual(research.spearman(a, b), want, places=12)

    def test_row_order_does_not_matter(self):
        rng = np.random.default_rng(3)
        a, b = rng.integers(0, 4, 40).astype(float), rng.normal(size=40)
        p = rng.permutation(40)
        self.assertAlmostEqual(research.spearman(a, b), research.spearman(a[p], b[p]), places=12)

    def test_fewer_than_five_pairs_or_missing_values(self):
        self.assertTrue(math.isnan(research.spearman(np.arange(4.0), np.arange(4.0))))
        a = np.array([1, 2, np.nan, 4, 5, 6, 7.0])
        self.assertAlmostEqual(research.spearman(a, a), 1.0)


class Terciles(unittest.TestCase):
    def test_clean_split(self):
        bottom, top = research.terciles(np.arange(9.0))
        self.assertEqual(list(np.flatnonzero(bottom)), [0, 1, 2])
        self.assertEqual(list(np.flatnonzero(top)), [6, 7, 8])

    def test_a_tie_across_an_edge_is_left_out_not_split(self):
        x = np.array([1, 2, 3, 3, 5, 6, 7, 8, 9], dtype=float)   # the two 3s straddle the bottom third's edge
        bottom, top = research.terciles(x)
        self.assertEqual(list(x[bottom]), [1, 2])
        self.assertEqual(list(x[top]), [7, 8, 9])

    def test_groups_never_share_a_name(self):
        rng = np.random.default_rng(5)
        for _ in range(200):
            x = rng.integers(0, 4, rng.integers(6, 30)).astype(float)
            groups = research.terciles(x)
            if groups is not None:
                bottom, top = groups
                self.assertFalse((bottom & top).any())
                self.assertTrue((x[bottom].max() < x[top].min()))

    def test_unavailable_when_ties_leave_a_third_too_small(self):
        self.assertIsNone(research.terciles(np.ones(12)))
        self.assertIsNone(research.terciles(np.array([1, 1, 1, 1, 2, 3, 4, 5, 6.0])))  # bottom third would be empty

    def test_order_does_not_change_membership(self):
        x = np.array([4, 1, 3, 3, 9, 7, 2, 8, 5], dtype=float)
        p = np.random.default_rng(1).permutation(9)
        b1, t1 = research.terciles(x)
        b2, t2 = research.terciles(x[p])
        self.assertEqual(sorted(x[b1]), sorted(x[p][b2]))
        self.assertEqual(sorted(x[t1]), sorted(x[p][t2]))


class Basket(unittest.TestCase):
    def test_equal_capital_basket_by_hand(self):
        # Two stocks +10% and -10%, market flat: an equal-capital basket earns 0%, not the geometric -0.5%.
        log_rel = np.log1p(np.array([0.10, -0.10]))
        self.assertAlmostEqual(research.basket(log_rel), 0.0, places=12)

    def test_relative_to_a_common_benchmark(self):
        r, m = np.array([0.05, 0.15, -0.02]), 0.04
        log_rel = np.log1p(r) - np.log1p(m)
        self.assertAlmostEqual(research.basket(log_rel), (1 + r.mean()) / (1 + m) - 1, places=12)

    def test_evaluate_reports_the_basket_spread(self):
        # One date, 9 names: scores rank the outcomes perfectly; bottom third -6%, top third +6% relative.
        score = np.arange(9.0)[None, :]
        rel = np.array([-0.06] * 3 + [0.0] * 3 + [0.06] * 3)
        out = research.evaluate(score, np.log1p(rel)[None, :], 1)
        self.assertEqual(out["top_minus_bottom_tercile_pct"], 12.0)
        self.assertGreater(out["mean_ic"], 0.9)

    def test_evaluate_with_constant_scores_has_no_ic(self):
        out = research.evaluate(np.ones((3, 9)), np.random.default_rng(2).normal(size=(3, 9)), 1)
        self.assertEqual(out, {"dates": 0, "independent_dates": 0})


if __name__ == "__main__":
    unittest.main()
