"""Verify the dashboard's point-in-time paths and the shared instrument roster."""
from datetime import date, datetime, timedelta
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.connectors.kite import collector, history
from market_pulse.storage.delivery_upload import ingest
from market_pulse.nse import settings as nse_settings
from market_pulse.web.legacy_view import daily, legacy_day, metadata
from market_pulse.web.market_view import DashboardData, MarketHistory, watchlist
from market_pulse.web.server import candles, list_instruments


def clock(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=history.IST)


class DashboardTests(TestCase):
    def setUp(self):
        with patch.object(collector, "DB", Path(":memory:")):
            self.db = collector.create_database()
        self.addCleanup(self.db.close)
        rows = [
            ("NSE:SBIN", 100, "NSE", "SBIN", "EQ", None, 1, date(2026, 12, 3)),
            ("NFO:SBIN26DECFUT", 200, "NFO", "SBIN26DECFUT", "FUT", date(2026, 12, 29), 750, date(2026, 12, 3)),
            ("NFO:SBIN27JANFUT", 201, "NFO", "SBIN27JANFUT", "FUT", date(2027, 1, 25), 750, date(2026, 12, 3)),
        ]
        self.db.executemany("INSERT INTO market.instruments VALUES (?,?,?,?,?,?,?,?)", rows)
        history.init_tables(self.db, [(r[0], "SBIN", date(2026, 12, 3)) for r in rows])
        self.ids = [(r[0], r[4] == "FUT") for r in rows]

    def write_day(self, day, base):
        for index, (identity, future) in enumerate(self.ids):
            start = clock(day, 9, 15)
            minutes = 385 if future else 360
            candles = {}
            for i in range(minutes):
                when = start + timedelta(minutes=i)
                price = base + i / 100
                oi = 50000 + (i // 15) ** 2 * (300 if day == 2 else 30) + index * 10000 if future else None
                candles[when] = (when, price, price + 1, price - 1, price, 1000, oi)
            history.store(self.db, identity, start, start + timedelta(minutes=minutes),
                          candles, [], future)

    def test_one_watchlist_row_for_cash_and_two_futures(self):
        groups = watchlist(list_instruments(self.db))
        self.assertEqual([g["symbol"] for g in groups], ["SBIN"])
        self.assertEqual(groups[0]["instrument"], "NSE:SBIN")
        self.assertEqual(len(groups[0]["instruments"]), 3)
        self.assertGreater(len(watchlist([])), 200)

    def test_first_chart_paint_matches_complete_chart_at_selected_slot(self):
        self.write_day(2, 1130)
        for symbol, future in self.ids:
            args = self.db, symbol, 5, clock(3, 17), date(2026, 12, 2), 1
            quick = candles(*args, prices_only=True)["bars"]
            complete = candles(*args)["bars"]
            self.assertEqual(len(quick), 6)
            for first, full in zip(quick, complete, strict=True):
                # The first cash paint reads only cash prices. Combined futures OI
                # arrives with the indicators; dated contracts already carry OI.
                expected = {key: full[key] for key in first}
                if not future:
                    expected["oi"] = None
                self.assertEqual(first, expected)

    def test_historical_scan_and_dashboard_are_invariant_after_later_session(self):
        self.write_day(1, 1120)
        self.write_day(2, 1130)
        listing = watchlist(list_instruments(self.db))
        earlier = DashboardData(self.db, listing, date(2026, 12, 2), clock(3, 17))
        self.assertEqual(earlier.table()["market"]["up"], 1)
        self.assertEqual(earlier.table()["slot"], 23)
        self.assertEqual(earlier.stock_detail("SBIN")["stock"]["price"], 1133.59)
        self.assertGreater(len(earlier.stock_detail("SBIN")["oic"]["steps"]), 0)
        self.write_day(3, 2500)
        again = DashboardData(self.db, listing, date(2026, 12, 2), clock(3, 17))
        self.assertEqual(earlier.scan(), again.scan())
        self.assertEqual(earlier.table(), again.table())
        self.assertEqual(earlier.stock_detail("SBIN"), again.stock_detail("SBIN"))
        cutoff = DashboardData(self.db, listing, date(2026, 12, 2), clock(3, 17), slot=0)
        self.assertEqual(cutoff.table()["stocks"][0]["price"], 1130.14)
        self.assertEqual(len(cutoff.table()["breadth"]), 1)
        self.assertFalse(any(row["day"] == "2026-12-02" for row in cutoff.stock_detail("SBIN")["daily"]))

    def test_shared_history_matches_full_scan_after_restart_and_correction(self):
        self.write_day(1, 1120)
        self.write_day(2, 1130)
        listing = watchlist(list_instruments(self.db))
        args = self.db, listing, date(2026, 12, 2), clock(2, 17)
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "history.parquet"
            for index in range(3):
                if index < 2:
                    cache = MarketHistory(file)
                else:
                    # A Kite history correction to the earlier session, through the real writer, so the change
                    # counters move (Phase 2); the same cache must notice it without a restart.
                    when = clock(1, 15, 14)
                    o, h, lo, v = self.db.execute("""SELECT open, high, low, volume FROM market.bars_1m
                        WHERE instrument_id='NSE:SBIN' AND bar_start=?""", [when]).fetchone()
                    history.store(self.db, "NSE:SBIN", when, when + timedelta(minutes=1),
                                  {when: (when, o, max(h, 1200), lo, 1200, v, None)}, [], False)
                fast = DashboardData(*args, compact_history=True, market_history=cache)
                reference = DashboardData(*args)
                self.assertEqual(fast.scan(), reference.scan())
                self.assertEqual(fast.table(), reference.table())
                self.assertTrue(file.is_file())

    def test_legacy_shell_data_uses_zerodha_candles(self):
        self.write_day(1, 1120)
        self.write_day(2, 1130)
        day = date(2026, 12, 2)
        now = clock(3, 17)
        listing = watchlist(list_instruments(self.db))
        result = legacy_day(DashboardData(self.db, listing, day, now))
        self.assertEqual(result["date"], day.isoformat())
        self.assertEqual(result["scans"][0]["time"], "09:30")
        self.assertEqual(result["scans"][0]["source"], "Zerodha")
        stock = result["stocks"][0]
        self.assertEqual(stock["m"]["candle_open"][0], 1130)
        self.assertEqual(stock["m"]["close"][0], 1130.14)
        self.assertEqual(result["groups"]["market"]["fo"]["members"], ["SBIN"])
        self.assertEqual(metadata(self.db, now)["days"][0]["scans"], len(result["scans"]))

    def test_today_shows_forming_scan_from_closed_minutes(self):
        self.write_day(4, 1130)
        listing = watchlist(list_instruments(self.db))
        day = date(2026, 12, 4)
        now = clock(4, 9, 18)
        self.assertEqual(metadata(self.db, now)["days"][0]["date"], day)
        self.assertFalse(legacy_day(DashboardData(self.db, listing, day, now))["scans"])

        board = legacy_day(DashboardData(self.db, listing, day, now, include_open_slot=True))
        self.assertTrue(board["scans"][0]["forming"])
        self.assertEqual(board["stocks"][0]["m"]["close"], [1130.02])
        self.assertEqual(board["stocks"][0]["m"]["rvol_pct"], [None])

        overview = DashboardData(self.db, listing, day, now, include_open_slot=True, overview=True)
        self.assertEqual(legacy_day(overview)["stocks"][0]["m"]["close"], [1130.02])

        complete = DashboardData(self.db, listing, day, clock(4, 9, 30), include_open_slot=True)
        self.assertFalse(legacy_day(complete)["scans"][0]["forming"])

    def test_official_close_populates_preview_without_intraday_candles(self):
        self.db.execute(nse_settings.path("schema_sql").read_text(encoding="utf-8"))
        self.db.execute("""
            INSERT INTO ref.trading_day (trade_date, session_type, use_in_analysis)
            VALUES ('2026-12-01', 'regular', true), ('2026-12-02', 'regular', true)
        """)
        self.db.execute("""
            INSERT INTO clean.stock_eod_1d
                (trade_date, symbol, open, high, low, close, prev_close, vwap, volume, delivery_qty, delivery_pct)
            VALUES ('2026-12-01', 'SBIN', 100, 106, 97, 101, 99, 100.2, 1000, 110, 11),
                   ('2026-12-02', 'SBIN', 102, 109, 101, 105, 101, 104, 1500, 285, 19)
        """)
        now = clock(3, 17)
        data = DashboardData(self.db, watchlist(list_instruments(self.db)), date(2026, 12, 2), now)
        board = legacy_day(data)
        self.assertEqual(board["scans"][0]["source"], "NSE EOD")
        self.assertTrue(board["scans"][0]["eod"])
        self.assertEqual(board["stocks"][0]["m"]["close"], [105])
        self.assertNotIn("candle_open", board["stocks"][0]["m"])
        self.assertEqual(daily(data, "SBIN")["days"][-1]["dp"], 19)
        self.assertTrue(metadata(self.db, now)["days"][0]["eod"])

    def test_delivery_report_is_repeatable_and_rows_stay_dated(self):
        def body(amount, percent):
            return ("SYMBOL, SERIES, DATE1, DELIV_QTY, DELIV_PER, TTL_TRD_QNTY\n"
                    f"SBIN, EQ, 02-Dec-2026, {amount}, {percent}, 100\n").encode()
        first = ingest(self.db, body(42, 42), "nse.csv", clock(3, 16))
        duplicate = ingest(self.db, body(42, 42), "nse.csv", clock(3, 17))
        correction = ingest(self.db, body(52, 52), "nse-corrected.csv", clock(3, 18))
        self.assertFalse(first["duplicate"])
        self.assertTrue(duplicate["duplicate"])
        self.assertFalse(correction["duplicate"])
        self.assertEqual(self.db.execute("select count(*) from market.nse_delivery_observations").fetchone()[0], 2)
        items = watchlist(list_instruments(self.db))
        self.assertIsNone(DashboardData(self.db, items, date(2026, 12, 1), clock(3, 18))
                          .stock_detail("SBIN")["stock"]["delivery"])
        self.assertEqual(DashboardData(self.db, items, date(2026, 12, 2), clock(3, 18))
                         .stock_detail("SBIN")["stock"]["delivery"], 52)
