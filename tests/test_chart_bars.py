"""The pre-built 3-, 15- and 75-minute chart bars match the reference aggregation and update in place."""
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import random
import sys
from unittest import TestCase

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.calculations.main_oi import main_indicator
from market_pulse.calculations.pine_indicators import aggregate
from market_pulse.connectors.kite import history
from market_pulse.revisions import REVISIONS
from market_pulse.web import bar_store
from market_pulse.web.bar_store import BarStore, cutoff

CASH, NEAR, NEXT = "NSE:TEST", "NFO:TEST26DECFUT", "NFO:TEST27JANFUT"
DAYS = [date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4), date(2026, 12, 7)]
NOW = history.session_time(date(2026, 12, 7), time(11, 7, 30))


def database():
    db = duckdb.connect(":memory:")
    db.execute("SET TimeZone='Asia/Kolkata'")
    db.execute("CREATE SCHEMA market")
    db.execute("""CREATE TABLE market.instruments (instrument_id VARCHAR PRIMARY KEY, instrument_token BIGINT,
        exchange VARCHAR, trading_symbol VARCHAR, instrument_type VARCHAR, expiry DATE, lot_size INTEGER, mapped_on DATE)""")
    db.execute("""CREATE TABLE market.bars_1m (instrument_id VARCHAR, bar_start TIMESTAMPTZ,
        open DECIMAL(18,6), high DECIMAL(18,6), low DECIMAL(18,6), close DECIMAL(18,6), volume BIGINT,
        open_interest BIGINT, oi_observed_at TIMESTAMPTZ, source VARCHAR, quality VARCHAR, closed BOOLEAN,
        last_observed_at TIMESTAMPTZ, PRIMARY KEY(instrument_id, bar_start, source))""")
    history.init_tables(db, [])
    for key, kind, expiry in ((CASH, "EQ", None), (NEAR, "FUT", date(2026, 12, 29)), (NEXT, "FUT", date(2027, 1, 25))):
        db.execute("INSERT INTO market.instruments VALUES (?, 1, ?, ?, ?, ?, 1, ?)",
                   [key, key[:3], key[4:], kind, expiry, DAYS[-1]])
        db.execute("INSERT INTO market.instrument_underlying VALUES (?, 'TEST', ?)", [key, DAYS[-1]])
    rng = random.Random(7)
    rows = []
    for key in (CASH, NEAR, NEXT):
        price, oi = 100.0, 1_000_000
        for day in DAYS:
            close = history.session_time(day, history.regular_close(day, key != CASH))
            minute = history.session_time(day, history.OPEN)
            while minute < min(close, NOW):
                if rng.random() < 0.03:  # a missing minute
                    minute += history.MINUTE
                    continue
                move = rng.uniform(-0.4, 0.4)
                o, c = price, round(price + move, 2)
                h, l = max(o, c) + 0.1, min(o, c) - 0.1
                volume = None if rng.random() < 0.01 else rng.randint(100, 5000)
                oi += rng.randint(-500, 800)
                level = oi if key != CASH and rng.random() > 0.05 else None
                live = minute >= NOW - timedelta(minutes=4)
                rows.append([key, minute, o, h, l, c, volume, level,
                             "kite_websocket" if live else "kite_historical", minute + history.MINUTE <= NOW])
                if not live and rng.random() < 0.05:  # a WebSocket copy that history replaced
                    rows.append([key, minute, o + 5, h + 5, l, c, 1, level, "kite_websocket", True])
                price = c
                minute += history.MINUTE
    columns = [list(column) for column in zip(*rows)]
    db.execute("""INSERT INTO market.bars_1m SELECT unnest(?::VARCHAR[]), unnest(?::TIMESTAMPTZ[]),
        unnest(?::DOUBLE[]), unnest(?::DOUBLE[]), unnest(?::DOUBLE[]), unnest(?::DOUBLE[]), unnest(?::BIGINT[]),
        unnest(?::BIGINT[]), NULL, unnest(?::VARCHAR[]), 'api', unnest(?::BOOLEAN[]), now()""", columns)
    db.execute("""INSERT INTO market.history_requests VALUES (?, ?, ?, ?, 1, 0, 0, NULL, NULL, NULL)""",
               [CASH, history.session_time(DAYS[0], time.min), NOW, NOW - timedelta(hours=1)])
    return db


def reference(db, key, interval, now, futures):
    rows = db.execute(f"""SELECT bar_start, open, high, low, close, volume, open_interest, closed, source
        FROM market.bars_1m WHERE instrument_id = ? AND bar_start < ? {history.PREFERRED_CANDLES}
        ORDER BY bar_start""", [key, now]).fetchall()
    return aggregate(rows, interval, now, futures=futures)


class ChartBarTests(TestCase):
    def setUp(self):
        self.db = database()
        self.now = NOW
        self.store = BarStore(self.db, clock=lambda: self.now)
        self.refresh, bar_store.REFRESH_SECONDS = bar_store.REFRESH_SECONDS, 0

    def tearDown(self):
        bar_store.REFRESH_SECONDS = self.refresh

    def read(self, key, interval, **options):
        return json.loads(self.store.bars(key, interval, **options))

    def test_bars_match_the_reference_aggregation(self):
        for key, futures in ((CASH, False), (NEAR, True)):
            for interval in (3, 15, 75):
                expected = reference(self.db, key, interval, NOW, futures)
                got = self.read(key, interval)["bars"]
                self.assertEqual(len(got), len(expected), (key, interval))
                for bar, ref in zip(got, expected):
                    self.assertEqual(bar[0], int(ref.time.timestamp()))
                    self.assertEqual(bar[1:5], [ref.open, ref.high, ref.low, ref.close])
                    self.assertEqual(bar[5], ref.volume)
                    self.assertEqual(bool(bar[8] & 1), ref.closed)
                    self.assertEqual(bool(bar[8] & 2), ref.provisional)
                    if futures:
                        self.assertEqual(bar[6], ref.oi if ref.oi and ref.oi > 0 else None)

    def test_futures_close_later_than_cash(self):
        fut = self.read(NEAR, 15)["bars"]
        last = datetime.fromtimestamp([b for b in fut if b[0] < int(history.session_time(DAYS[2], time(23)).timestamp())][-1][0], history.IST)
        self.assertEqual(last.time(), time(15, 30))  # 4 Dec: futures closed 15:40, cash 15:15
        cash = [b for b in self.read(CASH, 15)["bars"] if datetime.fromtimestamp(b[0], history.IST).date() == DAYS[2]]
        self.assertEqual(datetime.fromtimestamp(cash[-1][0], history.IST).time(), time(15, 0))

    def test_cash_open_interest_adds_the_near_and_next_months(self):
        near = {b[0]: b[6] for b in self.read(NEAR, 3)["bars"]}
        nxt = {b[0]: b[6] for b in self.read(NEXT, 3)["bars"]}
        for bar in self.read(CASH, 3)["bars"]:
            if near.get(bar[0]) and nxt.get(bar[0]):
                self.assertEqual(bar[6], near[bar[0]] + nxt[bar[0]])
            else:
                self.assertIsNone(bar[6])

    def test_vwap_restarts_each_session(self):
        bars = self.read(CASH, 15)["bars"]
        first = [b for b in bars if datetime.fromtimestamp(b[0], history.IST).time() == history.OPEN]
        for bar in first:
            if bar[5] is not None and bar[8] & 1 and bar[7] is not None:
                typical = (bar[2] + bar[3] + bar[4]) / 3
                self.assertLess(abs(bar[7] - typical), 1.0)

    def test_a_poll_sends_only_changed_bars(self):
        full = self.read(CASH, 3)
        self.assertEqual(full["kind"], "full")
        quiet = self.read(CASH, 3, version=full["version"], revision=full["revision"])
        self.assertEqual((quiet["kind"], quiet["bars"]), ("changes", []))
        # A new live minute changes only the forming bar.
        minute = history.session_time(date(2026, 12, 7), time(11, 7))
        self.db.execute("""UPDATE market.bars_1m SET close = 120.5, high = 121, last_observed_at = now()
            WHERE instrument_id = ? AND bar_start = ? AND source = 'kite_websocket'""", [CASH, minute])
        REVISIONS.saved_live()  # as the collector does after each commit; the chart re-reads only then
        self.now = NOW + timedelta(seconds=20)
        update = self.read(CASH, 3, version=full["version"], revision=full["revision"])
        self.assertEqual(update["kind"], "changes")
        self.assertEqual([b[0] for b in update["bars"]], [int(history.session_time(DAYS[-1], time(11, 6)).timestamp())])
        self.assertEqual(update["bars"][0][4], 120.5)
        self.assertGreater(update["version"], full["version"])

    def test_history_revision_of_an_older_session_reloads(self):
        full = self.read(CASH, 15)
        start = history.session_time(DAYS[1], time(10))
        # A Kite history correction, written the way history.store writes it (it moves the change counters).
        o, lo, c, v = self.db.execute(f"""SELECT open, low, close, volume FROM market.bars_1m
            WHERE instrument_id = ? AND bar_start = ? {history.PREFERRED_CANDLES}""", [CASH, start]).fetchone()
        history.store(self.db, CASH, history.session_time(DAYS[1], time.min), history.session_time(DAYS[2], time.min),
                      {start: (start, o, 999, lo, c, v, None)}, [], False)
        reply = self.read(CASH, 15, version=full["version"], revision=full["revision"])
        self.assertEqual(reply["kind"], "full")
        self.assertGreater(reply["revision"], full["revision"])
        self.assertIn(999, [b[2] for b in reply["bars"]])

    def test_selected_day_and_slot_stop_at_the_cut(self):
        until = cutoff(DAYS[1], 1)  # 3 Dec, first two 15-minute scans
        bars = self.read(CASH, 3, until=until)["bars"]
        self.assertEqual(bars[-1][0], until - 180)
        self.assertEqual(datetime.fromtimestamp(bars[0][0], history.IST).date(), DAYS[0])

    def test_older_pages_and_only_supported_timeframes(self):
        full = self.read(CASH, 3)
        older = self.read(CASH, 3, before=full["bars"][0][0])
        self.assertTrue(all(b[0] < full["bars"][0][0] for b in older["bars"]))
        self.assertEqual(self.read(CASH, 75)["interval"], 75)
        with self.assertRaises(ValueError):
            self.store.bars(CASH, 5)

    def test_75_minute_session_boundaries_and_historical_cutoff(self):
        bars = self.read(CASH, 75)["bars"]
        day = DAYS[1]
        stamps = [datetime.fromtimestamp(b[0], history.IST).time() for b in bars
                  if datetime.fromtimestamp(b[0], history.IST).date() == day]
        self.assertEqual(stamps, [time(9, 15), time(10, 30), time(11, 45), time(13), time(14, 15)])
        cut = cutoff(day, 1)  # 09:45, first 75-minute candle is not yet complete
        early = self.read(CASH, 75, until=cut)["bars"]
        self.assertTrue(all(b[0] < int(history.session_time(day, history.OPEN).timestamp()) for b in early))
        complete = self.read(CASH, 75, until=cutoff(day, 4))["bars"]  # 10:30
        self.assertEqual(complete[-1][0], int(history.session_time(day, history.OPEN).timestamp()))
        self.assertTrue(complete[-1][8] & 1)

    def test_75_minute_live_changes_are_incremental(self):
        full = self.read(CASH, 75)
        minute = history.session_time(DAYS[-1], time(11, 7))
        self.db.execute("""UPDATE market.bars_1m SET close=120.5, high=121, last_observed_at=now()
            WHERE instrument_id=? AND bar_start=? AND source='kite_websocket'""", [CASH, minute])
        REVISIONS.saved_live()
        self.now = NOW + timedelta(seconds=20)
        update = self.read(CASH, 75, version=full["version"], revision=full["revision"])
        self.assertEqual(update["kind"], "changes")
        self.assertEqual([b[0] for b in update["bars"]],
                         [int(history.session_time(DAYS[-1], time(10, 30)).timestamp())])
        self.assertEqual(update["bars"][0][4], 120.5)

    def test_open_interest_change_follows_each_leg_through_the_session(self):
        rows = {}
        for key, stamp, oi in self.db.execute(f"""SELECT instrument_id, bar_start, open_interest FROM market.bars_1m
                WHERE bar_start < ? AND open_interest > 0 {history.PREFERRED_CANDLES} ORDER BY bar_start""", [NOW]).fetchall():
            rows.setdefault((key, stamp.astimezone(history.IST).date()), []).append((int(stamp.timestamp()), oi))

        def change(legs, start, interval):
            # Plan step A3: every leg must print; a leg's base is its close in the previous bar, else its own first
            # print in this bar (this fixture has no bad prints).
            day = datetime.fromtimestamp(start, history.IST).date()
            step, total = interval * 60, 0
            for leg in legs:
                prints = rows.get((leg, day), [])
                inside = [oi for t, oi in prints if start <= t < start + step]
                if not inside:
                    return None
                before = [oi for t, oi in prints if start - step <= t < start]
                total += inside[-1] - (before[-1] if before else inside[0])
            return total

        spec = self.store.spec(CASH)
        for key in (NEAR, CASH):
            for interval in (3, 15, 75):
                bars = self.read(key, interval)["bars"]
                self.assertTrue(any(b[9] for b in bars))
                for bar in bars:
                    legs = (NEAR,) if key == NEAR else spec.oi_legs(datetime.fromtimestamp(bar[0], history.IST).date())
                    self.assertEqual(bar[9], change(legs, bar[0], interval), (key, interval, bar[0]))

    def test_averages_match_the_main_pane(self):
        """ΔOI, its average and the OV ratio average agree with calculations/main_oi.py (3-minute cash)."""
        spec = self.store.spec(CASH)

        def minutes(key):
            return self.db.execute(f"""SELECT bar_start, open, high, low, close, volume, open_interest, closed, source
                FROM market.bars_1m WHERE instrument_id = ? AND bar_start < ? {history.PREFERRED_CANDLES}
                ORDER BY bar_start""", [key, NOW]).fetchall()
        cash = aggregate(minutes(CASH), 3, NOW)
        futures = {key: aggregate(minutes(key), 3, NOW, futures=True, cash_clock=True) for key in (NEAR, NEXT)}
        main = main_indicator(cash, futures, spec.oi_legs, cash, 3, NOW)
        bars = self.read(CASH, 3)["bars"]
        self.assertEqual(len(bars), len(main))
        checked = 0
        for bar in bars:
            ref = main[bar[0]]
            seed = ref["oiAverage"] if ref["oiAverage"] is not None else ref["oiSeedMean"]
            self.assertEqual(bar[10], None if seed is None else round(seed), bar[0])
            if bar[8] & 1 and ref["delta"] is not None and ref["observedSlots"] == ref["slots"]:
                self.assertEqual(bar[9], ref["delta"], bar[0])
                checked += 1
        self.assertGreater(checked, 300)
        # A step line: one value per session, moving only after a completed session.
        per_day = {}
        for bar in bars:
            per_day.setdefault(datetime.fromtimestamp(bar[0], history.IST).date(), set()).add((bar[10], bar[12]))
        self.assertTrue(all(len(values) == 1 for values in per_day.values()))
        self.assertEqual(per_day[DAYS[0]], {(None, None)})
        self.assertNotEqual(per_day[DAYS[1]], per_day[DAYS[2]])

    def test_ov_ratio_average_is_the_mean_of_completed_sessions(self):
        for key in (NEAR, CASH):
            for interval in (3, 15, 75):
                bars = self.read(key, interval)["bars"]
                samples = []
                for day in DAYS:
                    today = [b for b in bars if datetime.fromtimestamp(b[0], history.IST).date() == day]
                    expected = sum(samples) / len(samples) if samples else None
                    for bar in today:
                        if expected is None:
                            self.assertIsNone(bar[12])
                        else:
                            self.assertAlmostEqual(bar[12], expected, places=2)
                    samples += [b[11] for b in today if b[9] and b[9] > 0 and b[11] and 0 < b[11] <= 100]

    def test_averages_stay_the_same_after_older_sessions_load_and_today_refreshes(self):
        first = {b[0]: b[10:] for b in self.read(CASH, 15)["bars"]}
        self.now = NOW + timedelta(seconds=30)
        again = {b[0]: b[10:] for b in self.read(CASH, 15)["bars"]}
        self.assertEqual(first, again)
