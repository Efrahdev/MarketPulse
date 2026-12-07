"""Regression tests for the 7 Dec 2026 dashboard fixes.

1. An earlier day picked in the date menu: built from the sessions MarketHistory keeps for today's board
   (it used to re-read 100 days of minutes, 10 to 22 s, and a second pick got 503), with identical results,
   and its kept reply is not thrown away when the page's version moves.
2. NSE delivery: today's reports, not yet published during the day, no longer stop the nightly workflow
   from importing the earlier days already downloaded (4 Dec's files sat unloaded all day).
"""
from datetime import date, time as clock_time, timedelta
import json
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import MagicMock, patch
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from market_pulse.connectors.kite import history
from market_pulse.nse import download, pipeline
from market_pulse.web import legacy_view
from market_pulse.web.market_view import DashboardData, MarketHistory, read_buckets

import test_phase3 as phase3  # a module name, so its own tests are not collected here again
from test_phase3 import TODAY, at, text


class PastDayFromKeptSessions(phase3.Fixture):
    def products(self, day, **options):
        board = DashboardData(self.db, self.listing, day, self.now, include_open_slot=True, compact_history=True, **options)
        market = DashboardData(self.db, self.listing, day, self.now, compact_history=True, **options)
        slot = DashboardData(self.db, self.listing, day, self.now, 3, compact_history=True, **options)
        return {"day": text(legacy_view.legacy_day(board)), "scan": text(market.scan()), "table": text(market.table()),
                "slot table": text(slot.table()), "eod": text({sym: market.eod[sym] for sym in sorted(market.eod)})}

    def test_earlier_days_match_a_direct_read(self):
        cache = MarketHistory(None)
        DashboardData(self.db, self.listing, TODAY, self.now, compact_history=True, market_history=cache)  # today's board fills it
        checks = cache.checks
        for day in (self.days[-2], self.days[-3], self.days[5], self.days[0]):
            reference, kept = self.products(day), self.products(day, market_history=cache)
            for name in reference:
                with self.subTest(day=day, product=name):
                    self.assertEqual(kept[name], reference[name])
            self.assertEqual(json.loads(kept["day"])["date"], day.isoformat())  # that day, not today
        self.assertEqual(cache.checks, checks)  # served from the kept sessions: no new read of the 100 days

    def test_a_correction_to_an_earlier_session_is_seen(self):
        cache = MarketHistory(None)
        day = self.days[-3]
        self.products(day, market_history=cache)
        self.minutes(self.ids[1][0], self.ids[1][1], day, 375, bump=2.0)  # Kite corrects that session
        self.assertEqual(self.products(day, market_history=cache), self.products(day))

    def test_sessions_older_than_the_kept_ones_are_read_from_the_table(self):
        cache = MarketHistory(None)
        ids = sorted({i for i, _ in self.ids})
        midnight = lambda d: history.session_time(d, clock_time.min)
        start, end = midnight(self.days[0] - timedelta(days=3)), midnight(self.days[-3] + timedelta(days=1))
        kept_start = midnight(self.days[6])  # the kept range begins after `start`: the head comes from the table
        got = cache.read_past(self.db, ids, start, end, kept_start, midnight(TODAY))
        want = read_buckets(self.db, ids, start, end)
        self.assertEqual(sorted(got), sorted(want))
        self.assertTrue(all(got[key] == want[key] for key in want))
        self.assertTrue(any(day < self.days[6] for _, day in got))


class PastDayKeptReply(phase3.KeptReplies):
    # the server fixture only; test_phase3 runs its own tests
    test_same_version_is_served_from_the_kept_reply_and_a_correction_rebuilds = None
    test_momentum_is_kept_until_end_of_day_data_changes = None
    test_board_is_built_ahead_when_the_version_moves = None

    def test_earlier_day_is_kept_when_the_version_moves(self):
        day = self.days[-2]
        version = json.loads(self.get("/api/version")[0])["version"]
        first, _ = self.get(f"/api/day?dataset=live&date={day}&revision={quote(version)}")
        self.assertEqual(self.last("/api/day")["x"]["cache"], "built")
        self.assertEqual(json.loads(first)["date"], day.isoformat())
        self.minutes_today(126)  # today moves on: the page asks again with the new version
        self.now = at(TODAY, 11, 22)
        moved = json.loads(self.get("/api/version")[0])["version"]
        self.assertNotEqual(moved, version)
        again, _ = self.get(f"/api/day?dataset=live&date={day}&revision={quote(moved)}")
        self.assertEqual(self.last("/api/day")["x"]["cache"], "hit")
        self.assertEqual(again, first)


class TodayNotPublishedYet(TestCase):
    def run_download(self, today, published=()):
        def get_one(src, d, p, cfg, log):
            return "ok" if d != today or src.key in published else "not_published"
        with patch.object(download, "get_one", get_one), patch.object(download.S, "today_ist", lambda: today), \
                patch.object(download.S, "append_csv"), patch.object(download.time, "sleep"), \
                patch.object(download, "previous_trading_day", lambda d: d - timedelta(days=1)):
            return download.run([today - timedelta(days=3), today], final_pass=False, dry_run=False)

    def test_today_is_pending_not_a_failure(self):
        today = date(2026, 12, 7)
        report = self.run_download(today)
        self.assertEqual(report["days"], ["2026-12-04"])
        self.assertEqual(report["pending"], [{"date": "2026-12-07", "source": "cash_bhavcopy", "status": "not_published"}])
        self.assertEqual(report["missing"], report["pending"])  # the command line still says it is missing

    def test_evening_with_only_the_cash_files_out_is_pending_too(self):
        today = date(2026, 12, 7)  # 17:23 IST on 7 Dec: cash, delivery, ban list and short selling, no F&O yet
        report = self.run_download(today, published={"cash_bhavcopy", "delivery", "fo_ban_list", "short_selling"})
        self.assertEqual(report["days"], ["2026-12-04", "2026-12-07"])
        self.assertEqual({r["source"] for r in report["pending"]},
                         {"fo_bhavcopy", "index_close", "combined_oi_mwpl", "participant_oi", "participant_vol", "fii_derivative_stats"})
        self.assertEqual(report["missing"], report["pending"])
        with patch.object(download, "get_one", lambda *a: "ok" if a[1] != today or a[0].key == "cash_bhavcopy" else "not_published"), \
                patch.object(download.S, "today_ist", lambda: today), patch.object(download.S, "append_csv"), \
                patch.object(download.time, "sleep"), patch.object(download, "previous_trading_day", lambda d: d):
            final = download.run([today], final_pass=True, dry_run=False)
        self.assertEqual(final["pending"], [])  # the night's last pass: still missing is missing
        self.assertTrue(final["missing"])

    def nightly(self, report):
        class Imported(Exception):
            pass
        night = pipeline.Nightly.__new__(pipeline.Nightly)
        night.db = MagicMock()  # never reached for a query: the import step stops the run below
        self.before = "not called"

        def load_all(conn, before=None):
            self.before = before
            raise Imported
        with patch.object(pipeline.inbox, "collect", lambda: []), \
                patch.object(pipeline.download, "days_to_process", lambda start, today: []), \
                patch.object(pipeline.download, "run", lambda days, final_pass, dry_run: report), \
                patch.object(pipeline.load_raw, "load_all", load_all), patch.object(pipeline.S, "progress"):
            try:
                return night.run_steps("full", allow_missing=False, offline=False)
            except Imported:
                return "imported"

    def test_nightly_imports_earlier_days_while_today_is_pending(self):
        today = {"date": "2026-12-07", "source": "cash_bhavcopy", "status": "not_published"}
        self.assertEqual(self.nightly({"days": ["2026-12-04"], "missing": [today], "holidays": [], "pending": [today]}), "imported")
        self.assertEqual(self.before, date(2026, 12, 7))  # today's files wait until all of them are out

    def test_a_complete_run_imports_everything(self):
        self.assertEqual(self.nightly({"days": ["2026-12-04"], "missing": [], "holidays": [], "pending": []}), "imported")
        self.assertIsNone(self.before)

    def test_a_missing_earlier_report_still_stops_the_import(self):
        gap = {"date": "2026-12-04", "source": "delivery", "status": "not_published"}
        self.assertEqual(self.nightly({"days": ["2026-12-04"], "missing": [gap], "holidays": [], "pending": []}), 2)
        self.assertEqual(self.before, "not called")


class ImportBefore(TestCase):
    def test_files_from_the_held_day_are_not_imported(self):
        import tempfile
        from market_pulse.nse import load_raw
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        (folder / "short_selling").mkdir()
        for name in ("shortselling_04122026.csv", "shortselling_07122026.csv"):
            (folder / "short_selling" / name).write_text("x", encoding="utf-8")
        seen = []

        def reader(path):
            seen.append(path.name)
            raise ValueError("stop here")
        con = MagicMock()
        con.execute.return_value.fetchall.return_value = [(1,)]
        sources = {"short_selling": ("short_selling", "shortselling_*.csv", load_raw._ddmmyyyy, reader, "raw.short_selling_1d")}
        with patch.object(load_raw, "SOURCES", sources), patch.object(load_raw.S, "path", lambda key: folder), \
                patch.object(load_raw, "check"), patch.object(load_raw.S, "ROOT", folder.parent):
            load_raw.load_all(con, verbose=False, before=date(2026, 12, 7))
        self.assertEqual(seen, ["shortselling_04122026.csv"])
