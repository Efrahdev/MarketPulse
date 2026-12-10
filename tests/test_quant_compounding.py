"""Strict compounding and analytical interval tests."""
import math
from unittest import TestCase

import numpy as np

from market_pulse.intelligence import returns as R


class Compounding(TestCase):

    def test_compounding_round_trip(self):
        self.assertAlmostEqual(
            float(R.compound_returns([0.2,-1/6])),
            0.0,places=14
        )

    def test_invalid_intervals(self):
        for bad in (np.nan,np.inf,-1,-1.1):
            self.assertTrue(np.isnan(
                R.compound_returns([0.1,bad,0.1])
            ))

    def test_empty_interval(self):
        self.assertTrue(np.isnan(
            R.compound_returns([])
        ))

        self.assertEqual(
            R.compound_returns(
                np.empty((0,3))
            ).shape,(3,)
        )

    def test_independent_stock_columns(self):
        actual = R.compound_returns([
            [0.1,0.2,np.nan],
            [0.1,-0.1,0.2]
        ])

        np.testing.assert_allclose(
            actual,[0.21,0.08,np.nan],
            atol=1e-14,equal_nan=True
        )

    def test_rolling_window_recovers_after_gap(self):
        actual = R.rolling_compound(
            [0.02,0.01,np.nan,0.03,0.01,0.02],
            3
        )

        np.testing.assert_allclose(
            actual,
            [np.nan]*5+[1.03*1.01*1.02-1],
            atol=1e-14,equal_nan=True
        )

    def test_strict_rolling_log_values(self):
        actual = R.rolling_log_sum(
            [1,2,np.inf,3,4],2
        )

        np.testing.assert_allclose(
            actual,[np.nan,3,np.nan,np.nan,7],
            equal_nan=True
        )

    def test_invalid_windows(self):
        for window in (0,-1,1.5,True):
            with self.assertRaises(ValueError):
                R.rolling_compound([0.1],window)

        self.assertTrue(np.isnan(
            R.rolling_compound([0.1],2)
        ).all())

    def test_special_session_folding(self):
        prices = [14106,14573,14205]

        exchange = R.adjacent_returns(prices)

        actual = R.fold_intervals(
            exchange,[0,2]
        )

        np.testing.assert_allclose(
            actual,[np.nan,14205/14106-1],
            atol=1e-14,equal_nan=True
        )

    def test_invalid_interval_endpoints(self):
        for ends in (
            [-1,2],[0,4],[1,1],[2,1],[0.5,2]
        ):
            with self.assertRaises(ValueError):
                R.fold_intervals(
                    [0.1,0.2,0.3],ends
                )

        actual = R.fold_intervals(
            [0.1,np.nan,0.2,0.3],
            [0,2,3]
        )

        np.testing.assert_allclose(
            actual,[np.nan,np.nan,0.3],
            atol=1e-14,equal_nan=True
        )

    def test_randomised_scalar_compounding_oracle(self):
        rng = np.random.default_rng(20261209)

        for _ in range(500):

            n = int(rng.integers(1,61))
            value = rng.uniform(-0.15,0.15,n)

            expected = math.prod(
                1+float(x) for x in value
            )-1

            actual = float(R.compound_returns(value))

            self.assertTrue(math.isclose(
                actual,expected,
                rel_tol=1e-11,abs_tol=1e-13
            ))

            window = int(rng.integers(1,n+1))

            expected = [
                math.nan if i+1 < window
                else math.prod(
                    1+float(x)
                    for x in value[i-window+1:i+1]
                )-1
                for i in range(n)
            ]

            np.testing.assert_allclose(
                R.rolling_compound(value,window),
                expected,
                rtol=1e-11,atol=1e-13,
                equal_nan=True
            )
