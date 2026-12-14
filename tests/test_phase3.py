"""Latency plan Phase 3: dashboard products kept until their inputs change, and today built on top of a
kept walk over the earlier sessions. Every product must come out byte for byte as a full build."""
from datetime import date, datetime, time as clock_time, timedelta
import json
from pathlib import Path
import random
import sys
import time
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import quote
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse import perf
from market_pulse.connectors.kite import collector, history
from market_pulse.nse import settings as nse_settings
from market_pulse.revisions import REVISIONS
from market_pulse.storage.delivery_upload import ingest
from market_pulse.web import legacy_view
from market_pulse.web.market_view import DashboardData, MarketHistory, PastFold, watchlist
from market_pulse.web.server import list_instruments, serve

STOCKS = ("SBIN", "INFY")
EXPIRIES = {"26NOV": date(2026, 11, 24), "26DEC": date(2026, 12, 29), "27JAN": date(2027, 1, 25)}
TODAY = date(2026, 12, 4)


def at(day, hour, minute=0):
    return datetime.combine(day, clock_time(hour, minute), tzinfo=history.IST)


def text(value):
    # No sort_keys: the order of keys must match too, as the browser receives it.
    return json.dumps(value, default=str, allow_nan=False)


class Fixture(TestCase):
    """Three weeks across a monthly expiry (24 Nov), NSE end-of-day rows, a delivery upload, missing minutes,
    and a live session today with WebSocket minutes over and beyond Kite history."""

    def setUp(self):
        REVISIONS.reset()
        with patch.object(collector, "DB", Path(":memory:")):
            self.db = collector.create_database()
        self.addCleanup(self.db.close)
        # One thread: DuckDB's parallel sums may differ in the last bit between runs, and this test compares bytes.
        self.db.execute("SET threads=1")
        rows, mapping = [], []
        for sym in STOCKS:
            rows.append((f"NSE:{sym}", len(rows), "NSE", sym, "EQ", None, 1, TODAY))
            for code, expiry in EXPIRIES.items():
                rows.append((f"NFO:{sym}{code}FUT", len(rows), "NFO", f"{sym}{code}FUT", "FUT", expiry, 500, TODAY))
        mapping = [(r[0], r[3][:4] if r[3].startswith("SBIN") else "INFY", TODAY) for r in rows]
        self.db.executemany("INSERT INTO market.instruments VALUES (?,?,?,?,?,?,?,?)", rows)
        history.init_tables(self.db, mapping)
        self.ids = [(r[0], r[5]) for r in rows]
        self.db.execute(nse_settings.path("schema_sql").read_text(encoding="utf-8"))
        self.days = [d for d in (date(2026, 11, 9) + timedelta(n) for n in range(26)) if history.regular_day(d)]
        self.rng = random.Random(11)
        for d in self.days:
            self.db.execute("INSERT INTO ref.trading_day (trade_date, session_type, use_in_analysis) VALUES (?, 'regular', true)", [d])
        self.db.execute("INSERT INTO ref.fo_expiry VALUES ('2026-11-24','stock','monthly'), ('2026-12-29','stock','monthly'), "
                        "('2027-01-25','stock','monthly')")
        for d in self.days[:-1]:
            if d != self.days[3]:  # one session without NSE rows: the dashboard computes it from minutes
                for sym in STOCKS:
                    close = 500 + self.rng.random() * 50
                    self.db.execute("""INSERT INTO clean.stock_eod_1d (trade_date, symbol, open, high, low, close, prev_close,
                                       vwap, volume, delivery_qty, delivery_pct) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                                    [d, sym, close, close + 5, close - 5, close, close - 1, close, 900_000, 400_000, 44.4])
            for identity, expiry in self.ids:
                if expiry is not None and not d <= expiry:
                    continue
                self.minutes(identity, expiry, d, 375, skip=(d == self.days[5]))
        self.minutes_today(118)
        body = ("SYMBOL, SERIES, DATE1, DELIV_QTY, DELIV_PER, TTL_TRD_QNTY\n"
                f"SBIN, EQ, {self.days[-2]:%d-%b-%Y}, 4242, 42.42, 10000\n").encode()
        ingest(self.db, body, "upload.csv", at(TODAY, 9))
        self.listing = watchlist(list_instruments(self.db))
        self.now = at(TODAY, 11, 17, )

    def minutes(self, identity, expiry, day, count, skip=False, bump=0.0):
        start = at(day, 9, 15)
        base = 500 + (hash(identity) % 50) + (day.toordinal() % 7) + bump
        candles = {}
        for i in range(count):
            if skip and 100 <= i < 104:
                continue  # missing minutes: VWAP and volume averages must stop, never be filled
            when = start + timedelta(minutes=i)
            p = round(base + 3 * ((i * 7919 + day.toordinal()) % 13) / 13, 2)
            oi = 100_000 + (day.toordinal() % 9) * 4000 + i * 37 if expiry else None
            candles[when] = (when, p, p + 1, p - 1, p, 100 + (i * 31) % 400, oi)
        history.store(self.db, identity, start, start + timedelta(minutes=count), candles, [], expiry is not None)

    def minutes_today(self, count, bump=0.0):
        for identity, expiry in self.ids:
            if expiry is not None and expiry < TODAY:
                continue
            self.minutes(identity, expiry, TODAY, count - 4, bump=bump)
        # The last minutes exist only from the WebSocket (provisional), through the collector's writer.
        rows = []
        for identity, expiry in self.ids:
            if expiry is not None and expiry < TODAY:
                continue
            for i in range(count - 4, count):
                when = at(TODAY, 9, 15) + timedelta(minutes=i)
                rows.append((identity, when, 510 + bump, 512 + bump, 509, 511 + bump, 50, 120_000 + i if expiry else None,
                             None, "kite_websocket", "sampled", True, when))
        collector.write_batch(self.db, collector.Batch(rows, [], [], [], [], 0.0, len(rows)))


class PastFoldParity(Fixture):
    def products(self, **options):
        common = dict(compact_history=True)
        board = DashboardData(self.db, self.listing, TODAY, self.now, include_open_slot=True, **common, **options)
        market = DashboardData(self.db, self.listing, TODAY, self.now, **common, **options)
        slot = DashboardData(self.db, self.listing, TODAY, self.now, 3, **common, **options)
        return {"day": text(legacy_view.legacy_day(board)), "scan": text(market.scan()), "table": text(market.table()),
                "steady": text(market.live_steady()), "slot table": text(slot.table()),
                "export": legacy_view.export_csv(board).decode("utf-8-sig"),
                "eod": text({sym: market.eod[sym] for sym in sorted(market.eod)})}

    def assert_same(self, fold, cache, label):
        reference = self.products()
        kept = self.products(past_fold=fold, market_history=cache)
        for name in reference:
            with self.subTest(label=label, product=name):
                self.assertEqual(kept[name], reference[name])

    def test_every_product_matches_a_full_build(self):
        fold, cache = PastFold(), MarketHistory(None)
        self.assert_same(fold, cache, "first build")
        self.assertEqual(fold.misses, 1)
        self.assert_same(fold, cache, "kept walk")  # and again: the kept copy must not have been changed
        self.assert_same(fold, cache, "kept walk again")
        self.assertGreater(fold.hits, 0)
        self.assertEqual(fold.misses, 1)

        self.minutes_today(126, bump=0.5)  # new minutes today: the kept walk is still valid
        self.assert_same(fold, cache, "after today's minutes")
        self.assertEqual(fold.misses, 1)

        self.minutes(self.ids[1][0], self.ids[1][1], self.days[-3], 375, bump=2.0)  # Kite corrects an earlier session
        self.assert_same(fold, cache, "after a correction to an earlier session")
        self.assertEqual(fold.misses, 2)

        body = ("SYMBOL, SERIES, DATE1, DELIV_QTY, DELIV_PER, TTL_TRD_QNTY\n"
                f"INFY, EQ, {self.days[-2]:%d-%b-%Y}, 777, 7.77, 10000\n").encode()
        ingest(self.db, body, "second.csv", at(TODAY, 10))
        REVISIONS.saved_delivery()  # the server does this after an upload
        self.assert_same(fold, cache, "after a delivery upload")
        self.assertEqual(fold.misses, 3)

    def test_nightly_end_of_day_rows_rebuild_the_kept_walk(self):
        fold, cache = PastFold(), MarketHistory(None)
        self.assert_same(fold, cache, "first")
        self.db.execute("UPDATE clean.stock_eod_1d SET close = close + 1 WHERE symbol='INFY' AND trade_date=?", [self.days[-2]])
        REVISIONS.saved_eod()  # pipeline.Nightly does this when a run finishes
        self.assert_same(fold, cache, "after the nightly run")
        self.assertEqual(fold.misses, 2)


class KeptReplies(Fixture):
    """The server keeps a reply until its inputs move, and builds today's board ahead when they do."""

    def setUp(self):
        super().setUp()
        clock = patch("market_pulse.web.server.datetime")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.clock.now.side_effect = lambda tz=None: self.now
        self.clock.fromtimestamp = datetime.fromtimestamp
        self.server = serve(self.db, 0)
        self.server.prebuild.stop()
        self.server.prebuild.clock = lambda: self.now
        from threading import Thread
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def get(self, path):
        name = path.split("?")[0]
        count = len(self.records(name))
        with urlopen(self.base + path, timeout=30) as reply:
            body, headers = reply.read(), reply.headers
        # The server records a request just after sending it: wait for this one's record.
        for _ in range(200):
            if len(self.records(name)) > count:
                break
            time.sleep(0.005)
        return body, headers

    @staticmethod
    def records(name):
        return [item for item in perf.RECORDER.items("request") if item["n"] == name]

    def last(self, name):
        return self.records(name)[-1]

    def test_same_version_is_served_from_the_kept_reply_and_a_correction_rebuilds(self):
        version = json.loads(self.get("/api/version")[0])["version"]
        path = f"/api/day?dataset=live&date={TODAY}&revision={quote(version)}"
        first, _ = self.get(path)
        self.assertEqual(self.last("/api/day")["x"]["cache"], "built")
        self.now += timedelta(seconds=40)  # was rebuilt after 15 s; the version has not moved
        again, _ = self.get(path)
        self.assertEqual(again, first)
        self.assertEqual(self.last("/api/day")["x"]["cache"], "hit")
        self.minutes(self.ids[0][0], None, self.days[-2], 375, bump=1.5)  # an earlier session corrected
        moved = json.loads(self.get("/api/version")[0])["version"]
        self.assertNotEqual(moved, version)
        self.get(f"/api/day?dataset=live&date={TODAY}&revision={quote(moved)}")
        self.assertEqual(self.last("/api/day")["x"]["cache"], "built")

    def test_momentum_is_kept_until_end_of_day_data_changes(self):
        self.get(f"/api/momentum?date={TODAY}")
        self.minutes_today(126)  # minutes do not change momentum
        self.now += timedelta(minutes=10)
        self.get(f"/api/momentum?date={TODAY}")
        self.assertEqual(self.last("/api/momentum")["x"]["cache"], "hit")
        REVISIONS.saved_eod()
        self.get(f"/api/momentum?date={TODAY}")
        self.assertEqual(self.last("/api/momentum")["x"]["cache"], "built")

    def test_board_is_built_ahead_when_the_version_moves(self):
        prebuild = self.server.prebuild
        self.assertEqual(prebuild.step(), 0)  # no page has asked for anything
        version = json.loads(self.get("/api/version")[0])["version"]
        self.get(f"/api/day?dataset=live&date={TODAY}&revision={quote(version)}")
        prebuild.last = version
        self.assertEqual(prebuild.step(), 0)  # nothing moved
        self.minutes_today(126)  # the next 5-minute step closes
        self.now = at(TODAY, 11, 22)
        self.assertEqual(prebuild.step(), 1)
        moved = json.loads(self.get("/api/version")[0])["version"]
        self.assertNotEqual(moved, version)
        reply, _ = self.get(f"/api/day?dataset=live&date={TODAY}&revision={quote(moved)}")
        self.assertEqual(self.last("/api/day")["x"]["cache"], "hit")
        self.assertEqual(json.loads(reply)["date"], str(TODAY))

    def test_a_new_version_is_shown_only_once_its_board_is_built(self):
        """Tracker item 9: the page's reload is answered from memory, never by a build it waits for."""
        from market_pulse.web.prebuild import HOLD_SECONDS
        prebuild = self.server.prebuild
        first = json.loads(self.get("/api/version")[0])["version"]
        board, _ = self.get(f"/api/day?dataset=live&date={TODAY}&revision={quote(first)}")
        overview, _ = self.get(f"/api/day?dataset=live&date={TODAY}&overview=1&revision={quote(first)}")
        self.assertEqual(prebuild.step(), 2)  # the board and its first-paint overview: both kept already
        self.assertEqual(prebuild.last, first)

        self.minutes_today(126)  # the next 5-minute step closes in the data
        self.now = at(TODAY, 11, 22)
        self.assertEqual(json.loads(self.get("/api/version")[0])["version"], first)  # not built yet: held
        self.assertEqual(json.loads(self.get("/api/meta")[0])["version"], first)
        again, _ = self.get(f"/api/day?dataset=live&date={TODAY}&revision={quote(first)}")
        self.assertEqual(again, board)
        self.assertEqual(self.last("/api/day")["x"]["cache"], "hit")

        self.assertEqual(prebuild.step(), 2)  # built in the background
        moved = json.loads(self.get("/api/version")[0])["version"]
        self.assertNotEqual(moved, first)
        self.assertEqual(prebuild.last, moved)
        reply, _ = self.get(f"/api/day?dataset=live&date={TODAY}&revision={quote(moved)}")
        self.assertEqual(self.last("/api/day")["x"]["cache"], "hit")
        self.assertNotEqual(reply, board)
        self.get(f"/api/day?dataset=live&date={TODAY}&overview=1&revision={quote(moved)}")
        self.assertEqual(self.last("/api/day")["x"]["cache"], "hit")
        self.assertGreaterEqual(prebuild.held, 3)

        # Never held for long, and not while the builds fail.
        self.minutes_today(131)
        self.now = at(TODAY, 11, 27)
        self.assertEqual(json.loads(self.get("/api/version")[0])["version"], moved)
        prebuild.behind_since -= HOLD_SECONDS + 1
        newest = json.loads(self.get("/api/version")[0])["version"]
        self.assertNotEqual(newest, moved)
        prebuild.behind_since = None
        prebuild.failing = True
        self.assertEqual(json.loads(self.get("/api/version")[0])["version"], newest)
