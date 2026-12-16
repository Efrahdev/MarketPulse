"""The database gate (storage/db_gate.py): no close while a cursor is busy; busy cursors are interrupted, within a
deadline, and a reader that cannot be stopped is named instead of the process failing inside DuckDB."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from unittest import TestCase, main

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.storage.db_gate import DatabaseBusy, DatabaseClosing, DatabaseGate

# Runs for minutes unless interrupted.
ENDLESS = "SELECT sum(r.range * random()) FROM range(400000000000) r"


def reader(target, started, outcome):
    """Run ENDLESS on `target` (a cursor or the connection) in this thread; record how it ended."""
    def run():
        started.set()
        try:
            target.execute(ENDLESS).fetchall()
            outcome.append("finished")
        except Exception as exc:
            outcome.append(type(exc).__name__)
    thread = Thread(target=run, name="slow-reader", daemon=True)
    thread.start()
    started.wait(5)
    sleep(0.3)  # inside the statement
    return thread


class GateTests(TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.raw = duckdb.connect(str(Path(self.folder.name) / "gate.duckdb"))
        self.raw.execute("CREATE TABLE t AS SELECT range AS i FROM range(10)")
        self.db = DatabaseGate(self.raw)

    def tearDown(self):
        try:
            self.raw.close()
        except duckdb.Error:
            pass
        self.folder.cleanup()

    def test_the_bare_connection_refuses_to_close_while_a_cursor_is_busy(self):
        # Why the gate exists (DuckDB as pinned in requirements.txt).
        cursor, outcome = self.raw.cursor(), []
        thread = reader(cursor, Event(), outcome)
        with self.assertRaises(duckdb.Error) as refused:
            self.raw.close()
        self.assertIn("busy", str(refused.exception).lower())
        cursor.interrupt()
        thread.join(10)
        self.assertEqual(outcome, ["InterruptException"])

    def test_cursors_are_tracked_until_closed(self):
        with self.db.cursor() as cursor:
            self.assertEqual(cursor.execute("SELECT count(*) FROM t").fetchall(), [(10,)])
            self.assertEqual(self.db.open_cursors(), 1)
        self.assertEqual(self.db.open_cursors(), 0)
        kept = self.db.cursor()
        nested = kept.cursor()
        self.assertEqual(self.db.open_cursors(), 2)
        kept.close()
        nested.close()
        self.assertEqual(self.db.open_cursors(), 0)
        # Everything else is the connection's own.
        self.assertEqual(self.db.execute("SELECT 41 + 1").fetchall(), [(42,)])

    def test_quiesce_interrupts_a_busy_reader_then_the_connection_closes(self):
        idle, busy, outcome = self.db.cursor(), self.db.cursor(), []
        thread = reader(busy, Event(), outcome)
        began = monotonic()
        report = self.db.quiesce(timeout=10)
        thread.join(10)
        self.assertLess(monotonic() - began, 5)
        self.assertEqual(outcome, ["InterruptException"])
        self.assertEqual(report["interrupted"], ["slow-reader"])
        self.assertEqual((report["closed"], report["busy"]), (2, []))
        self.assertTrue(idle.closed and busy.closed)
        self.db.execute("CHECKPOINT")
        self.db.close()  # no ResourceInUseException

    def test_second_quiesce_adds_to_the_first_report(self):
        # The web server quiesces before joining its request threads, the session again before the checkpoint.
        busy = self.db.cursor()
        reader(busy, Event(), [])
        self.db.quiesce(timeout=10)
        with self.db.cursor():  # the closing thread opens one for the backup
            pass
        self.db.cursor()  # and leaves one open
        report = self.db.quiesce(timeout=10)
        self.assertEqual((report["closed"], report["interrupted"], report["busy"]), (2, ["slow-reader"], []))

    def test_other_threads_get_no_new_cursor_once_shutdown_begins(self):
        self.db.quiesce(timeout=1)
        refused = []

        def ask():
            try:
                self.db.cursor()
            except DatabaseClosing:
                refused.append(True)
        other = Thread(target=ask)
        other.start()
        other.join(5)
        self.assertEqual(refused, [True])
        # The thread that is closing (the final checkpoint and backup) still may.
        with self.db.cursor() as cursor:
            self.assertEqual(cursor.execute("SELECT count(*) FROM t").fetchall(), [(10,)])

    def test_a_reader_that_cannot_be_stopped_is_named_and_nothing_is_closed(self):
        class Stuck:
            def close(self):
                raise duckdb.Error("Resource In Use Error: connection is busy with another call")

            def interrupt(self):
                pass
        tracked = self.db.cursor()
        tracked._raw.close()
        tracked._raw = Stuck()
        tracked.user = "chart-warm"
        began = monotonic()
        with self.assertRaises(DatabaseBusy) as busy:
            self.db.quiesce(timeout=0.3)
        self.assertGreaterEqual(monotonic() - began, 0.3)
        self.assertEqual(busy.exception.users, ["chart-warm"])
        self.assertIn("chart-warm", str(busy.exception))
        self.assertEqual(self.db.report["busy"], ["chart-warm"])

    def test_a_statement_on_the_connection_itself_is_interrupted_at_close(self):
        outcome = []
        thread = reader(self.raw, Event(), outcome)
        self.db.close(timeout=10)
        thread.join(10)
        self.assertEqual(outcome, ["InterruptException"])


if __name__ == "__main__":
    main()
