"""Watchlist price snapshots do not build charts or read the database."""
from datetime import date
from threading import Lock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from market_pulse.web.bar_store import BarStore


class TestWatchlistQuotes(TestCase):
    def setUp(self):
        self.store = BarStore.__new__(BarStore)
        self.store.lock = Lock()
        def day(t, price):
            return SimpleNamespace(times=[t], bar=lambda i: f"[{t},0,0,0,{price}]")
        days = {date(2026, 12, 7): day(100, 90), date(2026, 12, 8): day(200, 100)}
        def entry(contract):
            return SimpleNamespace(lock=Lock(), spec=SimpleNamespace(contract=contract, symbol="TEST"), days={3: days})
        self.store.entries = {"NSE:TEST": entry(False), "NFO:TESTFUT": entry(True)}

    def test_cached_cash_and_no_futures(self):
        with patch("market_pulse.web.bar_store.LIVE.cash_quotes", return_value={}):
            self.assertEqual(self.store.cash_quotes(), {
                "NSE:TEST": {"price": 100, "previous_close": 90, "as_of": 200}})

    def test_fresh_live_quote_wins_and_locked_chart_does_not_block(self):
        live = {"NSE:TEST": {"price": 105.05, "previous_close": 90, "as_of": 201}}
        with patch("market_pulse.web.bar_store.LIVE.cash_quotes", return_value=live):
            with self.store.entries["NSE:TEST"].lock:
                self.assertEqual(self.store.cash_quotes(), live)
            self.assertEqual(self.store.cash_quotes(), live)

    def test_newer_cached_session_wins(self):
        live = {"NSE:TEST": {"price": 80, "previous_close": 75, "as_of": 99}}
        with patch("market_pulse.web.bar_store.LIVE.cash_quotes", return_value=live):
            self.assertEqual(self.store.cash_quotes()["NSE:TEST"]["price"], 100)
