"""Historical snapshot reference identity."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase

import numpy as np

from market_pulse.intelligence import snapshots as S
from market_pulse.intelligence import membership_history as H
from market_pulse.intelligence import reference_timeline as R


class TemporalSnapshots(TestCase):

    def setUp(self):
        self.t0 = datetime(2026,12,7,tzinfo=timezone.utc)
        self.t1 = self.t0 + timedelta(days=1)

        self.first = H.capture(self.t0, ["AAA"], {})
        self.change = H.capture(self.t1, ["BBB"], {})

    def test_future_reference_change_does_not_change_prefix(self):
        a = R.build([self.t0,self.t1],[self.first])
        b = R.build([self.t0,self.t1],[self.first,self.change])

        self.assertEqual(
            S._reference_identity(a,0),
            S._reference_identity(b,0)
        )

        self.assertNotEqual(
            S._reference_identity(a,1),
            S._reference_identity(b,1)
        )

    def test_assumed_and_observed_inputs_have_distinct_identity(self):
        a = R.build([self.t0],[],assumed=self.first)
        b = R.build([self.t0],[self.first])

        self.assertNotEqual(
            S._reference_identity(a,0),
            S._reference_identity(b,0)
        )

    def test_contributor_symbols_come_from_panel_order(self):
        matrix = np.array([[True, True]])

        ev = SimpleNamespace(
            matrix_at=lambda t: matrix,
            values={"valid_members": np.array([[2]])}
        )

        feats = SimpleNamespace(
            values={"rs_market_20": np.array([[0.3,-0.2]])}
        )

        eligible = np.ones((1,2),dtype=bool)

        actual = S._top_at(
            ev, feats, eligible, 0, ["ZZZ","AAA"]
        )

        self.assertEqual(actual[0][0]["symbol"], "ZZZ")
        self.assertAlmostEqual(
            actual[0][0]["contribution_pct"], 15.0
        )
