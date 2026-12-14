"""L1 validation: coverage, consistency and reconciliation before any feature is calculated.

Findings never change data. They are stored (intel.quality_day, intel.quality_issue), carried into every
snapshot's Data coverage score, and shown on the Data health view. A stock that fails a check on a session
is treated as unavailable for that session's features (never as a zero).
"""
from __future__ import annotations

from datetime import datetime, timezone

import numpy as np

EXTREME_RETURN = 0.25           # a daily move this large without a recorded adjustment is flagged
RECONCILE_PRICE = 0.005         # Kite vs NSE close
RECONCILE_VOLUME = 0.05         # Kite vs NSE cash volume


def price_anchor_mask(open_, high, low, close, volume):
    """Structural validity of raw EOD prices, independent of return size.

    This is not proof of source correctness. A close can be usable as the
    next interval's anchor even if its incoming return is quarantined.
    Missing volume is permitted; invalid/negative volume is not.
    """
    o, h, l, c, v = map(lambda x: np.asarray(x, dtype=float),
                         (open_, high, low, close, volume))
    if any(x.shape != c.shape for x in (o, h, l, v)):
        raise ValueError("Price anchor axis mismatch")
    return (np.isfinite(o) & np.isfinite(h) & np.isfinite(l) & np.isfinite(c)
            & (o > 0) & (h > 0) & (l > 0) & (c > 0)
            & (l <= np.minimum(o,c) + 1e-9)
            & (np.maximum(o,c) <= h + 1e-9)
            & (np.isnan(v) | (np.isfinite(v) & (v >= 0))))


def panel_checks(panel, adjustments=(), *, tracked=None):
    """Checks on the daily panel. Returns (valid mask [T, N], per-session coverage, issues).

    `adjustments`: (symbol, ex_date) pairs with a recorded corporate action."""
    T, N = panel.T, panel.N
    adjusted = set(adjustments)
    close, o, h, l = panel.close, panel.open, panel.high, panel.low
    present = ~np.isnan(close)
    with np.errstate(invalid="ignore"):
        ohlc_ok = (~present) | ((l <= np.fmin(o, close) + 1e-9) & (np.fmax(o, close) <= h + 1e-9) & (l > 0))
        ohlc_ok |= np.isnan(o) | np.isnan(h) | np.isnan(l)  # partial rows are judged by the return checks
        volume_ok = np.isnan(panel.volume) | (panel.volume >= 0)
        oi_ok = np.isnan(panel.fut_oi) | (panel.fut_oi >= 0)
        extreme = np.abs(panel.ret) > EXTREME_RETURN
    valid = present & ohlc_ok & volume_ok & ~np.isnan(panel.ret)
    issues = []
    for i, day in enumerate(panel.sessions):
        for j in np.flatnonzero(present[i] & ~ohlc_ok[i]):
            issues.append((day, "nse_eod", panel.symbols[j], "ohlc_inconsistent", "error",
                           f"O {o[i, j]:g} H {h[i, j]:g} L {l[i, j]:g} C {close[i, j]:g}"))
        for j in np.flatnonzero(~volume_ok[i]):
            issues.append((day, "nse_eod", panel.symbols[j], "negative_volume", "error", ""))
        for j in np.flatnonzero(~oi_ok[i]):
            issues.append((day, "fo_eod", panel.symbols[j], "negative_oi", "error", ""))
        for j in np.flatnonzero(extreme[i]):
            symbol = panel.symbols[j]
            if (symbol, day) in adjusted:
                continue
            valid[i, j] = False
            issues.append((day, "nse_eod", symbol, "extreme_return", "warn",
                           f"{panel.ret[i, j]:+.1%} without a recorded corporate action: excluded that session"))
        for j in np.flatnonzero(present[i] & (panel.volume[i] == 0)):
            issues.append((day, "nse_eod", panel.symbols[j], "no_trades", "info", "close carried, volume 0"))
        missing_oi = panel.fno[i] & np.isnan(panel.fut_oi[i])
        if not panel.provisional or i < T - 1:
            for j in np.flatnonzero(missing_oi):
                issues.append((day, "fo_eod", panel.symbols[j], "futures_oi_missing", "warn", ""))
    coverage = []
    for i, day in enumerate(panel.sessions):
        provisional = panel.provisional and i == T - 1
        fno = panel.fno[i]
        coverage.append({
            "session": day,
            "prices": float(present[i].mean()) if N else 0.0,
            "valid": float(valid[i].mean()) if N else 0.0,
            "delivery": None if provisional else float((~np.isnan(panel.delivery_qty[i])).mean()) if N else 0.0,
            "futures_oi": float((~np.isnan(panel.fut_oi[i]) & fno).sum() / fno.sum()) if fno.any() else None,
            "provisional": provisional,
        })
    if tracked is not None:
        tracked = np.asarray(tracked)

        if tracked.shape != (T,N) or tracked.dtype.kind != "b":
            raise ValueError("Invalid quality coverage membership mask")

        for i,day in enumerate(panel.sessions):
            scope = tracked[i]
            n = int(scope.sum())
            fno = panel.fno[i] & scope

            coverage[i]["prices"] = (
                float(present[i,scope].mean()) if n else None
            )

            coverage[i]["valid"] = (
                float(valid[i,scope].mean()) if n else None
            )

            coverage[i]["delivery"] = (
                None if coverage[i]["provisional"] or not n
                else float(
                    (~np.isnan(panel.delivery_qty[i,scope])).mean()
                )
            )

            coverage[i]["futures_oi"] = (
                float(
                    (~np.isnan(panel.fut_oi[i]) & fno).sum()
                    / fno.sum()
                ) if fno.any() else None
            )

        row_index = {
            day:i for i,day in enumerate(panel.sessions)
        }

        col_index = {
            symbol:j for j,symbol in enumerate(panel.symbols)
        }

        issues = [
            item for item in issues
            if tracked[row_index[item[0]],col_index[item[2]]]
        ]

    return valid, coverage, issues


def reconcile(panel, kite_daily):
    """Compare Kite cash minutes (summed per session) with NSE's official close and volume.

    `kite_daily`: {(session, symbol): (close, volume)} from completed sessions' 15-minute buckets."""
    issues = []
    col = {s: j for j, s in enumerate(panel.symbols)}
    row = {d: i for i, d in enumerate(panel.sessions)}
    checked = differ = 0
    for (day, symbol), (kclose, kvolume) in kite_daily.items():
        i, j = row.get(day), col.get(symbol)
        if i is None or j is None or (panel.provisional and i == panel.T - 1):
            continue
        nclose, nvolume = panel.close[i, j], panel.volume[i, j]
        if np.isnan(nclose) or kclose is None:
            continue
        checked += 1
        if abs(kclose / nclose - 1) > RECONCILE_PRICE:
            differ += 1
            issues.append((day, "reconcile", symbol, "close_differs", "warn",
                           f"Kite {kclose:g} vs NSE {nclose:g}"))
        if kvolume is not None and nvolume and abs(kvolume / nvolume - 1) > RECONCILE_VOLUME:
            issues.append((day, "reconcile", symbol, "volume_differs", "info",
                           f"Kite {kvolume:,.0f} vs NSE {nvolume:,.0f}"))
    return {"checked": checked, "close_differs": differ}, issues


def minute_checks(conn, start, end):
    """Checks on the canonical one-minute candles of [start, end): invalid OHLC, negative volume or OI,
    and more than one row per instrument and minute after the source rule (must be none)."""
    from market_pulse.connectors.kite.history import PREFERRED_CANDLES
    row = conn.execute(f"""
        WITH canonical AS (
            SELECT instrument_id, bar_start, open, high, low, close, volume, open_interest
            FROM market.bars_1m WHERE bar_start >= ? AND bar_start < ? AND closed {PREFERRED_CANDLES}
        )
        SELECT count(*),
               count(*) FILTER (WHERE low > least(open, close) OR high < greatest(open, close) OR low <= 0),
               count(*) FILTER (WHERE volume < 0 OR open_interest < 0),
               count(*) - count(DISTINCT (instrument_id, bar_start))
        FROM canonical""", [start, end]).fetchone()
    return {"minutes": row[0], "ohlc_invalid": row[1], "negative": row[2], "duplicates": row[3]}


def store(conn, coverage, issues, sources=("nse_eod",)):
    """Replace the stored findings of the sessions checked (re-checking a session replaces its rows)."""
    now = datetime.now(timezone.utc)
    days = sorted({c["session"] for c in coverage})
    if not days:
        return
    conn.execute("DELETE FROM intel.quality_issue WHERE session_date IN (SELECT unnest(?::DATE[]))", [days])
    conn.execute("DELETE FROM intel.quality_day WHERE session_date IN (SELECT unnest(?::DATE[]))", [days])
    for c in coverage:
        if c["provisional"]:
            continue
        for source, value in (("prices", c["prices"]), ("valid", c["valid"]), ("delivery", c["delivery"]),
                              ("futures_oi", c["futures_oi"])):
            if value is not None:
                conn.execute("INSERT INTO intel.quality_day VALUES (?,?,?,?,?,?,?,?)",
                             [c["session"], source, None, None, None, value, None, now])
    if issues:
        conn.executemany("INSERT INTO intel.quality_issue VALUES (?,?,?,?,?,?,?)",
                         [(*issue, now) for issue in issues if issue[0] in set(days)])
