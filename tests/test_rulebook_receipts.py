"""Fix 9: receipt times on ingested rows. New rows carry received_at; rows from before keep NULL (unknown)."""
import datetime as dt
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
        self.assertIsNone(rows["OLD"])                 # existed before the column: unknown, not guessed
        self.assertIsNotNone(rows["NEW"])
        known = con.execute("SELECT known_from FROM rb.event WHERE symbol='OLD'").fetchone()[0]
        self.assertEqual(known, dt.date(2026, 3, 10))  # the import still did its normal update
        self.assertEqual(receipts.ensure(con), [])     # idempotent

    def test_first_receipt_of_an_event_is_kept(self):
        con = duckdb.connect()
        text = "Symbol,Purpose,Meeting Date,Broadcast Date\nNEW,Financial Results,24-Mar-2026,11-Mar-2026\n"
        events.import_board_meetings(con, text, "bm.csv", DAYS, DAYS[0], DAYS[-1])
        first = con.execute("SELECT received_at FROM rb.event").fetchone()[0]
        events.import_board_meetings(con, text.replace("11-Mar", "10-Mar"), "bm2.csv", DAYS, DAYS[0], DAYS[-1])
        self.assertEqual(con.execute("SELECT received_at FROM rb.event").fetchone()[0], first)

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


if __name__ == "__main__":
    unittest.main()
