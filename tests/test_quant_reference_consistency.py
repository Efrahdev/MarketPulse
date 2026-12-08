"""Reference setup must synchronise the captured mapping."""
from datetime import date
from unittest import TestCase
from unittest.mock import patch

import duckdb

from market_pulse.intelligence import reference, schema
from market_pulse.intelligence.reference import Classification


class ReferenceConsistency(TestCase):

    def setUp(self):
        self.db = duckdb.connect(":memory:")
        self.addCleanup(self.db.close)

        schema.ensure(self.db)

        self.today = date(2026,12,8)

        self.cls = Classification(
            "AAA", "Company A", "101010",
            "Macro A", "Sector A",
            "Industry A", "Basic A"
        )

    def test_explicit_capture_is_not_reread(self):
        with patch.object(
            reference, "taxonomy",
            side_effect=AssertionError("Unexpected second read")
        ):
            changed = reference.sync_classification(
                self.db, self.today,
                current={"AAA":self.cls}
            )

        self.assertEqual(changed,1)

        actual = self.db.execute("""
            SELECT symbol,sector,industry,valid_from
            FROM intel.classification_history
        """).fetchone()

        self.assertEqual(
            actual,
            ("AAA","Sector A","Industry A",self.today)
        )

    def test_legacy_default_still_reads_taxonomy(self):
        with patch.object(
            reference,"taxonomy",
            return_value={"AAA":self.cls}
        ) as read:
            changed = reference.sync_classification(
                self.db,self.today
            )

        read.assert_called_once_with()
        self.assertEqual(changed,1)

    def test_empty_capture_does_not_trigger_fallback_read(self):
        with patch.object(
            reference,"taxonomy",
            side_effect=AssertionError("Unexpected fallback")
        ):
            changed = reference.sync_classification(
                self.db,self.today,current={}
            )

        self.assertEqual(changed,0)
