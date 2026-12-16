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

from market_pulse import perf
from market_pulse.storage.db_gate import DatabaseBusy, DatabaseClosing, DatabaseGate, ResultAbandoned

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


class HalfReadResults(TestCase):
    """The cause of the slow OI view (16 Dec 2026): a result read only in part keeps its transaction open, DuckDB
    then skips every automatic checkpoint, the write-ahead log grows and each write gets slower. Through the gate no
    result is left half read."""

    def setUp(self):
        self.folder = TemporaryDirectory()
        self.path = Path(self.folder.name) / "wal.duckdb"
        self.raw = duckdb.connect(str(self.path))
        self.raw.execute("CREATE TABLE bars (i BIGINT PRIMARY KEY, close DOUBLE)")
        self.raw.execute("INSERT INTO bars SELECT range, range * 0.5 FROM range(20000)")
        self.raw.execute("CHECKPOINT")
        self.db = DatabaseGate(self.raw)

    def tearDown(self):
        try:
            self.db.close()
        except Exception:
            pass
        self.folder.cleanup()

    def checkpoint(self):
        """A write commits, then a manual CHECKPOINT: refused while an older transaction is still open."""
        self.write(1, 0.5)
        with self.db.cursor() as c:
            c.execute("CHECKPOINT").fetchall()

    def write(self, rounds, step):
        for k in range(rounds):
            with self.db.cursor() as c:
                c.execute("BEGIN")
                c.execute("UPDATE bars SET close = close + ? WHERE i % 7 = ?", [step + k, k % 7])
                c.execute("COMMIT")

    def wal_mb(self):
        wal = Path(str(self.path) + ".wal")
        return wal.stat().st_size / 1048576 if wal.exists() else 0.0

    def test_why_a_bare_duckdb_cursor_read_in_part_blocks_the_checkpoint(self):
        # The DuckDB behaviour the gate exists for (as pinned in requirements.txt).
        idle = self.raw.cursor()
        idle.execute("SELECT i FROM bars LIMIT 1").fetchone()
        self.write(1, 0.5)
        with self.assertRaises(duckdb.Error) as refused:
            self.raw.cursor().execute("CHECKPOINT")
        self.assertIn("transaction", str(refused.exception).lower())
        idle.close()

    def test_why_only_updates_of_existing_rows_are_held_back(self):
        # Pure inserts still checkpoint behind an open reader; an update of a row the reader could see does not.
        idle = self.raw.cursor()
        idle.execute("SELECT max(i) FROM bars").fetchone()
        with self.db.cursor() as c:
            c.execute("INSERT INTO bars SELECT range, 0 FROM range(100000, 101000)")
            c.execute("CHECKPOINT")
        self.write(1, 0.5)
        with self.assertRaises(duckdb.Error):
            self.raw.cursor().execute("CHECKPOINT")
        idle.close()

    def test_fetchone_on_a_limit_query_ends_its_transaction(self):
        idle = self.db.cursor()
        self.assertEqual(idle.execute("SELECT i FROM bars ORDER BY i LIMIT 1").fetchone(), (0,))
        self.checkpoint()  # refused before the fix: "there are other write transactions active"
        timed = perf.TimedCursor(self.db.cursor())
        self.assertEqual(timed.execute("SELECT i FROM bars ORDER BY i LIMIT 1").fetchone(), (0,))
        self.checkpoint()

    def test_fetchmany_and_the_connection_itself_end_their_transactions(self):
        idle = self.db.cursor()
        self.assertEqual(idle.execute("SELECT i FROM bars ORDER BY i").fetchmany(3), [(0,), (1,), (2,)])
        self.checkpoint()
        self.assertEqual(self.db.execute("SELECT i FROM bars ORDER BY i").fetchone(), (0,))
        self.checkpoint()

    def test_the_write_ahead_log_stays_bounded_while_an_idle_cursor_holds_a_one_row_read(self):
        self.db.execute("SET checkpoint_threshold = '256KB'")
        idle = self.db.cursor()
        idle.execute("SELECT i FROM bars LIMIT 1").fetchone()
        self.write(40, 1)
        bounded = self.wal_mb()
        # The same writes with a bare cursor read in part: the log only grows (why the test above matters).
        bare = self.raw.cursor()
        bare.execute("SELECT i FROM bars LIMIT 1").fetchone()
        self.write(40, 100)
        grown = self.wal_mb()
        bare.close()
        self.assertLess(bounded, 0.5)
        self.assertGreater(grown, 1.0)

    def test_rows_come_back_exactly_as_duckdb_gives_them(self):
        query = "SELECT i, close, DATE '2026-12-16' + i::INT AS d FROM bars WHERE i < 10 ORDER BY i"
        expected = self.raw.cursor().execute(query).fetchall()
        c = self.db.cursor()
        c.execute(query)
        self.assertEqual(c.description[0][0], "i")
        got = [c.fetchone(), *c.fetchmany(2), *c.fetchmany(0), *c.fetchall()]
        self.assertEqual(got, expected)
        self.assertIsNone(c.fetchone())
        self.assertEqual(c.fetchmany(5), [])
        self.assertEqual(c.fetchall(), [])
        self.assertEqual(c.execute(query).fetchall(), expected)
        self.assertEqual(c.execute(query).df()["i"].tolist(), list(range(10)))
        c.execute(query).fetchone()
        rest = c.df()
        self.assertEqual(rest["i"].tolist(), list(range(1, 10)))
        self.assertIsNone(c.execute("SELECT 1 WHERE false").fetchone())

    def test_streaming_reads_are_refused(self):
        c = self.db.cursor()
        c.execute("SELECT i FROM bars")
        with self.assertRaises(AttributeError):
            c.fetch_record_batch()
        with self.assertRaises(AttributeError):
            self.db.fetch_df_chunk()
        c.fetchall()

    def test_a_result_nobody_reads_is_discarded_by_the_watch_and_named(self):
        lines = []
        idle = self.db.cursor()
        idle.execute("SELECT i FROM bars")
        self.db.execute("INSERT INTO bars VALUES (-1, 0)")  # a count, finished inside execute: never "unread"
        state = self.db.watch(idle=60, record=lambda *a, **k: lines.append((a, k)))
        self.assertEqual(state["unread"], 1)
        self.assertEqual(lines, [])
        sleep(0.05)
        state = self.db.watch(idle=0.01, record=lambda *a, **k: lines.append((a, k)))
        self.assertEqual((state["unread"], state["discarded"]), (0, 1))
        (kind, name, _), extra = lines[0]
        self.assertEqual((kind, name, extra["sql"], extra["user"]), ("database", "discarded", "SELECT i FROM bars",
                                                                      "MainThread"))
        self.checkpoint()
        with self.assertRaises(ResultAbandoned) as late:
            idle.fetchall()
        self.assertIn("SELECT i FROM bars", str(late.exception))
        self.assertEqual(idle.execute("SELECT count(*) FROM bars").fetchone(), (20001,))

    def test_the_watch_never_waits_for_a_cursor_in_use(self):
        c = self.db.cursor()
        c.execute("SELECT i FROM bars")
        held, release = Event(), Event()

        def owner():  # another thread inside a call on this cursor
            with c._lock:
                held.set()
                release.wait(5)
        thread = Thread(target=owner, daemon=True)
        thread.start()
        held.wait(5)
        try:
            began = monotonic()
            state = self.db.watch(idle=0)
            self.assertLess(monotonic() - began, 1)
            self.assertEqual((state["unread"], state["discarded"]), (1, 0))
        finally:
            release.set()
            thread.join(5)
        c.fetchall()

    def test_the_watch_names_open_transactions_when_the_log_is_large(self):
        import market_pulse.storage.db_gate as gate
        lines = []
        holder = self.db.cursor()
        holder.execute("BEGIN TRANSACTION")
        holder.execute("SELECT count(*) FROM bars").fetchall()
        old = gate.WAL_ALERT_MB
        gate.WAL_ALERT_MB = 0
        try:
            state = self.db.watch(record=lambda *a, **k: lines.append((a, k)))
        finally:
            gate.WAL_ALERT_MB = old
        self.assertIsNotNone(state["wal_mb"])
        (kind, name, _), extra = lines[-1]
        self.assertEqual((kind, name), ("database", "wal_high"))
        self.assertEqual(extra["transactions"][0]["user"], "MainThread")
        holder.execute("COMMIT")
        self.assertEqual(self.db.watch()["txn_max_s"], 0.0)

    def test_the_watch_thread_stops_with_the_database(self):
        self.db.start_watch(every=0.05)
        sleep(0.2)
        self.assertIn("wal_mb", self.db.state)
        self.db.quiesce(timeout=1)
        self.assertFalse(self.db._watch[1].is_alive())


if __name__ == "__main__":
    main()
