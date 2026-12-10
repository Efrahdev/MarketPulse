"""Temporal reference loader: strict and explicitly assumed history."""
from datetime import date
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import duckdb

from market_pulse.intelligence import compute, availability
from market_pulse.intelligence import membership_history as H


class TemporalLoader(TestCase):

    def setUp(self):
        self.db = duckdb.connect(":memory:")
        self.addCleanup(self.db.close)

        self.days = [
            date(2026,12,7),
            date(2026,12,8)
        ]

        self.cuts = [
            availability.at(d,availability.time(15,30))
            for d in self.days
        ]

        self.db.execute("CREATE SCHEMA ref")

        self.db.execute(
            "CREATE TABLE ref.trading_day "
            "(trade_date DATE, session_type VARCHAR)"
        )

        self.db.executemany(
            "INSERT INTO ref.trading_day VALUES (?,?)",
            [(d,"regular") for d in self.days]
        )

        H.ensure(self.db)

        a = patch.object(
            compute.panel_mod, "sessions_through",
            return_value=self.days
        )

        b = patch.object(
            compute.panel_mod, "load_daily",
            side_effect=lambda c,s,d,t: SimpleNamespace(
                symbols=list(s),sessions=self.days
            )
        )

        a.start()
        b.start()

        self.addCleanup(a.stop)
        self.addCleanup(b.stop)

    def load(self, **kwargs):
        return compute.load_inputs(
            self.db,self.days[-1],
            reference_mode="temporal",**kwargs
        )

    def test_no_reference_is_not_silently_reconstructed(self):
        with self.assertRaisesRegex(LookupError,"No reference members"):
            self.load()

    def test_unknown_history_remains_unknown(self):
        H.record(
            self.db,H.capture(self.cuts[1],["AAA"],{})
        )

        result = self.load()

        self.assertEqual(
            result.reference_timeline.provenance,
            ("unknown","verified")
        )

        self.assertEqual(
            result.reference_timeline.membership.tolist(),
            [[-1],[1]]
        )

    def test_explicit_assumption_has_distinct_provenance(self):
        assumed = H.capture(self.cuts[1],["AAA"],{})

        result = self.load(assumed_reference=assumed)

        self.assertEqual(
            result.reference_timeline.provenance,
            ("assumed","assumed")
        )

    def test_future_observation_cannot_extend_historical_axis(self):
        H.record(
            self.db,H.capture(self.cuts[0],["AAA"],{})
        )

        future = availability.daily_decision_time(
            self.days[-1]
        )

        H.record(
            self.db,H.capture(future,["AAA","BBB"],{})
        )

        result = self.load()

        self.assertEqual(result.reference_timeline.symbols,("AAA",))

    def test_unsupported_session_clock_fails_closed(self):
        self.db.execute(
            "UPDATE ref.trading_day SET session_type='special'"
        )

        with self.assertRaisesRegex(ValueError,"Unsupported reference session"):
            self.load()

    def test_intraday_temporal_loading_not_enabled(self):
        with self.assertRaisesRegex(ValueError,"completed daily"):
            self.load(clock="intraday")
