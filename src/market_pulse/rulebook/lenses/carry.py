"""Carry-adjusted basis, rollover against its own normal, roll cost, arbitrage shadow (build plan 5.10, step 21).
Logged only; F&O stocks only; never in the live path.

    b      = ln F - ln[(S - PV(Div)) x (1 + r_f * tau)],   PV(Div) = sum over dividends k of Div_k / (1 + r_f * tau_k)
             (fix 5, outside review, 12 Dec 2026: the discrete-dividend cost-of-carry fair value F* =
             (S - PV(Div)) x G(t, T), in logs, b = ln(F / F*). G is simple interest, 1 + r_f * tau, because the 91-day
             T-bill yield is quoted as a simple annual yield on a 365-day year; tau_k counts calendar days from t to
             the ex-date of dividend k. ln(F / F*) is used, not (F - F*) / S: the two agree to first order, and the log
             adds across horizons and does not depend on the price level.)
             The earlier approximation b_approx = ln(F / S) - r_f * tau + ln(1 + Div / S) is logged as basis_log_approx.
             F the near-month futures settlement price, S the underlying close (both closing-session averages),
             r_f the 91-day T-bill yield known that evening, tau calendar days to the near expiry / 365, Div the
             rupees per share of dividends known by t with ex-date after t and on or before the near expiry.
             Unknown on the expiry day itself (tau = 0), when the rate is unknown, or when the captured
             corporate-action spans do not cover every ex-date to the expiry; the dividend-unadjusted
             b_ex = ln(F / S) - r_f * tau is logged under its own name.
    basis percentile = mid-rank of b against the stock's own b over the prior 250 sessions in the same
             sessions-to-expiry bucket (basis shrinks mechanically into expiry); at least 20 earlier values.
    rollover share = (next + far OI) / total OI; matched = share at k sessions before expiry minus the mean at the
             same k in the previous 3 series.
    roll cost = ln(F_next / F_near) * 365 / (calendar days between the two expiries), annualised; roll excess =
             roll cost - r_f.
    arbitrage shadow = delivery above expected (a1 > 0), OI up, a typical-sized move (a3 < 1) and b in the top
             fifth of its own bucket history. A flag, not a claim about who traded.
Sessions to expiry count the panel's sessions after t up to the expiry, and past the panel's last session the
weekdays in NSE's published holiday list (config/market_calendar.json), so nothing after t is read.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import numpy as np

from .oi import PREVIOUS_SERIES, series_index

BUCKETS = (0, 3, 6, 11, 16)          # sessions to expiry: 0-2, 3-5, 6-10, 11-15, 16+
HISTORY = 250
MIN_HISTORY = 20
RICH_PCT = 80.0

LENS_IDS = ("oi.carry_adjusted_basis", "oi.rollover", "delivery.arbitrage_shadow")


@dataclass
class CarryInputs:
    near: np.ndarray        # near-month futures settlement price [T,N]
    next: np.ndarray        # next-month futures settlement price
    spot: np.ndarray        # underlying close
    oi_near: np.ndarray     # shares
    oi_next: np.ndarray
    oi_far: np.ndarray
    expiries: tuple         # stock-futures expiries, sorted (published calendar)
    rate: np.ndarray        # [T] annual decimal, NaN unknown
    dividends: object       # carry_inputs.Dividends
    holidays: tuple = ()    # future holidays (dates) beyond the panel


@dataclass
class Carry:
    sessions_left: np.ndarray        # [T]
    tau_days: np.ndarray             # [T]
    basis_raw: np.ndarray            # ln(F/S)
    basis_ex_dividend: np.ndarray
    basis: np.ndarray
    basis_reason: np.ndarray         # [T,N] object
    dividend_inside: np.ndarray      # bool
    basis_percentile: np.ndarray
    rollover_share: np.ndarray
    rollover_matched: np.ndarray
    roll_cost: np.ndarray
    roll_excess: np.ndarray
    arbitrage_shadow: np.ndarray     # float 1/0, NaN unknown
    basis_log_approx: np.ndarray = None   # fix 5: the earlier first-order formula, kept for comparison


def sessions_to_expiry(sessions, expiries, holidays=()):
    """([T] sessions after t up to its series' expiry, [T] series number, [T] calendar days to it)."""
    sid, _ = series_index(sessions, expiries)
    ex = sorted(expiries)
    T = len(sessions)
    left = np.full(T, -1)
    tau = np.full(T, np.nan)
    pos = {d: t for t, d in enumerate(sessions)}
    last = sessions[-1] if T else None
    hol = [h for h in holidays]
    for t in range(T):
        if sid[t] < 0:
            continue
        e = ex[sid[t]]
        tau[t] = (e - sessions[t]).days
        if e <= last:
            # the count of panel sessions in (t, e]; e is a session on any normal expiry
            j = pos.get(e)
            if j is None:
                j = int(np.searchsorted(np.array(sessions, dtype="datetime64[D]"), np.datetime64(e), "right")) - 1
            left[t] = j - t
        else:
            beyond = np.busday_count(np.datetime64(last + dt.timedelta(1)), np.datetime64(e + dt.timedelta(1)),
                                     holidays=np.array(hol, dtype="datetime64[D]"))
            left[t] = (T - 1 - t) + int(beyond)
    return left, sid, tau


def bucket_of(left):
    b = np.full(len(left), -1)
    for i, lo in enumerate(BUCKETS):
        b[left >= lo] = i
    b[left < 0] = -1
    return b


def measure(panel, inp: CarryInputs, a1=None, a3=None, oi_change=None) -> Carry:
    T, N = panel.T, panel.N
    sessions = panel.sessions
    left, sid, tau = sessions_to_expiry(sessions, inp.expiries, inp.holidays)
    F, F2, S = (np.asarray(x, float) for x in (inp.near, inp.next, inp.spot))
    r = np.asarray(inp.rate, float)[:, None]
    with np.errstate(divide="ignore", invalid="ignore"):
        raw = np.where((F > 0) & (S > 0), np.log(F / S), np.nan)
    tau_y = (tau / 365.0)[:, None]
    reason = np.full((T, N), None, dtype=object)
    expiry_day = (tau == 0)[:, None] & np.ones((1, N), bool)
    ex_div = raw - r * tau_y
    ex_div[expiry_day] = np.nan
    div, covered = _dividend_terms(sessions, sid, inp.expiries, inp.dividends, T, N)
    with np.errstate(invalid="ignore"):
        approx = ex_div + np.log1p(np.where(S > 0, div / S, np.nan))
    approx[~covered[:, None] & np.ones((1, N), bool)] = np.nan
    pv = _dividend_pv(sessions, sid, inp.expiries, inp.dividends, np.asarray(inp.rate, float), T, N)
    with np.errstate(invalid="ignore", divide="ignore"):
        g = 1.0 + r * tau_y
        net = S - pv
        basis = np.where((F > 0) & (net > 0) & (g > 0), np.log(F) - np.log(np.where(net > 0, net, 1.0)) - np.log(g),
                         np.nan)
    basis[expiry_day] = np.nan
    basis[~covered[:, None] & np.ones((1, N), bool)] = np.nan
    reason[~np.isfinite(raw)] = "no futures or spot price"
    reason[np.isfinite(raw) & ~np.isfinite(r * np.ones((1, N)))] = "financing rate unknown"
    reason[np.isfinite(raw) & np.isfinite(r * np.ones((1, N))) & ~covered[:, None]] = "dividends not captured"
    reason[np.isfinite(raw) & expiry_day] = "expiry day"
    inside = div > 0
    pct = _bucket_percentile(basis, bucket_of(left))
    # rollover share, matched on k sessions before expiry
    tot = np.asarray(inp.oi_near, float) + np.asarray(inp.oi_next, float) + np.asarray(inp.oi_far, float)
    with np.errstate(invalid="ignore", divide="ignore"):
        share = np.where(tot > 0, (np.asarray(inp.oi_next, float) + np.asarray(inp.oi_far, float)) / tot, np.nan)
    at = {}
    for t in range(T):
        if sid[t] >= 0 and left[t] >= 0:
            at.setdefault((sid[t], left[t]), t)
    matched = np.full((T, N), np.nan)
    for t in range(T):
        s, k = sid[t], left[t]
        if s < 0 or k < 0:
            continue
        rows = [at.get((s - j, k)) for j in range(1, PREVIOUS_SERIES + 1)]
        if all(x is not None and x < t for x in rows):
            matched[t] = share[t] - np.mean(share[rows], axis=0)
    # roll cost: near to next expiry
    ex = sorted(inp.expiries)
    gap = np.full(T, np.nan)
    for t in range(T):
        if 0 <= sid[t] < len(ex) - 1:
            gap[t] = (ex[sid[t] + 1] - ex[sid[t]]).days
    with np.errstate(divide="ignore", invalid="ignore"):
        roll = np.where((F > 0) & (F2 > 0) & (gap[:, None] > 0), np.log(F2 / F) * 365.0 / gap[:, None], np.nan)
    excess = roll - r
    shadow = np.full((T, N), np.nan)
    if a1 is not None and a3 is not None and oi_change is not None:
        a1, a3, dO = (np.asarray(x, float) for x in (a1, a3, oi_change))
        known = np.isfinite(a1) & np.isfinite(a3) & np.isfinite(dO) & np.isfinite(pct)
        with np.errstate(invalid="ignore"):
            flag = (a1 > 0) & (dO > 0) & (a3 < 1) & (pct >= RICH_PCT)
        shadow = np.where(known, flag.astype(float), np.nan)
    return Carry(left, tau, raw, ex_div, basis, reason, inside, pct, share, matched, roll, excess, shadow, approx)


def _dividend_terms(sessions, sid, expiries, divs, T, N):
    ex = sorted(expiries)
    div = np.zeros((T, N))
    covered = np.zeros(T, bool)
    if divs is None:
        return div, covered
    spans = sorted(divs.spans)
    strict = getattr(divs, "strict", True)
    for t in range(T):
        if sid[t] < 0:
            continue
        lo, hi = sessions[t] + dt.timedelta(1), ex[sid[t]]
        # B.2: a span counts on an evening only once it had been received by that evening (or, outside strict
        # mode, as reconstructed history); "no record" is "no dividend" only inside such a span
        seen = [(sp[0], sp[1]) for sp in spans
                if len(sp) < 3 or sp[2] is None or not strict or sp[2] <= sessions[t]]
        covered[t] = hi < lo or _covers(seen, lo, hi)
    for rec in divs.records:
        j, known, exd, amount = rec[:4]
        until = rec[4] if len(rec) > 4 else None       # the version is replaced after this evening (Track B)
        for t in range(T):
            if sid[t] < 0:
                continue
            if known <= sessions[t] < exd <= ex[sid[t]] and (until is None or sessions[t] <= until):
                div[t, j] += amount
    return div, covered


def _dividend_pv(sessions, sid, expiries, divs, rate, T, N):
    """[T, N] present value at t of the dividends known by t with ex-date after t and on or before the near expiry,
    each discounted at simple interest to its own ex-date: Div / (1 + r_f * days / 365)."""
    ex = sorted(expiries)
    pv = np.zeros((T, N))
    if divs is None:
        return pv
    for rec in divs.records:
        j, known, exd, amount = rec[:4]
        until = rec[4] if len(rec) > 4 else None
        for t in range(T):
            if sid[t] < 0:
                continue
            if known <= sessions[t] < exd <= ex[sid[t]] and (until is None or sessions[t] <= until):
                pv[t, j] += amount / (1.0 + rate[t] * (exd - sessions[t]).days / 365.0)
    return pv


def _covers(spans, lo, hi):
    reach = lo
    for a, b in spans:
        if a <= reach <= b + dt.timedelta(1):
            reach = max(reach, b + dt.timedelta(1))
        if reach > hi:
            return True
    return reach > hi


def _bucket_percentile(x, bucket):
    T, N = x.shape
    out = np.full((T, N), np.nan)
    for t in range(1, T):
        if bucket[t] < 0:
            continue
        lo = max(0, t - HISTORY)
        mask = bucket[lo:t] == bucket[t]
        if mask.sum() < MIN_HISTORY:
            continue
        past = x[lo:t][mask]
        cur = x[t]
        ok = np.isfinite(past)
        n = ok.sum(axis=0)
        below = (ok & (past < cur)).sum(axis=0)
        eq = (ok & (past == cur)).sum(axis=0)
        with np.errstate(invalid="ignore", divide="ignore"):
            v = 100.0 * (below + 0.5 * eq) / n
        out[t] = np.where(np.isfinite(cur) & (n >= MIN_HISTORY), v, np.nan)
    return out


def load(con, panel, rate, divs, holidays=()) -> CarryInputs:
    """Near and next futures prices from clean.futures_1d, OI by month from clean.fno_stock_1d."""
    T, N = panel.T, panel.N
    nan = lambda: np.full((T, N), np.nan)  # noqa: E731
    near, nxt, spot, o1, o2, o3 = nan(), nan(), nan(), nan(), nan(), nan()
    index = {d: t for t, d in enumerate(panel.sessions)}
    sym = np.array(panel.symbol, dtype=object)
    col = [{s: j for j, s in enumerate(sym[t]) if s} for t in range(T)]
    lo, hi = panel.sessions[0], panel.sessions[-1]
    for d, s, rank, settle, close, und in con.execute(
            "SELECT trade_date, underlying, expiry_rank, settle_price, close, underlying_close FROM clean.futures_1d "
            "WHERE underlying_type = 'stock' AND expiry_rank IN (1, 2) AND trade_date BETWEEN ? AND ?",
            [lo, hi]).fetchall():
        t = index.get(d)
        j = col[t].get(s) if t is not None else None
        if j is None:
            continue
        price = settle if settle else close
        (near if rank == 1 else nxt)[t, j] = price if price else np.nan
        if rank == 1 and und:
            spot[t, j] = und
    for d, s, a, b, c in con.execute(
            "SELECT trade_date, symbol, fut_oi_near_shares, fut_oi_next_shares, fut_oi_far_shares "
            "FROM clean.fno_stock_1d WHERE trade_date BETWEEN ? AND ?", [lo, hi]).fetchall():
        t = index.get(d)
        j = col[t].get(s) if t is not None else None
        if j is None:
            continue
        o1[t, j], o2[t, j], o3[t, j] = (np.nan if v is None else v for v in (a, b, c))
    o3 = np.where(np.isfinite(o1) & ~np.isfinite(o3), 0.0, o3)        # no far contract listed = none held
    ex = tuple(sorted(d for (d,) in con.execute(
        "SELECT expiry_date FROM ref.fo_expiry WHERE underlying_type = 'stock' "
        "UNION SELECT DISTINCT expiry_date FROM clean.futures_1d WHERE underlying_type = 'stock'").fetchall()))
    return CarryInputs(near, nxt, spot, o1, o2, o3, ex, rate, divs, tuple(holidays))
