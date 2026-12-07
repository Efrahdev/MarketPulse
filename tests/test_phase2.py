"""Latency plan Phase 2: change counters instead of scanning stored minutes, and one written source rule."""
from datetime import date, datetime, time as clock_time, timedelta
from pathlib import Path
import re
import sys
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.connectors.kite import collector, history
from market_pulse.revisions import REVISIONS
from market_pulse.web import legacy_view
from market_pulse.web.market_view import DashboardData, MarketHistory, SlotIndex, watchlist
from market_pulse.web.server import list_instruments

DAYS = [date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)]
IDS = [("NSE:SBIN", False), ("NFO:SBIN26DECFUT", True), ("NFO:SBIN27JANFUT", True)]


def at(day, hour, minute=0):
    return datetime.combine(day, clock_time(hour, minute), tzinfo=history.IST)


class Counters(TestCase):
    def setUp(self):
        REVISIONS.reset()
        with patch.object(collector, "DB", Path(":memory:")):
            self.db = collector.create_database()
        self.addCleanup(self.db.close)
        rows = [(i, n, i[:3], i[4:], "FUT" if f else "EQ", date(2026, 12, 29) if "DEC" in i else date(2027, 1, 25) if f else None,
                 1, DAYS[0]) for n, (i, f) in enumerate(IDS)]
        self.db.executemany("INSERT INTO market.instruments VALUES (?,?,?,?,?,?,?,?)", rows)
        history.init_tables(self.db, [(i, "SBIN", DAYS[0]) for i, _ in IDS])
        for day in DAYS[:2]:
            self.write(day, 375)
        self.write(DAYS[2], 120)  # today, through 11:15

    def candles(self, day, count, future, bump=0.0):
        start = at(day, 9, 15)
        result = {}
        for i in range(count):
            when = start + timedelta(minutes=i)
            price = 1000 + i / 10 + bump
            result[when] = (when, price, price + 1, price - 1, price, 500, 70000 + i * 10 if future else None)
        return result

    def write(self, day, count, bump=0.0, only=None):
        for identity, future in IDS:
            if only and identity != only:
                continue
            start = at(day, 9, 15)
            history.store(self.db, identity, start, start + timedelta(minutes=count),
                          self.candles(day, count, future, bump), [], future)

    def test_history_counter_moves_only_when_rows_really_change(self):
        before = REVISIONS.history
        self.write(DAYS[0], 375)  # the same candles again: nothing changed
        self.assertEqual(REVISIONS.history, before)
        self.write(DAYS[0], 375, bump=0.5, only="NSE:SBIN")
        self.assertEqual(REVISIONS.history, before + 1)
        self.assertEqual(REVISIONS.history_first_day(["NSE:SBIN"], before), DAYS[0])
        self.assertIsNone(REVISIONS.history_first_day(["NFO:SBIN26DECFUT"], before))
        self.assertEqual(REVISIONS.history_through(DAYS[0]), before + 1)

    def test_collector_write_moves_live_counter_and_latest_closed_minute(self):
        live = REVISIONS.live
        minute = at(DAYS[2], 11, 15)
        row = ("NSE:SBIN", minute, 1, 2, 0.5, 1.5, 10, None, None, "kite_websocket", "sampled", True, minute)
        collector.write_batch(self.db, collector.Batch([row], [], [], [], [], 0.0, 1))
        self.assertEqual(REVISIONS.live, live + 1)
        self.assertEqual(REVISIONS.latest_closed, minute)

    def test_version_moves_for_a_past_correction_and_a_new_step_but_not_today_minutes(self):
        now = at(DAYS[2], 11, 17)
        first = legacy_view.version(self.db, now)
        self.write(DAYS[2], 120, bump=0.2)  # today's minutes corrected inside the same 5-minute step
        self.assertEqual(legacy_view.version(self.db, now), first)
        self.write(DAYS[1], 375, bump=0.3, only="NFO:SBIN26DECFUT")  # an earlier session corrected
        second = legacy_view.version(self.db, now)
        self.assertNotEqual(second, first)
        self.write(DAYS[2], 126)  # a closed minute in the next 5-minute step
        self.assertNotEqual(legacy_view.version(self.db, at(DAYS[2], 11, 22)), second)

    def test_version_reads_no_rows_after_the_first_call(self):
        legacy_view.version(self.db, at(DAYS[2], 11, 17))

        class NoReads:
            def execute(self, *_):
                raise AssertionError("version() read the database")
        legacy_view.version(NoReads(), at(DAYS[2], 11, 17))
        legacy_view.version(NoReads(), at(DAYS[2], 18, 0))

    def test_outside_the_session_every_saved_change_moves_the_version(self):
        evening = at(DAYS[1], 18)
        first = legacy_view.version(self.db, evening)
        self.write(DAYS[1], 375, bump=0.4, only="NSE:SBIN")
        self.assertNotEqual(legacy_view.version(self.db, evening), first)

    def test_history_cache_hashes_only_when_counters_move(self):
        listing = watchlist(list_instruments(self.db))
        now = at(DAYS[2], 11, 17)
        cache = MarketHistory(None)

        def build():
            fast = DashboardData(self.db, listing, DAYS[2], now, compact_history=True, market_history=cache)
            reference = DashboardData(self.db, listing, DAYS[2], now)
            self.assertEqual(fast.table(), reference.table())
            self.assertEqual(fast.scan(), reference.scan())
        build()
        build()
        self.assertEqual(cache.checks, 1)  # was: one full hash of every stored minute per build
        self.write(DAYS[2], 121, bump=0.1)  # today only: older sessions untouched
        build()
        self.assertEqual(cache.checks, 1)
        self.write(DAYS[0], 375, bump=1.0, only="NSE:SBIN")  # an older session corrected
        build()
        self.assertEqual(cache.checks, 2)

    def test_restart_still_checks_the_kept_parquet_against_the_data(self):
        listing = watchlist(list_instruments(self.db))
        now = at(DAYS[2], 11, 17)
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "history.parquet"
            DashboardData(self.db, listing, DAYS[2], now, compact_history=True, market_history=MarketHistory(file))
            # An edit the counters never saw (another program, an older build): a restart must still catch it.
            self.db.execute("UPDATE market.bars_1m SET close = close + 7 WHERE instrument_id='NSE:SBIN' AND bar_start=?",
                            [at(DAYS[0], 15, 14)])
            REVISIONS.reset()
            fast = DashboardData(self.db, listing, DAYS[2], now, compact_history=True, market_history=MarketHistory(file))
            self.assertEqual(fast.table(), DashboardData(self.db, listing, DAYS[2], now).table())

    def test_slot_list_rereads_earlier_days_after_a_correction(self):
        index = SlotIndex()
        now = at(DAYS[2], 11, 17)
        index.rows(self.db, now)
        key = index.key
        index.rows(self.db, now)
        self.assertEqual(index.key, key)
        self.write(DAYS[0], 375, bump=0.7, only="NSE:SBIN")
        index.rows(self.db, now)
        self.assertNotEqual(index.key, key)


class SourceRule(TestCase):
    """Every query that reads prices, volume or OI from market.bars_1m applies history.PREFERRED_CANDLES."""
    # Reads that do not choose a candle: timestamps only, counts, or both sources side by side on purpose.
    ALLOWED = ("max(bar_start)", "count(*)", "SELECT 1 FROM market.bars_1m", "DISTINCT", "source='kite_websocket'",
               "source='kite_historical'", "bit_xor(hash(", "INSERT INTO market.bars_1m", "market.bars_1m.open",
               "CREATE TABLE IF NOT EXISTS market.bars_1m")

    def test_every_price_reader_uses_the_source_rule(self):
        offenders = []
        for path in (ROOT / "src/market_pulse").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"market\.bars_1m", text):
                line = text[text.rfind("\n", 0, match.start()) + 1:match.start()]
                if line.lstrip().startswith("#") or path.name == "revisions.py":
                    continue  # prose, not a query
                window = text[max(0, match.start() - 400):match.end() + 500]
                if "PREFERRED_CANDLES" in window or any(token in window for token in self.ALLOWED):
                    continue
                offenders.append(f"{path.name}:{text.count(chr(10), 0, match.start()) + 1}")
        self.assertEqual(offenders, [])
