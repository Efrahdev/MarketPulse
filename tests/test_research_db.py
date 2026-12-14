"""Tracker item 24: research and checks read the verified nightly backup, read-only, never the live database."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.storage import research  # noqa: E402


def make(folder: Path, day: str, manifest: dict | None, rows: int = 3) -> Path:
    f = folder / f"market_pulse_{day.replace('-', '')}.duckdb"
    with duckdb.connect(str(f)) as db:
        db.execute("CREATE SCHEMA market; CREATE TABLE market.bars_1m AS SELECT range AS n FROM range(?)", [rows])
    if manifest is not None:
        f.with_suffix(".json").write_text(json.dumps(manifest), encoding="utf-8")
    return f


class Backups(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_newest_verified_backup_is_chosen(self):
        make(self.folder, "2026-12-10", {"day": "2026-12-10", "candle_rows": 3})
        make(self.folder, "2026-12-11", {"day": "2026-12-11", "candle_rows": 3})
        make(self.folder, "2026-12-12", None)                                   # no manifest: not verified
        make(self.folder, "2026-12-13", {"day": "2026-12-13"})                 # no candle count: not verified
        self.assertEqual(research.latest_backup(self.folder).name, "market_pulse_20261211.duckdb")

    def test_no_verified_backup_is_a_clear_error(self):
        make(self.folder, "2026-12-12", None)
        with self.assertRaises(FileNotFoundError):
            research.latest_backup(self.folder)

    def test_the_connection_is_read_only(self):
        make(self.folder, "2026-12-11", {"day": "2026-12-11", "candle_rows": 3})
        with research.connect(folder=self.folder) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM market.bars_1m").fetchone()[0], 3)
            with self.assertRaises(duckdb.Error):
                db.execute("CREATE TABLE x (a INT)")

    def test_the_live_database_is_refused_however_it_is_named(self):
        live = self.folder / "data" / "database" / "market_pulse.duckdb"
        live.parent.mkdir(parents=True)
        with self.assertRaises(research.LiveDatabase):
            research.connect(live)
        with self.assertRaises(research.LiveDatabase):
            research.connect(research.LIVE)
        self.assertFalse(research.is_live(self.folder / "market_pulse_20261211.duckdb"))


class Scripts(unittest.TestCase):
    ALLOWED = {"startup_history_check.py"}       # the launcher's read-only look before the app starts

    def test_no_script_opens_a_database_file_except_through_research(self):
        for f in [*(ROOT / "scripts").glob("*.py"), ROOT / "src/market_pulse/intelligence/sector_replay.py"]:
            if f.name in self.ALLOWED:
                continue
            for m in re.finditer(r"duckdb\.connect\(([^)]*)\)", f.read_text(encoding="utf-8")):
                self.assertIn(":memory:", m.group(1), f"{f.name} opens {m.group(1)!r} directly; use storage.research")


if __name__ == "__main__":
    unittest.main()
