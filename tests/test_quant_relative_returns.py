import math
from unittest import TestCase
import numpy as np

from market_pulse.intelligence import returns as R


class RelativeReturns(TestCase):

    def test_distinct_definitions(self):
        a, b = [0.2], [0.1]
        self.assertAlmostEqual(
            R.rolling_relative_log(a,b,1)[0], math.log(1.2/1.1)
        )
        self.assertAlmostEqual(
            R.rolling_relative_return(a,b,1)[0], 1.2/1.1-1
        )
        self.assertAlmostEqual(R.rolling_return_spread(a,b,1)[0],0.1)

    def test_multi_session_compounding(self):
        a,b = [0.1,-0.05,0.02],[0.03,0.01,-0.02]
        ga = math.prod(1+x for x in a)
        gb = math.prod(1+x for x in b)

        self.assertAlmostEqual(
            R.rolling_relative_return(a,b,3)[-1],ga/gb-1
        )
        self.assertAlmostEqual(
            R.rolling_return_spread(a,b,3)[-1],ga-gb
        )

    def test_identical_performance(self):
        a = [0.1,-0.02,0.03]

        for f in (
            R.rolling_relative_log,
            R.rolling_relative_return,
            R.rolling_return_spread
        ):
            np.testing.assert_allclose(
                f(a,a,2),[np.nan,0,0],atol=1e-14,equal_nan=True
            )

    def test_invalid_intervals(self):
        a,b = [0.1]*5,[0,np.nan,-1,0,0]

        for f in (
            R.rolling_relative_log,
            R.rolling_relative_return,
            R.rolling_return_spread
        ):
            actual = f(a,b,2)
            self.assertTrue(np.isnan(actual[:4]).all())
            self.assertTrue(np.isfinite(actual[4]))

    def test_matrix_benchmark_alignment(self):
        a = np.array([[0.1,0.2],[0.1,0.2]])
        b = np.array([0.05,0.05])

        np.testing.assert_allclose(
            R.rolling_relative_return(a,b,2)[-1],
            [(1.1/1.05)**2-1,(1.2/1.05)**2-1],
            atol=1e-14
        )

        np.testing.assert_array_equal(
            R.rolling_relative_log(a,b,2),
            R.rolling_relative_log(a,b[:,None],2)
        )

    def test_invalid_windows_and_axes(self):
        with self.assertRaises(ValueError):
            R.rolling_relative_log([0.1],[0.1],0)
        with self.assertRaises(ValueError):
            R.rolling_relative_log([0.1,0.2],[0.1],1)
        with self.assertRaises(ValueError):
            R.rolling_relative_log([[0.1],[0.2]],[[0.1,0.2]]*2,1)

    def test_future_observations_do_not_change_prefix(self):
        a,b = [0.1,-0.05,0.02,0.08],[0.03,0.01,-0.02,0.02]

        for f in (
            R.rolling_relative_log,
            R.rolling_relative_return,
            R.rolling_return_spread
        ):
            np.testing.assert_array_equal(
                f(a,b,2),
                f(a+[0.9,-0.8],b+[-0.7,0.6],2)[:len(a)]
            )

    def test_randomised_independent_oracle(self):
        rng = np.random.default_rng(20261209)

        for _ in range(250):
            n = int(rng.integers(1,61))
            w = int(rng.integers(1,n+1))
            a = rng.uniform(-0.15,0.15,n)
            b = rng.uniform(-0.15,0.15,n)

            log = np.full(n,np.nan)
            geom = np.full(n,np.nan)
            spread = np.full(n,np.nan)

            for t in range(w-1,n):
                ga = math.prod(1+float(x) for x in a[t-w+1:t+1])
                gb = math.prod(1+float(x) for x in b[t-w+1:t+1])

                log[t],geom[t],spread[t] = (
                    math.log(ga/gb),ga/gb-1,ga-gb
                )

            for f, expected in (
                (R.rolling_relative_log,log),
                (R.rolling_relative_return,geom),
                (R.rolling_return_spread,spread)
            ):
                np.testing.assert_allclose(
                    f(a,b,w),expected,
                    rtol=1e-11,atol=1e-13,equal_nan=True
                )
