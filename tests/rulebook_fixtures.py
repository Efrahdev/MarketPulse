"""Small synthetic NSE databases for the rulebook tests. Real schema (eod_schema.sql), made-up rows."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EOD_SCHEMA = ROOT / "src" / "market_pulse" / "nse" / "eod_schema.sql"

try:
    import duckdb
except ImportError:          # pragma: no cover - the tests skip without it
    duckdb = None


def fresh_db():
    con = duckdb.connect(":memory:")
    con.execute(EOD_SCHEMA.read_text(encoding="utf-8"))
    return con


def weekdays(start: date, count: int, skip=()):
    out, day = [], start
    while len(out) < count:
        if day.weekday() < 5 and day not in skip:
            out.append(day)
        day += timedelta(days=1)
    return out


def add_sessions(con, days, kind="regular", used=True):
    for d in days:
        con.execute("INSERT INTO ref.trading_day (trade_date, session_type, use_in_analysis) VALUES (?,?,?)",
                    [d, kind, used])


def add_bar(con, day, symbol, close, prev_close, *, open_=None, high=None, low=None, volume=100_000,
            delivery_qty=None, series="EQ", vwap=None, turnover=None):
    open_ = close if open_ is None else open_
    high = max(close, open_) if high is None else high
    low = min(close, open_) if low is None else low
    turnover = close * volume if turnover is None else turnover
    con.execute("""INSERT INTO clean.stock_eod_1d (trade_date, symbol, series, open, high, low, close, last,
                   prev_close, vwap, volume, turnover_rs, trades, delivery_qty, delivery_pct, is_fno)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                [day, symbol, series, open_, high, low, close, close, prev_close, vwap or close, volume,
                 turnover, 1000, delivery_qty, None, False])


def add_path(con, symbol, days, closes, start_prev=None):
    """Bars whose prev_close is the previous close (no corporate actions)."""
    prev = closes[0] if start_prev is None else start_prev
    for d, c in zip(days, closes):
        add_bar(con, d, symbol, c, prev)
        prev = c


def add_index(con, day, name, close):
    con.execute("INSERT INTO clean.index_eod_1d (trade_date, index_name, close) VALUES (?,?,?)",
                [day, name, close])


def synthetic_panel(sessions, ids, close, *, turnover=None, symbols=None, series="EQ"):
    """A rulebook.pit.Panel built directly from arrays (no database): close [T, N], NaN where absent.

    Returns are close-to-close with no corporate actions; a return needs a row on the previous session."""
    import numpy as np
    from market_pulse.rulebook import pit

    close = np.asarray(close, dtype=float)
    T, N = close.shape
    raw = {f: np.full((T, N), np.nan) for f in pit.FIELDS}
    for f in ("open", "high", "low", "close", "vwap"):
        raw[f] = close.copy()
    raw["prev_close"][1:] = close[:-1]
    raw["volume"] = np.where(np.isfinite(close), 1_000_000.0, np.nan)
    raw["turnover"] = (np.where(np.isfinite(close), close * 1_000_000.0, np.nan) if turnover is None
                       else np.asarray(turnover, dtype=float))
    raw["trades"] = np.where(np.isfinite(close), 1000.0, np.nan)
    ret = np.full((T, N), np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        ret[1:] = close[1:] / close[:-1] - 1
    reason = np.where(np.isfinite(ret), None, "gap: no trade on the previous session").astype(object)
    reason[0] = "first session"
    names = np.empty((T, N), dtype=object)
    for j, s in enumerate(symbols or ids):
        names[:, j] = s
    names[~np.isfinite(close)] = None
    ser = np.where(np.isfinite(close), series, None).astype(object)
    return pit.Panel(sessions[-1], tuple(sessions), tuple(ids), raw, ser, names, ret, reason,
                     np.ones((T, N)), (), {}, {}, True)


def factor_market(T, sectors=3, industries=2, per_industry=5, seed=7):
    """Closes [T, N] from a two-level factor model, plus a {symbol: Classification} taxonomy."""
    import numpy as np
    from market_pulse.intelligence.reference import Classification

    rng = np.random.default_rng(seed)
    market = rng.normal(0.0004, 0.010, T)
    cols, taxonomy = [], {}
    for s in range(sectors):
        sec = rng.normal(0, 0.006, T)
        for i in range(industries):
            ind = rng.normal(0, 0.004, T)
            for k in range(per_industry):
                beta = 0.6 + 0.8 * rng.random()
                r = beta * market + sec + ind + rng.normal(0, 0.012, T)
                sym = f"S{s}I{i}K{k}"
                cols.append(100 * np.exp(np.cumsum(np.log1p(r))))
                taxonomy[sym] = Classification(sym, sym, f"{s}{i}", f"Macro{s}", f"Sector {s}",
                                               f"Industry {s}.{i}", f"Basic {s}.{i}")
    return np.column_stack(cols), taxonomy


def write_gap1(folder, rows, *, counts=None, gz=False, tamper=None):
    """A MarketPulse.gap/1 corpus and acceptance record from rows (session, security_id, symbol, comparison, gap):
    gap is a simple gap for "equivalent" rows and ignored otherwise. Returns (csv_path, acceptance_path)."""
    import gzip as _gz
    import hashlib as _h
    import json as _j
    import math as _m
    from pathlib import Path as _P
    folder = _P(folder)
    lines = ["session,security_id,symbol,status,comparison,F20_gap_log,comparable_simple_gap,config,basis_epoch"]
    have = {}
    for session, sid, sym, kind, g in rows:
        have[kind] = have.get(kind, 0) + 1
        if kind == "equivalent":
            lines.append(f"{session},{sid},{sym},available,{kind},{_m.log1p(g)!r},{g!r},cfg,epoch")
        else:
            lines.append(f"{session},{sid},{sym},warmup_or_reset,{kind},,,cfg,epoch")
    text = ("\n".join(lines) + "\n").encode()
    if tamper:
        text = tamper(text)
    csv_path = folder / ("gap_comparison.csv" + (".gz" if gz else ""))
    csv_path.write_bytes(_gz.compress(text) if gz else text)
    src = {"format": "MarketPulse.gap/1", "research_only": True, "trade_authority": False, "rows": len(rows),
           "counts": counts or have, "sha256_uncompressed": _h.sha256(text).hexdigest(),
           "file": "gap_comparison.csv.gz", "sha256": _h.sha256(csv_path.read_bytes()).hexdigest() if gz else None}
    acc = {"contract": "MarketPulse.gap/1", "source": src,
           "verified": {"counts": counts or have, "max_abs_expm1_vs_simple": 0.0, "unique_keys": len(rows)}}
    acc_path = folder / "gap_corpus_acceptance.json"
    acc_path.write_text(_j.dumps(acc))
    return csv_path, acc_path
