"""Offline fixtures for Kite requests, DuckDB reconciliation and the Pine data path."""
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
import struct
import sys
from threading import Event, Thread
from unittest import TestCase, main
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.calculations.main_oi import main_indicator
from market_pulse.calculations.pine_indicators import aggregate, indicators, pine_round
from market_pulse.connectors.kite import collector, history
from market_pulse.web.server import candles, continuity, live_trade_dots, serve

AFTER_HOURS = datetime(2026, 12, 7, 20, 0, tzinfo=history.IST)  # history passes outside market hours


def stamp(day, hour=9, minute=15):
    return datetime(2026, 12, day, hour, minute, tzinfo=history.IST)


def minute(when, price, volume=100, oi=None, closed=True, source=history.SOURCE):
    return [when, price, price + 2, price - 1, price + 1, volume, oi, closed, source]


class HistoryTests(TestCase):
    def setUp(self):
        with patch.object(collector, "DB", Path(":memory:")):
            self.db = collector.create_database()
        self.addCleanup(self.db.close)
        history.init_tables(self.db, [])

    def test_mapping_uses_dated_symbol_and_rejects_expired_and_other_indices(self):
        columns = "instrument_token,tradingsymbol,name,expiry,instrument_type,segment,exchange,lot_size"
        nse = (columns + "\n"
               "10,SBIN,SBI,,EQ,NSE,NSE,1\n11,NIFTY 50,Nifty,,EQ,INDICES,NSE,1")
        nfo = (columns + "\n1,SBIN26DECFUT,,2026-12-29,FUT,NFO-FUT,NFO,750\n"
               "2,SBIN27JANFUT,,2027-01-26,FUT,NFO-FUT,NFO,750\n"
               "3,SBIN26NOVFUT,,2026-11-23,FUT,NFO-FUT,NFO,750\n"
               "4,NIFTY26DECFUT,,2026-12-29,FUT,NFO-FUT,NFO,75\n"
               "5,FINNIFTY26DECFUT,,2026-12-29,FUT,NFO-FUT,NFO,50")
        with patch.object(collector.login, "request",
                          side_effect=[Mock(text=nse), Mock(text=nfo)]):
            selected, jobs, mapping, _ = history.resolve(Mock(), date(2026, 12, 4), ["SBIN", "NIFTY"])
        self.assertEqual(set(selected), {1, 2, 4, 10, 11})
        self.assertEqual(set(jobs), {1, 2, 4, 10, 11})
        self.assertFalse(jobs[11][3])
        self.assertLessEqual(jobs[11][1], history.expiry_cycle_start(date(2026, 12, 4), earlier_cycles=1))
        self.assertTrue(any(row[1] == "SBIN" for row in mapping))
        self.assertEqual(history.lifecycle(date(2027, 2, 23)), date(2026, 11, 25))

    def test_candle_validation_and_retry(self):
        start, end = stamp(4), stamp(4, 9, 18)
        raw = ["2026-12-04T03:45:00+0000", 10, 13, 9, 11, 800, 500]
        parsed = history.parse_candles([raw, raw], start, end, True)
        self.assertEqual(list(parsed), [start])
        duplicate = [*raw[:-1], 501]
        with self.assertRaises(history.HistoryError):
            history.parse_candles([raw, duplicate], start, end, True)
        for invalid in ("2026-12-04T09:15:00", "2026-12-04T09:15:10+05:30"):
            with self.assertRaises(history.HistoryError):
                history.parse_candles([[invalid, *raw[1:]]], start, end, True)
        healthy = Mock(status_code=200)
        healthy.json.return_value = {"status": "success", "data": {"candles": [raw]}}
        session = Mock()
        session.get.side_effect = [Mock(status_code=429, headers={"Retry-After": "12"}), healthy]
        client = history.HistoryClient(session, Event())
        client.wait = Mock()
        self.assertEqual(client.get(1, start, end, True), parsed)
        client.wait.assert_any_call(12)
        sent = session.get.call_args.kwargs["params"]
        self.assertEqual(sent, {"from": "2026-12-04 09:15:00", "to": "2026-12-04 09:17:00",
                                "continuous": 0, "oi": 1})

    def test_gap_audit_restart_and_source_selection(self):
        start, end = stamp(4), stamp(4, 9, 18)
        second = start + history.MINUTE
        parsed = {start: (start, 10, 13, 9, 11, 800, 500),
                  second: (second, 11, 13, 9, 11, 900, None)}
        gaps = history.get_gaps(parsed, start, end, start.date(), True)
        self.assertEqual(gaps, [(second, second + history.MINUTE, "no_oi"),
                                (second + history.MINUTE, end, "no_candle")])
        identifier = "NFO:SBIN26DECFUT"
        self.db.execute("INSERT INTO market.bars_1m VALUES (?, ?, 20, 21, 19, 20, 5, 50, NULL, 'kite_websocket', 'sampled', true, ?)",
                        [identifier, start, start])
        for _ in range(2):
            history.store(self.db, identifier, start, end, parsed, gaps, True)
        self.assertEqual(self.db.execute("SELECT count(*) FROM market.bars_1m").fetchone()[0], 3)
        self.assertEqual(self.db.execute("""SELECT source, close FROM market.candles_1m
                                             WHERE bar_start=?""", [start]).fetchone(),
                         ("kite_historical", Decimal("11")))
        self.assertEqual(self.db.execute("SELECT missing_minutes, missing_oi FROM market.history_requests").fetchone(), (1, 1))
        self.db.execute("DELETE FROM market.history_requests")
        midnight = stamp(4, 0, 0)
        jobs = {1: (identifier, start.date(), start.date(), True, None)}
        client = Mock(stop=Event())
        client.get.side_effect = [{start: parsed[start]}, {second: parsed[second]}]
        self.assertEqual(history.backfill(self.db, client, jobs, end, now=AFTER_HOURS), (2, 0))
        self.assertEqual(client.get.call_args_list[0].args[1:3], (midnight, end))
        client.get.reset_mock()
        self.assertEqual(history.backfill(self.db, client, jobs, end, now=AFTER_HOURS), (0, 0))
        client.get.assert_not_called()

    def test_aggregation_and_pine_session_values(self):
        monday = stamp(7)
        friday = stamp(4)
        cash = [minute(friday, 100), minute(friday + history.MINUTE, 110, 300),
                minute(monday, 105), minute(monday + history.MINUTE, 106, closed=False)]
        near_rows = [minute(friday, 100, 100, 1000), minute(friday + history.MINUTE, 110, 100, 1020),
                     minute(monday, 105, 100, 1030), minute(monday + history.MINUTE, 106, 100, 1035, False)]
        next_rows = [minute(friday, 100, 100, 500), minute(friday + history.MINUTE, 110, 100, 510),
                     minute(monday, 105, 100, 520), minute(monday + history.MINUTE, 106, 100, 525, False)]
        now = monday + history.MINUTE
        price = aggregate(cash, 1, now)
        legs = {"near": aggregate(near_rows, 1, now, futures=True),
                "next": aggregate(next_rows, 1, now, futures=True)}
        bars = indicators(price, legs, lambda day: ("near", "next"), 1)
        first_today = bars[2]
        self.assertAlmostEqual(first_today["pdVwap"], ((100 + 2/3) * 100 + (110 + 2/3) * 300) / 400)
        self.assertEqual(first_today["oi"], 1550)
        self.assertEqual(first_today["doi"], 20)
        self.assertEqual(first_today["screener"]["OV ratio %"], 10)
        self.assertEqual(first_today["screener"]["Scan ID"], 261207091501)
        self.assertFalse(bars[-1]["closed"])
        self.assertEqual(bars[-1]["screener"], {})
        self.assertEqual(bars[-1]["oi"], 1560)
        self.assertEqual(pine_round(-1.5), -1)
        self.assertEqual(history.regular_close(friday.date(), True).isoformat(), "15:40:00")
        self.assertEqual(history.regular_close(friday.date()).isoformat(), "15:15:00")

    def test_existing_collector_reconciles_without_losing_sampled_bars(self):
        observed = stamp(2)
        token = 10
        identity = "NFO:SBIN26DECFUT"
        selection = {token: {"exchange": "NFO", "tradingsymbol": "SBIN26DECFUT",
                             "instrument_type": "FUT"}}
        builder = collector.MinuteBuilder(selection)
        epoch = int(observed.timestamp())
        builder.accept({"token": token, "timestamp": epoch, "trade_time": epoch,
                        "price": 99.0, "volume": 300, "oi": 1000}, now=epoch)
        with self.db.cursor() as live, self.db.cursor() as rest:
            builder.flush(live)
            api = {observed: (observed, 100, 102, 99, 101, 400, 1010)}
            history.store(rest, identity, observed, observed + history.MINUTE, api, [], True)
        rows = self.db.execute("SELECT source, close FROM market.bars_1m ORDER BY source").fetchall()
        self.assertEqual(rows, [("kite_historical", Decimal("101")), ("kite_websocket", Decimal("99"))])
        report = continuity(self.db, observed.date())[0]
        self.assertEqual((report["overlap"], report["price_differences"], report["oi_differences"]), (1, 1, 1))

    def test_expiry_cycle_uses_known_expiry_and_includes_an_earlier_cycle_for_warmup(self):
        known = (date(2026, 10, 27), date(2026, 11, 25), date(2026, 12, 29))
        self.assertEqual(history.expiry_cycle_start(date(2026, 12, 29), known), date(2026, 11, 26))
        self.assertEqual(history.expiry_cycle_start(date(2026, 12, 30), known), date(2026, 12, 30))
        self.assertEqual(history.expiry_cycle_start(date(2026, 12, 29), known, earlier_cycles=1), date(2026, 10, 28))

    def test_heaviest_trade_rolls_up_reported_quantity_and_survives_backfill(self):
        opened = stamp(7)
        epoch = int(opened.timestamp())
        identity = "NSE:SBIN"
        selected = {10: {"exchange": "NSE", "tradingsymbol": "SBIN", "instrument_type": "EQ"}}
        builder = collector.MinuteBuilder(selected)
        builder.trade_stream_from = epoch
        packet = [0] * 46
        packet[0], packet[1], packet[2], packet[4], packet[11], packet[15] = 10, 10245, 60, 20900, epoch + 58, epoch + 61
        decoded = list(collector.decode(struct.pack(">HH46I", 1, 184, *packet)))[0]
        self.assertEqual((decoded["price"], decoded["trade_quantity"], decoded["trade_time"]), (102.45, 60, epoch + 58))

        def quote(agent, second, price, quantity, volume, delay=0):
            when = epoch + second
            agent.accept({"token": 10, "price": price, "volume": volume, "trade_quantity": quantity,
                          "oi": None, "trade_time": when, "timestamp": when + delay}, now=when + delay)

        quote(builder, -1, 90, 20000, 20000)   # previous trade on subscription
        quote(builder, 5, 101, 35, 20035)
        quote(builder, 58, 102.45, 60, 20900, delay=3)
        quote(builder, 58, 110, 600, 20900, delay=4)   # repeat quote volume
        quote(builder, 67, 103, 10, 22000)   # biggest quote volume jump is not the biggest trade
        quote(builder, 127, 104, 60, 22060)   # later tie
        quote(builder, 185, 105.75, 70, 22130)
        builder.flush(self.db)

        restarted = collector.MinuteBuilder(selected)
        restarted.trade_stream_from = epoch + 190
        quote(restarted, 196, 99, 20, 22150)
        restarted.flush(self.db)

        history.store(self.db, identity, opened, opened + history.MINUTE,
                      {opened: (opened, 100, 103, 99, 101, 300, None)}, [], False)
        at = opened + 6 * history.MINUTE
        for interval, expected_price in [(1, 102.45), (3, 102.45), (5, 105.75), (15, 105.75), (75, 105.75)]:
            with self.subTest(interval=interval):
                marks = live_trade_dots(self.db, identity, interval, at)
                self.assertEqual(marks[epoch]["price"], expected_price)
        self.assertEqual(live_trade_dots(self.db, identity, 3, at)[epoch]["time"], epoch + 58)
        self.assertEqual(live_trade_dots(self.db, identity, 3, at)[epoch + 180]["quantity"], 70)
        self.assertEqual(live_trade_dots(self.db, identity, 3, stamp(8, 10)), {})

    def test_main_api_clips_both_futures_legs_to_the_cash_close(self):
        cash, near, next_month = "NSE:SBIN", "NFO:SBIN26DECFUT", "NFO:SBIN27JANFUT"
        day = stamp(4).date()
        history.init_tables(self.db, [(key, "SBIN", day) for key in (cash, near, next_month)])
        self.db.executemany("INSERT INTO market.instruments VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
            (cash, 1, "NSE", "SBIN", "EQ", None, 1, day),
            (near, 2, "NFO", "SBIN26DECFUT", "FUT", date(2026, 12, 29), 750, day),
            (next_month, 3, "NFO", "SBIN27JANFUT", "FUT", date(2027, 1, 26), 750, day),
        ])
        start, end = stamp(4, 15, 12), stamp(4, 15, 18)
        for key, length, base in [(cash, 3, None), (near, 6, 1000), (next_month, 6, 2000)]:
            rows = {}
            for offset in range(length):
                when = start + offset * history.MINUTE
                rows[when] = (when, 100, 103, 99, 101, 100, base + offset if base else None)
            history.store(self.db, key, start, end, rows, [], base is not None)
        for interval in (3, 15, 75):
            with self.subTest(interval=interval):
                result = candles(self.db, cash, interval, end)
                self.assertTrue(result["mainAvailable"])
                self.assertEqual(result["expiryCycleStart"], date(2026, 11, 25))
                self.assertEqual(len(result["bars"]), 1)
                main = result["bars"][0]["main"]
                self.assertEqual((main["delta"], main["futuresVolume"], main["matchedSlots"]), (4, 600, 1))
                self.assertIsNone(main["oiAverage"])

    def test_main_freezes_the_ema_and_rolls_up_the_same_cash_slots(self):
        cash, near, next_month = [], [], []

        def session(day, base, changes):
            level = base
            for slot, change in enumerate(changes):
                for offset in range(3):
                    when = stamp(day) + (slot * 3 + offset) * history.MINUTE
                    if day != 7 or slot != 1:
                        cash.append(minute(when, 100))
                    for leg, premium in [(near, 0), (next_month, 1000)]:
                        oi = level + premium + (change if offset == 2 else 0)
                        leg.append(minute(when, 100, oi=oi))
                level += change

        session(4, 10000, [10, 10, -10, -20])
        session(7, 30000, [10, 250, 15, 20, 20, -30] + [0] * 20)
        now = stamp(7, 10, 31)

        def readings(interval, as_of):
            bars = aggregate(cash, interval, as_of)
            slots = aggregate(cash, 3, as_of)
            futures = {key: aggregate(rows, 3, as_of, futures=True, cash_clock=True) for key, rows in
                       [("near", near), ("next", next_month)]}
            values = main_indicator(slots, futures, lambda day: ("near", "next"), bars, interval, as_of,
                                    ema_length=2)
            return [values[int(bar.time.timestamp())] for bar in bars if bar.time.date() == as_of.date()]

        small, medium, large = (readings(interval, now) for interval in (3, 15, 75))
        self.assertTrue(all(value["oiAverage"] == 20 for value in small + medium + large))
        self.assertTrue(all(value["reductionAverage"] == 30 for value in small + medium + large))
        self.assertTrue(all(value["baselineThrough"] == "2026-12-04" for value in small + medium + large))
        self.assertEqual([value["delta"] for value in small[:5]], [20, 30, 40, 40, -60])
        self.assertEqual(medium[0]["delta"], 130)
        self.assertEqual(large[0]["delta"], 70)
        self.assertEqual(large[0]["delta"], sum(value["delta"] for value in medium if value["delta"] is not None))
        self.assertEqual(large[0]["delta"], sum(value["delta"] for value in small if value["delta"] is not None))
        self.assertEqual((large[0]["slots"], large[0]["matchedSlots"], large[0]["requiredSlots"]), (25, 24, 3))
        self.assertEqual((small[-1]["steadyCount"], small[-1]["unusualCount"]), (4, 3))
        self.assertEqual((large[-1]["steadyCount"], large[-1]["unusualCount"]), (1, 1))
        self.assertIsNone(large[-1]["delta"])
        self.assertEqual(large[-1]["statusDelta"], 70)

        session(8, 35000, [50])
        following = readings(3, stamp(8, 9, 18))[0]
        self.assertEqual(following["baselineThrough"], "2026-12-07")
        self.assertAlmostEqual(following["oiAverage"], 1040 / 27)
        self.assertEqual(following["reductionAverage"], 50)

    def test_dashboard_response_handles_client_disconnect(self):
        with serve(self.db, 0) as server:
            handler = object.__new__(server.RequestHandlerClass)
            handler.path = "/api/status"
            handler.send_response = Mock()
            handler.send_header = Mock()
            handler.end_headers = Mock()
            handler.wfile = Mock()
            for error in (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                with self.subTest(error=error):
                    handler.close_connection = False
                    handler.wfile.write.side_effect = error()
                    handler.reply(200, "application/json", b"{}")
                    self.assertTrue(handler.close_connection)
            handler.wfile.write.side_effect = OSError("Unexpected write error")
            with self.assertRaises(OSError):
                handler.reply(200, "application/json", b"{}")

    def test_closing_interrupts_a_request_still_reading_before_joining_it(self):
        # Windows QA, 16 Dec 2026: the process exited with ResourceInUseException because a reader was still inside a
        # statement when the connection closed. server_close now closes every cursor of the session's gate (busy ones
        # interrupted) before it joins request threads, so a long read can neither hang nor outlive the close.
        from market_pulse.storage.db_gate import DatabaseGate
        gate = DatabaseGate(self.db)
        reading, outcome = Event(), []

        def slow(handler):
            with gate.cursor() as cursor:
                reading.set()
                try:
                    cursor.execute("SELECT sum(r.range * random()) FROM range(400000000000) r").fetchall()
                    outcome.append("finished")
                except Exception as exc:
                    outcome.append(type(exc).__name__)
            handler.send_error(503)

        server = serve(gate, 0)
        server.RequestHandlerClass.do_GET = slow
        loop = Thread(target=server.serve_forever, daemon=True)
        loop.start()
        client = Thread(target=lambda: self.assertRaises(Exception, urlopen,
                                                         f"http://127.0.0.1:{server.server_port}/api/slow"), daemon=True)
        client.start()
        self.assertTrue(reading.wait(10))
        server.shutdown()
        closing = Thread(target=server.server_close, daemon=True)  # a regression hangs in the join: fail, not hang
        closing.start()
        closing.join(15)
        self.assertFalse(closing.is_alive())
        self.assertEqual(outcome, ["InterruptException"])
        self.assertEqual(len(gate.report["interrupted"]), 1)
        self.assertEqual((gate.report["busy"], gate.open_cursors()), ([], 0))
        self.db.execute("CHECKPOINT")  # the parent is free: nothing is reading

    def test_local_dashboard_routes(self):
        s = serve(self.db, 0)
        thread = Thread(target=s.serve_forever)
        thread.start()
        try:
            base = f"http://127.0.0.1:{s.server_port}"
            with urlopen(base + "/chart", timeout=5) as response:
                page = response.read()
                self.assertIn(b"/chart/app.js", page)
                self.assertIn(b"Chart style", page)
            from market_pulse.web.server import LEGACY_STATIC
            from market_pulse.perf import BUILD
            # The page is the file on disk with this process's build id added to <head>.
            expected_shell = (LEGACY_STATIC / "index.html").read_bytes().replace(
                b"<head>", f'<head>\n  <meta name="mp-build" content="{BUILD}">'.encode(), 1)
            for path in ("/", "/scan", "/sectors", "/stocks", "/setup"):
                with self.subTest(path=path), urlopen(base + path, timeout=5) as response:
                    self.assertEqual(response.headers["X-Market-Pulse-Build"], BUILD)
                    self.assertEqual(response.read(), expected_shell)
            with urlopen(base + "/api/watchlist", timeout=5) as response:
                self.assertIn(b'"symbol": "SBIN"', response.read())
            with urlopen(base + "/api/market", timeout=5) as response:
                self.assertIn(b'"observed": 0', response.read())
            with urlopen(base + "/api/stock?symbol=SBIN", timeout=5) as response:
                self.assertIn(b'"symbol": "SBIN"', response.read())
            with urlopen(base + "/api/setup", timeout=5) as response:
                self.assertIn(b'"received": []', response.read())
            with urlopen(base + "/api/instruments", timeout=5) as response:
                self.assertEqual(response.read(), b"[]")
            with urlopen(base + "/api/status", timeout=5) as response:
                self.assertIn(b"latest_completed_api_bar", response.read())
            with urlopen(base + "/chart/layout.js", timeout=5) as response:
                self.assertIn(b"PulseChartLayout", response.read())
            # OI participation exists for the NIFTY 50 and NIFTY BANK index charts only: no other chart gets an answer,
            # and an out-of-scope request starts no background pass.
            day = stamp(4).date()
            history.init_tables(self.db, [("NSE:NIFTY 50", "NIFTY", day), ("NSE:SBIN", "SBIN", day)])
            self.db.executemany("INSERT INTO market.instruments VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
                ("NSE:NIFTY 50", 256265, "NSE", "NIFTY 50", "EQ", None, 1, day),
                ("NSE:SBIN", 779521, "NSE", "SBIN", "EQ", None, 1, day)])
            for query in ("", "&instrument=NSE:SBIN", "&instrument=NSE:UNKNOWN"):
                with self.subTest(query=query), self.assertRaises(HTTPError) as refused:
                    urlopen(base + "/api/participation?interval=3&start=0&end=86400" + query.replace(" ", "%20"), timeout=5)
                self.assertEqual(refused.exception.code, 404)
            with urlopen(base + "/api/build", timeout=5) as response:
                state = json.loads(response.read())["participation"]
                self.assertEqual((state["running"], state["passes"]), (False, 0))
            # The NIFTY 50 chart is answered at once, before its first background pass: pending, no rows, every configured stock.
            with urlopen(base + "/api/participation?interval=3&start=0&end=86400&instrument=NSE:NIFTY%2050", timeout=5) as response:
                reply = json.loads(response.read())
                self.assertEqual((reply["rows"], reply["pending"], reply["interval"], reply["scope"]), ([], True, 3, "NIFTY"))
                self.assertEqual(reply["universe"], len(set(json.loads((ROOT / "config/universe.json").read_text(encoding="utf-8-sig"))["stocks"])))
            with self.assertRaises(HTTPError) as refused:
                urlopen(base + "/api/participation?interval=3&instrument=NSE:NIFTY%2050", timeout=5)
            self.assertEqual(refused.exception.code, 400)
        finally:
            s.shutdown()
            thread.join()
            s.server_close()


if __name__ == "__main__":
    main()
