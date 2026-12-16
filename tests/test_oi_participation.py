"""OI participation counts each stock's unusual OI moves exactly as its own chart shows them: a change at or above
the chart's own OI change average (wire fields 9 and 10, the shading rule of static/chart/app.js strength()),
parity with /api/bars at 3, 15 and 75 minutes, no look-ahead, missing data (no average included) reported apart,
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
# Universe. Every stock with futures adds 10 contracts a minute on each leg on 2 Dec, so from 3 Dec its chart has an
# OI change average (MAIN averages additions only, from sessions that have ended). From 3 Dec: BIG adds twice as fast
# (unusual addition), SMALL half as fast (an ordinary addition), CUT cuts twice as fast (unusual reduction), TRIM cuts
# half as fast (ordinary reduction). FLAT never changes, so it never has an average (always missing). MIXED adds on
# one leg and cuts the same on the other (a real zero; no average until its one addition after a gap on 3 Dec). NOFUT
# has no futures (its change can never be observed), GHOST has no instrument at all.
SYMBOLS = ["BIG", "SMALL", "CUT", "TRIM", "FLAT", "MIXED", "NOFUT", "GHOST"]
# The bank universe for NIFTY BANK: a subset, with one stock that has no instrument.
BANKS = ["CUT", "MIXED", "GHOST"]
NIFTY, BANK = "NSE:NIFTY 50", "NSE:NIFTY BANK"
# MIXED's next-month leg prints nothing from 10:00 to 10:05 on 3 Dec (one whole 3-minute bar and part of the next).
GAP = (history.session_time(DAYS[1], time(10, 0)), history.session_time(DAYS[1], time(10, 6)))
# BIG's near leg prints one absurd value at 11:02 on 3 Dec, the last minute of the 11:00 bar: a bad print (a move
# over a quarter of the previous session's OI). The first session has no previous level, so it is checked on the second.
SPIKE = history.session_time(DAYS[1], time(11, 2))
# Today's last few minutes are WebSocket minutes, not yet replaced by Kite history.
LIVE_FROM = NOW - timedelta(minutes=4)


def step(symbol, leg, day):
    """OI change per minute of one futures leg on one session."""
    if symbol in ("FLAT", "MIXED"):
        return {"FLAT": (0, 0), "MIXED": (5, -5)}[symbol][leg]
    if day == DAYS[0]:
        return 10
    return {"BIG": 20, "SMALL": 5, "CUT": -20, "TRIM": -5}[symbol]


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
    for symbol in SYMBOLS[:7]:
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
                    oi += step(underlying, leg, day)
                    level = oi
                    if underlying == "BIG" and leg == 0 and minute == SPIKE:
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


def bar(t, change, average, flags=1):
    return [t, 0, 0, 0, 0, 0, 0, 0, flags, change, average, None, None]


def unusual(change, average):
    """The chart's own rule (app.js strength()): -1 reduced, 1 added, 0 the rest, None missing."""
    if change is None or average is None or not average > 0:
        return None
    return 1 if change >= average else -1 if -change >= average else 0


class TallyTests(TestCase):
    def test_unusual_rest_missing_and_flags(self):
        t = 1_000
        stocks = [
            [bar(t, 120, 60)],          # an addition twice the average: added
            [bar(t, 60, 60)],           # exactly the average (1.0x, drawn at full strength): added
            [bar(t, -60, 60)],          # a reduction as large as the average: reduced
            [bar(t, 59, 60)],           # an addition below the average: the rest
            [bar(t, -59, 60, 3)],       # a reduction below the average, provisional: the rest
            [bar(t, 0, 60)],            # no change, with an average: the rest (observed, not missing)
            [bar(t, 500, None)],        # no average yet: missing, however large the change
            [bar(t, 500, 0)],           # an average of 0: missing
            [bar(t, None, 60, 0)],      # no observable change, forming
            [],                         # no bar at all
            None,                       # no bars loaded
        ]
        self.assertEqual(tally(stocks), [[t, 2, 1, 3, 6, 2]])  # forming bar present -> not closed; provisional seen
        stocks[8] = []
        self.assertEqual(tally(stocks), [[t, 2, 1, 3, 6, 3]])

    def test_each_stock_against_its_own_average(self):
        t = 60
        # The same change is unusual for one stock and ordinary for another; size across stocks never matters.
        self.assertEqual(tally([[bar(t, 100, 50)], [bar(t, 100, 500)], [bar(t, -10 ** 9, 10 ** 9)]]),
                         [[t, 1, 1, 1, 3, 1]])

    def test_rows_are_sorted_by_time_and_union_of_times(self):
        a = [bar(120, 5, 1)]
        b = [bar(60, -1, 1), bar(120, None, 1)]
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
        self.part = Participation(self.store, {"NIFTY": SYMBOLS + ["BIG"], "BANKNIFTY": BANKS}, autostart=False)

    def tearDown(self):
        bar_store.REFRESH_SECONDS = self.refresh

    def reply(self, interval, start=None, end=None, instrument=NIFTY, **options):
        start = ts(DAYS[0], time.min) if start is None else start
        end = ts(DAYS[-1], time(23)) if end is None else end
        return json.loads(self.part.reply(interval, start, end, instrument=instrument, **options))

    def chart(self, symbol, interval):
        return json.loads(self.store.bars(f"NSE:{symbol}", interval))["bars"]

    def charts(self, symbols, interval):
        return {symbol: {b[0]: b for b in self.chart(symbol, interval)} for symbol in symbols}

    def assert_chart_parity(self, rows, charts, label):
        """Each row equals the chart rule applied to every stock's own bar at that time, from /api/bars."""
        self.assertEqual([row[0] for row in rows], sorted(set().union(*charts.values())), label)
        for t, a, r, u, n, flags in rows:
            marks = [unusual(charts[s][t][9], charts[s][t][10]) for s in charts if t in charts[s]]
            self.assertEqual((a, r, u), (marks.count(1), marks.count(-1), marks.count(0)), (label, t))
            self.assertEqual(n, a + r + u)
            present = [charts[s][t] for s in charts if t in charts[s]]
            self.assertEqual(bool(flags & 1), all(b[8] & 1 for b in present))
            self.assertEqual(bool(flags & 2), any(b[8] & 2 for b in present))

    def test_before_the_first_pass_the_reply_is_pending_and_empty(self):
        got = self.reply(3)
        self.assertEqual((got["pending"], got["rows"], got["universe"], got["as_of"], got["scope"], got["ready"]),
                         (True, [], 8, None, "NIFTY", 0))
        self.assertEqual(got["mapped"], 7)  # how many of the universe's charts the first counts wait for

    def test_counts_match_every_stock_charts_own_shading_at_3_15_and_75(self):
        self.part.update()
        for interval in (3, 15, 75):
            got = self.reply(interval)
            self.assertEqual((got["universe"], got["mapped"], got["ready"], got["pending"]), (8, 7, 7, False))
            charts = self.charts(SYMBOLS[:7], interval)
            self.assert_chart_parity(got["rows"], charts, interval)
            # The yardstick is each timeframe's own average: it differs between 3, 15 and 75 minutes.
            averages = {b[10] for b in charts["BIG"].values() if b[10] is not None}
            self.assertTrue(averages, interval)
        big = [{b[10] for b in self.chart("BIG", interval) if b[0] >= ts(DAYS[1], time.min)} for interval in (3, 15, 75)]
        self.assertEqual(len({frozenset(v) for v in big}), 3)

    def test_known_counts_by_construction(self):
        self.part.update()
        rows = {row[0]: row[1:] for row in self.reply(3)["rows"]}
        universe = 8
        # 2 Dec, the first session: no stock has an average yet (nothing has ended before it), so all are missing.
        first_day = [row for t, row in rows.items() if t < ts(DAYS[1], time.min)]
        self.assertTrue(first_day and all(row[3] == 0 for row in first_day))
        # 3 Dec, 12:00: averages are 2 Dec's additions (60 a bar). BIG +120 added, CUT -120 reduced, SMALL +30 and
        # TRIM -30 the rest; FLAT and MIXED have no average yet; NOFUT and GHOST are missing.
        a, r, u, n, flags = rows[ts(DAYS[1], time(12, 0))]
        self.assertEqual((a, r, u, n, universe - n, flags), (1, 1, 2, 4, 4, 1))
        self.assertEqual({b[0]: b for b in self.chart("BIG", 3)}[ts(DAYS[1], time(12, 0))][9:11], [120, 60])
        # The session's first bar counts the change inside the bar (close minus its own first print): BIG +80.
        self.assertEqual(rows[ts(DAYS[1], history.OPEN)][:4], [1, 1, 2, 4])
        # BIG's bad print blanks its 11:00 bar: missing there, never counted as ordinary.
        self.assertEqual(rows[ts(DAYS[1], time(11, 0))][:4], [0, 1, 2, 3])
        self.assertIsNone({b[0]: b[9] for b in self.chart("BIG", 3)}[ts(DAYS[1], time(11, 0))])
        # MIXED reads +5 after its silent leg (MAIN's leg rule) but has no average yet on 3 Dec: missing, not added.
        self.assertEqual(rows[ts(DAYS[1], time(10, 6))][:4], [1, 1, 2, 4])
        # 7 Dec, 10:30: BIG's average is now 2 and 3 Dec together (about 90), still below +120; CUT's average stays
        # 60 (3 Dec added nothing), SMALL's falls to about 45 (+30 stays ordinary); MIXED has an average (its +5) and
        # its 0 is the rest: observed, not missing.
        self.assertEqual(rows[ts(DAYS[-1], time(10, 30))][:4], [1, 1, 3, 5])
        # Today's forming bar is counted but not closed, and is provisional (WebSocket minutes).
        last = max(rows)
        self.assertEqual(last, ts(DAYS[-1], time(11, 6)))
        self.assertEqual(rows[last][4], 2)

    def test_no_look_ahead_the_session_never_feeds_its_own_average(self):
        self.part.update()
        early = {row[0]: row for row in self.reply(3)["rows"]}
        averages = {s: {b[0]: b[10] for b in self.chart(s, 3)} for s in ("BIG", "SMALL")}
        # Later on 7 Dec SMALL adds 50 a minute on each leg, ten times its average: those bars are unusual, but the
        # average for 7 Dec, and so every count before them, stays what it was at the open.
        later = history.session_time(DAYS[-1], time(13, 0))
        minute, rows = NOW.replace(second=0) + timedelta(minutes=1), []
        level = {leg: self.db.execute("""SELECT open_interest FROM market.bars_1m WHERE instrument_id = ?
            ORDER BY bar_start DESC LIMIT 1""", [leg]).fetchone()[0] for leg in ("NFO:SMALL26DECFUT", "NFO:SMALL27JANFUT")}
        while minute < later:
            rows.append(("NSE:SMALL", minute, None))
            for leg in level:
                level[leg] += 50
                rows.append((leg, minute, level[leg]))
            minute += history.MINUTE
        for leg, at, oi in rows:
            self.db.execute("""INSERT INTO market.bars_1m VALUES (?, ?, 100, 100.5, 99.5, 100.2, 1000, ?, NULL,
                'kite_historical', 'api', true, now())""", [leg, at, oi])
        self.now = later
        self.part.update()
        after = {row[0]: row for row in self.reply(3)["rows"]}
        closed_before = [t for t, row in early.items() if row[5] & 1]
        self.assertTrue(closed_before)
        for t in closed_before:
            self.assertEqual(after[t], early[t], t)
        small = {b[0]: b for b in self.chart("SMALL", 3)}
        self.assertEqual({b[10] for t, b in small.items() if t >= ts(DAYS[-1], time.min)},
                         {averages["SMALL"][ts(DAYS[-1], time(10, 30))]})
        # The new bars themselves: SMALL alone has minutes there, +300 a bar against its open's average of 45.
        self.assertEqual(after[ts(DAYS[-1], time(12, 0))][1:5], [1, 0, 0, 1])
        self.assertEqual(small[ts(DAYS[-1], time(12, 0))][9], 300)

    def test_breadth_base_is_every_stock_with_data(self):
        self.part.update()
        row = {row[0]: row for row in self.reply(15)["rows"]}[ts(DAYS[-1], time(10, 0))]
        t, a, r, u, n, flags = row
        # N counts the stocks with data and an average, unusual or not: the page's percent and breadth divide by it.
        # BIG added, CUT reduced, SMALL and TRIM the rest. MIXED is missing at 15 minutes: its +5 after the gap on 3
        # Dec fell inside a 15-minute bar that reads 0, so its 15-minute chart has no average yet (its 3-minute one has).
        self.assertEqual((a, r, u, n), (1, 1, 2, 4))
        self.assertEqual(n, a + r + u)
        mixed = {interval: {b[0]: b[10] for b in self.chart("MIXED", interval)} for interval in (3, 15)}
        self.assertIsNone(mixed[15][t])
        self.assertEqual(mixed[3][ts(DAYS[-1], time(10, 0))], 5)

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
        chart = json.loads(self.store.bars("NSE:BIG", 75, until=until))["bars"]
        cut75 = self.reply(75, ts(day, time.min), ts(day, time(23)), until=until)["rows"]
        self.assertEqual([row[0] for row in cut75], [b[0] for b in chart if b[0] >= ts(day, time.min)])

    def test_finished_sessions_are_tallied_once_and_today_again(self):
        self.part.update()
        before = {day: kept for day, kept in self.part.tallies["NIFTY"][3].items()}
        last = ts(DAYS[-1], time(11, 6))
        self.assertEqual({row[0]: row for row in self.reply(3)["rows"]}[last][1:4], [0, 1, 4])
        self.now = NOW + timedelta(minutes=1)
        self.db.execute("""UPDATE market.bars_1m SET open_interest = open_interest - 1000
            WHERE instrument_id = 'NFO:TRIM26DECFUT' AND bar_start = ?""", [history.session_time(DAYS[-1], time(11, 7))])
        self.part.update()
        after = self.part.tallies["NIFTY"][3]
        for day in DAYS[:-1]:
            self.assertIs(after[day], before[day], day)
        self.assertIsNot(after[DAYS[-1]], before[DAYS[-1]])
        # TRIM's forming bar now falls 1,020, far past its average of 60: reduced.
        self.assertEqual({row[0]: row for row in self.reply(3)["rows"]}[last][1:4], [0, 2, 3])

    def test_index_charts_are_not_in_the_universe(self):
        self.part.update()
        for key in ("NIFTY", "BANKNIFTY"):
            self.assertFalse({NIFTY, BANK, "NFO:NIFTY26DECFUT"} & set(self.part.members[key].values()))
        self.assertEqual(sorted(self.part.members["NIFTY"]), sorted(SYMBOLS[:7]))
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
        for instrument in ("NSE:BIG", "NSE:CUT", "NFO:BIG26DECFUT", "NFO:NIFTY26DECFUT", "NSE:UNKNOWN", "", None):
            self.assertIsNone(self.part.scope(instrument), instrument)
            with self.assertRaises(LookupError):
                self.part.reply(3, 0, 1, instrument=instrument)
        self.assertEqual(self.part.asked.keys(), set())  # a refused request marks no universe as wanted
        # The chart tells the page: only the two index charts carry a scope.
        meta = lambda instrument: json.loads(self.store.bars(instrument, 3))["instrument"]["participation"]
        self.assertEqual((meta(NIFTY), meta(BANK), meta("NSE:BIG"), meta("NFO:NIFTY26DECFUT")),
                         ("NIFTY", "BANKNIFTY", None, None))

    def test_bank_universe_counts_and_denominator_at_every_interval(self):
        self.part.update()
        for interval in (3, 15, 75):
            bank = self.reply(interval, instrument=BANK)
            nifty = self.reply(interval)
            self.assertEqual((bank["scope"], bank["universe"], bank["mapped"], bank["pending"]),
                             ("BANKNIFTY", 3, 2, False), interval)
            self.assertEqual((nifty["universe"], nifty["mapped"]), (8, 7), interval)
            self.assert_chart_parity(bank["rows"], self.charts(("CUT", "MIXED"), interval), interval)
            self.assertTrue(all(row[4] <= 2 for row in bank["rows"]))  # GHOST (no instrument) is always missing
        rows = {row[0]: row[1:] for row in self.reply(3, instrument=BANK)["rows"]}
        self.assertEqual(rows[ts(DAYS[1], time(12, 0))][:4], [0, 1, 0, 1])   # CUT unusual; MIXED has no average yet
        self.assertEqual(rows[ts(DAYS[-1], time(10, 30))][:4], [0, 1, 1, 2])  # MIXED's 0 is the rest on 7 Dec

    def test_a_pass_reads_only_the_universes_asked_for(self):
        self.part.update(scopes=["BANKNIFTY"])
        self.assertEqual(sorted(self.part.snapshots), ["NSE:CUT", "NSE:MIXED"])
        self.assertIsNone(self.part.last_pass["NIFTY"])
        self.assertTrue(self.reply(3)["pending"])                      # NIFTY not built yet
        self.assertEqual(self.reply(3)["ready"], 2)                    # its two banks' charts are loaded already
        self.assertFalse(self.reply(3, instrument=BANK)["pending"])

    def test_universes_from_the_classification(self):
        classes = {"HDFCBANK": ("HDFC Bank", "Financial Services", "Banks"),
                   "BAJFINANCE": ("Bajaj Finance", "Financial Services", "Finance"),
                   "TCS": ("TCS", "Information Technology", "IT - Software")}
        got = universes(["TCS", "HDFCBANK", "BAJFINANCE", "NEW", "HDFCBANK"], classes.get)
        self.assertEqual(got, {"NIFTY": ["TCS", "HDFCBANK", "BAJFINANCE", "NEW"], "BANKNIFTY": ["HDFCBANK"]})
        with self.assertRaises(ValueError):
            Participation(self.store, {"FINNIFTY": ["BIG"]})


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
            self.part.reply(3, 0, 1, instrument="NSE:BIG")   # a stock's chart starts nothing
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
    """First counts (16 Dec 2026). The average a stock is measured against comes from its chart's own history read,
    so the counts wait for every stock's chart (no shorter read is exact). The smaller universe (the banks) is
    published before the 220, a universe asked for mid-pass goes before the rest of the other's pass, a universe's
    first counts wait behind a person's request at most 0.5 s a stock, and older sessions come last."""

    def setUp(self):
        self.db = database()
        self.now = NOW
        self.store = BarStore(self.db, clock=lambda: self.now)
        self.refresh, bar_store.REFRESH_SECONDS = bar_store.REFRESH_SECONDS, 0
        self.part = Participation(self.store, {"NIFTY": SYMBOLS, "BANKNIFTY": BANKS}, autostart=False)
        self.calls = []
        original = self.store.ready_days

        def wrapped(instrument, *args, **kwargs):
            self.calls.append(("ready_days", instrument))
            hook = getattr(self, "hook", None)
            if hook:
                hook("ready_days", instrument)
            return original(instrument, *args, **kwargs)
        self.store.ready_days = wrapped

    def tearDown(self):
        bar_store.REFRESH_SECONDS = self.refresh

    def reply(self, interval, instrument=NIFTY, day=None):
        start = ts(day or DAYS[0], time.min)
        end = ts(day or DAYS[-1], time(23)) if day is None else ts(day, time(23))
        return json.loads(self.part.reply(interval, start, end, instrument=instrument))

    def test_first_counts_wait_for_every_chart_and_report_how_many_are_loaded(self):
        self.reply(3, instrument=BANK)
        self.reply(3)
        seen = []

        def hook(name, instrument):
            seen.append((instrument, self.reply(3)))
        self.hook = hook
        self.part.update()
        self.hook = None
        nifty = [reply for instrument, reply in seen]
        # Before the last of the universe's charts is loaded, no partial count is ever shown: rows stay empty.
        self.assertTrue(all(reply["pending"] and reply["rows"] == [] for reply in nifty))
        self.assertEqual([reply["ready"] for reply in nifty], list(range(7)))
        final = self.reply(3)
        self.assertEqual((final["pending"], final["ready"], final["mapped"]), (False, 7, 7))
        self.assertTrue(final["rows"])
        self.assertIsNotNone(self.part.state()["scopes"]["NIFTY"]["first_counts_seconds"])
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
            if name == "ready_days" and instrument == "NSE:BIG" and not state:
                state["asked"] = True
                self.reply(3, BANK)  # NIFTY BANK opened while the 220's charts load
            if name == "ready_days" and instrument == "NSE:SMALL":
                state["bank at SMALL"] = self.part.last_pass["BANKNIFTY"]
        self.hook = hook
        self.part.update(scopes=["NIFTY"], follow=True)
        order = [i for name, i in self.calls if name == "ready_days"]
        self.assertEqual(order, ["NSE:BIG", "NSE:CUT", "NSE:MIXED", "NSE:SMALL", "NSE:TRIM", "NSE:FLAT", "NSE:NOFUT"])
        self.assertIsNotNone(state["bank at SMALL"])  # published before the NIFTY pass went on
        self.assertFalse(self.reply(3, BANK)["pending"])

    def test_first_counts_wait_at_most_half_a_second_a_stock_for_a_persons_request(self):
        # Dot, 16 Dec 2026: under steady cold chart loads, reads waiting at warm priority (up to 5 s each) held NIFTY's
        # first counts past a minute. A universe's first counts wait like a pre-build (0.5 s); later passes as warm.
        from threading import Event, Thread
        from time import monotonic
        from market_pulse.admission import ADMISSION
        self.reply(3, instrument=BANK)
        busy, done = Event(), Event()

        def person():
            with ADMISSION.working("foreground"):  # a chart request computing for the whole test
                busy.set()
                done.wait(60)
        Thread(target=person, daemon=True).start()
        busy.wait(5)
        began = monotonic()
        try:
            self.part.update(scopes=["BANKNIFTY"])
            first = monotonic() - began
            self.assertFalse(self.reply(3, BANK)["pending"])
            began = monotonic()
            self.part.update(scopes=["BANKNIFTY"])  # published already: waits at warm priority
            later = monotonic() - began
        finally:
            done.set()
        self.assertLess(first, 2 * 0.5 + 1.0)   # two banks, at most 0.5 s each
        self.assertGreater(later, 2 * 4.5)      # two banks at warm priority, 5 s each

    def test_older_sessions_come_after_every_chart(self):
        self.part.update()
        self.part.wanted = DAYS[0] - timedelta(days=60)
        self.calls.clear()
        self.part.update()
        kinds = [(name, i) for name, i in self.calls]
        refreshes = [i for i, (name, _) in enumerate(kinds) if name == "ready_days"]
        self.assertEqual(len(refreshes), 2 * 7)  # each chart refreshed, then read back
        self.assertIsNone(self.part.wanted)

    def test_chart_warm_up_waits_for_a_participation_pass(self):
        from time import sleep
        with self.store.holding():
            self.store.warm(["NSE:BIG", "NSE:CUT"], pause=0)
            sleep(0.5)
            self.assertEqual([i for i, e in self.store.entries.items() if e.loaded_from is not None], [])
        self.store.warming.join(10)
        self.assertEqual(sorted(i for i, e in self.store.entries.items() if e.loaded_from is not None),
                         ["NSE:BIG", "NSE:CUT"])
        # And stop() ends a warm-up that is waiting.
        with self.store.holding():
            self.store.warming = None
            self.store.warm(["NSE:FLAT"], pause=0)
            self.store.stop(wait=5)
            self.assertFalse(self.store.warming.is_alive())

    def test_a_closed_archive_read_the_next_day_counts_its_last_session(self):
        # Dot's Dec 15 backup read on Dec 16: the newest session with bars is the archive's last.
        self.now = history.session_time(date(2026, 12, 8), time(18, 0))
        self.reply(3, day=date(2026, 12, 8))
        self.part.update(scopes=["NIFTY"])
        got = self.reply(15)
        self.assertFalse(got["pending"])
        last = [row for row in got["rows"] if row[0] >= ts(DAYS[-1], time.min)]
        self.assertTrue(last and all(row[4] > 0 for row in last))
