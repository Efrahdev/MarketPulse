"""Tracker item 23: each session's intraday OI outputs are frozen once, insert-only, with the code that made them."""
from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse import forward_log  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
DAY = date(2026, 12, 11)
NOW = datetime(2026, 12, 11, 15, 45, tzinfo=IST)
STEADY = {"as_of": "2026-12-11", "scan_time": "15:30", "roll_window": False,
          "steady": [{"symbol": "SBIN", "tv_symbol": "SBIN", "side": "long", "score": 72.5, "strong": True},
                     {"symbol": "TCS", "tv_symbol": "TCS", "side": "short", "score": 41.0, "strong": False}]}
DAY_BOARD = {"date": "2026-12-11", "scans": [{"time": "15:15"}, {"time": "15:30"}],
             "stocks": [{"sym": "SBIN", "sector": "Banks", "industry": "Public Sector Bank", "pres": [1, 1],
                         "m": {"oi_pct": [0.4, 1.2]}, "d": {"add_k": [2, 3], "red_k": [0, 1], "ev_den": [24, 25], "pat_steady": [0, 1]}},
                        {"sym": "GONE", "sector": "Banks", "industry": "x", "pres": [1, 0], "m": {"oi_pct": [0.1, None]}, "d": {}}]}


class Freeze(unittest.TestCase):
    def setUp(self):
        self.db = duckdb.connect()

    def test_rows_hold_the_last_scan_of_each_present_stock(self):
        rows = forward_log.rows_of("day", DAY_BOARD)
        self.assertEqual(set(rows), {"SBIN"})                     # absent at the last scan: not a reading
        self.assertEqual(rows["SBIN"]["d"], {"add_k": 3, "red_k": 1, "ev_den": 25, "pat_steady": 1})
        self.assertEqual(rows["SBIN"]["scan"], "15:30")
        self.assertEqual(forward_log.rows_of("steady", STEADY)["SBIN"], {"side": "long", "score": 72.5, "strong": True})

    def test_a_frozen_session_is_never_rewritten(self):
        first = forward_log.freeze(self.db, DAY, {"steady": STEADY, "day": DAY_BOARD}, build="b1", commit="c1", now=NOW)
        self.assertEqual(first, {"steady": 2, "day": 1})
        changed = {**STEADY, "steady": [{"symbol": "SBIN", "side": "short", "score": 1.0, "strong": False}]}
        again = forward_log.freeze(self.db, DAY, {"steady": changed, "day": DAY_BOARD}, build="b2", commit="c2",
                                   now=NOW + timedelta(hours=3))
        self.assertEqual(again, {"steady": None, "day": None})
        self.assertEqual(forward_log.read(self.db, DAY, "steady"), STEADY)
        build, commit, rows = self.db.execute("SELECT build, git_commit, rows FROM forward.frozen_product "
                                              "WHERE session=? AND product='steady'", [DAY]).fetchone()
        self.assertEqual((build, commit, rows), ("b1", "c1", 2))
        self.assertEqual(self.db.execute("SELECT count(*) FROM forward.signal").fetchone()[0], 3)

    def test_an_empty_product_is_not_frozen_so_a_later_run_can_still_write_it(self):
        out = forward_log.freeze(self.db, DAY, {"steady": None, "day": DAY_BOARD}, build="b", commit=None, now=NOW)
        self.assertEqual(out, {"steady": None, "day": 1})
        self.assertEqual(forward_log.frozen(self.db, DAY), {"day"})
        out = forward_log.freeze(self.db, DAY, {"steady": STEADY}, build="b", commit=None, now=NOW)
        self.assertEqual(out, {"steady": 2})

    def test_the_stored_body_matches_its_hash(self):
        import gzip
        import hashlib
        forward_log.freeze(self.db, DAY, {"day": DAY_BOARD}, build="b", commit=None, now=NOW)
        body, digest = self.db.execute("SELECT body, sha256 FROM forward.frozen_product").fetchone()
        self.assertEqual(hashlib.sha256(body).hexdigest(), digest)
        self.assertEqual(gzip.decompress(body)[:1], b"{")

    def test_the_session_freezes_before_the_backup(self):
        text = (ROOT / "src/market_pulse/session.py").read_text(encoding="utf-8")
        body = text[text.index("def backup_after_close"):text.index("def resolve_kite")]
        self.assertLess(body.index("forward_log.freeze_day"), body.index("backup.nightly_backup"))


if __name__ == "__main__":
    unittest.main()
