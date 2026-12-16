"""OI participation counts each stock's own chart OI change: parity with /api/bars, missing data reported apart,
only on the NIFTY 50 (all configured F&O stocks) and NIFTY BANK (the banks) charts."""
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
from market_pulse.web import participation as participation_module
from market_pulse.web.participation import Participation, tally, universes

DAYS = [date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 7)]
NOW = history.session_time(date(2026, 12, 7), time(11, 7, 30))
NEAR_EXPIRY, NEXT_EXPIRY = date(2026, 12, 29), date(2027, 1, 25)
# Universe: ADD always adds OI, CUT always cuts, FLAT never changes, MIXED adds on one leg and cuts the same on the
# other (a real zero), NOFUT has no futures (its change can never be observed), GHOST has no instrument at all.
SYMBOLS = ["ADD", "CUT", "FLAT", "MIXED", "NOFUT", "GHOST"]
# The bank universe for NIFTY BANK: a subset, with one stock that has no instrument.
BANKS = ["CUT", "MIXED", "GHOST"]
NIFTY, BANK = "NSE:NIFTY 50", "NSE:NIFTY BANK"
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
    instruments = [(NIFTY, "NIFTY", "INDEX", None), (BANK, "BANKNIFTY", "INDEX", None),
                   ("NFO:NIFTY26DECFUT", "NIFTY", "FUT", NEAR_EXPIRY)]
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
        leg = None if kind != "FUT" or underlying == "NIFTY" else (0 if expiry == NEAR_EXPIRY else 1)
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
        # a repeated symbol counts once
        self.part = Participation(self.store, {"NIFTY": SYMBOLS + ["ADD"], "BANKNIFTY": BANKS}, autostart=False)

    def tearDown(self):
        bar_store.REFRESH_SECONDS = self.refresh

    def reply(self, interval, start=None, end=None, instrument=NIFTY, **options):
        start = ts(DAYS[0], time.min) if start is None else start
        end = ts(DAYS[-1], time(23)) if end is None else end
        return json.loads(self.part.reply(interval, start, end, instrument=instrument, **options))

    def chart(self, symbol, interval):
        return json.loads(self.store.bars(f"NSE:{symbol}", interval))["bars"]

    def test_before_the_first_pass_the_reply_is_pending_and_empty(self):
        got = self.reply(3)
        self.assertEqual((got["pending"], got["rows"], got["universe"], got["as_of"], got["scope"]),
                         (True, [], 6, None, "NIFTY"))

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
        cut75 = self.reply(75, ts(day, time.min), ts(day, time(23)), until=until)["rows"]
        self.assertEqual([row[0] for row in cut75], [b[0] for b in chart if b[0] >= ts(day, time.min)])

    def test_finished_sessions_are_tallied_once_and_today_again(self):
        self.part.update()
        before = {day: kept for day, kept in self.part.tallies["NIFTY"][3].items()}
        self.now = NOW + timedelta(minutes=1)
        self.db.execute("""UPDATE market.bars_1m SET open_interest = open_interest - 1000
            WHERE instrument_id = 'NFO:FLAT26DECFUT' AND bar_start = ?""", [history.session_time(DAYS[-1], time(11, 7))])
        self.part.update()
        after = self.part.tallies["NIFTY"][3]
        for day in DAYS[:-1]:
            self.assertIs(after[day], before[day], day)
        self.assertIsNot(after[DAYS[-1]], before[DAYS[-1]])
        rows = {row[0]: row[1:] for row in self.reply(3)["rows"]}
        self.assertEqual(rows[ts(DAYS[-1], time(11, 6))][:4], [1, 2, 1, 4])  # FLAT now cut OI in that bar

    def test_index_charts_are_not_in_the_universe(self):
        self.part.update()
        for key in ("NIFTY", "BANKNIFTY"):
            self.assertFalse({NIFTY, BANK, "NFO:NIFTY26DECFUT"} & set(self.part.members[key].values()))
        self.assertEqual(sorted(self.part.members["NIFTY"]), ["ADD", "CUT", "FLAT", "MIXED", "NOFUT"])
        self.assertEqual(sorted(self.part.members["BANKNIFTY"]), ["CUT", "MIXED"])

    def test_bad_interval_is_refused(self):
        with self.assertRaises(ValueError):
            self.part.reply(5, 0, 1, instrument=NIFTY)

    def test_older_than_any_stock_has_is_not_pending(self):
        self.part.update()
        start = ts(DAYS[0] - timedelta(days=20), time.min)
        got = self.reply(3, start, ts(DAYS[0], time.min))
        self.assertEqual((got["rows"], got["pending"]), ([], False))  # every chart read back to its first minute

    # ---- scope (owner, 16 Dec 2026): NIFTY 50 = every configured stock, NIFTY BANK = the banks, nothing else ----
    def test_only_the_two_index_charts_have_participation(self):
        self.part.update()
        self.assertEqual(self.part.scope(NIFTY), "NIFTY")
        self.assertEqual(self.part.scope(BANK), "BANKNIFTY")
        for instrument in ("NSE:ADD", "NSE:CUT", "NFO:ADD26DECFUT", "NFO:NIFTY26DECFUT", "NSE:UNKNOWN", "", None):
            self.assertIsNone(self.part.scope(instrument), instrument)
            with self.assertRaises(LookupError):
                self.part.reply(3, 0, 1, instrument=instrument)
        self.assertEqual(self.part.asked.keys(), set())  # a refused request marks no universe as wanted
        # The chart tells the page: only the two index charts carry a scope.
        meta = lambda instrument: json.loads(self.store.bars(instrument, 3))["instrument"]["participation"]
        self.assertEqual((meta(NIFTY), meta(BANK), meta("NSE:ADD"), meta("NFO:NIFTY26DECFUT")),
                         ("NIFTY", "BANKNIFTY", None, None))

    def test_bank_universe_counts_and_denominator_at_every_interval(self):
        self.part.update()
        for interval in (3, 15, 75):
            charts = {symbol: {b[0]: b for b in self.chart(symbol, interval)} for symbol in ("CUT", "MIXED")}
            bank = self.reply(interval, instrument=BANK)
            nifty = self.reply(interval)
            self.assertEqual((bank["scope"], bank["universe"], bank["mapped"], bank["pending"]),
                             ("BANKNIFTY", 3, 2, False), interval)
            self.assertEqual((nifty["universe"], nifty["mapped"]), (6, 5), interval)
            self.assertEqual([row[0] for row in bank["rows"]], sorted(set().union(*charts.values())), interval)
            for t, a, r, u, n, flags in bank["rows"]:
                changes = [charts[s][t][9] for s in charts if t in charts[s]]
                self.assertEqual((a, r, u), (sum(1 for c in changes if c is not None and c > 0),
                                             sum(1 for c in changes if c is not None and c < 0),
                                             sum(1 for c in changes if c == 0)), (interval, t))
                self.assertEqual(n, a + r + u)
                self.assertLessEqual(n, 2)   # GHOST (no instrument) is always missing: universe 3 - N >= 1
        rows = {row[0]: row[1:] for row in self.reply(3, instrument=BANK)["rows"]}
        self.assertEqual(rows[ts(DAYS[1], time(12, 0))][:4], [0, 1, 1, 2])         # CUT cuts, MIXED is a real zero
        self.assertEqual(rows[ts(DAYS[1], time(10, 0))][:4], [0, 1, 0, 1])         # MIXED's silent leg: missing
        self.assertEqual(rows[ts(DAYS[1], time(10, 6))][:4], [1, 1, 0, 2])         # MIXED +5 after the gap (MAIN)

    def test_a_pass_reads_only_the_universes_asked_for(self):
        self.part.update(scopes=["BANKNIFTY"])
        self.assertEqual(sorted(self.part.snapshots), ["NSE:CUT", "NSE:MIXED"])
        self.assertIsNone(self.part.last_pass["NIFTY"])
        self.assertTrue(self.reply(3)["pending"])                      # NIFTY not built yet
        self.assertFalse(self.reply(3, instrument=BANK)["pending"])

    def test_universes_from_the_classification(self):
        classes = {"HDFCBANK": ("HDFC Bank", "Financial Services", "Banks"),
                   "BAJFINANCE": ("Bajaj Finance", "Financial Services", "Finance"),
                   "TCS": ("TCS", "Information Technology", "IT - Software")}
        got = universes(["TCS", "HDFCBANK", "BAJFINANCE", "NEW", "HDFCBANK"], classes.get)
        self.assertEqual(got, {"NIFTY": ["TCS", "HDFCBANK", "BAJFINANCE", "NEW"], "BANKNIFTY": ["HDFCBANK"]})
        with self.assertRaises(ValueError):
            Participation(self.store, {"FINNIFTY": ["ADD"]})


class LifecycleTests(TestCase):
    """Nothing runs before a chart asks; the passes stop when no chart asks and on stop() (server_close)."""

    def setUp(self):
        self.db = database()
        self.store = BarStore(self.db, clock=lambda: NOW)
        self.saved = (participation_module.IDLE_STOP, participation_module.LIVE_SECONDS, participation_module.IDLE_SECONDS)
        participation_module.LIVE_SECONDS = participation_module.IDLE_SECONDS = 0.2
        self.part = Participation(self.store, {"NIFTY": SYMBOLS, "BANKNIFTY": BANKS})

    def tearDown(self):
        self.part.stop()
        participation_module.IDLE_STOP, participation_module.LIVE_SECONDS, participation_module.IDLE_SECONDS = self.saved

    def wait(self, test, seconds=20):
        from time import monotonic, sleep
        end = monotonic() + seconds
        while not test():
            self.assertLess(monotonic(), end)
            sleep(0.05)

    def test_no_pass_until_an_index_chart_asks(self):
        self.assertIsNone(self.part.thread)
        with self.assertRaises(LookupError):
            self.part.reply(3, 0, 1, instrument="NSE:ADD")   # a stock's chart starts nothing
        self.assertIsNone(self.part.thread)
        self.assertEqual(self.part.passes, 0)
        self.part.reply(3, 0, 1, instrument=BANK)
        self.wait(lambda: self.part.passes >= 1)
        self.assertIsNotNone(self.part.last_pass["BANKNIFTY"])
        self.assertIsNone(self.part.last_pass["NIFTY"])      # only the universe asked for is read

    def test_passes_end_when_no_chart_asks_and_restart_on_the_next_request(self):
        participation_module.IDLE_STOP = 0.5
        self.part.reply(3, 0, 1, instrument=NIFTY)
        self.wait(lambda: self.part.passes >= 1)
        self.wait(lambda: self.part.thread is None)          # nobody asked for 0.5 s: the thread has ended
        done = self.part.passes
        self.part.reply(3, 0, 1, instrument=NIFTY)
        self.wait(lambda: self.part.passes > done)

    def test_stop_ends_the_thread_and_nothing_restarts_it(self):
        self.part.reply(3, 0, 1, instrument=NIFTY)
        self.wait(lambda: self.part.passes >= 1)
        thread = self.part.thread
        self.part.stop()
        self.assertFalse(thread.is_alive())
        self.part.reply(3, 0, 1, instrument=NIFTY)
        self.assertIsNone(self.part.thread)


class ColdOrderTests(TestCase):
    """Dot's archive QA, 16 Dec 2026: a cold chart build is about 1.5 s a stock, so first counts waited minutes for a
    whole pass. The session on screen is now read first with a short read whose OI change is the chart's own, the
    smaller universe (the banks) is published before the 220, and older sessions come last."""

    def setUp(self):
        self.db = database()
        self.now = NOW
        self.store = BarStore(self.db, clock=lambda: self.now)
        self.refresh, bar_store.REFRESH_SECONDS = bar_store.REFRESH_SECONDS, 0
        self.part = Participation(self.store, {"NIFTY": SYMBOLS, "BANKNIFTY": BANKS}, autostart=False)
        self.calls = []
        for name in ("ready_days", "session_days_many"):
            original = getattr(self.store, name)

            def wrapped(instrument, *args, _original=original, _name=name, **kwargs):
                for one in (instrument if _name == "session_days_many" else [instrument]):
                    self.calls.append((_name.replace("_many", ""), one))
                hook = getattr(self, "hook", None)
                if hook:
                    hook(_name, instrument)
                return _original(instrument, *args, **kwargs)
            setattr(self.store, name, wrapped)

    def tearDown(self):
        bar_store.REFRESH_SECONDS = self.refresh

    def reply(self, interval, instrument=NIFTY, day=None):
        start = ts(day or DAYS[0], time.min)
        end = ts(day or DAYS[-1], time(23))
        return json.loads(self.part.reply(interval, start, end, instrument=instrument))

    @staticmethod
    def fields(days):
        """Wire fields 0, 8 and 9 (time, flags, OI change): all that the counts read."""
        return {interval: {day: [[b[0], b[8], b[9]] for b in json.loads("[" + item.text() + "]")]
                           for day, item in found.items()} for interval, found in days.items()}

    def test_short_read_has_the_charts_own_oi_change_at_3_15_and_75(self):
        chart = BarStore(database(), clock=lambda: self.now)
        stocks = [f"NSE:{symbol}" for symbol in SYMBOLS[:5]]
        full = {instrument: chart.ready_days(instrument) for instrument in stocks}
        for day in DAYS[1:]:
            # All five stocks in one query: each gets exactly its own rows.
            many = BarStore(self.db, clock=lambda: self.now).session_days_many(stocks, day)
            for instrument in stocks:
                expected = self.fields({i: {day: full[instrument][i][day]} for i in bar_store.INTERVALS})
                self.assertEqual(self.fields(many[instrument]), expected, (instrument, day))
                one = BarStore(self.db, clock=lambda: self.now).session_days(instrument, day)
                self.assertEqual(self.fields(one), expected, (instrument, day))
        # The bad print on 3 Dec is caught only with the level carried from 2 Dec: the short read carries it.
        quick = BarStore(self.db, clock=lambda: self.now).session_days("NSE:ADD", DAYS[1])
        bars = {b[0]: b for b in json.loads("[" + quick[3][DAYS[1]].text() + "]")}
        self.assertIsNone(bars[ts(DAYS[1], time(11, 0))][9])

    def test_short_read_reads_only_the_session_and_the_one_before(self):
        # Only the carried OI level is needed from before the session, so the first read starts at the previous
        # trading session: 3 Dec (Thursday) reads from 2 Dec; 7 Dec (Monday) from Friday 4 Dec, which has no bars in
        # this archive, so it widens once to the month and is still the chart's own.
        store = BarStore(self.db, clock=lambda: self.now)
        starts = []
        original = store._build_many
        store._build_many = lambda specs, start, *a: starts.append(start.date()) or original(specs, start, *a)
        store.session_days_many([f"NSE:{symbol}" for symbol in SYMBOLS[:5]], DAYS[1])
        self.assertEqual(starts, [DAYS[0]])
        starts.clear()
        store.session_days("NSE:ADD", DAYS[2])
        self.assertEqual(starts, [date(2026, 12, 4), DAYS[2] - timedelta(days=30)])

    def test_short_read_widens_when_the_previous_session_is_out_of_reach(self):
        saved = bar_store.SHORT_READS
        bar_store.SHORT_READS = (1, 30)  # 7 Dec minus one day reaches no session: widened to the month
        try:
            store = BarStore(self.db, clock=lambda: self.now)
            queries = []
            original = store._query
            store._query = lambda statement, *a: (statement == bar_store.BARS_SQL and queries.append(1)) or original(
                statement, *a)
            quick = store.session_days("NSE:ADD", DAYS[-1])
        finally:
            bar_store.SHORT_READS = saved
        full = BarStore(database(), clock=lambda: self.now).ready_days("NSE:ADD")
        self.assertEqual(len(queries), 2)
        self.assertEqual(self.fields(quick), self.fields({i: {DAYS[-1]: full[i][DAYS[-1]]} for i in bar_store.INTERVALS}))
        # The first session of the archive has nothing before it: no short read can be exact.
        self.assertIsNone(BarStore(self.db, clock=lambda: self.now).session_days("NSE:ADD", DAYS[0]))

    def test_a_loaded_chart_answers_with_its_own_bars(self):
        full = self.store.ready_days("NSE:CUT")
        queries = []
        original = self.store._query
        self.store._query = lambda statement, *a: (statement == bar_store.BARS_SQL and queries.append(1)) or original(
            statement, *a)
        quick = self.store.session_days("NSE:CUT", DAYS[1])
        self.assertEqual(queries, [])
        self.assertIs(quick[15][DAYS[1]], full[15][DAYS[1]])

    def test_first_counts_are_the_session_on_screen_before_any_chart_loads(self):
        self.reply(3, instrument=BANK)
        self.reply(3)
        seen = {}

        def hook(name, instrument):
            if name == "ready_days" and not seen:
                seen["bank"], seen["nifty"] = self.reply(3, BANK), self.reply(3)
        self.hook = hook
        self.part.update()
        self.hook = None
        kinds = [name for name, _ in self.calls]
        first_full = kinds.index("ready_days")
        # Step 1 covers both universes before any chart is loaded, the banks first.
        self.assertTrue(all(k == "session_days" for k in kinds[:first_full]))
        self.assertEqual([i for _, i in self.calls[:2]], ["NSE:CUT", "NSE:MIXED"])
        final = {"bank": self.reply(3, BANK), "nifty": self.reply(3)}
        for key in ("bank", "nifty"):
            early = seen[key]
            self.assertTrue(early["pending"])  # the full pass is still to come
            self.assertIsNotNone(early["as_of"])
            today = [row for row in final[key]["rows"] if row[0] >= ts(DAYS[-1], time.min)]
            # The early counts are the session on screen only, and exactly the final counts for it.
            self.assertEqual(early["rows"], today, key)
            self.assertFalse(final[key]["pending"])
        self.assertIsNotNone(self.part.state()["scopes"]["BANKNIFTY"]["first_counts_seconds"])

    def test_banks_are_published_before_the_rest_of_the_220(self):
        self.part.update()
        order = [i for name, i in self.calls if name == "ready_days"]
        self.assertEqual(order[:2], ["NSE:CUT", "NSE:MIXED"])  # the bank universe's charts first
        self.calls.clear()
        published = {}

        def hook(name, instrument):
            if name == "ready_days" and instrument not in ("NSE:CUT", "NSE:MIXED"):
                published.setdefault(instrument, self.part.last_pass["BANKNIFTY"])
        self.part.last_pass = {"NIFTY": None, "BANKNIFTY": None}
        self.hook = hook
        self.part.update()
        self.assertTrue(published and all(stamp is not None for stamp in published.values()))

    def test_a_universe_asked_mid_pass_does_not_wait_for_the_other(self):
        self.reply(3)
        for key in ("NIFTY", "BANKNIFTY"):
            self.part.asked.pop(key, None)
        self.part.asked["NIFTY"] = participation_module.monotonic()
        state = {}

        def hook(name, instrument):
            if name == "ready_days" and instrument == "NSE:ADD" and not state:
                state["asked"] = True
                self.reply(3, BANK)  # NIFTY BANK opened while the 220's charts load
            if name == "ready_days" and instrument == "NSE:FLAT":
                state["bank at FLAT"] = self.part.last_pass["BANKNIFTY"]
        self.hook = hook
        self.part.update(scopes=["NIFTY"], follow=True)
        order = [i for name, i in self.calls if name == "ready_days"]
        self.assertEqual(order, ["NSE:ADD", "NSE:CUT", "NSE:MIXED", "NSE:FLAT", "NSE:NOFUT"])
        self.assertIsNotNone(state["bank at FLAT"])  # published before the NIFTY pass went on
        self.assertFalse(self.reply(3, BANK)["pending"])

    def test_short_reads_wait_at_most_half_a_second_for_a_persons_request(self):
        # Dot, 16 Dec 2026: under steady cold chart loads NIFTY's first counts took 62 s, each read waiting at warm
        # priority (up to 5 s). The short reads now wait like a pre-build (0.5 s); the chart loads still wait as warm.
        from threading import Event, Thread
        from time import monotonic
        from market_pulse.admission import ADMISSION
        self.reply(3, instrument=BANK)
        self.reply(3)
        busy, done, seen = Event(), Event(), {}

        def person():
            with ADMISSION.working("foreground"):  # a chart request computing for the whole test
                busy.set()
                done.wait(60)
        Thread(target=person, daemon=True).start()
        busy.wait(5)

        publish = self.part._publish_focus

        def published(*args):
            publish(*args)
            seen.setdefault("published", []).append(monotonic() - began)
            if len(seen["published"]) == 2:
                seen["replies"] = self.reply(3, BANK), self.reply(3)
                self.part.stopping.set()  # step 1 is what is measured
        self.part._publish_focus = published
        began = monotonic()
        try:
            self.part.update()
        finally:
            done.set()
        self.assertLess(seen["published"][-1], 3.0)  # two short reads (banks, then the rest) at 0.5 s each
        self.assertTrue(all(reply["rows"] for reply in seen["replies"]))

    def test_older_sessions_come_after_every_chart(self):
        self.part.update()
        self.part.wanted = DAYS[0] - timedelta(days=60)
        self.calls.clear()
        self.part.update()
        kinds = [(name, i) for name, i in self.calls]
        refreshes = [i for i, (name, _) in enumerate(kinds) if name == "ready_days"]
        self.assertEqual(len(refreshes), 2 * 5)  # each chart refreshed, then read back
        self.assertIsNone(self.part.wanted)

    def test_chart_warm_up_waits_for_a_participation_pass(self):
        from time import sleep
        with self.store.holding():
            self.store.warm(["NSE:ADD", "NSE:CUT"], pause=0)
            sleep(0.5)
            self.assertEqual([i for i, e in self.store.entries.items() if e.loaded_from is not None], [])
        self.store.warming.join(10)
        self.assertEqual(sorted(i for i, e in self.store.entries.items() if e.loaded_from is not None),
                         ["NSE:ADD", "NSE:CUT"])
        # And stop() ends a warm-up that is waiting.
        with self.store.holding():
            self.store.warming = None
            self.store.warm(["NSE:FLAT"], pause=0)
            self.store.stop(wait=5)
            self.assertFalse(self.store.warming.is_alive())

    def test_a_chart_moving_to_another_session_mid_read_never_mixes_two_sessions(self):
        saved = participation_module.FOCUS_BATCH
        participation_module.FOCUS_BATCH = 2
        self.reply(3)  # the NIFTY 50 chart shows 7 Dec
        state = {}

        def hook(name, instrument):
            if name == "session_days_many" and not state:
                state["moved"] = True
                self.reply(3, day=DAYS[1])  # scrolled to 3 Dec during the first short read
        self.hook = hook
        try:
            self.part.update(scopes=["NIFTY"])
        finally:
            participation_module.FOCUS_BATCH = saved
            self.hook = None
        day, rows = self.part.quick["NIFTY"]
        self.assertEqual(day, DAYS[1])
        # Every stock was read for 3 Dec: its counts equal the full tally of 3 Dec, with nothing counted missing.
        self.assertEqual(rows[3], self.part.tallies["NIFTY"][3][DAYS[1]][1])

    def test_first_counts_step_back_to_the_last_session_with_bars(self):
        # A closed archive read the next day (Dot's Dec 15 backup on Dec 16): the chart's newest session is the
        # archive's last, so the first counts are that session's, not an empty today.
        self.now = history.session_time(date(2026, 12, 8), time(18, 0))
        self.reply(3, day=date(2026, 12, 8))
        early = {}

        def hook(name, instrument):
            if name == "ready_days" and not early:
                early.update(self.part.quick)
        self.hook = hook
        self.part.update(scopes=["NIFTY"])
        self.hook = None
        day, rows = early["NIFTY"]
        self.assertEqual(day, DAYS[-1])
        self.assertEqual(rows[15], self.part.tallies["NIFTY"][15][DAYS[-1]][1])
        self.assertTrue(rows[15])
        # The page's next poll for the same day does not send the read back to the empty day.
        self.reply(3, day=date(2026, 12, 8))
        self.assertEqual(self.part.focus["NIFTY"], DAYS[-1])
