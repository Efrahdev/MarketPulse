"""Model 02C: temporal taxonomy and mathematical eligibility."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase

import numpy as np

from market_pulse.intelligence import membership_history as H
from market_pulse.intelligence import reference_timeline as R
from market_pulse.intelligence import temporal_groups as G
from market_pulse.intelligence import universe as U
from market_pulse.intelligence.reference import Classification


def cls(symbol, industry, sector="Sector A", macro="Macro A"):
    return Classification(
        symbol, symbol, "101010",
        macro, sector, industry, "Basic"
    )


class TemporalTaxonomy(TestCase):

    def setUp(self):
        self.t0 = datetime(
            2026, 12, 8, 3, 45, tzinfo=timezone.utc
        )
        self.t1 = self.t0 + timedelta(days=1)

        self.a = H.capture(
            self.t0, ["AAA", "BBB"],
            {
                "AAA": cls("AAA", "Industry X"),
                "BBB": cls("BBB", "Industry X")
            }
        )

        self.b = H.capture(
            self.t1, ["AAA", "CCC"],
            {
                "AAA": cls("AAA", "Industry Y"),
                "CCC": cls("CCC", "Industry Y")
            }
        )

    def test_classification_is_specific_to_each_row(self):
        timeline = R.build(
            [self.t0, self.t1], [self.a, self.b]
        )

        groups = G.build(timeline)["industry"]

        x = groups.ids.index("industry:industry-x")
        y = groups.ids.index("industry:industry-y")

        np.testing.assert_array_equal(
            groups.matrix[:, x],
            [[True, True, False], [False, False, False]]
        )

        np.testing.assert_array_equal(
            groups.matrix[:, y],
            [[False, False, False], [True, False, True]]
        )

    def test_return_membership_uses_previous_observation(self):
        timeline = R.build(
            [self.t0, self.t1], [self.a, self.b]
        )

        groups = G.build(timeline)["industry"]

        self.assertFalse(groups.interval_matrix[0].any())

        np.testing.assert_array_equal(
            groups.interval_matrix[1], groups.matrix[0]
        )

    def test_unknown_history_creates_no_group_membership(self):
        before = self.t0 - timedelta(days=1)

        timeline = R.build(
            [before, self.t0], [self.a]
        )

        for groups in G.build(timeline).values():
            self.assertFalse(groups.matrix[0].any())

    def test_missing_industry_retains_known_parents(self):
        observation = H.capture(
            self.t0, ["AAA"],
            {"AAA": cls("AAA", "Unclassified")}
        )

        groups = G.build(
            R.build([self.t0], [observation])
        )

        self.assertTrue(groups["macro"].matrix.any())
        self.assertTrue(groups["sector"].matrix.any())
        self.assertEqual(
            groups["industry"].matrix.shape, (1, 0, 1)
        )

    def test_missing_parent_blocks_finer_classification(self):
        observation = H.capture(
            self.t0, ["AAA"],
            {"AAA": cls("AAA", "Industry X", "Unclassified")}
        )

        groups = G.build(
            R.build([self.t0], [observation])
        )

        self.assertTrue(groups["macro"].matrix.any())
        self.assertFalse(groups["sector"].matrix.any())
        self.assertFalse(groups["industry"].matrix.any())

    def test_hierarchical_rollup(self):
        timeline = R.build(
            [self.t0, self.t1], [self.a, self.b]
        )

        groups = G.build(timeline)
        industries = groups["industry"]
        sectors = groups["sector"]

        for t in range(2):
            for g, gid in enumerate(sectors.ids):
                children = [
                    k for k, child in enumerate(industries.ids)
                    if industries.parent_at(t).get(child) == gid
                ]

                combined = industries.matrix[t, children].sum(axis=0)

                np.testing.assert_array_equal(
                    combined, sectors.matrix[t, g]
                )

    def test_parent_changes_do_not_rewrite_history(self):
        later = H.capture(
            self.t1, ["AAA"],
            {"AAA": cls("AAA", "Industry X", "Sector B")}
        )

        groups = G.build(
            R.build([self.t0, self.t1], [self.a, later])
        )["industry"]

        self.assertEqual(
            groups.parent_at(0)["industry:industry-x"],
            "sector:sector-a"
        )

        self.assertEqual(
            groups.parent_at(1)["industry:industry-x"],
            "sector:sector-b"
        )

    def test_conflicting_parent_assignment_is_rejected(self):
        observation = H.capture(
            self.t0, ["AAA", "BBB"],
            {
                "AAA": cls("AAA", "Industry X", "Sector A"),
                "BBB": cls("BBB", "Industry X", "Sector B")
            }
        )

        with self.assertRaises(ValueError):
            G.build(R.build([self.t0], [observation]))

    def test_identifier_collision_is_rejected(self):
        observation = H.capture(
            self.t0, ["AAA", "BBB"],
            {
                "AAA": cls("AAA", "Industry X"),
                "BBB": cls("BBB", "Industry-X")
            }
        )

        with self.assertRaises(ValueError):
            G.build(R.build([self.t0], [observation]))

    def test_unused_future_observations_do_not_change_groups(self):
        old = G.build(R.build([self.t0], [self.a]))
        new = G.build(R.build([self.t0], [self.a, self.b]))

        for level in old:
            self.assertEqual(old[level].ids, new[level].ids)

            np.testing.assert_array_equal(
                old[level].matrix, new[level].matrix
            )

    def test_empty_history(self):
        groups = G.build(R.build([self.t0], []))

        for g in groups.values():
            self.assertEqual(g.matrix.shape, (1, 0, 0))

    def test_read_only_group_matrices(self):
        groups = G.build(
            R.build([self.t0], [self.a])
        )["industry"]

        with self.assertRaises(ValueError):
            groups.matrix[0, 0, 0] = False


class MathematicalEligibility(TestCase):

    def setUp(self):
        self.settings = {
            "eligibility": {
                "min_price": 20,
                "min_median_turnover_rs": 10,
                "min_history": 2
            },
            "benchmarks": {"liquidity_lookback": 3}
        }

        self.panel = SimpleNamespace(
            close=np.full((5, 1), 100.0),
            turnover=np.full((5, 1), 20.0),
            provisional=False
        )

        self.valid = np.ones((5, 1), dtype=bool)

    def membership(self, tracked=None):
        return U.membership(
            self.panel, self.valid,
            self.settings, tracked=tracked
        )

    def test_legacy_eligibility_is_preserved(self):
        eligible, reason, median = self.membership()

        np.testing.assert_array_equal(
            eligible[:, 0], [False, False, True, True, True]
        )

    def test_confirmed_exclusion_overrides_eligibility(self):
        tracked = np.ones((5, 1), dtype=np.int8)
        tracked[3] = 0

        eligible, reason, _ = self.membership(tracked)

        self.assertFalse(eligible[3, 0])
        self.assertEqual(
            U.REASONS[reason[3, 0]], "outside_universe"
        )

        self.assertTrue(eligible[4, 0])

    def test_unknown_membership_is_distinct_from_exclusion(self):
        tracked = np.ones((5, 1), dtype=np.int8)
        tracked[3] = -1

        eligible, reason, _ = self.membership(tracked)

        self.assertFalse(eligible[3, 0])
        self.assertEqual(
            U.REASONS[reason[3, 0]], "membership_unknown"
        )

    def test_invalid_membership_state_is_rejected(self):
        tracked = np.full((5, 1), 2)

        with self.assertRaises(ValueError):
            self.membership(tracked)

    def test_invalid_membership_shape_is_rejected(self):
        with self.assertRaises(ValueError):
            self.membership(np.ones((4, 1)))

    def test_nonfinite_close_is_never_eligible(self):
        self.panel.close[3, 0] = np.inf

        eligible, reason, _ = self.membership()

        self.assertFalse(eligible[3, 0])
        self.assertEqual(
            U.REASONS[reason[3, 0]], "no_valid_close"
        )

    def test_negative_close_is_invalid(self):
        self.panel.close[3, 0] = -100

        eligible, reason, _ = self.membership()

        self.assertFalse(eligible[3, 0])
        self.assertEqual(
            U.REASONS[reason[3, 0]], "no_valid_close"
        )

    def test_invalid_turnover_does_not_count_as_history(self):
        self.panel.turnover[:, 0] = [20, 20, np.inf, -1, 20]

        eligible, _, median = self.membership()

        self.assertTrue(eligible[2, 0])
        self.assertTrue(eligible[3, 0])
        self.assertFalse(eligible[4, 0])
        self.assertTrue(np.isnan(median[4, 0]))

    def test_current_turnover_cannot_create_current_eligibility(self):
        self.panel.turnover[:, 0] = [1, 1, 1e9, 1, 1]

        eligible, _, _ = self.membership()

        self.assertFalse(eligible[2, 0])

    def test_trailing_median_ignores_infinity(self):
        values = np.array([[1.0], [np.inf], [3.0]])

        median = U.trailing_median(
            values, 3, include_current=True, min_count=2
        )

        self.assertTrue(np.isnan(median[1, 0]))
        self.assertEqual(median[2, 0], 2.0)
