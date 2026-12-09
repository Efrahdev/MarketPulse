"""Historical Steady OI uses the existing score over closed-candle prefixes."""
from datetime import date
from unittest.mock import patch
from market_pulse.web.market_view import DashboardData


def test_steady_replay_prefixes_and_missing_capture():
    data = DashboardData.__new__(DashboardData)
    data.day = date(2026, 12, 9)
    data.rolls = set()
    data.items = [{"symbol": "A", "benchmark": False}, {"symbol": "B", "benchmark": False}]
    data.candles = {data.day.isoformat(): {
        "A": [{"time": "09:30"}, {"time": "09:45"}],
        "B": [{"time": "09:45"}],
    }}
    def score(cs, cfg, roll=False):
        return dict(usable_candles=len(cs), provisional=False, strong=True, score=len(cs) * 40,
                    added_candles=len(cs), ov_vs_usual=1, net_units=1, side="long", price_ok=True)
    with patch("market_pulse.web.market_view.strategy_settings", return_value={}), \
         patch("market_pulse.web.market_view.steady_buildup", side_effect=score):
        rows = data.live_steady_history()
    assert [r["scan_time"] for r in rows] == ["09:30", "09:45"]
    assert [(r["symbol"], r["score"]) for r in rows[0]["steady"]] == [("A", 40)]
    assert [(r["symbol"], r["score"]) for r in rows[1]["steady"]] == [("A", 80), ("B", 40)]
