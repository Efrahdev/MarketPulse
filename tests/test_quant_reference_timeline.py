"""Model 02B: historical reference timeline invariants."""
from datetime import datetime, timedelta, timezone
from unittest import TestCase

import numpy as np

from market_pulse.intelligence import membership_history as H
from market_pulse.intelligence import reference_timeline as T
from market_pulse.intelligence.reference import Classification


def cls(symbol, industry):
    return Classification(
        symbol, symbol, "101010",
        "Macro", "Sector", industry, "Basic"
    )


class ReferenceTimeline(TestCase):

    def setUp(self):
        self.t0 = datetime(2026, 12, 8, 3, 45, tzinfo=timezone.utc)
        self.t1 = self.t0 + timedelta(days=1)
        self.t2 = self.t1 + timedelta(days=1)
        self.before = self.t0 - timedelta(days=1)

        self.a = H.capture(
            self.t0, ["AAA", "BBB"],
            {"AAA": cls("AAA", "A"), "BBB": cls("BBB", "A")}
        )

        self.b = H.capture(
            self.t1, ["AAA", "CCC"],
            {"AAA": cls("AAA", "B"), "CCC": cls("CCC", "B")}
        )

        self.c = H.capture(self.t2, ["DDD"], {})

    def test_three_state_membership(self):
        x = T.build([self.before, self.t0, self.t1], [self.a, self.b])
        self.assertEqual(x.symbols, ("AAA", "BBB", "CCC"))

        np.testing.assert_array_equal(
            x.membership, [[-1,-1,-1], [1,1,0], [1,0,1]]
        )

    def test_removed_stock_remains_in_history(self):
        x = T.build([self.t0, self.t1], [self.a, self.b])
        j = x.symbols.index("BBB")
        self.assertEqual(x.membership[0,j], 1)
        self.assertEqual(x.membership[1,j], 0)

    def test_future_observation_cannot_change_prefix(self):
        old = T.build([self.t0], [self.a])
        new = T.build([self.t0], [self.a, self.b, self.c])
        self.assertEqual(old.symbols, new.symbols)
        np.testing.assert_array_equal(old.membership, new.membership)

    def test_classification_changes(self):
        x = T.build([self.t0, self.t1], [self.a, self.b])
        self.assertEqual(x.classifications[0]["AAA"].industry, "A")
        self.assertEqual(x.classifications[1]["AAA"].industry, "B")

    def test_assumptions_are_labelled(self):
        x = T.build(
            [self.before, self.t0, self.t1],
            [self.a, self.b], assumed=self.a
        )
        self.assertEqual(x.provenance, ("assumed","verified","verified"))
        self.assertFalse(x.verified_included[0].any())
        np.testing.assert_array_equal(
            x.verified_included[1], [True,True,False]
        )

    def test_verified_evidence_overrides_assumption(self):
        x = T.build([self.t0], [self.a], assumed=self.b)
        self.assertEqual(x.symbols, ("AAA","BBB"))
        self.assertEqual(x.provenance, ("verified",))

    def test_missing_classification_keeps_membership(self):
        x = T.build([self.t2], [self.c])
        self.assertTrue(x.included[0,0])
        self.assertNotIn("DDD", x.classifications[0])

    def test_empty_history_is_unknown(self):
        x = T.build([self.t0], [])
        self.assertEqual(x.provenance, ("unknown",))
        self.assertEqual(x.membership.shape, (1,0))

    def test_out_of_order_decisions_rejected(self):
        with self.assertRaises(ValueError):
            T.build([self.t1,self.t0], [self.a,self.b])

    def test_duplicate_timestamps_rejected(self):
        with self.assertRaises(ValueError):
            T.build([self.t0], [self.a,self.a])

    def test_read_only_outputs(self):
        x = T.build([self.t0], [self.a])
        with self.assertRaises(ValueError):
            x.membership[0,0] = 0
        with self.assertRaises(TypeError):
            x.classifications[0]["AAA"] = None

    def test_independent_resolution_parity(self):
        decisions = [self.before,self.t0,self.t1,self.t2]
        observations = [self.c,self.a,self.b]
        x = T.build(decisions, observations)

        for t, decision in enumerate(decisions):
            independent = H.resolve(observations, decision)
            self.assertEqual(x.provenance[t], independent.provenance)

            for j, symbol in enumerate(x.symbols):
                value = independent.membership(symbol)
                expected = -1 if value is None else int(value)
                self.assertEqual(x.membership[t,j], expected)
                self.assertEqual(
                    x.classifications[t].get(symbol),
                    independent.classification(symbol)
                )
