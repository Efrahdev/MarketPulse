"""Prospective reference observation and persistence."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

import duckdb

from market_pulse.intelligence import membership_history as H
from market_pulse.intelligence import reference
from market_pulse.intelligence.reference import Classification


class ReferenceCapture(TestCase):

    def setUp(self):
        self.db = duckdb.connect(":memory:")
        self.addCleanup(self.db.close)

        H.ensure(self.db)

        self.t0 = datetime(
            2026,12,8,10,0,tzinfo=timezone.utc
        )

        self.t1 = self.t0 + timedelta(minutes=5)

        self.cls = Classification(
            "AAA", "Company A", "101010",
            "Macro A", "Sector A",
            "Industry A", "Basic A"
        )

    def observe(self, when, symbols=("AAA",), classifications=None):
        if classifications is None:
            classifications = {"AAA": self.cls}

        with patch.object(
            reference, "configured_universe", return_value=symbols
        ), patch.object(
            reference, "taxonomy", return_value=classifications
        ):
            return H.runtime_observation(lambda: when)

    def test_observation_timestamp_and_payload(self):
        obs = self.observe(self.t0)

        self.assertEqual(obs.observed_at, self.t0)

        members, mapping = obs.decode()

        self.assertEqual(members, ("AAA",))
        self.assertEqual(mapping["AAA"], self.cls)

    def test_unchanged_reference_is_not_duplicated(self):
        a = self.observe(self.t0)
        b = self.observe(self.t1)

        self.assertTrue(H.record(self.db, a))
        self.assertFalse(H.record(self.db, b))

        self.assertEqual(H.load(self.db), (a,))

    def test_membership_change_creates_new_observation(self):
        a = self.observe(self.t0)
        b = self.observe(self.t1, ("AAA","BBB"))

        self.assertTrue(H.record(self.db, a))
        self.assertTrue(H.record(self.db, b))

        self.assertNotEqual(a.content_sha256, b.content_sha256)
        self.assertEqual(H.load(self.db), (a,b))

        self.assertFalse(H.resolve([a,b], self.t0).membership("BBB"))
        self.assertTrue(H.resolve([a,b], self.t1).membership("BBB"))

    def test_classification_change_creates_new_observation(self):
        a = self.observe(self.t0)

        changed = replace(
            self.cls, company="Renamed Company A"
        )

        b = self.observe(
            self.t1, classifications={"AAA":changed}
        )

        self.assertTrue(H.record(self.db, a))
        self.assertTrue(H.record(self.db, b))
        self.assertNotEqual(a.content_sha256, b.content_sha256)

        self.assertEqual(
            H.resolve([a,b],self.t0).classification("AAA"),
            self.cls
        )

        self.assertEqual(
            H.resolve([a,b],self.t1).classification("AAA"),
            changed
        )

    def test_clock_is_read_after_reference_configuration(self):
        events = []

        def symbols():
            events.append("universe")
            return ("AAA",)

        def taxonomy():
            events.append("taxonomy")
            return {"AAA":self.cls}

        def clock():
            events.append("clock")
            return self.t0

        with patch.object(
            reference, "configured_universe", side_effect=symbols
        ), patch.object(
            reference, "taxonomy", side_effect=taxonomy
        ):
            H.runtime_observation(clock)

        self.assertEqual(
            events, ["universe","taxonomy","clock"]
        )
