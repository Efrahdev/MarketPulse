"""Latency plan Phase 1: same answers, less work.

Momentum and the daily OIC from end-of-day rows only, the slot list kept between calls, and collector
writes on their own thread with no minute lost when a write fails."""
from datetime import date, datetime, time as clock_time, timedelta
import json
from pathlib import Path
import random
import sys
from threading import Event
import time
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.connectors.kite import collector, history
from market_pulse.nse import settings as nse_settings
from market_pulse.storage.delivery_upload import ingest
from market_pulse.web import legacy_view, momentum
from market_pulse.web.market_view import DailyData, DashboardData, SlotIndex, watchlist
from market_pulse.web.server import list_instruments

STOCKS = ("SBIN", "INFY")


def at(day, hour, minute=0):
    return datetime.combine(day, clock_time(hour, minute), tzinfo=history.IST)


def same(a, b):
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


class EndOfDayParity(TestCase):
    """Momentum and the daily OIC must not change when they stop reading minute history."""

    def setUp(self):
        with patch.object(collector, "DB", Path(":memory:")):
            self.db = collector.create_database()
        self.addCleanup(self.db.close)
        rows, mapping = [], []
        for n, sym in enumerate(STOCKS):
            for identity, kind, expiry in ((f"NSE:{sym}", "EQ", None),
                                           (f"NFO:{sym}26DECFUT", "FUT", date(2026, 12, 29)),
                                           (f"NFO:{sym}27JANFUT", "FUT", date(2027, 1, 25))):
                rows.append((identity, 100 + len(rows), identity[:3], identity[4:], kind, expiry, 1, date(2026, 12, 1)))
                mapping.append((identity, sym, date(2026, 12, 1)))
        self.db.executemany("INSERT INTO market.instruments VALUES (?,?,?,?,?,?,?,?)", rows)
        history.init_tables(self.db, mapping)
        self.db.execute(nse_settings.path("schema_sql").read_text(encoding="utf-8"))
        rng = random.Random(7)
        self.days = [d for d in (date(2026, 10, 1) + timedelta(n) for n in range(70)) if d.weekday() < 5]
        for d in self.days:
            self.db.execute("INSERT INTO ref.trading_day (trade_date, session_type, use_in_analysis) VALUES (?, 'regular', true)", [d])
        self.db.execute("INSERT INTO ref.fo_expiry VALUES ('2026-10-27','stock','monthly'), ('2026-11-24','stock','monthly'), "
                        "('2026-12-29','stock','monthly'), ('2027-01-25','stock','monthly')")
        expiries = [date(2026, 10, 27), date(2026, 11, 24), date(2026, 12, 29), date(2027, 1, 25)]
        for sym in STOCKS:
            price, oi = 500.0 + rng.random() * 300, 1_000_000
            for d in self.days:
                prev, price = price, price * (1 + rng.uniform(-0.03, 0.03))
                high, low = max(prev, price) * 1.01, min(prev, price) * 0.99
                volume = rng.randint(100_000, 900_000)
                delivery = int(volume * rng.uniform(0.2, 0.7))
                skip_delivery = rng.random() < 0.1
                self.db.execute("""INSERT INTO clean.stock_eod_1d (trade_date, symbol, open, high, low, close, prev_close,
                                   vwap, volume, delivery_qty, delivery_pct) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                                [d, sym, prev, high, low, price, prev, (high + low + price) / 3, volume,
                                 None if skip_delivery else delivery, None if skip_delivery else 100 * delivery / volume])
                live = [e for e in expiries if e >= d][:2]
                for rank, expiry in enumerate(live, 1):
                    change = rng.randint(-60_000, 90_000)
                    oi = max(10_000, oi + change)
                    self.db.execute("""INSERT INTO clean.futures_1d (trade_date, underlying, underlying_type, expiry_date,
                                       expiry_rank, oi_shares, oi_change_shares) VALUES (?,?,'stock',?,?,?,?)""",
                                    [d, sym, expiry, rank, oi // rank, change])
        # An uploaded delivery report overrides the bhavcopy for its day: both readers must apply it.
        upload = self.days[-2]
        body = ("SYMBOL, SERIES, DATE1, DELIV_QTY, DELIV_PER, TTL_TRD_QNTY\n"
                f"SBIN, EQ, {upload:%d-%b-%Y}, 4242, 42.42, 10000\n").encode()
        ingest(self.db, body, "upload.csv", at(self.days[-1], 18))
        # Minute history on the last sessions, so the full dashboard path has real candles to walk.
        for d in self.days[-3:]:
            for identity, kind, *_ in rows:
                start = at(d, 9, 15)
                minutes = 30
                candles = {start + timedelta(minutes=i): (start + timedelta(minutes=i), 100 + i, 101 + i, 99 + i, 100 + i,
                                                          1000, 50_000 + i * 10 if kind == "FUT" else None)
                           for i in range(minutes)}
                history.store(self.db, identity, start, start + timedelta(minutes=minutes), candles, [], kind == "FUT")

    def readers(self, day, now, symbols=()):
        listing = watchlist(list_instruments(self.db))
        return (DashboardData(self.db, listing, day, now, symbols=list(symbols)),
                DailyData(self.db, listing, day, now, symbols=list(symbols)))

    def test_momentum_board_is_identical(self):
        for day, now in ((self.days[-1], at(self.days[-1], 18)),        # after the close
                         (self.days[-1], at(self.days[-1], 10, 30)),    # during the session
                         (self.days[-12], at(self.days[-12], 16))):     # an older day
            with self.subTest(day=day, now=now):
                full, daily = self.readers(day, now)
                cfg = legacy_view.config()
                before, after = momentum.board(full, cfg), momentum.board(daily, cfg)
                self.assertTrue(before["stocks"], "the fixture must score stocks")
                self.assertTrue(same(before, after))

    def test_daily_oic_is_identical(self):
        day, now = self.days[-1], at(self.days[-1], 18)
        for sym in STOCKS:
            with self.subTest(sym=sym):
                full, daily = self.readers(day, now, [sym])
                before = momentum.daily_oic(full, sym, legacy_view.config())
                self.assertTrue(before["found"])
                self.assertTrue(same(before, momentum.daily_oic(daily, sym, legacy_view.config())))

    def test_uploaded_delivery_reaches_momentum(self):
        _, daily = self.readers(self.days[-1], at(self.days[-1], 18))
        self.assertEqual(daily.eod["SBIN"][self.days[-2].isoformat()]["dq"], 4242)
        self.assertEqual(daily.eod["SBIN"][self.days[-2].isoformat()]["dp"], 42.42)


class SlotIndexParity(TestCase):
    def setUp(self):
        with patch.object(collector, "DB", Path(":memory:")):
            self.db = collector.create_database()
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO market.instruments VALUES ('NSE:SBIN', 1, 'NSE', 'SBIN', 'EQ', NULL, 1, '2026-12-01')")
        history.init_tables(self.db, [("NSE:SBIN", "SBIN", date(2026, 12, 1))])

    def store(self, day, hour, minute, count):
        start = at(day, hour, minute)
        candles = {start + timedelta(minutes=i): (start + timedelta(minutes=i), 100, 101, 99, 100, 10, None)
                   for i in range(count)}
        history.store(self.db, "NSE:SBIN", start, start + timedelta(minutes=count), candles, [], False)

    def test_kept_slot_list_matches_a_full_scan(self):
        today = date(2026, 12, 8)
        self.store(date(2026, 12, 4), 9, 15, 60)
        self.store(date(2026, 12, 7), 9, 15, 375)
        self.store(today, 9, 15, 50)
        index = SlotIndex()
        for now in (at(today, 9, 40), at(today, 10, 5), at(today, 16)):
            with self.subTest(now=now):
                self.assertEqual(legacy_view.metadata(self.db, now)["days"],
                                 legacy_view.metadata(self.db, now, slots=index)["days"])
        kept = index.key
        legacy_view.metadata(self.db, at(today, 10, 6), slots=index)
        self.assertEqual(index.key, kept, "older days are not read again while nothing changed them")
        # Kite history then fills an afternoon of an older day: the list must show it.
        self.store(date(2026, 12, 4), 13, 0, 30)
        now = at(today, 10, 7)
        self.assertEqual(legacy_view.metadata(self.db, now)["days"],
                         legacy_view.metadata(self.db, now, slots=index)["days"])
        self.assertIn("13:15/15", next(d for d in legacy_view.metadata(self.db, now, slots=index)["days"]
                                       if d["date"] == date(2026, 12, 4))["times"])


class SlowCommit:
    """A database connection whose COMMIT can be held or made to fail, for the collector writer."""

    def __init__(self, db):
        self.db = db
        self.release = Event()
        self.release.set()
        self.entered = Event()
        self.fail = 0

    def execute(self, statement, *args):
        if statement == "COMMIT":
            self.entered.set()
            self.release.wait(10)
            if self.fail:
                self.fail -= 1
                self.db.execute("ROLLBACK")
                self.db.execute("BEGIN")  # the caller's ROLLBACK then ends this one
                raise OSError("disk busy")
        return self.db.execute(statement, *args)


class CollectorWriter(TestCase):
    def setUp(self):
        with patch.object(collector, "DB", Path(":memory:")):
            self.db = collector.create_database()
        self.addCleanup(self.db.close)
        self.selected = {10: {"exchange": "NSE", "tradingsymbol": "SBIN", "instrument_type": "EQ"},
                         11: {"exchange": "NFO", "tradingsymbol": "SBIN26DECFUT", "instrument_type": "FUT"}}
        self.epoch = int(at(date(2026, 12, 7), 9, 15).timestamp())
        self.volume = {}

    def tick(self, builder, token, second, price):
        when = self.epoch + second
        self.volume[token] = self.volume.get(token, 1000) + 10
        builder.accept({"token": token, "timestamp": when, "trade_time": when, "price": price,
                        "volume": self.volume[token], "oi": 5000 + second if token == 11 else None}, now=when)

    def saved(self):
        return self.db.execute("""SELECT instrument_id, epoch(bar_start)::BIGINT, close::DOUBLE, closed
                                  FROM market.bars_1m ORDER BY 1, 2""").fetchall()

    def test_closed_minutes_leave_the_open_set_once_saved(self):
        builder = collector.MinuteBuilder(self.selected)
        for second in range(0, 300, 20):
            self.tick(builder, 10, second, 100 + second / 100)
        self.assertEqual(len(builder.open), 5)
        builder.flush(self.db)
        self.assertEqual(builder.open, set())
        self.assertIsNone(builder.batch(), "nothing left to write")
        self.assertEqual(len(self.saved()), 5)
        self.assertTrue(all(row[3] for row in self.saved()))

    def test_the_forming_minute_stays_in_memory_and_each_minute_is_inserted_once(self):
        # 17 Dec 2026: saving the forming minute on every 2 s flush rewrote ~7,000 existing rows a minute.
        builder = collector.MinuteBuilder(self.selected)
        clock = self.epoch
        with patch.object(collector.time, "time", lambda: clock):
            for second in range(0, 59, 5):
                clock = self.epoch + second
                self.tick(builder, 10, second, 100 + second)
                self.tick(builder, 11, second, 200 + second)
                self.assertIsNone(builder.batch(), "nothing is written while the minute forms")
            self.assertEqual(len(builder.unsaved({10, 11})), 2, "the chart still reads it from memory")
            clock = self.epoch + 60 + collector.SAVE_GRACE - 1
            self.assertIsNone(builder.batch(), "not before the grace ends")
            clock = self.epoch + 65
            self.tick(builder, 10, 63, 999)          # the next minute starts forming
            batch = builder.batch()
            self.assertEqual(sorted((row[0], row[11]) for row in batch.rows),
                             [("NFO:SBIN26DECFUT", True), ("NSE:SBIN", True)], "the closed minute, once")
            collector.write_batch(self.db, batch)
            builder.saved(batch)
            self.assertIsNone(builder.batch(), "the closed minute is not written again")
            # a tick of the saved minute arriving late (accepted up to 120 s old) updates that row once more
            self.volume[11] += 10
            builder.accept({"token": 11, "timestamp": self.epoch + 59, "trade_time": self.epoch + 59, "price": 259,
                            "volume": self.volume[11], "oi": 5059}, now=clock)
            late = builder.batch()
            self.assertEqual([(row[0], float(row[5]), row[11]) for row in late.rows], [("NFO:SBIN26DECFUT", 259.0, True)])
            collector.write_batch(self.db, late)
            builder.saved(late)
            self.assertIsNone(builder.batch())
        self.assertEqual(self.saved(), [("NFO:SBIN26DECFUT", self.epoch, 259.0, True),
                                        ("NSE:SBIN", self.epoch, 155.0, True)], "no row with closed = false")

    def test_stopping_saves_the_forming_minute_too(self):
        builder = collector.MinuteBuilder(self.selected)
        clock = self.epoch + 30
        with patch.object(collector.time, "time", lambda: clock):
            self.tick(builder, 10, 30, 101)
            self.assertIsNone(builder.batch())
            builder.flush(self.db, force=True)
        self.assertEqual(self.saved(), [("NSE:SBIN", self.epoch, 101.0, False)], "saved as not closed, as before")

    def test_slow_commit_does_not_hold_up_ticks(self):
        builder = collector.MinuteBuilder(self.selected)
        conn = SlowCommit(self.db)
        conn.release.clear()
        writer = collector.Writer(conn, name="test-writer")
        self.tick(builder, 10, 0, 100)
        builder.flush(writer)
        self.assertTrue(conn.entered.wait(5))
        started = time.perf_counter()
        for second in range(1, 50):          # ticks keep arriving while the commit is held
            self.tick(builder, 10, second, 100 + second)
            builder.flush(writer)
        self.assertLess(time.perf_counter() - started, 0.5)
        conn.release.set()
        self.assertTrue(writer.close(builder))
        self.assertEqual(self.saved(), [("NSE:SBIN", self.epoch, 149.0, True)], "the latest value was written")
        self.assertEqual(writer.status()["write_errors"], 0)

    def test_failed_write_is_retried_and_reported(self):
        builder = collector.MinuteBuilder(self.selected)
        conn = SlowCommit(self.db)
        conn.fail = 1
        writer = collector.Writer(conn, name="test-writer")
        for second in range(0, 130, 10):
            self.tick(builder, 10, second, 100 + second)
            self.tick(builder, 11, second, 200 + second)
        with patch("builtins.print"):
            builder.flush(writer)
            deadline = time.monotonic() + 5
            while writer.status()["write_errors"] == 0 and time.monotonic() < deadline:
                time.sleep(0.01)
            status = writer.status()
            self.assertEqual((status["write_errors"], status["last_write_error"]), (1, "OSError"))
            self.assertEqual(self.saved(), [], "the failed batch was rolled back")
            builder.flush(writer)            # settles the failure: the minutes are dirty again
            self.assertEqual(len(builder.dirty), 6)
            writer.retry_at = 0              # skip the 2 s pause
            builder.flush(writer)
            deadline = time.monotonic() + 5
            while writer.status()["write_errors"] and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(writer.close(builder))
        self.assertEqual(len(self.saved()), 6)
        self.assertEqual(writer.status()["write_errors"], 0)
        self.assertEqual(builder.open, set())
        self.assertIsNotNone(writer.status()["last_write_ok_ist"])

    def test_close_writes_what_is_left(self):
        builder = collector.MinuteBuilder(self.selected)
        writer = collector.Writer(self.db, name="test-writer")
        self.tick(builder, 10, 0, 100)
        builder.flush(writer)
        self.tick(builder, 10, 70, 101)      # arrives after the last hand-over
        self.assertTrue(writer.close(builder))
        self.assertEqual([row[:3] for row in self.saved()], [("NSE:SBIN", self.epoch, 100.0),
                                                             ("NSE:SBIN", self.epoch + 60, 101.0)])
        self.assertFalse(writer.thread.is_alive())
