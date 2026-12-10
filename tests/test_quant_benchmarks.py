import sys
from pathlib import Path
from unittest import TestCase

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.intelligence.benchmarks import interval_members


class IntervalMembership(TestCase):

    def test_first_session_requires_prior_evidence(self):
        eligible = np.array([[True], [True]])
        ret = np.array([[0.02], [0.03]])
        np.testing.assert_array_equal(
            interval_members(eligible, ret),
            [[False], [True]]
        )

    def test_membership_uses_previous_session(self):
        eligible = np.array([[False], [True], [False], [True]])
        ret = np.full((4, 1), 0.02)
        np.testing.assert_array_equal(
            interval_members(eligible, ret),
            [[False], [False], [True], [False]]
        )

    def test_nonfinite_returns_are_rejected(self):
        eligible = np.ones((2, 4), dtype=bool)
        ret = np.array([
            [0.01, 0.01, 0.01, 0.01],
            [np.nan, np.inf, -np.inf, 0.0]
        ])
        np.testing.assert_array_equal(
            interval_members(eligible, ret),
            [[False, False, False, False],
             [False, False, False, True]]
        )

    def test_empty_history_is_safe(self):
        eligible = np.empty((0, 3), dtype=bool)
        ret = np.empty((0, 3))
        self.assertEqual(interval_members(eligible, ret).shape, (0, 3))


class LiquidityWeights(TestCase):

    def test_proportional_weights_without_binding_cap(self):
        from market_pulse.intelligence.benchmarks import cap_weights
        w = cap_weights([2, 3, 5], 0.60)
        np.testing.assert_allclose(w, [0.2, 0.3, 0.5])

    def test_excess_weight_is_redistributed(self):
        from market_pulse.intelligence.benchmarks import cap_weights
        w = cap_weights([90, 5, 5], 0.40)
        np.testing.assert_allclose(w, [0.4, 0.3, 0.3])
        self.assertAlmostEqual(w.sum(), 1.0)

    def test_repeated_capping(self):
        from market_pulse.intelligence.benchmarks import cap_weights
        w = cap_weights([70, 20, 8, 2], 0.35)
        np.testing.assert_allclose(w, [0.35, 0.35, 0.24, 0.06])

    def test_exact_feasibility_boundary(self):
        from market_pulse.intelligence.benchmarks import cap_weights
        w = cap_weights([90, 20, 10, 5, 1], 0.20)
        np.testing.assert_allclose(w, [0.2] * 5)

    def test_infeasible_cap_and_zero_liquidity(self):
        from market_pulse.intelligence.benchmarks import cap_weights
        np.testing.assert_allclose(
            cap_weights([100, 0, 0], 0.40), [1, 0, 0]
        )
        np.testing.assert_allclose(
            cap_weights([10, 20, 30], 0.20), [1 / 3] * 3
        )

    def test_empty_or_zero_liquidity(self):
        from market_pulse.intelligence.benchmarks import cap_weights
        np.testing.assert_array_equal(cap_weights([0, 0], 0.20), [0, 0])
        self.assertEqual(cap_weights([], 0.20).size, 0)

    def test_invalid_inputs_are_rejected(self):
        from market_pulse.intelligence.benchmarks import cap_weights
        for raw in ([1, -1], [1, np.inf], [1, np.nan]):
            with self.assertRaises(ValueError):
                cap_weights(raw, 0.20)
        for cap in (0, -0.1, 1.1, np.nan, np.inf):
            with self.assertRaises(ValueError):
                cap_weights([1, 2], cap)


class LiquidityIntegration(TestCase):

    def test_fallback_tracks_actual_eligible_members_by_month(self):
        from datetime import date
        from market_pulse.intelligence.benchmarks import liquidity_weighted

        sessions = [
            date(2026, 12, 28),
            date(2026, 12, 29),
            date(2026, 12, 30),
            date(2027, 1, 4),
            date(2027, 1, 5)
        ]

        ret = np.zeros((5, 5))
        ret[1:, 0] = 0.10

        eligible = np.ones((5, 5), dtype=bool)
        eligible[:2, 3:] = False

        turnover = np.full((5, 5), 100.0)
        matrix = np.ones((1, 5), dtype=bool)

        returns, flags, _ = liquidity_weighted(
            sessions, ret, eligible, turnover, matrix, 0.20
        )

        np.testing.assert_array_equal(
            flags[:, 0], [False, True, True, False, False]
        )

        self.assertTrue(np.isnan(returns[0, 0]))
        self.assertAlmostEqual(returns[1, 0], 0.10 / 3)
        self.assertAlmostEqual(returns[2, 0], 0.10 * 1.1 / 3.1)
        self.assertAlmostEqual(returns[3, 0], 0.02)
        self.assertAlmostEqual(returns[4, 0], 0.10 * 1.1 / 5.1)

    def test_invalid_liquidity_is_excluded(self):
        from datetime import date
        from market_pulse.intelligence.benchmarks import liquidity_weighted

        sessions = [date(2026, 12, 1), date(2026, 12, 2)]
        ret = np.array([[0.0] * 5, [0.0, 0.0, 0.0, 0.02, 0.04]])
        eligible = np.ones((2, 5), dtype=bool)
        turnover = np.array([[np.inf, -1, 0, 100, 200]] * 2)
        matrix = np.ones((1, 5), dtype=bool)

        returns, flags, _ = liquidity_weighted(
            sessions, ret, eligible, turnover, matrix, 0.20
        )

        self.assertAlmostEqual(returns[1, 0], 0.03)
        self.assertTrue(flags[1, 0])

    def test_no_valid_liquidity_produces_no_benchmark(self):
        from datetime import date
        from market_pulse.intelligence.benchmarks import liquidity_weighted

        sessions = [date(2026, 12, 1), date(2026, 12, 2)]
        ret = np.full((2, 3), 0.02)
        eligible = np.ones((2, 3), dtype=bool)
        turnover = np.array([[0, np.nan, np.inf]] * 2)
        matrix = np.ones((1, 3), dtype=bool)

        returns, flags, _ = liquidity_weighted(
            sessions, ret, eligible, turnover, matrix, 0.20
        )

        self.assertTrue(np.isnan(returns).all())
        self.assertFalse(flags.any())

    def test_invalid_returns_suspend_unknown_portfolio(self):
        from datetime import date
        from market_pulse.intelligence.benchmarks import liquidity_weighted

        sessions = [
            date(2026, 12, 1),
            date(2026, 12, 2),
            date(2026, 12, 3)
        ]

        ret = np.array([[0.0], [np.inf], [0.04]])
        eligible = np.ones((3, 1), dtype=bool)
        turnover = np.full((3, 1), 100.0)
        matrix = np.ones((1, 1), dtype=bool)

        returns, flags, _ = liquidity_weighted(
            sessions, ret, eligible, turnover, matrix, 0.20
        )

        self.assertTrue(np.isnan(returns[1, 0]))
        self.assertTrue(np.isnan(returns[2, 0]))


class BetaEstimation(TestCase):

    def test_preferred_benchmark_is_not_spliced(self):
        from market_pulse.intelligence.benchmarks import beta_with_source

        stock = np.array([[0.02], [0.04], [0.06], [0.08]])
        primary = np.array([0.01, 0.02, np.nan, 0.04])
        fallback = stock[:, 0]

        beta, source = beta_with_source(
            stock, primary, fallback, 4, 3
        )

        self.assertAlmostEqual(beta[-1, 0], 2.0)
        self.assertEqual(source[-1, 0], "Nifty 500")

    def test_fallback_when_primary_history_is_insufficient(self):
        from market_pulse.intelligence.benchmarks import beta_with_source

        stock = np.array([[0.02], [0.04], [0.06], [0.08]])
        primary = np.array([0.01, np.nan, np.nan, 0.04])

        beta, source = beta_with_source(
            stock, primary, stock[:, 0], 4, 3
        )

        self.assertAlmostEqual(beta[-1, 0], 1.0)
        self.assertEqual(source[-1, 0], "universe equal weight")

    def test_source_is_selected_independently_per_stock(self):
        from market_pulse.intelligence.benchmarks import beta_with_source

        stock = np.array([
            [0.02, 0.02],
            [0.04, np.nan],
            [0.06, 0.06],
            [0.08, 0.08]
        ])

        primary = np.array([0.01, 0.02, np.nan, 0.04])
        fallback = stock[:, 0]

        beta, source = beta_with_source(
            stock, primary, fallback, 4, 3
        )

        np.testing.assert_allclose(beta[-1], [2.0, 1.0])
        np.testing.assert_array_equal(
            source[-1], ["Nifty 500", "universe equal weight"]
        )

    def test_zero_variance_uses_fallback(self):
        from market_pulse.intelligence.benchmarks import beta_with_source

        stock = np.array([[0.02], [0.04], [0.06]])
        primary = np.full(3, 0.01)

        beta, source = beta_with_source(
            stock, primary, stock[:, 0], 3, 3
        )

        self.assertAlmostEqual(beta[-1, 0], 1.0)
        self.assertEqual(source[-1, 0], "universe equal weight")

    def test_unavailable_when_both_benchmarks_fail(self):
        from market_pulse.intelligence.benchmarks import beta_with_source

        stock = np.array([[0.02], [0.04], [0.06]])
        primary = np.full(3, np.nan)
        fallback = np.zeros(3)

        beta, source = beta_with_source(
            stock, primary, fallback, 3, 3
        )

        self.assertTrue(np.isnan(beta[-1, 0]))
        self.assertEqual(source[-1, 0], "unavailable")

    def test_infinite_observations_are_excluded(self):
        from market_pulse.intelligence.benchmarks import rolling_beta

        stock = np.array([[0.02], [0.04], [np.inf], [0.08]])
        market = np.array([0.01, 0.02, 0.03, 0.04])

        beta = rolling_beta(stock, market, 4, 3)
        self.assertAlmostEqual(beta[-1, 0], 2.0)

    def test_provisional_beta_is_frozen(self):
        from market_pulse.intelligence.benchmarks import beta_with_source

        stock = np.array([[0.02], [0.04], [0.06], [0.80]])
        market = np.array([0.01, 0.02, 0.03, 0.04])

        beta, source = beta_with_source(
            stock, market, stock[:, 0], 4, 3,
            provisional=True
        )

        self.assertAlmostEqual(beta[-1, 0], 2.0)
        self.assertEqual(beta[-1, 0], beta[-2, 0])
        self.assertEqual(source[-1, 0], source[-2, 0])

        beta, source = beta_with_source(
            stock[:1], market[:1], stock[:1, 0], 4, 3,
            provisional=True
        )

        self.assertTrue(np.isnan(beta[0, 0]))
        self.assertEqual(source[0, 0], "unavailable")

    def test_residual_factor_matches_estimation_source(self):
        from market_pulse.intelligence.benchmarks import beta_factor

        primary = np.array([0.01, np.nan])
        fallback = np.array([0.02, 0.03])

        source = np.array([
            "Nifty 500", "universe equal weight", "unavailable"
        ])

        actual = beta_factor(primary, fallback, source)

        np.testing.assert_allclose(
            actual,
            [[0.01, 0.02, np.nan],
             [np.nan, 0.03, np.nan]],
            equal_nan=True
        )


class ReturnIntegrity(TestCase):

    def test_valid_index_prices(self):
        from market_pulse.intelligence.benchmarks import index_returns

        actual = index_returns([100, 102, 102, 105.06])

        np.testing.assert_allclose(
            actual, [np.nan, 0.02, 0.0, 0.03],
            equal_nan=True
        )

    def test_invalid_prices_break_adjacent_returns(self):
        from market_pulse.intelligence.benchmarks import index_returns

        for bad in (0, -10, np.nan, np.inf, -np.inf):
            actual = index_returns([100, bad, 105, 110])

            np.testing.assert_allclose(
                actual,
                [np.nan, np.nan, np.nan, 110 / 105 - 1],
                equal_nan=True
            )

    def test_overflowing_returns_are_rejected(self):
        from market_pulse.intelligence.benchmarks import index_returns

        actual = index_returns([1e-300, 1e300])

        self.assertTrue(np.isnan(actual).all())

    def test_missing_return_is_not_flat_performance(self):
        from market_pulse.intelligence.benchmarks import level

        np.testing.assert_allclose(
            level([0.02, 0.0, 0.03]),
            [102, 102, 105.06]
        )

        np.testing.assert_allclose(
            level([0.02, np.nan, 0.03]),
            [102, np.nan, np.nan],
            equal_nan=True
        )

    def test_index_columns_remain_independent(self):
        from market_pulse.intelligence.benchmarks import level

        actual = level([
            [0.10, 0.02],
            [np.nan, 0.00],
            [0.05, 0.03]
        ])

        np.testing.assert_allclose(
            actual,
            [[110, 102],
             [np.nan, 102],
             [np.nan, 105.06]],
            equal_nan=True
        )

    def test_impossible_returns_are_excluded(self):
        from market_pulse.intelligence.benchmarks import valid_returns

        actual = valid_returns(
            np.array([-1.5, -1.0, -0.99, 0, 0.10, np.inf, np.nan])
        )

        np.testing.assert_array_equal(
            actual,
            [False, False, True, True, True, False, False]
        )

        eligible = np.ones((2, 2), dtype=bool)
        ret = np.array([[0, 0], [-1.0, -1.5]])

        self.assertFalse(interval_members(eligible, ret).any())

    def test_invalid_index_base(self):
        from market_pulse.intelligence.benchmarks import level

        for base in (0, -100, np.nan, np.inf):
            with self.assertRaises(ValueError):
                level([0.02], base)


class BenchmarkCoverage(TestCase):

    def portfolio(self, sessions, ret, turnover, cap=0.5):
        from market_pulse.intelligence.benchmarks import liquidity_weighted
        ret = np.asarray(ret, dtype=float)
        return liquidity_weighted(
            sessions, ret, np.ones(ret.shape, dtype=bool),
            np.asarray(turnover, dtype=float),
            np.ones((1, ret.shape[1]), dtype=bool), cap
        )

    def test_missing_weight_suspends_until_rebalance(self):
        from datetime import date

        days = [
            date(2026, 12, 28), date(2026, 12, 29),
            date(2026, 12, 30), date(2027, 1, 4),
            date(2027, 1, 5)
        ]
        r, flags, c = self.portfolio(
            days,
            [[0, 0], [0.1, np.nan], [0.02, 0.04],
             [0.02, 0.04], [0, 0]],
            [[100, 100]] * 5
        )
        np.testing.assert_allclose(
            r[:, 0], [np.nan, np.nan, np.nan, 0.03, 0],
            equal_nan=True
        )
        np.testing.assert_allclose(
            c[:, 0], [np.nan, 0.5, np.nan, 1, 1],
            equal_nan=True
        )
        self.assertFalse(flags.any())

    def test_unallocated_stock_cannot_break_portfolio(self):
        from datetime import date

        r, flags, c = self.portfolio(
            [date(2026, 12, 1), date(2026, 12, 2)],
            [[0, 0, 0], [0.02, 0.04, np.nan]],
            [[100, 100, 0]] * 2
        )
        self.assertAlmostEqual(r[1, 0], 0.03)
        self.assertEqual(c[1, 0], 1)
        self.assertFalse(flags[1, 0])

    def test_zero_coverage_differs_from_unknown_weights(self):
        from datetime import date

        r, _, c = self.portfolio(
            [date(2026, 12, d) for d in (1, 2, 3)],
            [[0, 0], [np.nan, np.nan], [0.02, 0.04]],
            [[100, 100]] * 3
        )
        self.assertTrue(np.isnan(r).all())
        self.assertEqual(c[1, 0], 0)
        self.assertTrue(np.isnan(c[2, 0]))

    def test_unallocated_portfolio_can_initialise_later(self):
        from datetime import date

        r, _, c = self.portfolio(
            [date(2026, 12, d) for d in (1, 2, 3)],
            [[0, 0], [0.02, 0.04], [0.02, 0.04]],
            [[np.nan, np.nan], [100, 100], [100, 100]]
        )
        self.assertTrue(np.isnan(c[1, 0]))
        self.assertEqual(c[2, 0], 1)
        self.assertAlmostEqual(r[2, 0], 0.03)

    def test_equal_weight_coverage(self):
        from market_pulse.intelligence.benchmarks import (
            prior_eligible, membership_coverage, equal_weight
        )

        eligible = np.array([
            [True, True, False],
            [True, False, True],
            [True, True, True]
        ])

        ret = np.array([
            [0, 0, 0],
            [0, np.nan, 0.02],
            [np.nan, 0.02, 0.03]
        ])

        expected = prior_eligible(eligible)
        observed = interval_members(eligible, ret)
        matrix = np.array([
            [True, True, False],
            [False, False, True]
        ])

        np.testing.assert_allclose(
            membership_coverage(expected, observed),
            [np.nan, 0.5, 0.5], equal_nan=True
        )

        np.testing.assert_allclose(
            membership_coverage(expected, observed, matrix),
            [[np.nan, np.nan], [0.5, np.nan], [0, 1]],
            equal_nan=True
        )

        np.testing.assert_allclose(
            equal_weight(ret, observed),
            [np.nan, 0, 0.03], equal_nan=True
        )
