"""Tracker item 18: the rotation score once called Confidence is Data coverage, on screen, in the API and in the
database. An existing database keeps its stored rows when the column is renamed, and the rename is repeatable."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.intelligence import schema  # noqa: E402


class Rename(unittest.TestCase):
    def test_an_old_database_keeps_its_rows_and_the_rename_is_repeatable(self):
        db = duckdb.connect()
        db.execute("CREATE SCHEMA intel")
        db.execute("""CREATE TABLE intel.snapshot_entity (snapshot_id BIGINT NOT NULL, entity_type VARCHAR NOT NULL,
            entity_id VARCHAR NOT NULL, parent_id VARCHAR, momentum DOUBLE, emergence DOUBLE, participation DOUBLE,
            entry_quality DOUBLE, risk DOUBLE, confidence DOUBLE, opportunity DOUBLE, state VARCHAR,
            payload VARCHAR NOT NULL, PRIMARY KEY (snapshot_id, entity_type, entity_id))""")
        db.execute("INSERT INTO intel.snapshot_entity VALUES (1,'stock','SBIN',NULL,1,2,3,4,5,87.5,6,'x','{}')")
        for _ in range(2):
            schema.ensure(db)
        cols = [r[0] for r in db.execute("""SELECT column_name FROM information_schema.columns
            WHERE table_schema='intel' AND table_name='snapshot_entity' ORDER BY ordinal_position""").fetchall()]
        self.assertIn("data_coverage", cols)
        self.assertNotIn("confidence", cols)
        self.assertEqual(cols.index("data_coverage"), 9, "same position, so positional inserts still line up")
        self.assertEqual(db.execute("SELECT data_coverage FROM intel.snapshot_entity").fetchone()[0], 87.5)

    def test_a_new_database_has_only_the_new_name(self):
        db = duckdb.connect()
        schema.ensure(db)
        cols = {r[0] for r in db.execute("""SELECT column_name FROM information_schema.columns
            WHERE table_schema='intel' AND table_name='snapshot_entity'""").fetchall()}
        self.assertIn("data_coverage", cols)
        self.assertNotIn("confidence", cols)


class Names(unittest.TestCase):
    def test_no_page_or_engine_file_calls_it_confidence(self):
        src = ROOT / "src" / "market_pulse"
        files = [*(src / "intelligence").glob("*.py"), *(src / "web" / "static" / "legacy" / "js").glob("*.js"),
                 src / "web" / "static" / "rotation" / "app.js", ROOT / "config" / "rotation_selection.json"]
        for f in files:
            if f.name == "institutional.py":       # an FPI sector-map match quality, a different thing
                continue
            text = f.read_text(encoding="utf-8").lower()
            for line in text.splitlines():
                if "confidence" in line and "renamed" not in line and "was called confidence" not in line:
                    self.fail(f"{f.name}: {line.strip()[:120]}")


if __name__ == "__main__":
    unittest.main()
