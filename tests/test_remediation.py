"""Checks for the market calendar file, the nightly backup and the smaller chart replies."""
from datetime import date, time
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from unittest import TestCase

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse import market_calendar
from market_pulse.connectors.kite import history
from market_pulse.storage import backup
from market_pulse.web.server import DATASETS, ChartResults, chart_view


class CalendarTests(TestCase):
    def test_holidays_come_from_the_calendar_file(self):
        self.assertIs(history.HOLIDAYS, market_calendar.HOLIDAYS)
        self.assertTrue(market_calendar.is_holiday(date(2026, 1, 26)))
        self.assertFalse(history.regular_day(date(2026, 1, 26)))
        self.assertTrue(history.regular_day(date(2026, 12, 7)))

    def test_closing_times_follow_each_era(self):
        self.assertEqual(history.regular_close(date(2026, 7, 31)), time(15, 30))
        self.assertEqual(history.regular_close(date(2026, 8, 3)), time(15, 15))
        self.assertEqual(history.regular_close(date(2026, 8, 3), futures=True), time(15, 40))
        self.assertEqual(history.regular_close(date(2026, 12, 7)), time(15, 30))
        self.assertEqual(history.regular_close(date(2026, 12, 7), futures=True), time(15, 45))
        self.assertEqual(history.regular_close(date(2026, 12, 29), futures=True, index_expiry=True), time(15, 30))

    def test_warns_when_next_year_is_not_official(self):
        self.assertEqual(market_calendar.warnings(date(2026, 6, 1)), [])
        messages = market_calendar.warnings(date(2026, 12, 7))
        self.assertEqual(len(messages), 1)
        self.assertIn("2027", messages[0])


class BackupTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = duckdb.connect(str(self.root / "live.duckdb"))
        self.addCleanup(self.db.close)
        self.db.execute("CREATE SCHEMA market")
        self.db.execute("CREATE TABLE market.bars_1m AS SELECT range AS n FROM range(500)")
        self.config = {"enabled": True, "folder": self.root / "backups", "keep": 2}
        self.messages = []

    def run_backup(self, day, **options):
        return backup.nightly_backup(self.db, day, config=self.config, log=self.messages.append, **options)

    def test_copy_is_verified_and_only_the_newest_are_kept(self):
        for day in (date(2026, 12, 3), date(2026, 12, 4), date(2026, 12, 7)):
            target = self.run_backup(day)
            self.assertTrue(target.exists())
        kept = sorted(path.name for path in self.config["folder"].glob("*.duckdb"))
        self.assertEqual(kept, ["market_pulse_20261204.duckdb", "market_pulse_20261207.duckdb"])
        manifest = json.loads(target.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["candle_rows"], 500)
        self.assertFalse(list(self.config["folder"].glob("*.partial")))
        with duckdb.connect(str(target), read_only=True) as copy:
            self.assertEqual(copy.execute("SELECT count(*) FROM market.bars_1m").fetchone()[0], 500)

    def test_runs_once_per_day(self):
        first = self.run_backup(date(2026, 12, 7))
        stamp = first.stat().st_mtime_ns
        self.db.execute("INSERT INTO market.bars_1m VALUES (999)")
        self.assertEqual(self.run_backup(date(2026, 12, 7)), first)
        self.assertEqual(first.stat().st_mtime_ns, stamp)

    def test_waits_while_the_nse_workflow_runs(self):
        self.assertIsNone(self.run_backup(date(2026, 12, 7), lock=Lock(), busy=lambda: True))
        self.assertIn("postponed", self.messages[0])
        self.assertFalse(list(self.config["folder"].glob("*.duckdb")))

    def test_switched_off(self):
        self.config["enabled"] = False
        self.assertIsNone(self.run_backup(date(2026, 12, 7)))


class ChartReplyTests(TestCase):
    def setUp(self):
        extra = {name: {"value": index} for index, name in enumerate(DATASETS)}
        self.result = {"instrument": "NSE:SBIN", "readAt": 1,
                       "bars": [{"time": 60 * minute, "close": minute, **extra} for minute in range(10)]}

    def test_since_returns_only_newer_candles(self):
        view = chart_view(self.result, since=420)
        self.assertEqual([bar["time"] for bar in view["bars"]], [420, 480, 540])
        self.assertEqual(view["since"], 420)
        self.assertEqual(len(self.result["bars"]), 10)

    def test_dataset_keeps_one_data_window_set(self):
        bar = chart_view(self.result, dataset="tracker")["bars"][0]
        self.assertIn("tracker", bar)
        self.assertFalse(set(DATASETS) - {"tracker"} & set(bar))
        main = chart_view(self.result, dataset="main")["bars"][0]
        self.assertFalse(set(DATASETS) & set(main))

    def test_recent_results_are_reused(self):
        cache, calls = ChartResults(ttl=60, size=2), []
        build = lambda: calls.append(1) or {"bars": []}
        cache.get("a", build)
        cache.get("a", build)
        self.assertEqual(len(calls), 1)
        cache.get("b", build)
        cache.get("c", build)
        cache.get("a", build)
        self.assertEqual(len(calls), 4)
