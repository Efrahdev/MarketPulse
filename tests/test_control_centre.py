"""Control Centre: single-instance locks, the trading clock, health rules (process vs data), the integrity
checks on a small database, and the in-session controls (no duplicates, refusals, graceful stop)."""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
from threading import Event
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import duckdb  # noqa: E402

from market_pulse.control import clock as market, health, integrity  # noqa: E402
from market_pulse.control.instance import IST, InstanceLock  # noqa: E402

MONDAY = date(2026, 12, 7)  # a trading day (2026 holidays are official)


def ist(day, hh, mm, ss=0):
    return datetime(day.year, day.month, day.day, hh, mm, ss, tzinfo=IST)


class Locks(unittest.TestCase):
    def test_one_holder_and_release(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second = InstanceLock("session", folder), InstanceLock("session", folder)
            self.assertTrue(first.acquire(port=8766))
            self.assertFalse(second.acquire())            # a second copy is refused
            self.assertTrue(second.held_elsewhere())
            self.assertEqual(second.info()["port"], 8766)  # facts readable while held
            first.release()
            self.assertFalse(second.held_elsewhere())
            self.assertTrue(second.acquire())
            second.release()


class Clock(unittest.TestCase):
    def test_phases(self):
        self.assertEqual(market.market_clock(ist(MONDAY, 8, 30))["phase"], "before_open")
        self.assertEqual(market.market_clock(ist(MONDAY, 9, 5))["phase"], "pre_open")
        self.assertTrue(market.market_clock(ist(MONDAY, 11, 0))["open"])
        self.assertEqual(market.market_clock(ist(MONDAY, 15, 50))["phase"], "closed")
        self.assertEqual(market.market_clock(ist(date(2026, 12, 6), 11, 0))["phase"], "weekend")
        self.assertEqual(market.market_clock(ist(date(2026, 12, 25), 11, 0))["phase"], "holiday")

    def test_nse_day_and_last_session(self):
        evening = market.market_clock(ist(MONDAY, 20, 0))
        self.assertEqual(evening["nse_expected_day"], "2026-12-04")  # today's files not due before 21:30
        self.assertTrue(evening["nse_today_pending"])
        self.assertEqual(market.market_clock(ist(MONDAY, 22, 0))["nse_expected_day"], "2026-12-07")
        self.assertEqual(market.market_clock(ist(MONDAY, 11, 0))["last_finished_session"], "2026-12-04")
        self.assertEqual(market.minutes_elapsed(ist(MONDAY, 9, 20), MONDAY), 3)
        self.assertEqual(market.minutes_elapsed(ist(MONDAY, 22, 0), date(2026, 12, 4), futures=True), 385)  # 15:40 close before 7 Dec


class Health(unittest.TestCase):
    open_clock = market.market_clock(ist(MONDAY, 11, 0))
    now = ist(MONDAY, 11, 0)

    def status(self, **changes):
        base = {"stage": "collecting", "updated_ist": (self.now - timedelta(seconds=5)).isoformat(),
                "subscribed": 880, "instruments_seen": 880, "last_exchange_ist": (self.now - timedelta(seconds=2)).isoformat(),
                "never_seen": [], "write_errors": 0, "last_write_ok_ist": self.now.isoformat()}
        base.update(changes)
        return base

    def test_connected_but_no_ticks_is_a_data_error(self):
        card = health.collector(True, self.status(last_exchange_ist=(self.now - timedelta(seconds=300)).isoformat()),
                                self.open_clock, self.now)
        self.assertEqual(card["process"]["state"], "running")
        self.assertEqual(card["data"]["state"], "error")
        self.assertEqual(card["overall"], "error")

    def test_ticking_is_healthy_and_quiet_instruments_warn(self):
        fresh = {"ticking": 880, "quiet": [], "subscribed": 880}
        self.assertEqual(health.collector(True, self.status(), self.open_clock, self.now, fresh)["overall"], "ok")
        quiet = {"ticking": 800, "quiet": [("NFO:X", 400)] * 80, "subscribed": 880}
        card = health.collector(True, self.status(), self.open_clock, self.now, quiet)
        self.assertEqual(card["data"]["state"], "warn")
        self.assertIn("80 quiet", card["data"]["label"])

    def test_stuck_status_and_not_running_while_open(self):
        stuck = health.collector(True, self.status(updated_ist=(self.now - timedelta(seconds=90)).isoformat()),
                                 self.open_clock, self.now)
        self.assertEqual(stuck["process"]["state"], "error")
        off = health.collector(False, self.status(stage="stopped"), self.open_clock, self.now, signed_in=True)
        self.assertEqual(off["data"]["state"], "error")  # market open, nothing collecting
        self.assertTrue(off["actions"]["start"])

    def test_write_failures_are_reported(self):
        card = health.collector(True, self.status(write_errors=3, last_write_error="IOException", unsaved_minutes=40,
                                                  last_write_ok_ist=(self.now - timedelta(seconds=200)).isoformat()),
                                self.open_clock, self.now)
        self.assertEqual(card["data"]["state"], "error")
        self.assertIn("Saving is failing", card["data"]["label"])

    def test_history_nse_and_engine(self):
        closed = market.market_clock(ist(MONDAY, 22, 0))
        now = ist(MONDAY, 22, 0)
        h = health.history(True, {"stage": "pass_finished"}, closed, now,
                           coverage={"instruments": 877, "behind": 0, "failing": 0, "target_ist": "2026-12-07T15:45+05:30"})
        self.assertEqual(h["overall"], "ok")
        h = health.history(False, {"stage": "authentication_error", "error": "rejected"}, closed, now)
        self.assertEqual(h["process"]["state"], "error")
        n = health.nse({}, {"last": {"at_ist": "2026-12-07 21:22:15", "status": "ok", "detail": "full: code 0"}},
                       closed, now, coverage={"latest_day": "2026-12-04", "trading_days_behind": 1})
        self.assertEqual(n["data"]["state"], "warn")
        self.assertTrue(n["last_success"] is None or n["last_success"].endswith("+05:30"))
        self.assertEqual(health.engine(None, {}, closed, now)["process"]["state"], "unknown")
        e = health.engine({"running": True, "stage": "current", "detail": "ok", "run_now_supported": True},
                          {"charts": 3, "chart_mb": 2.0}, closed, now)
        self.assertEqual(e["overall"], "ok")
        self.assertTrue(e["actions"]["run"])


def small_database(day, *, cash_minutes, future_minutes, covered):
    db = duckdb.connect()
    db.execute("SET TimeZone='Asia/Kolkata'")
    db.execute("CREATE SCHEMA market; CREATE SCHEMA raw")
    db.execute("""CREATE TABLE market.instruments (instrument_id VARCHAR, instrument_token BIGINT, exchange VARCHAR,
        trading_symbol VARCHAR, instrument_type VARCHAR, expiry DATE, lot_size INTEGER, mapped_on DATE)""")
    db.execute("""CREATE TABLE market.bars_1m (instrument_id VARCHAR, bar_start TIMESTAMPTZ, source VARCHAR)""")
    db.execute("""CREATE TABLE market.history_state (instrument_id VARCHAR, covered_through TIMESTAMPTZ,
        last_request_at TIMESTAMPTZ, last_rows INTEGER, last_missing INTEGER, last_error VARCHAR)""")
    db.execute("CREATE TABLE raw.cash_bhavcopy_1d (trad_dt DATE)")
    db.execute("CREATE TABLE raw.fo_bhavcopy_1d (trad_dt DATE)")
    db.execute("CREATE TABLE raw.delivery_1d (date1 DATE)")
    db.execute("INSERT INTO market.instruments VALUES ('NSE:SBIN',1,'NSE','SBIN','EQ',NULL,1,?),"
               "('NFO:SBIN26DECFUT',2,'NFO','SBIN26DECFUT','FUT','2026-12-29',750,?)", [day, day])
    opening = ist(day, 9, 15)
    db.executemany("INSERT INTO market.bars_1m VALUES (?, ?, 'kite_historical')",
                   [("NSE:SBIN", opening + timedelta(minutes=i)) for i in range(cash_minutes)]
                   + [("NFO:SBIN26DECFUT", opening + timedelta(minutes=i)) for i in range(future_minutes)])
    db.execute("INSERT INTO market.history_state VALUES ('NSE:SBIN', ?, NULL, 0, 0, NULL), "
               "('NFO:SBIN26DECFUT', ?, NULL, 0, 0, 'Kite history HTTP 500 after retries.')", [covered, covered])
    for table in ("cash_bhavcopy_1d", "fo_bhavcopy_1d"):
        db.execute(f"INSERT INTO raw.{table} VALUES (?)", [date(2026, 12, 4)])
    db.execute("INSERT INTO raw.delivery_1d VALUES (?)", [date(2026, 12, 4)])
    return db


class Integrity(unittest.TestCase):
    def test_measured_from_the_database(self):
        now = ist(MONDAY, 22, 0)
        db = small_database(MONDAY, cash_minutes=375, future_minutes=200, covered=ist(MONDAY, 15, 45))
        result = integrity.run_checks(db, now)
        checks = {c["id"]: c for c in result["checks"]}
        self.assertEqual(checks["minutes_last_session"]["state"], "warn")  # the only future is 190 minutes short
        rows = {r["instrument"]: r for r in result["instruments"]}
        self.assertTrue(rows["NSE:SBIN"]["complete"])
        self.assertEqual((rows["NFO:SBIN26DECFUT"]["last_session"], rows["NFO:SBIN26DECFUT"]["last_expected"]), (200, 390))
        self.assertFalse(rows["NFO:SBIN26DECFUT"]["complete"])
        self.assertEqual(result["history"]["failing"], 1)
        self.assertEqual(result["nse"]["latest_day"], "2026-12-04")
        self.assertEqual(result["nse"]["trading_days_behind"], 1)  # NSE has published 7 Dec by 22:00
        self.assertEqual(checks["nse"]["state"], "warn")
        self.assertEqual(result["instruments"][0]["instrument"], "NFO:SBIN26DECFUT")  # incomplete first

    def test_history_behind(self):
        now = ist(MONDAY, 22, 0)
        db = small_database(MONDAY, cash_minutes=375, future_minutes=390, covered=ist(MONDAY, 11, 0))
        result = integrity.run_checks(db, now)
        self.assertEqual(result["history"]["behind"], 2)


class FakeServer:
    def __init__(self):
        self.nightly = mock.Mock()
        self.nightly.status.return_value = {"running": False, "lines": []}


class FakeHandler:
    def __init__(self, body=None):
        raw = json.dumps(body or {}).encode()
        self.headers = {"Content-Length": str(len(raw))} if body is not None else {}
        self.rfile = mock.Mock(read=mock.Mock(return_value=raw))
        self.connection = mock.Mock()
        self.sent = None

    def json(self, code, payload):
        self.sent = (code, payload)


class Controls(unittest.TestCase):
    def make(self):
        from market_pulse.control.services import Services
        self.loops = []
        release = Event()

        def history_loop(db, headers, jobs, stop, final, once, rerun):
            self.loops.append(1)
            while not stop.is_set() and not release.is_set():
                stop.wait(0.05)
        services = Services(duckdb.connect(), FakeServer(), mode="managed", until=datetime.strptime("16:00", "%H:%M").time(),
                            history_loop=history_loop, backup_after_close=lambda db, nightly=None: None,
                            resolve_kite=None)
        return services, release

    def test_refusals_without_sign_in(self):
        services, _ = self.make()
        handler = FakeHandler({})
        services.handle(handler, "POST", mock.Mock(path="/api/control/collector/start"))
        self.assertEqual(handler.sent[0], 409)
        self.assertIn("Sign in to Kite first", handler.sent[1]["error"])
        reply = services.start_all()
        self.assertTrue(reply["needs_sign_in"])
        self.assertTrue(services.pending_start_all)

    def test_sync_twice_never_runs_two_loops(self):
        services, release = self.make()
        services.kite = {"key": "k", "token": "t", "selected": {}, "jobs": {}, "missing": [], "headers": {},
                         "day": datetime.now(IST).date()}
        services.auth.adopt("k", "t")
        services.sync_history()
        first = services.history_thread
        reply = services.sync_history()
        self.assertIs(services.history_thread, first)
        self.assertIn("fresh check", reply["message"])
        self.assertTrue(services.history_rerun.is_set())
        time.sleep(0.1)
        self.assertEqual(len(self.loops), 1)
        services.request_shutdown("test")
        self.assertTrue(services.shutdown.is_set())
        services.close()
        self.assertFalse(services.history_alive())
        release.set()

    def test_status_answers_without_a_session(self):
        services, _ = self.make()
        handler = FakeHandler()
        with mock.patch.object(services.integrity, "latest", return_value={"result": None, "running": False, "error": None}):
            services.handle(handler, "GET", mock.Mock(path="/api/control/status"))
        code, payload = handler.sent
        self.assertEqual(code, 200)
        self.assertEqual(set(payload["components"]), {"auth", "collector", "history", "nse", "engine", "server"})
        self.assertEqual(payload["components"]["engine"]["process"]["state"], "unknown")  # no engine attached



class TokenRefusal(unittest.TestCase):
    """16 Dec 2026: the collector kept retrying an expired Kite token from 07:06 IST for hours ("reconnecting", 627
    tries) while a fresh sign-in only reached Kite history. A refused token now stops the collector with its reason,
    a dropped connection still reconnects, and a new sign-in restarts the collector once."""

    def run_collect(self, failures):
        """collector.collect against a fake WebSocket whose connect() raises each of `failures` in turn, then halts."""
        from market_pulse.connectors.kite import collector
        class Halt(Event):                                      # no real back-off pause between tries
            def wait(self, timeout=None):
                return self.is_set()
        halt, calls, stages = Halt(), [], []

        def connect(*args, **kwargs):
            calls.append(1)
            if len(calls) >= len(failures):
                halt.set()
            raise failures[min(len(calls), len(failures)) - 1]
        until = datetime.now(IST) + timedelta(hours=1)
        with mock.patch.object(collector, "connect", connect), \
                mock.patch.object(collector, "status", lambda stage, **kw: stages.append((stage, kw))), \
                mock.patch.object(collector.time, "sleep", lambda s: None), \
                mock.patch.object(collector, "LIVE", None):
            error = None
            try:
                collector.collect("k", "t", {}, [], mock.MagicMock(), until, halt=halt)
            except collector.login.CheckError as exc:
                error = exc
        return calls, stages, error

    def refused(self, code):
        from websockets.exceptions import InvalidStatus
        from websockets.http11 import Response
        from websockets.datastructures import Headers
        return InvalidStatus(Response(code, "Forbidden", Headers()))

    def test_refused_token_stops_retrying_and_reports_the_reason(self):
        from market_pulse.connectors.kite import collector
        calls, stages, error = self.run_collect([self.refused(403), self.refused(403)])
        self.assertEqual(len(calls), 1)                         # no second try with the same token
        self.assertIsInstance(error, collector.TokenRefused)
        self.assertIn("sign in to Kite again", str(error))
        self.assertIn("HTTP 403", str(error))
        self.assertNotIn("reconnecting", [s for s, _ in stages])
        self.assertIsNone(collector.refused_status(self.refused(500)))   # a server error is not a refusal

    def test_a_dropped_connection_still_reconnects(self):
        from market_pulse.connectors.kite import collector
        calls, stages, error = self.run_collect([ConnectionResetError("drop"), self.refused(503)])
        self.assertIsNone(error)
        self.assertEqual(len(calls), 2)                         # the drop was retried
        self.assertEqual([kw.get("error_type") for s, kw in stages if s == "reconnecting"][:1], ["ConnectionResetError"])

    def services(self):
        from market_pulse.control.services import Services
        services = Services(duckdb.connect(), FakeServer(), mode="managed", until=datetime.strptime("16:00", "%H:%M").time(),
                            history_loop=lambda *a: None, backup_after_close=lambda db, nightly=None: None,
                            resolve_kite=lambda cursor, session, day, symbols: ({"1": {}}, {}, {}, [], {}))
        return services

    def test_a_new_sign_in_restarts_a_collector_stopped_for_its_token_once(self):
        from market_pulse.control import services as module
        services, runs = self.services(), []

        def fake_collect(key, token, selected, missing, db, until, halt=None):
            runs.append(token)
            if token == "old":
                raise module.collector.TokenRefused("Kite refused the live token (HTTP 403): sign in to Kite again.")
            halt.wait(5)
        open_clock = {"collect_possible": True}
        with mock.patch.object(module.collector, "collect", fake_collect), \
                mock.patch.object(module.collector, "status", lambda *a, **k: None), \
                mock.patch.object(module.market, "market_clock", lambda now=None: open_clock), \
                mock.patch.object(module.market, "at", lambda day, t: datetime.now(IST) + timedelta(hours=1)):
            services.kite = {"key": "k", "token": "old", "selected": {"1": {}}, "jobs": {}, "missing": [], "headers": {},
                             "day": datetime.now(IST).date()}
            services.auth.adopt("k", "old")
            services.start_collector()
            services.collector_thread.join(2)
            self.assertFalse(services.collector_alive())
            self.assertTrue(services.collector_refused)
            self.assertFalse(services.renew_collector("old"))   # the refused token itself never restarts it
            services._on_session(None, "k", "new")              # the page's sign-in path
            for _ in range(40):
                if services.collector_alive():
                    break
                time.sleep(0.05)
            self.assertTrue(services.collector_alive())
            self.assertEqual(runs, ["old", "new"])
            self.assertFalse(services.renew_collector("new"))   # the same token again changes nothing
            first = services.collector_thread
            self.assertTrue(services.renew_collector("newer"))  # a running collector on an older token is replaced
            for _ in range(60):
                if services.collector_thread is not first and services.collector_alive():
                    break
                time.sleep(0.05)
            self.assertFalse(first.is_alive())
            self.assertEqual(runs, ["old", "new", "new"])       # restarted with the session's current token
            services.collector_halt.set()
            services.collector_thread.join(2)

    def test_a_sign_in_never_starts_a_collector_stopped_on_purpose(self):
        services = self.services()
        self.assertFalse(services.renew_collector("new"))       # never started
        services.collector_refused = False
        self.assertFalse(services.renew_collector("new"))


if __name__ == "__main__":
    unittest.main()
