"""OI participation counts each stock's own chart OI change: parity with /api/bars, missing data reported apart."""
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import sys
from unittest import TestCase

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.connectors.kite import history
from market_pulse.web import bar_store
from market_pulse.web.bar_store import BarStore, cutoff
from market_pulse.web.participation import Participation, tally

DAYS = [date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 7)]
NOW = history.session_time(date(2026, 12, 7), time(11, 7, 30))
NEAR_EXPIRY, NEXT_EXPIRY = date(2026, 12, 29), date(2027, 1, 25)
# Universe: ADD always adds OI, CUT always cuts, FLAT never changes, MIXED adds on one leg and cuts the same on the
# other (a real zero), NOFUT has no futures (its change can never be observed), GHOST has no instrument at all.
SYMBOLS = ["ADD", "CUT", "FLAT", "MIXED", "NOFUT", "GHOST"]
# MIXED's next-month leg prints nothing from 10:00 to 10:05 on 3 Dec (one whole 3-minute bar and part of the next).
GAP = (history.session_time(DAYS[1], time(10, 0)), history.session_time(DAYS[1], time(10, 6)))
# ADD's near leg prints one absurd value at 11:02 on 3 Dec, the last minute of the 11:00 bar: a bad print (a move
# over a quarter of the previous session's OI). The first session has no previous level, so it is checked on the second.
SPIKE = history.session_time(DAYS[1], time(11, 2))
# Today's last few minutes are WebSocket minutes, not yet replaced by Kite history.
LIVE_FROM = NOW - timedelta(minutes=4)


def step(symbol, leg):
    """OI change per minute of one futures leg."""
    return {"ADD": (10, 10), "CUT": (-10, -10), "FLAT": (0, 0), "MIXED": (5, -5)}[symbol][leg]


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
    instruments = [("NSE:NIFTY 50", "NIFTY", "INDEX", None)]
    for symbol in SYMBOLS[:5]:
        instruments.append((f"NSE:{symbol}", symbol, "EQ", None))
        if symbol != "NOFUT":
            instruments.append((f"NFO:{symbol}26DECFUT", symbol, "FUT", NEAR_EXPIRY))
            instruments.append((f"NFO:{symbol}27JANFUT", symbol, "FUT", NEXT_EXPIRY))
    for key, underlying, kind, expiry in instruments:
        db.execute("INSERT INTO market.instruments VALUES (?, 1, ?, ?, ?, ?, 1, ?)",
                   [key, key[:3], key[4:], kind, expiry, DAYS[-1]])
        db.execute("INSERT INTO market.instrument_underlying VALUES (?, ?, ?)", [key, underlying, DAYS[-1]])
    rows = []
    for key, underlying, kind, expiry in instruments:
        leg = None if kind != "FUT" else (0 if expiry == NEAR_EXPIRY else 1)
        oi = 1_000_000
        for day in DAYS:
            minute = history.session_time(day, history.OPEN)
            close = history.session_time(day, history.regular_close(day, kind == "FUT"))
            while minute < min(close, NOW):
                level = None
                if leg is not None:
                    oi += step(underlying, leg)
                    level = oi
                    if underlying == "ADD" and leg == 0 and minute == SPIKE:
                        level = oi * 10
                    if underlying == "MIXED" and leg == 1 and GAP[0] <= minute < GAP[1]:
                        minute += history.MINUTE
                        continue
                live = minute >= LIVE_FROM
                rows.append([key, minute, 100.0, 100.5, 99.5, 100.2, 1000, level,
                             "kite_websocket" if live else "kite_historical", minute + history.MINUTE <= NOW])
                minute += history.MINUTE
    columns = [list(column) for column in zip(*rows)]
    db.execute("""INSERT INTO market.bars_1m SELECT unnest(?::VARCHAR[]), unnest(?::TIMESTAMPTZ[]),
        unnest(?::DOUBLE[]), unnest(?::DOUBLE[]), unnest(?::DOUBLE[]), unnest(?::DOUBLE[]), unnest(?::BIGINT[]),
        unnest(?::BIGINT[]), NULL, unnest(?::VARCHAR[]), 'api', unnest(?::BOOLEAN[]), now()""", columns)
    return db


def ts(day, clock):
    return int(history.session_time(day, clock).timestamp())


class TallyTests(TestCase):
    def test_signs_missing_and_flags(self):
        t = 1_000
        stocks = [
            [[t, 0, 0, 0, 0, 0, 0, 0, 1, 50, None, None, None]],   # addition, closed
            [[t, 0, 0, 0, 0, 0, 0, 0, 1, -1, None, None, None]],   # reduction, closed
            [[t, 0, 0, 0, 0, 0, 0, 0, 3, 0, None, None, None]],    # unchanged, closed and provisional
            [[t, 0, 0, 0, 0, 0, 0, 0, 0, None, None, None, None]],  # a bar with no observable change, forming
            [],                                                    # no bar at all
            None,                                                  # no bars loaded
        ]
        self.assertEqual(tally(stocks), [[t, 1, 1, 1, 3, 2]])  # forming bar present -> not closed; provisional seen
        stocks[3] = []
        self.assertEqual(tally(stocks), [[t, 1, 1, 1, 3, 3]])

    def test_magnitude_never_counts(self):
        t = 60
        big = [[t, 0, 0, 0, 0, 0, 0, 0, 1, 10 ** 9, None, None, None]]
        small = [[t, 0, 0, 0, 0, 0, 0, 0, 1, -1, None, None, None]]
        self.assertEqual(tally([big, small]), [[t, 1, 1, 0, 2, 1]])

    def test_rows_are_sorted_by_time_and_union_of_times(self):
        a = [[120, *[0] * 7, 1, 1, None, None, None]]
        b = [[60, *[0] * 7, 1, -1, None, None, None], [120, *[0] * 7, 1, None, None, None, None]]
        self.assertEqual(tally([a, b]), [[60, 0, 1, 0, 1, 1], [120, 1, 0, 0, 1, 1]])

    def test_no_bars_no_rows(self):
        self.assertEqual(tally([[], None]), [])


class ParticipationTests(TestCase):
    def setUp(self):
        self.db = database()
        self.now = NOW
        self.store = BarStore(self.db, clock=lambda: self.now)
        self.refresh, bar_store.REFRESH_SECONDS = bar_store.REFRESH_SECONDS, 0
        self.part = Participation(self.store, SYMBOLS + ["ADD"])  # a repeated symbol counts once

    def tearDown(self):
        bar_store.REFRESH_SECONDS = self.refresh

    def reply(self, interval, start=None, end=None, **options):
        start = ts(DAYS[0], time.min) if start is None else start
        end = ts(DAYS[-1], time(23)) if end is None else end
        return json.loads(self.part.reply(interval, start, end, **options))

    def chart(self, symbol, interval):
        return json.loads(self.store.bars(f"NSE:{symbol}", interval))["bars"]

    def test_before_the_first_pass_the_reply_is_pending_and_empty(self):
        got = self.reply(3)
        self.assertEqual((got["pending"], got["rows"], got["universe"], got["as_of"]), (True, [], 6, None))

    def test_counts_match_every_stock_charts_own_oi_change(self):
        self.part.update()
        for interval in (3, 15, 75):
            charts = {symbol: {b[0]: b for b in self.chart(symbol, interval)} for symbol in SYMBOLS[:5]}
            got = self.reply(interval)
            self.assertEqual((got["universe"], got["mapped"], got["pending"]), (6, 5, False))
            times = sorted(set().union(*charts.values()))
            self.assertEqual([row[0] for row in got["rows"]], times, interval)
            for row in got["rows"]:
                t, a, r, u, n, flags = row
                changes = [charts[s][t][9] for s in charts if t in charts[s]]
                self.assertEqual(a, sum(1 for c in changes if c is not None and c > 0), (interval, t))
                self.assertEqual(r, sum(1 for c in changes if c is not None and c < 0), (interval, t))
                self.assertEqual(u, sum(1 for c in changes if c == 0), (interval, t))
                self.assertEqual(n, a + r + u)
                present = [charts[s][t] for s in charts if t in charts[s]]
                self.assertEqual(bool(flags & 1), all(b[8] & 1 for b in present))
                self.assertEqual(bool(flags & 2), any(b[8] & 2 for b in present))

    def test_known_counts_by_construction(self):
        self.part.update()
        rows = {row[0]: row[1:] for row in self.reply(3)["rows"]}
        universe = 6
        # A normal bar: ADD adds, CUT cuts, FLAT and MIXED are unchanged; NOFUT and GHOST are missing.
        a, r, u, n, flags = rows[ts(DAYS[1], time(12, 0))]
        self.assertEqual((a, r, u, n, universe - n, flags), (1, 1, 2, 4, 2, 1))
        # The session's first bar counts the change inside the bar (close minus its own first print).
        self.assertEqual(rows[ts(DAYS[1], history.OPEN)][:4], [1, 1, 2, 4])
        # MIXED's silent leg: its 10:00 and 10:03 bars are missing, not unchanged.
        for clock in (time(10, 0), time(10, 3)):
            self.assertEqual(rows[ts(DAYS[1], clock)][:4], [1, 1, 1, 3], clock)
        # The first bar after the gap is observed again. MAIN's leg rule: the near leg keeps its 10:05 close as base
        # (+5 x 3 minutes) while the silent leg restarts from its own first print at 10:06 (-5 x 2 minutes), so
        # MIXED reads +5 there: an addition, exactly as its chart shows.
        self.assertEqual(rows[ts(DAYS[1], time(10, 6))][:4], [2, 1, 1, 4])
        self.assertEqual({b[0]: b[9] for b in self.chart("MIXED", 3)}[ts(DAYS[1], time(10, 6))], 5)
        # ADD's bad print blanks its bar: ADD is missing there. Every leg restarts from its next first print, so the
        # next bar is observed again and the spike's reversal never reaches a bar either.
        self.assertEqual(rows[ts(DAYS[1], time(11, 0))][:4], [0, 1, 2, 3])
        self.assertIsNone({b[0]: b[9] for b in self.chart("ADD", 3)}[ts(DAYS[1], time(11, 0))])
        self.assertEqual(rows[ts(DAYS[1], time(11, 3))][:4], [1, 1, 2, 4])
        # Today's forming bar is counted but not closed, and is provisional (WebSocket minutes).
        last = max(rows)
        self.assertEqual(last, ts(DAYS[-1], time(11, 6)))
        self.assertEqual(rows[last][4], 2)

    def test_breadth_inputs_on_a_wider_bar(self):
        self.part.update()
        rows = {row[0]: row[1:] for row in self.reply(15)["rows"]}
        # The 15-minute bar holding MIXED's gap still has prints from both legs: observed, a real zero.
        self.assertEqual(rows[ts(DAYS[1], time(10, 0))][:4], [1, 1, 2, 4])

    def test_window_and_replay_cut(self):
        self.part.update()
        day = DAYS[1]
        got = self.reply(3, ts(day, time.min), ts(day, time(23)))["rows"]
        self.assertTrue(got and all(datetime.fromtimestamp(row[0], history.IST).date() == day for row in got))
        until = cutoff(day, 3)  # the replay ends at 10:15
        cut = self.reply(3, ts(day, time.min), ts(day, time(23)), until=until)["rows"]
        self.assertEqual(cut, [row for row in got if row[0] < until])
        self.assertEqual(cut[-1][0], ts(day, time(10, 12)))
        # 75 minutes: a replay inside the first bucket shows no unfinished 75-minute bar, as the chart does.
        chart = json.loads(self.store.bars("NSE:ADD", 75, until=until))["bars"]
        cut75 = self.reply(75, ts(day, time.min), ts(day, time(23)), until=until, instrument="NSE:ADD")["rows"]
        self.assertEqual([row[0] for row in cut75], [b[0] for b in chart if b[0] >= ts(day, time.min)])

    def test_finished_sessions_are_tallied_once_and_today_again(self):
        self.part.update()
        before = {day: kept for day, kept in self.part.tallies[3].items()}
        self.now = NOW + timedelta(minutes=1)
        self.db.execute("""UPDATE market.bars_1m SET open_interest = open_interest - 1000
            WHERE instrument_id = 'NFO:FLAT26DECFUT' AND bar_start = ?""", [history.session_time(DAYS[-1], time(11, 7))])
        self.part.update()
        after = self.part.tallies[3]
        for day in DAYS[:-1]:
            self.assertIs(after[day], before[day], day)
        self.assertIsNot(after[DAYS[-1]], before[DAYS[-1]])
        rows = {row[0]: row[1:] for row in self.reply(3)["rows"]}
        self.assertEqual(rows[ts(DAYS[-1], time(11, 6))][:4], [1, 2, 1, 4])  # FLAT now cut OI in that bar

    def test_index_charts_are_not_in_the_universe(self):
        self.part.update()
        self.assertNotIn("NSE:NIFTY 50", self.part.members.values())
        self.assertEqual(sorted(self.part.members), ["ADD", "CUT", "FLAT", "MIXED", "NOFUT"])

    def test_bad_interval_is_refused(self):
        with self.assertRaises(ValueError):
            self.part.reply(5, 0, 1)

    def test_older_than_any_stock_has_is_not_pending(self):
        self.part.update()
        start = ts(DAYS[0] - timedelta(days=20), time.min)
        got = self.reply(3, start, ts(DAYS[0], time.min))
        self.assertEqual((got["rows"], got["pending"]), ([], False))  # every chart read back to its first minute
