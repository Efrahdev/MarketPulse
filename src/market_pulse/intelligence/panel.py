"""The point-in-time daily panel: one row per session, one column per tracked stock.

All calculations downstream read this panel, never the database, so the live engine and the research
replay use the same numbers. Values that do not exist stay NaN (never filled from another source); a
genuine zero stays zero.

Daily return = NSE close / NSE previous close - 1. NSE states the previous close already adjusted for
splits and bonuses, so returns and every return-based feature are corporate-action adjusted; the
adjusted price line is the chain of these returns (reference.py records each detected adjustment).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

import numpy as np

from . import availability
from .reference import has_table

INDEXES = ("Nifty 500", "Nifty 50", "India VIX")
ARRAYS = ("open", "high", "low", "close", "prev_close", "ret", "volume", "turnover", "trades", "delivery_qty",
          "delivery_pct", "vwap", "fut_oi", "fut_oi_change", "fut_volume", "fut_near_close", "basis",
          "rollover")


@dataclass
class Panel:
    sessions: list            # session dates, oldest first
    symbols: list             # stock symbols (columns)
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    prev_close: np.ndarray
    ret: np.ndarray           # adjusted daily return
    volume: np.ndarray
    turnover: np.ndarray      # rupees
    trades: np.ndarray
    delivery_qty: np.ndarray
    delivery_pct: np.ndarray
    vwap: np.ndarray
    fut_oi: np.ndarray        # all stock futures expiries added (shares)
    fut_oi_change: np.ndarray
    fut_volume: np.ndarray
    fut_near_close: np.ndarray
    basis: np.ndarray         # near futures basis %
    rollover: np.ndarray      # (next + far OI) / all OI %
    fno: np.ndarray           # bool: had stock futures that session
    in_ban: np.ndarray        # bool: F&O ban that session
    expiry: np.ndarray        # bool [T]: a stock futures monthly expiry session
    index_close: dict         # name -> [T]
    provisional: bool = False         # the last row is an intraday reading, not a completed session
    as_of_time: datetime | None = None
    rvol_time_adjusted: np.ndarray | None = None  # [N], provisional row only: volume vs same time earlier
    notes: list = field(default_factory=list)
    slot_close: np.ndarray | None = None  # [slots, N], provisional row only: today's close at each completed slot

    @property
    def T(self):
        return len(self.sessions)

    @property
    def N(self):
        return len(self.symbols)

    def column(self, symbol):
        return self.symbols.index(symbol)

    def adjusted_close(self):
        """Chain-linked adjusted price line (last row = actual close)."""
        growth = np.where(np.isnan(self.ret), 0.0, self.ret) + 1.0
        level = np.cumprod(growth, axis=0)
        last = self.close[-1]
        line = level / level[-1] * np.where(np.isnan(last), 1.0, last)
        return np.where(np.isnan(self.close), np.nan, line)  # only ratios of this line are used (scale-free)

    def through(self, k):
        """The panel as it stood at session index k (rows 0..k): the same object a replay of that day uses."""
        cut = {name: getattr(self, name)[: k + 1] for name in ARRAYS + ("fno", "in_ban")}
        return Panel(self.sessions[: k + 1], list(self.symbols), **cut, expiry=self.expiry[: k + 1],
                     index_close={n: v[: k + 1] for n, v in self.index_close.items()},
                     provisional=False, as_of_time=availability.at(self.sessions[k], availability.time(15, 30)),
                     notes=list(self.notes))


def sessions_through(conn, through: date):
    """Analysis sessions (muhurat excluded) up to and including `through`."""
    if not has_table(conn, "ref", "trading_day"):
        return []
    return [r[0] for r in conn.execute("""
        SELECT trade_date FROM ref.trading_day WHERE use_in_analysis AND trade_date <= ?
        ORDER BY trade_date""", [through]).fetchall()]


def load_daily(conn, symbols, through: date, decision_time: datetime | None = None) -> Panel:
    """The completed sessions up to `through` whose end-of-day data is usable at `decision_time`
    (default: the daily decision time of `through`)."""
    decision_time = decision_time or availability.daily_decision_time(through)
    sessions = availability.usable_eod_sessions(sessions_through(conn, through), decision_time)
    T, N = len(sessions), len(symbols)
    row = {d: i for i, d in enumerate(sessions)}
    col = {s: j for j, s in enumerate(symbols)}
    data = {name: np.full((T, N), np.nan) for name in ARRAYS}
    fno = np.zeros((T, N), dtype=bool)
    in_ban = np.zeros((T, N), dtype=bool)
    expiry = np.zeros(T, dtype=bool)
    index_close = {name: np.full(T, np.nan) for name in INDEXES}
    if T:
        first = sessions[0]
        for d, s, o, h, l, c, pc, v, t, n, dq, dp, vw, f in conn.execute("""
            SELECT trade_date, symbol, open, high, low, close, prev_close, volume, turnover_rs, trades,
                   delivery_qty, delivery_pct, vwap, is_fno
            FROM clean.stock_eod_1d
            WHERE trade_date BETWEEN ? AND ? AND symbol IN (SELECT unnest(?::VARCHAR[]))
        """, [first, through, list(symbols)]).fetchall():
            i, j = row.get(d), col.get(s)
            if i is None or j is None:
                continue
            for name, value in (("open", o), ("high", h), ("low", l), ("close", c), ("prev_close", pc),
                                ("volume", v), ("turnover", t), ("trades", n), ("delivery_qty", dq),
                                ("delivery_pct", dp), ("vwap", vw)):
                if value is not None:
                    data[name][i, j] = value
            fno[i, j] = bool(f)
        if has_table(conn, "clean", "fno_stock_1d"):
            for d, s, oi, ch, fv, nc, b, ro, ban in conn.execute("""
                SELECT trade_date, symbol, fut_oi_shares, fut_oi_change_shares, fut_volume_shares, near_close,
                       near_basis_pct, rollover_pct, in_ban
                FROM clean.fno_stock_1d
                WHERE trade_date BETWEEN ? AND ? AND symbol IN (SELECT unnest(?::VARCHAR[]))
            """, [first, through, list(symbols)]).fetchall():
                i, j = row.get(d), col.get(s)
                if i is None or j is None:
                    continue
                for name, value in (("fut_oi", oi), ("fut_oi_change", ch), ("fut_volume", fv),
                                    ("fut_near_close", nc), ("basis", b), ("rollover", ro)):
                    if value is not None:
                        data[name][i, j] = value
                fno[i, j] = fno[i, j] or oi is not None
                in_ban[i, j] = bool(ban)
        for d, flag in conn.execute("""SELECT trade_date, is_stock_expiry FROM ref.trading_day
                                       WHERE trade_date BETWEEN ? AND ?""", [first, through]).fetchall():
            if d in row:
                expiry[row[d]] = bool(flag)
        if has_table(conn, "clean", "index_eod_1d"):
            for d, name, c in conn.execute("""
                SELECT trade_date, index_name, close FROM clean.index_eod_1d
                WHERE trade_date BETWEEN ? AND ? AND index_name IN (SELECT unnest(?::VARCHAR[]))
            """, [first, through, list(INDEXES)]).fetchall():
                if d in row and c is not None:
                    index_close[name][row[d]] = c
    with np.errstate(divide="ignore", invalid="ignore"):
        ret = data["close"] / data["prev_close"] - 1.0
    ret[~np.isfinite(ret)] = np.nan
    data["ret"] = ret
    panel = Panel(sessions, list(symbols), **data, fno=fno, in_ban=in_ban, expiry=expiry,
                  index_close=index_close, as_of_time=decision_time)
    if T and np.isnan(data["fut_oi"][-1]).all():
        panel_note = f"No NSE F&O bhavcopy loaded for {sessions[-1]}: futures OI features are unavailable that session"
    else:
        panel_note = None
    missing = [s for s in symbols if T and np.isnan(data["close"][-1, col[s]])]
    if panel_note:
        panel.notes.append(panel_note)
    if missing:
        panel.notes.append(f"No NSE close on {sessions[-1]} for {len(missing)} stocks: {', '.join(missing[:8])}")
    return panel


def with_provisional_row(panel: Panel, session: date, as_of: datetime, values: dict, rvol=None) -> Panel:
    """Append today's intraday reading as a provisional last row (intraday.py builds `values`).

    End-of-day-only fields (delivery, trades, NSE previous close) are not known during the session:
    they stay NaN on that row. The return uses yesterday's NSE close as the base."""
    T, N = panel.T, panel.N
    grow = {}
    for name in ARRAYS:
        old = getattr(panel, name)
        new = np.full((T + 1, N), np.nan)
        new[:T] = old
        grow[name] = new
    for name, vector in values.items():
        if not name.startswith("_"):
            grow[name][T] = vector
    previous_close = panel.close[-1] if T else np.full(N, np.nan)
    grow["prev_close"][T] = previous_close
    with np.errstate(divide="ignore", invalid="ignore"):
        r = grow["close"][T] / previous_close - 1.0
    r[~np.isfinite(r)] = np.nan
    grow["ret"][T] = r
    fno = np.vstack([panel.fno, panel.fno[-1:] if T else np.zeros((1, N), dtype=bool)])
    in_ban = np.vstack([panel.in_ban, panel.in_ban[-1:] if T else np.zeros((1, N), dtype=bool)])
    expiry = np.append(panel.expiry, bool(values.get("_expiry", False)))
    readings = values.get("_index", {})
    index_close = {name: np.append(series, readings.get(name, np.nan)) for name, series in panel.index_close.items()}
    result = Panel(panel.sessions + [session], list(panel.symbols), **grow, fno=fno, in_ban=in_ban,
                   expiry=expiry, index_close=index_close, provisional=True, as_of_time=as_of,
                   rvol_time_adjusted=rvol, notes=list(panel.notes),
                   slot_close=values.get("_slot_close"))
    return result
