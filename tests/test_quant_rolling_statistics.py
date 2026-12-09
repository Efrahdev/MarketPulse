"""Independent tests of the canonical rolling-statistics engine."""
import math
import statistics
from unittest import TestCase

import numpy as np

from market_pulse.intelligence import rolling_statistics as W


class RollingStatistics(TestCase):

    def test_sum_mean_and_count(self):
        x = [1,2,3,4]

        np.testing.assert_allclose(
            W.rolling(x,3,"sum"),
            [np.nan,np.nan,6,9],equal_nan=True
        )

        np.testing.assert_allclose(
            W.rolling(x,3,"mean"),
            [np.nan,np.nan,2,3],equal_nan=True
        )

        np.testing.assert_allclose(
            W.rolling(x,3,"count"),
            [np.nan,np.nan,3,3],equal_nan=True
        )

    def test_strict_missing_and_recovery(self):
        x = [1,2,np.nan,4,5,6]

        np.testing.assert_allclose(
            W.rolling(x,3,"mean"),
            [np.nan]*5+[5],
            equal_nan=True
        )

    def test_explicit_partial_observations(self):
        x = [1,2,np.nan,4,5,6]

        np.testing.assert_allclose(
            W.rolling(x,3,"mean",min_count=2),
            [np.nan,np.nan,1.5,3,4.5,5],
            equal_nan=True
        )

    def test_infinite_observations_are_missing(self):
        x = [1,np.inf,-np.inf,4]

        np.testing.assert_allclose(
            W.rolling(x,2,"count"),
            [np.nan,1,0,1],equal_nan=True
        )

        self.assertTrue(
            np.isnan(W.rolling(x,2,"sum")).all()
        )

    def test_warmup_is_explicit(self):
        x = [2,4,6]

        self.assertTrue(
            np.isnan(W.rolling(x,5,"mean")).all()
        )

        np.testing.assert_allclose(
            W.rolling(
                x,5,"mean",
                min_count=2,full_window=False
            ),
            [np.nan,3,4],equal_nan=True
        )

    def test_exclusion_prevents_target_overlap(self):
        x = np.arange(1.,101.)

        mean,sd = W.prior_stats(x,6,5)
        oracle = x[-11:-5]

        self.assertAlmostEqual(
            mean[-1],statistics.mean(oracle)
        )

        self.assertAlmostEqual(
            sd[-1],statistics.stdev(oracle)
        )

        altered = x.copy()
        altered[-5:] = 1e8

        a,b = W.prior_stats(altered,6,5)

        self.assertEqual(mean[-1],a[-1])
        self.assertEqual(sd[-1],b[-1])

    def test_population_and_sample_deviation(self):
        x = [2,4,8]

        self.assertAlmostEqual(
            W.rolling(x,3,"std",ddof=0)[-1],
            statistics.pstdev(x)
        )

        self.assertAlmostEqual(
            W.rolling(x,3,"std",ddof=1)[-1],
            statistics.stdev(x)
        )

    def test_zero_variance_is_known_zero(self):
        result = W.rolling([3,3,3],3,"std",ddof=1)
        self.assertEqual(result[-1],0)

    def test_robust_statistics_are_distinct(self):
        x = [-2,-1,10]

        self.assertEqual(W.rolling(x,3,"median")[-1],-1)
        self.assertEqual(W.rolling(x,3,"median_abs")[-1],2)
        self.assertEqual(W.rolling(x,3,"mad")[-1],1)
        self.assertEqual(W.rolling(x,3,"min")[-1],-2)
        self.assertEqual(W.rolling(x,3,"max")[-1],10)

    def test_independent_stock_columns(self):
        x = [[1,10],[2,np.nan],[3,30]]

        np.testing.assert_allclose(
            W.rolling(x,3,"mean",min_count=2)[-1],
            [2,20]
        )

    def test_empty_axes_and_large_exclusion(self):
        self.assertEqual(
            W.rolling(np.empty((0,3)),5,"mean").shape,
            (0,3)
        )

        self.assertEqual(
            W.rolling(np.empty((5,0)),3,"mean").shape,
            (5,0)
        )

        self.assertTrue(
            np.isnan(W.rolling([1,2],2,"mean",exclude=3)).all()
        )

    def test_invalid_contracts(self):
        for w in (0,-1,True,1.5):
            with self.assertRaises(ValueError):
                W.rolling([1,2],w,"sum")

        for kwargs in (
            {"min_count":0},
            {"min_count":3},
            {"exclude":-1},
            {"full_window":1},
            {"ddof":1}
        ):
            with self.assertRaises(ValueError):
                W.rolling([1,2],2,"sum",**kwargs)

        with self.assertRaises(ValueError):
            W.rolling([1,2],2,"unknown")

        with self.assertRaises(ValueError):
            W.rolling([1,2],2,"std",ddof=2)

        with self.assertRaises(ValueError):
            W.rolling(1,2,"sum")

        with self.assertRaises(ValueError):
            W.prior_stats([1,2],2,0)

        with self.assertRaises(ValueError):
            W.rolling([1,2],2,"count",min_count=1)

    def test_nonfinite_results_not_published(self):
        self.assertTrue(np.isnan(
            W.rolling([1e308,1e308],2,"sum")[-1]
        ))

    def test_prefix_invariance(self):
        x = np.array([1,2,np.nan,4,5,6,7,8.])
        extended = np.append(x,[100,-500])

        for op in W.OPERATIONS:
            options = {"exclude":1}

            if op != "count":
                options["min_count"] = 2

            if op == "std":
                options["ddof"] = 1

            np.testing.assert_array_equal(
                W.rolling(x,3,op,**options),
                W.rolling(extended,3,op,**options)[:len(x)]
            )

    def test_randomised_independent_scalar_oracle(self):
        rng = np.random.default_rng(20261209)

        for _ in range(100):

            x = rng.normal(size=(20,3))
            x[rng.random(x.shape)<0.15] = np.nan

            w = int(rng.integers(2,9))
            exclusion = int(rng.integers(0,4))
            required = int(rng.integers(2,w+1))

            for op in sorted(W.OPERATIONS):

                options = {"exclude":exclusion}

                if op != "count":
                    options["min_count"] = required

                if op == "std":
                    options["ddof"] = 1

                actual = W.rolling(x,w,op,**options)
                expected = np.full(x.shape,np.nan)

                for t in range(len(x)):
                    end = t-exclusion+1
                    begin = end-w

                    if begin < 0:
                        continue

                    for j in range(x.shape[1]):
                        a = [
                            float(v) for v in x[begin:end,j]
                            if math.isfinite(v)
                        ]

                        if op == "count":
                            expected[t,j] = len(a)
                            continue

                        if len(a) < required:
                            continue

                        if op == "sum":
                            value = math.fsum(a)
                        elif op == "mean":
                            value = statistics.mean(a)
                        elif op == "std":
                            value = statistics.stdev(a)
                        elif op == "median":
                            value = statistics.median(a)
                        elif op == "median_abs":
                            value = statistics.median(
                                [abs(v) for v in a]
                            )
                        elif op == "mad":
                            m = statistics.median(a)
                            value = statistics.median(
                                [abs(v-m) for v in a]
                            )
                        elif op == "min":
                            value = min(a)
                        else:
                            value = max(a)

                        expected[t,j] = value

                np.testing.assert_allclose(
                    actual,expected,
                    rtol=1e-11,atol=1e-13,
                    equal_nan=True,err_msg=op
                )
