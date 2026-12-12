"""Fix 9: receipt times on ingested rows. New rows carry received_at; rows from before keep NULL (unknown)."""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.rulebook import carry_inputs as CI, events, receipts  # noqa: E402

DAYS = [dt.date(2026, 3, 2) + dt.timedelta(days=k) for k in range(30) if (dt.date(2026, 3, 2) + dt.timedelta(days=k)).weekday() < 5]


class Receipts(unittest.TestCase):
    def test_new_rows_are_stamped(self):
        con = duckdb.connect()
        before = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=5)
        events.import_sec_list(con, "Symbol,Series,Band\nABC,EQ,5\n", "sl.csv", DAYS[3])
        CI.apply(con)
        CI.import_financing_rate(con, "Date,Yield\n03-03-2026,6.5\n", "tb.csv", DAYS[0], DAYS[-1])
        for t in ("rb.price_band", "rb.financing_rate"):
            got = con.execute(f"SELECT received_at FROM {t}").fetchone()[0]
            self.assertIsNotNone(got, t)
            self.assertGreaterEqual(got, before)

    def test_an_old_table_gains_the_column_and_keeps_old_rows_null(self):
        con = duckdb.connect()
        con.execute("CREATE SCHEMA rb")
        con.execute("""CREATE TABLE rb.event (symbol VARCHAR NOT NULL, kind VARCHAR NOT NULL, event_date DATE NOT NULL,
                       announced_on DATE, known_from DATE NOT NULL, purpose VARCHAR, source VARCHAR NOT NULL,
                       PRIMARY KEY (symbol, kind, event_date))""")
        con.execute("INSERT INTO rb.event VALUES ('OLD','results','2026-03-20',NULL,'2026-03-16','x','nse_board_meetings')")
        text = ("Symbol,Purpose,Meeting Date,Broadcast Date\n"
                "OLD,Financial Results,20-Mar-2026,10-Mar-2026\n"
                "NEW,Financial Results,24-Mar-2026,11-Mar-2026\n")
        events.import_board_meetings(con, text, "bm.csv", DAYS, DAYS[0], DAYS[-1])
        rows = dict(con.execute("SELECT symbol, received_at FROM rb.event").fetchall())
        self.assertIsNotNone(rows["NEW"])
        known = con.execute("SELECT known_from FROM rb.event WHERE symbol='OLD'").fetchone()[0]
        self.assertEqual(known, dt.date(2026, 3, 10))  # the import still did its normal update
        # review 3: that update is new content, so it has a receipt now; the old content, which existed before the
        # column, went to rb.revision with an unknown receipt (never guessed)
        self.assertIsNotNone(rows["OLD"])
        old = con.execute("SELECT old_row, old_received_at FROM rb.revision WHERE table_name='rb.event'").fetchall()
        self.assertEqual(len(old), 1)
        self.assertIn("2026-03-16", old[0][0])
        self.assertIsNone(old[0][1])
        self.assertEqual(receipts.ensure(con), [])     # idempotent

    def test_an_event_keeps_its_receipt_until_its_content_changes(self):
        """Review 3, point 6: the same content keeps its first receipt; new content (an earlier known_from) is new
        evidence with a new receipt, and the first receipt stays with the old content in rb.revision. Keeping the
        first receipt on new content (the rule before review 3) would date the earlier known_from to a moment when
        it was not yet known."""
        con = duckdb.connect()
        text = "Symbol,Purpose,Meeting Date,Broadcast Date\nNEW,Financial Results,24-Mar-2026,11-Mar-2026\n"
        events.import_board_meetings(con, text, "bm.csv", DAYS, DAYS[0], DAYS[-1])
        first = con.execute("SELECT received_at FROM rb.event").fetchone()[0]
        events.import_board_meetings(con, text, "bm_same_again.csv", DAYS, DAYS[0], DAYS[-1])
        self.assertEqual(con.execute("SELECT received_at FROM rb.event").fetchone()[0], first)
        events.import_board_meetings(con, text.replace("11-Mar", "10-Mar"), "bm2.csv", DAYS, DAYS[0], DAYS[-1])
        self.assertGreater(con.execute("SELECT received_at FROM rb.event").fetchone()[0], first)
        self.assertEqual(con.execute("SELECT old_received_at FROM rb.revision WHERE table_name='rb.event'")
                         .fetchone()[0], first)

    def test_file_time_is_aware_utc(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            path = f.name
        try:
            os.utime(path, (1_700_000_000, 1_700_000_000))
            got = receipts.file_received_at(path)
            self.assertEqual(got, dt.datetime(2023, 11, 14, 22, 13, 20, tzinfo=dt.timezone.utc))
        finally:
            os.unlink(path)

    def test_missing_tables_are_skipped(self):
        self.assertEqual(receipts.ensure(duckdb.connect()), [])


class Revisions(unittest.TestCase):
    """Review 2, P0.1: a re-import that changes a row keeps the old content, with when it arrived."""

    def test_a_changed_rate_keeps_the_old_value(self):
        con = duckdb.connect()
        events.apply(con)
        CI.apply(con)
        CI.import_financing_rate(con, "Date,Yield\n03-03-2026,6.5\n", "tb.csv", DAYS[0], DAYS[-1])
        first = con.execute("SELECT received_at FROM rb.financing_rate").fetchone()[0]
        CI.import_financing_rate(con, "Date,Yield\n03-03-2026,6.5\n", "tb_again.csv", DAYS[0], DAYS[-1])
        self.assertEqual(con.execute("SELECT count(*) FROM rb.revision").fetchone()[0], 0)   # same content
        CI.import_financing_rate(con, "Date,Yield\n03-03-2026,6.6\n", "tb_fixed.csv", DAYS[0], DAYS[-1])
        table, key, old, new, at, file = con.execute(
            "SELECT table_name, row_key, old_row, new_row, old_received_at, file_name FROM rb.revision").fetchone()
        self.assertEqual((table, file), ("rb.financing_rate", "tb_fixed.csv"))
        self.assertIn("2026-03-03", key)
        self.assertEqual((json.loads(old)["rate_pct"], json.loads(new)["rate_pct"]), (6.5, 6.6))
        self.assertEqual(at, first)
        self.assertEqual(con.execute("SELECT rate_pct FROM rb.financing_rate").fetchone()[0], 6.6)

    def test_a_changed_band_and_an_earlier_event_notice_are_kept(self):
        con = duckdb.connect()
        events.import_sec_list(con, "Symbol,Series,Band\nABC,EQ,5\n", "sl.csv", DAYS[3])
        events.import_sec_list(con, "Symbol,Series,Band\nABC,EQ,10\n", "sl_late.csv", DAYS[3])
        text = "Symbol,Purpose,Meeting Date,Broadcast Date\nNEW,Financial Results,24-Mar-2026,11-Mar-2026\n"
        events.import_board_meetings(con, text, "bm.csv", DAYS, DAYS[0], DAYS[-1])
        events.import_board_meetings(con, text, "bm_same.csv", DAYS, DAYS[0], DAYS[-1])
        events.import_board_meetings(con, text.replace("11-Mar", "10-Mar"), "bm2.csv", DAYS, DAYS[0], DAYS[-1])
        rows = con.execute("SELECT table_name, old_row, new_row FROM rb.revision ORDER BY table_name").fetchall()
        self.assertEqual([r[0] for r in rows], ["rb.event", "rb.price_band"])
        self.assertEqual(json.loads(rows[0][1])["known_from"], "2026-03-11")
        self.assertEqual(json.loads(rows[0][2])["known_from"], "2026-03-10")
        self.assertEqual((json.loads(rows[1][1])["band_pct"], json.loads(rows[1][2])["band_pct"]), (5.0, 10.0))


if __name__ == "__main__":
    unittest.main()
