"""Model 02E: historical group evidence and fixed-cohort breadth."""
from types import SimpleNamespace
from unittest import TestCase

import numpy as np

from market_pulse.intelligence import aggregation as A
from market_pulse.intelligence.benchmarks import Groups
from market_pulse.intelligence.temporal_groups import TemporalGroups


class TemporalAggregation(TestCase):

    def setUp(self):
        self.T, self.N = 65, 4
        shape = (self.T, self.N)

        self.old = np.array([
            [True, True, False, False],
            [False, False, True, True]
        ])

        self.new = np.array([
            [True, True, True, False],
            [False, False, False, True]
        ])

        self.matrix = np.broadcast_to(
            self.old, (self.T, 2, self.N)
        ).copy()

        self.matrix[10:] = self.new

        self.eligible = np.ones(shape, dtype=bool)
        self.eligible[5, 1] = False

        self.rs = np.full(shape, 0.1)
        self.rs[5] = [0.1, -0.1, -0.1, 0.1]
        self.rs[10] = [-0.1, 0.1, 0.1, 0.1]

        self.panel = SimpleNamespace(
            T=self.T, N=self.N,
            delivery_qty=np.full(shape, 10.0),
            vwap=np.full(shape, 100.0),
            fut_oi=np.full(shape, 50.0),
            fut_oi_change=np.full(shape, 1.0),
            close=np.full(shape, 100.0)
        )

        names = set(A.ADDITIVE) | {
            "rel_breakout_20"
        }

        values = {
            name: self.rs.copy() for name in names
        }

        self.feats = SimpleNamespace(
            values=values,
            market_lr=np.zeros(self.T),
            turnover_effective=np.full(shape, 100.0),
            quadrant=np.ones(shape)
        )

        self.stock = {
            name: np.full(shape, 60.0)
            for name in (
                "rs_market_20", "participation",
                "p_directional_volume", "p_delivery",
                "p_price_oi", "p_participation_persistence"
            )
        }

        returns = np.full((self.T, 2), 0.01)

        self.bench = SimpleNamespace(
            group_ew={"sector": returns},
            group_lw={"sector": returns}
        )

    def groups(self, matrix=None):
        matrix = self.matrix if matrix is None else matrix

        return TemporalGroups(
            "sector", ("sector:x", "sector:y"),
            ("X", "Y"), matrix,
            tuple(
                {
                    "sector:x": "macro:a",
                    "sector:y": "macro:a"
                }
                for _ in range(self.T)
            )
        )

    def evidence(self, groups=None, top_rows=(5, 10)):
        groups = self.groups() if groups is None else groups

        return A.build(
            "sector", groups, self.panel, self.bench,
            self.feats, self.stock, self.eligible,
            top_rows=top_rows
        )

    def test_eligible_constituents_change_on_correct_row(self):
        ev = self.evidence()

        np.testing.assert_array_equal(
            ev.values["eligible_members"][9], [2, 2]
        )

        np.testing.assert_array_equal(
            ev.values["eligible_members"][10], [3, 1]
        )

    def test_fixed_cohort_excludes_new_and_previously_ineligible_stocks(self):
        ev = self.evidence()

        self.assertAlmostEqual(
            ev.values["breadth_change_5"][10, 0], -100.0
        )

    def test_empty_fixed_cohort_is_unavailable(self):
        self.eligible[5, :] = False

        ev = self.evidence()

        self.assertTrue(
            np.isnan(ev.values["breadth_change_5"][10]).all()
        )

    def test_temporal_additive_statistics(self):
        ev = self.evidence()
        stats = ev.stats["rs_market_20"]

        self.assertEqual(stats["n"][10, 0], 3)
        self.assertAlmostEqual(stats["sum"][10, 0], 0.1)
        self.assertAlmostEqual(stats["sumsq"][10, 0], 0.03)

    def test_median_and_concentration_use_current_constituents(self):
        ev = self.evidence()

        self.assertAlmostEqual(
            ev.values["median_rs_20"][10, 0], 0.1
        )

        self.assertAlmostEqual(
            ev.values["n_eff"][10, 0], 2.0
        )

        self.assertAlmostEqual(
            ev.values["diversity"][10, 0], 2 / 3
        )

    def test_turnover_migration_uses_historical_membership(self):
        ev = self.evidence()

        self.assertAlmostEqual(
            ev.values["turnover_share"][9, 0], 0.5
        )

        self.assertAlmostEqual(
            ev.values["turnover_share"][10, 0], 0.75
        )

        self.assertAlmostEqual(
            ev.values["total_turnover"][10, 0], 300.0
        )

    def test_contributors_are_resolved_on_requested_row(self):
        ev = self.evidence()

        earlier = {j for j, value in ev.top[0][0]}
        later = {j for j, value in ev.top[1][0]}

        self.assertNotIn(2, earlier)
        self.assertIn(2, later)

        np.testing.assert_array_equal(
            ev.matrix_at(5), self.old
        )

        np.testing.assert_array_equal(
            ev.matrix_at(10), self.new
        )

    def test_static_and_constant_temporal_aggregation_agree(self):
        self.eligible[:] = True

        static = Groups(
            "sector", ["sector:x","sector:y"],
            ["X","Y"], self.old,
            {
                "sector:x": "macro:a",
                "sector:y": "macro:a"
            }
        )

        matrix = np.broadcast_to(
            self.old, (self.T, 2, self.N)
        )

        a = self.evidence(static)
        b = self.evidence(self.groups(matrix))

        self.assertEqual(set(a.values), set(b.values))

        for name in a.values:
            np.testing.assert_allclose(
                a.values[name], b.values[name],
                rtol=1e-10, atol=1e-12,
                equal_nan=True, err_msg=name
            )

        for factor in a.stats:
            for statistic in a.stats[factor]:
                np.testing.assert_allclose(
                    a.stats[factor][statistic],
                    b.stats[factor][statistic],
                    rtol=1e-10, atol=1e-12,
                    equal_nan=True
                )

    def test_randomised_group_reduction_against_scalar_oracle(self):
        rng = np.random.default_rng(20261208)

        for _ in range(100):
            x = rng.normal(size=(8, 12))
            matrix = rng.random((8, 5, 12)) > 0.6

            actual = A._reduce(
                x, np.swapaxes(matrix, -1, -2)
            )

            expected = np.array([
                [
                    sum(x[t, i] for i in range(12) if matrix[t, g, i])
                    for g in range(5)
                ]
                for t in range(8)
            ])

            np.testing.assert_allclose(
                actual, expected,
                rtol=1e-10, atol=1e-12
            )
