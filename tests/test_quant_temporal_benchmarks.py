"""Model 02D: temporal benchmark mathematics."""
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import TestCase

import numpy as np

from market_pulse.intelligence import benchmarks as B


class TemporalBenchmarks(TestCase):

    def setUp(self):
        self.ret = np.array([
            [np.nan, np.nan, np.nan],
            [0.10, 0.20, 0.30],
            [0.40, 0.50, 0.60]
        ])

        self.members = np.array([
            [False, False, False],
            [True, True, True],
            [True, True, True]
        ])

        self.old = np.array([
            [True, True, False],
            [False, False, True]
        ])

        self.new = np.array([
            [False, True, False],
            [True, False, True]
        ])

        self.matrix = np.stack([
            np.zeros_like(self.old),
            self.old,
            self.new
        ])

    def test_equal_weight_uses_interval_classification(self):
        actual = B.equal_weight(
            self.ret, self.members, self.matrix
        )

        expected = [
            [np.nan, np.nan],
            [0.15, 0.30],
            [0.50, 0.50]
        ]

        np.testing.assert_allclose(
            actual, expected, equal_nan=True
        )

    def test_temporal_member_counts(self):
        np.testing.assert_array_equal(
            B.counts(self.members, self.matrix),
            [[0, 0], [2, 1], [1, 2]]
        )

    def test_temporal_coverage(self):
        observed = self.members.copy()
        observed[1, 0] = False

        actual = B.membership_coverage(
            self.members, observed, self.matrix
        )

        np.testing.assert_allclose(
            actual,
            [[np.nan,np.nan], [0.5,1], [1,1]],
            equal_nan=True
        )

    def test_leave_one_out_uses_historical_group(self):
        peer, level = B.leave_one_out(
            self.ret, self.members,
            self.matrix, self.matrix, 1
        )

        np.testing.assert_allclose(
            peer[1], [0.20, 0.10, 0.15]
        )

        np.testing.assert_allclose(
            peer[2], [0.60, 0.50, 0.40]
        )

        np.testing.assert_array_equal(
            level[2], [0, 2, 0]
        )

    def test_unclassified_stock_cannot_join_arbitrary_group(self):
        matrix = self.matrix.copy()
        matrix[2, :, 0] = False

        peer, level = B.leave_one_out(
            self.ret, self.members,
            matrix, matrix, 1
        )

        self.assertAlmostEqual(peer[2, 0], 0.55)
        self.assertEqual(level[2, 0], 2)

    def test_empty_groups_fall_back_to_market(self):
        empty = np.zeros((3, 0, 3), dtype=bool)

        peer, level = B.leave_one_out(
            self.ret, self.members,
            empty, empty, 1
        )

        np.testing.assert_allclose(
            peer[2], [0.55, 0.50, 0.45]
        )

        np.testing.assert_array_equal(
            level[2], [2, 2, 2]
        )

    def test_static_and_constant_temporal_groups_agree(self):
        matrix = np.broadcast_to(
            self.old, (3, 2, 3)
        )

        np.testing.assert_allclose(
            B.equal_weight(self.ret, self.members, self.old),
            B.equal_weight(self.ret, self.members, matrix),
            equal_nan=True
        )

        old = B.leave_one_out(
            self.ret, self.members,
            self.old, self.old, 1
        )

        new = B.leave_one_out(
            self.ret, self.members,
            matrix, matrix, 1
        )

        for a, b in zip(old, new):
            np.testing.assert_allclose(a, b, equal_nan=True)

    def test_liquidity_portfolio_holds_until_monthly_rebalance(self):
        sessions = [
            date(2026, 12, 8),
            date(2026, 12, 9),
            date(2026, 12, 10),
            date(2027, 1, 1)
        ]

        ret = np.array([
            [np.nan,np.nan,np.nan],
            [0.1,0.2,0.3],
            [0.4,0.5,0.6],
            [0.1,0.2,0.3]
        ])

        matrix = np.stack([
            np.zeros_like(self.old),
            self.old, self.new, self.new
        ])

        eligible = np.ones((4,3), dtype=bool)
        liquidity = np.ones((4,3))

        actual, _, coverage = B.liquidity_weighted(
            sessions, ret, eligible, liquidity, matrix, 1.0
        )

        expected_drift = (
            1.1 * 0.4 + 1.2 * 0.5
        ) / (1.1 + 1.2)

        np.testing.assert_allclose(
            actual[1], [0.15, 0.30]
        )

        np.testing.assert_allclose(
            actual[2], [expected_drift, 0.60]
        )

        np.testing.assert_allclose(
            actual[3], [0.20, 0.20]
        )

        np.testing.assert_allclose(
            coverage[1:], np.ones((3,2))
        )

    def test_ambiguous_classification_is_rejected(self):
        matrix = self.matrix.copy()
        matrix[2, :, 0] = True

        with self.assertRaises(ValueError):
            B.leave_one_out(
                self.ret, self.members,
                matrix, matrix, 1
            )

    def test_benchmark_engine_uses_interval_matrix(self):
        panel = SimpleNamespace(
            T=3, N=3,
            ret=self.ret,
            sessions=[
                date(2026,12,8) + timedelta(days=i)
                for i in range(3)
            ],
            index_close={},
            provisional=False
        )

        groups = {
            level: SimpleNamespace(
                matrix=np.stack([
                    self.old, self.new, self.new
                ]),
                interval_matrix=self.matrix
            )
            for level in ("macro","sector","industry")
        }

        settings = {
            "benchmarks": {
                "liquidity_weight_cap": 1.0,
                "peer_min_members": 1,
                "beta_lookback": 3,
                "beta_min_history": 2
            }
        }

        actual = B.compute(
            panel,
            np.ones((3,3), dtype=bool),
            np.ones((3,3)),
            groups, settings
        )

        expected = [
            [np.nan,np.nan],
            [0.15,0.30],
            [0.50,0.50]
        ]

        np.testing.assert_allclose(
            actual.group_ew["industry"],
            expected, equal_nan=True
        )
