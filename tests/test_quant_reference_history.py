"""Model 02: independent temporal reference invariants."""
from datetime import datetime, timedelta, timezone
from unittest import TestCase

import duckdb

from market_pulse.intelligence import membership_history as H
from market_pulse.intelligence.reference import Classification


def cls(symbol, industry="Industry A"):
    return Classification(
        symbol, symbol, "101010",
        "Macro A", "Sector A", industry, "Basic A"
    )


class TemporalReference(TestCase):

    def setUp(self):
        self.t0 = datetime(
            2026, 12, 8, 3, 45, tzinfo=timezone.utc
        )
        self.t1 = self.t0 + timedelta(hours=1)
        self.t2 = self.t1 + timedelta(hours=1)

        self.a = H.capture(
            self.t0, ["AAA", "BBB"],
            {"AAA": cls("AAA"), "BBB": cls("BBB")}
        )
        self.b = H.capture(
            self.t1, ["AAA", "CCC"],
            {
                "AAA": cls("AAA", "Industry B"),
                "CCC": cls("CCC")
            }
        )

    def test_no_evidence_is_unknown_not_excluded(self):
        view = H.resolve([], self.t0)
        self.assertEqual(view.provenance, "unknown")
        self.assertIsNone(view.membership("AAA"))

    def test_future_observation_cannot_enter_verified_history(self):
        view = H.resolve(
            [self.a, self.b],
            self.t0 - timedelta(seconds=1)
        )
        self.assertEqual(view.provenance, "unknown")
        self.assertIsNone(view.classification("AAA"))

    def test_exact_timestamp_boundary(self):
        before = H.resolve(
            [self.a, self.b],
            self.t1 - timedelta(microseconds=1)
        )
        after = H.resolve([self.a, self.b], self.t1)

        self.assertTrue(before.membership("BBB"))
        self.assertFalse(after.membership("BBB"))

    def test_new_stock_never_enters_earlier_universe(self):
        old = H.resolve([self.a, self.b], self.t0)
        new = H.resolve([self.a, self.b], self.t2)

        self.assertFalse(old.membership("CCC"))
        self.assertTrue(new.membership("CCC"))

    def test_classification_changes_do_not_rewrite_history(self):
        old = H.resolve([self.a, self.b], self.t0)
        new = H.resolve([self.a, self.b], self.t2)

        self.assertEqual(
            old.classification("AAA").industry, "Industry A"
        )
        self.assertEqual(
            new.classification("AAA").industry, "Industry B"
        )

    def test_future_append_preserves_historical_prefix(self):
        prefix = H.resolve([self.a], self.t0)
        extended = H.resolve([self.a, self.b], self.t0)

        self.assertEqual(prefix, extended)

    def test_reconstructed_history_is_explicitly_assumed(self):
        view = H.resolve(
            [self.a], self.t0 - timedelta(days=1),
            assumed=self.a
        )

        self.assertEqual(view.provenance, "assumed")
        self.assertTrue(view.membership("AAA"))

        verified = H.resolve([self.a], self.t0)
        self.assertEqual(verified.provenance, "verified")

    def test_missing_classification_does_not_remove_membership(self):
        observation = H.capture(self.t0, ["AAA"], {})
        view = H.resolve([observation], self.t0)

        self.assertTrue(view.membership("AAA"))
        self.assertIsNone(view.classification("AAA"))

    def test_timezone_equivalence(self):
        ist = timezone(timedelta(hours=5, minutes=30))
        view = H.resolve(
            [self.a], self.t0.astimezone(ist)
        )

        self.assertEqual(view.observation, self.a)

    def test_naive_timestamps_are_rejected(self):
        with self.assertRaises(ValueError):
            H.resolve([], self.t0.replace(tzinfo=None))

    def test_duplicate_symbols_are_rejected(self):
        with self.assertRaises(ValueError):
            H.capture(self.t0, ["AAA", "AAA"], {})

    def test_classification_identity_must_match(self):
        with self.assertRaises(ValueError):
            H.capture(
                self.t0, ["AAA"], {"AAA": cls("BBB")}
            )

    def test_mapping_order_does_not_change_checksum(self):
        reversed_mapping = H.capture(
            self.t0, ["AAA", "BBB"],
            {"BBB": cls("BBB"), "AAA": cls("AAA")}
        )

        self.assertEqual(
            self.a.content_sha256,
            reversed_mapping.content_sha256
        )


class ReferenceStorage(TestCase):

    def setUp(self):
        self.con = duckdb.connect(":memory:")
        self.addCleanup(self.con.close)

        H.ensure(self.con)

        self.t0 = datetime(
            2026, 12, 8, 3, 45, tzinfo=timezone.utc
        )
        self.t1 = self.t0 + timedelta(hours=1)

        self.a = H.capture(
            self.t0, ["AAA"], {"AAA": cls("AAA")}
        )
        self.b = H.capture(
            self.t1, ["BBB"], {"BBB": cls("BBB")}
        )

    def test_roundtrip_and_schema_idempotence(self):
        self.assertTrue(H.record(self.con, self.a))

        H.ensure(self.con)

        self.assertEqual(H.load(self.con), (self.a,))

    def test_changed_observation_preserves_original(self):
        H.record(self.con, self.a)
        H.record(self.con, self.b)

        self.assertEqual(
            H.load(self.con), (self.a, self.b)
        )

    def test_unchanged_configuration_is_not_duplicated(self):
        H.record(self.con, self.a)

        later = H.capture(
            self.t1, ["AAA"], {"AAA": cls("AAA")}
        )

        self.assertFalse(H.record(self.con, later))
        self.assertEqual(len(H.load(self.con)), 1)

    def test_conflicting_same_timestamp_is_rejected(self):
        H.record(self.con, self.a)

        conflict = H.capture(
            self.t0, ["BBB"], {"BBB": cls("BBB")}
        )

        with self.assertRaises(ValueError):
            H.record(self.con, conflict)

        self.assertEqual(H.load(self.con), (self.a,))

    def test_out_of_order_observation_is_rejected(self):
        H.record(self.con, self.b)

        with self.assertRaises(ValueError):
            H.record(self.con, self.a)

        self.assertEqual(H.load(self.con), (self.b,))

    def test_corrupted_payload_is_detected(self):
        H.record(self.con, self.a)

        self.con.execute("""
            UPDATE intel.reference_observation
            SET payload_json = '{}'
        """)

        with self.assertRaises(ValueError):
            H.load(self.con)
