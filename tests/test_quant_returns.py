"""Independent tests of atomic return mathematics."""
import math
from unittest import TestCase

import numpy as np

from market_pulse.intelligence import returns as R


class AtomicReturns(TestCase):

    def test_simple_positive_and_negative(self):
        actual = R.simple_returns(
            [120,100,100],[100,120,100]
        )

        np.testing.assert_allclose(
            actual,[0.2,-1/6,0],atol=1e-15
        )

    def test_invalid_prices(self):
        actual = R.simple_returns(
            [0,-1,np.nan,np.inf,100,100,100],
            [100,100,100,100,0,-1,np.inf]
        )

        self.assertTrue(np.isnan(actual).all())

    def test_broadcasting(self):
        np.testing.assert_allclose(
            R.simple_returns([[100,120],[90,110]],100),
            [[0,0.2],[-0.1,0.1]],
            atol=1e-15
        )

    def test_unrepresentable_price_ratios(self):
        actual = R.simple_returns(
            [1e308,1e-308],[1e-308,1e308]
        )

        self.assertTrue(np.isnan(actual).all())

    def test_return_domain(self):
        np.testing.assert_array_equal(
            R.valid_returns([-1.1,-1,0,0.5,np.inf,np.nan]),
            [False,False,True,True,False,False]
        )

    def test_logarithmic_conversion(self):
        actual = R.log_returns([0.2,-0.2,0,-1,np.inf])

        expected = [
            math.log(1.2),math.log(0.8),0,np.nan,np.nan
        ]

        np.testing.assert_allclose(
            actual,expected,atol=1e-15,equal_nan=True
        )

    def test_inverse_rejects_unrepresentable_growth(self):
        actual = R.simple_from_log(
            [0,math.log(1.2),1000,-1000,np.inf]
        )

        np.testing.assert_allclose(
            actual,[0,0.2,np.nan,np.nan,np.nan],
            atol=1e-15,equal_nan=True
        )

    def test_randomised_round_trip(self):
        rng = np.random.default_rng(1234)

        simple = rng.uniform(-0.99,4,10000)

        actual = R.simple_from_log(
            R.log_returns(simple)
        )

        np.testing.assert_allclose(
            actual,simple,rtol=1e-13,atol=1e-15
        )

    def test_relative_growth_ratio(self):
        actual = R.relative_log_returns(
            [0.1,-0.1,np.nan,0.2],
            [0.05,-0.2,0.1,-1]
        )

        expected = [
            math.log(1.1/1.05),
            math.log(0.9/0.8),
            np.nan,np.nan
        ]

        np.testing.assert_allclose(
            actual,expected,atol=1e-15,equal_nan=True
        )

    def test_adjacent_returns_do_not_bridge_gaps(self):
        actual = R.adjacent_returns(
            [100,110,np.nan,130,143]
        )

        np.testing.assert_allclose(
            actual,[np.nan,0.1,np.nan,np.nan,0.1],
            atol=1e-15,equal_nan=True
        )

    def test_adjacent_time_axis(self):
        actual = R.adjacent_returns(
            [[100,200],[110,180],[121,198]]
        )

        np.testing.assert_allclose(
            actual,
            [[np.nan,np.nan],[0.1,-0.1],[0.1,0.1]],
            atol=1e-15,equal_nan=True
        )

    def test_empty_and_scalar_inputs(self):
        self.assertEqual(
            R.adjacent_returns(np.empty((0,2))).shape,
            (0,2)
        )

        with self.assertRaises(ValueError):
            R.adjacent_returns(100)
