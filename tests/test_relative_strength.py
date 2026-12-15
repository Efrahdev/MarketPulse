"""Tracker item 13: one relative-strength kernel, against the equal-weight F&O market, for every tab and the strategy."""
from datetime import date, timedelta
from pathlib import Path
import sys
from unittest import TestCase

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse import relative_strength as K  # noqa: E402
from market_pulse.intelligence import features  # noqa: E402
from market_pulse.nse import settings as nse_settings, signals  # noqa: E402
from market_pulse.nse.common import cfg  # noqa: E402

DAYS = [date(2026, 9, 1) + timedelta(days=k) for k in range(60) if (date(2026, 9, 1) + timedelta(days=k)).weekday() < 5]
STOCKS = {  # symbol: (sector, industry, F&O)
    "A1": ("Power", "Power", True), "A2": ("Power", "Power", True), "A3": ("Power", "Power", True),
    "A4": ("Power", "Power", True), "B1": ("Realty", "Realty", True), "B2": ("Realty", "Realty", True),
    "C1": ("Realty", "Realty", False),  # not in F&O: has an RS, is not part of the market
}


def frame(seed=7):
    rng = np.random.default_rng(seed)
    rows = []
    for symbol, (_, _, fno) in STOCKS.items():
        close = 100.0
        for day in DAYS:
            r = rng.normal(0.0005, 0.015)
            previous, close = close, close * (1 + r)
            # `ret` is what signals.load_inputs takes from the price kernel (here every basis is plain)
            rows.append({"trade_date": day, "symbol": symbol, "close": close, "prev_close": previous,
                         "ret": close / previous - 1, "is_fno": fno})
    p = pd.DataFrame(rows)
    inst = pd.DataFrame([{"symbol": s, "tv_sector": v[0], "tv_industry": v[1]} for s, v in STOCKS.items()])
    return p, inst


def nifty(scale=1.0):
    return pd.DataFrame({"trade_date": DAYS, "index_name": "Nifty 50",
                         "close": [20000 * (1 + scale * 0.01 * np.sin(k)) for k in range(len(DAYS))], "change_pct": 0.0})


def returns(p):
    wide = p.pivot(index="trade_date", columns="symbol", values="close") / p.pivot(index="trade_date", columns="symbol", values="prev_close") - 1
    return wide.sort_index()


class Kernel(TestCase):
    def test_the_rotation_engine_and_the_strategy_share_it(self):
        self.assertIs(features.relative, K.relative)
        self.assertIs(features.rs_line, K.line)
        source = (ROOT / "src/market_pulse/intelligence/features.py").read_text(encoding="utf-8")
        self.assertNotIn("lr - market_lr", source)
        engine = (ROOT / "src/market_pulse/nse/engine.py").read_text(encoding="utf-8")
        self.assertNotIn("rs_vs_nifty", engine)
        self.assertIn('blended_pct(f, "rs_market_20", c)', engine)

    def test_strategy_rs20_is_the_log_return_against_the_equal_weight_fno_market(self):
        p, inst = frame()
        out = signals.relative_signals(p, nifty(), inst, cfg())
        r = returns(p)
        fno = [s for s, v in STOCKS.items() if v[2]]
        valid = r[fno].notna()
        prior = valid.shift(1, fill_value=False)   # in F&O at the previous close, with a return today
        market = r[fno].where(prior).mean(axis=1, skipna=True).where(prior.any(axis=1))
        rel = np.log1p(r).sub(np.log1p(market), axis=0)
        expected = 100.0 * rel.rolling(20, min_periods=20).sum()
        for symbol in ("A1", "B2", "C1"):
            got = out[out.symbol == symbol].set_index("trade_date")["rs_market_20"]
            np.testing.assert_allclose(got.to_numpy(), expected[symbol].to_numpy(), atol=1e-9, equal_nan=True)
        self.assertTrue(out["rs_market_20"].notna().any())

    def test_nifty_does_not_move_any_rs_number(self):
        p, inst = frame()
        one = signals.relative_signals(p, nifty(1.0), inst, cfg())
        two = signals.relative_signals(p, nifty(5.0), inst, cfg())
        for col in ("rs_market_5", "rs_market_20", "rs_market_60", "rs_peer_20", "rs_rank_all", "red_day_resilience_60d"):
            np.testing.assert_allclose(one[col].astype(float), two[col].astype(float), equal_nan=True)

    def test_peer_rs_leaves_the_stock_out(self):
        p, inst = frame()
        out = signals.relative_signals(p, nifty(), inst, cfg())
        r = returns(p)
        # A1 has three other Power stocks (the minimum): peers are A2, A3, A4, each in F&O at the previous close.
        peers = r[["A2", "A3", "A4"]].mean(axis=1)
        peers.iloc[0] = np.nan
        expected = 100.0 * (np.log1p(r["A1"]) - np.log1p(peers)).rolling(20, min_periods=20).sum()
        got = out[out.symbol == "A1"].set_index("trade_date")["rs_peer_20"]
        np.testing.assert_allclose(got.to_numpy(), expected.to_numpy(), atol=1e-9, equal_nan=True)


class Schema(TestCase):
    def test_an_existing_database_moves_to_the_new_columns(self):
        db = duckdb.connect()
        db.execute("CREATE SCHEMA sig")
        db.execute("""CREATE TABLE sig.stock_relative_1d (trade_date DATE NOT NULL, symbol VARCHAR NOT NULL,
            rs_vs_nifty DOUBLE, rs_vs_nifty_chg_20d DOUBLE, rs_vs_sector DOUBLE, rs_vs_sector_chg_20d DOUBLE,
            rs_new_high_60d BOOLEAN, red_day_resilience_60d DOUBLE, corr_sector_20d DOUBLE,
            rs_rank_all DOUBLE, rs_rank_sector DOUBLE, PRIMARY KEY (trade_date, symbol))""")
        db.execute("INSERT INTO sig.stock_relative_1d (trade_date, symbol, rs_vs_nifty) VALUES ('2026-12-01', 'X', 1)")
        sql = nse_settings.path("schema_sql").read_text(encoding="utf-8")
        db.execute(sql)
        db.execute(sql)  # runs every night: must be repeatable
        cols = [r[0] for r in db.execute("DESCRIBE sig.stock_relative_1d").fetchall()]
        for col in ("rs_market_5", "rs_market_20", "rs_market_60", "rs_peer_20", "corr_peer_20d", "rs_rank_all"):
            self.assertIn(col, cols)
        self.assertFalse([c for c in cols if c.startswith("rs_vs_") or c == "corr_sector_20d"])
        self.assertIn("rs_market_20", [r[0] for r in db.execute("DESCRIBE sig.sector_1d").fetchall()])
        db.execute("SELECT * FROM feed.stock_card_latest").fetchall()
